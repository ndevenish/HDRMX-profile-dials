"""Hardware performance counters per step via `perf stat` (counting mode, follows children).

Events are probed once per host: whatever the CPU/kernel/perf_event_paranoid allows
is used and recorded.  With perf_event_paranoid >= 2 only user-space is counted (:u).

The DRAM-read estimate is last-level-cache misses x 64 bytes (demand + core-prefetch
reads that missed L3).  It does not see write-backs.

Where the host allows system-wide counting (perf_event_paranoid <= 0, CAP_PERFMON or
root), memory-controller counters are also collected while each step runs: exact DRAM
read/write traffic, but for the whole machine (attributable to the step on a quiet host).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess

# (name, role); first supported event of each role is used
CANDIDATES = [
    ("cycles", "cycles"),
    ("instructions", "instructions"),
    ("cache-references", "cache_refs"),
    ("cache-misses", "cache_misses"),
    ("branch-instructions", "branches"),
    ("branch-misses", "branch_misses"),
    ("longest_lat_cache.miss", "llc_miss"),     # Intel: all L3 misses from the core
    ("LLC-load-misses", "llc_miss"),            # generic fallback (loads only)
    ("ll_cache_miss_rd", "llc_miss"),           # Arm PMU
    ("LLC-store-misses", "llc_store_miss"),
    ("dTLB-load-misses", "dtlb_misses"),
]

_PROBED: dict | None = None


def _paranoid() -> int:
    try:
        with open("/proc/sys/kernel/perf_event_paranoid") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 2


def probe(override: list[str] | None = None) -> dict:
    """-> {'perf': path, 'suffix': ':u' or '', 'events': {role: event}} or {} if unusable."""
    global _PROBED
    if _PROBED is not None:
        return _PROBED
    perf = shutil.which("perf")
    if not perf:
        _PROBED = {}
        return _PROBED
    suffix = ":u" if _paranoid() >= 2 else ""
    chosen: dict[str, str] = {}
    cands = [(e, e) for e in override] if override else CANDIDATES
    for ev, role in cands:
        if role in chosen:
            continue
        p = subprocess.run([perf, "stat", "-x,", "-e", ev + suffix, "true"], capture_output=True, text=True)
        out = p.stderr
        if p.returncode == 0 and "<not supported>" not in out and "not counted" not in out and ev in out:
            chosen[role] = ev
    _PROBED = {"perf": perf, "suffix": suffix, "events": chosen, "paranoid": _paranoid()} if chosen else {}
    return _PROBED


def wrap(cmd: list[str], out_path: str, probe_result: dict) -> list[str]:
    evs = ",".join(e + probe_result["suffix"] for e in probe_result["events"].values())
    return [probe_result["perf"], "stat", "-x,", "--no-big-num", "-o", out_path, "-e", evs, "--", *cmd]


def parse(out_path: str, probe_result: dict, wall_s: float) -> dict:
    roles = {e: r for r, e in probe_result["events"].items()}
    vals: dict = {"events": {}, "user_only": probe_result["suffix"] == ":u"}
    try:
        with open(out_path) as f:
            lines = f.read().splitlines()
    except OSError:
        return {}
    for line in lines:
        f = line.split(",")
        if len(f) < 3 or line.startswith("#"):
            continue
        ev = f[2].split(":")[0]
        if ev not in roles:
            continue
        try:
            v = float(f[0])
        except ValueError:
            v = None  # <not counted> / <not supported>
        pct = None
        try:
            pct = float(f[4]) if len(f) > 4 and f[4] else None
        except ValueError:
            pass
        vals["events"][ev] = {"value": v, "running_pct": pct}
        vals[roles[ev]] = v
    d = {}
    if vals.get("cycles") and vals.get("instructions"):
        d["ipc"] = vals["instructions"] / vals["cycles"]
    if vals.get("cache_refs") and vals.get("cache_misses") is not None:
        d["cache_miss_pct"] = 100 * vals["cache_misses"] / vals["cache_refs"]
    if vals.get("branches") and vals.get("branch_misses") is not None:
        d["branch_miss_pct"] = 100 * vals["branch_misses"] / vals["branches"]
    if vals.get("llc_miss") is not None:
        d["dram_read_bytes_est"] = vals["llc_miss"] * 64
        d["dram_read_gbps_est"] = d["dram_read_bytes_est"] / wall_s / 1e9 if wall_s else None
        d["llc_event"] = probe_result["events"].get("llc_miss")
    vals.update(d)
    return vals


# system-wide memory-controller events: (event, direction).  Intel IMC first; others can be
# given in bench.toml as perf_system_events = [["event", "read"|"write"], ...]
SYSTEM_CANDIDATES = [
    ("uncore_imc/cas_count_read/", "read"),
    ("uncore_imc/cas_count_write/", "write"),
    ("uncore_imc_free_running/data_read/", "read"),
    ("uncore_imc_free_running/data_write/", "write"),
]

_SYS: dict | None = None


def probe_system(perf: str | None, override=None) -> dict:
    """-> {'events': [(event, dir)]} for system-wide DRAM counters that work here, or {}."""
    global _SYS
    if _SYS is not None:
        return _SYS
    _SYS = {}
    if not perf:
        return _SYS
    chosen, seen = [], set()
    for ev, d in ([tuple(x) for x in override] if override else SYSTEM_CANDIDATES):
        if d in seen:
            continue
        p = subprocess.run([perf, "stat", "-a", "-x,", "-e", ev, "sleep", "0.05"], capture_output=True, text=True)
        first = (p.stderr.strip().splitlines() or [""])[-1].split(",")[0]
        try:
            float(first)
        except ValueError:
            continue
        if p.returncode == 0:
            chosen.append((ev, d))
            seen.add(d)
    if chosen:
        _SYS = {"perf": perf, "events": chosen}
    return _SYS


def start_system(sysprobe: dict, out_path: str):
    evs = ",".join(e for e, _ in sysprobe["events"])
    return subprocess.Popen([sysprobe["perf"], "stat", "-a", "-x,", "-o", out_path, "-e", evs],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def stop_system(proc, sysprobe: dict, out_path: str, wall_s: float) -> dict:
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    dirs = {e.rstrip("/").split("/")[-1] if "/" in e else e: d for e, d in sysprobe["events"]}
    tot = {"read": 0.0, "write": 0.0}
    found = False
    try:
        lines = open(out_path).read().splitlines()
    except OSError:
        return {}
    for line in lines:
        f = line.split(",")
        if len(f) < 3 or line.startswith("#"):
            continue
        name = f[2].rstrip("/").split("/")[-1].split(":")[0]
        d = dirs.get(name)
        if not d:
            continue
        try:
            v = float(f[0])
        except ValueError:
            continue
        unit = f[1].strip()
        mult = {"MiB": 2**20, "MB": 1e6, "GiB": 2**30, "KiB": 1024, "B": 1, "": 64}.get(unit, 1)
        tot[d] += v * mult  # unitless counts are cache lines
        found = True
    if not found:
        return {}
    return {"dram_read_bytes": tot["read"], "dram_write_bytes": tot["write"],
            "dram_read_gbps": tot["read"] / wall_s / 1e9 if wall_s else None,
            "dram_write_gbps": tot["write"] / wall_s / 1e9 if wall_s else None,
            "events": [e for e, _ in sysprobe["events"]], "scope": "system-wide"}
