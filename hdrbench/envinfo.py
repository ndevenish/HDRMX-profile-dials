"""Host description and build-environment capture."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def host_info(label: str | None = None) -> dict:
    cpuinfo = _read("/proc/cpuinfo")
    model = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.M)
    cores = {(m.group(1), m.group(2)) for m in re.finditer(
        r"physical id\s*:\s*(\d+).*?core id\s*:\s*(\d+)", cpuinfo, re.S)}
    sockets = {k for k, _ in cores}
    if not model:  # ARM: no "model name"; lscpu knows the marketing name
        try:
            out = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r"^Model name:\s*(.+)$", out, re.M)
            model_name = m.group(1).strip() if m else ""
            m = re.search(r"^Core\(s\) per (?:socket|cluster):\s*(\d+)", out, re.M)
            s = re.search(r"^Socket\(s\):\s*(\d+)", out, re.M)
            n_phys = int(m.group(1)) * int(s.group(1)) if m and s else None
            n_sock = int(s.group(1)) if s else None
        except Exception:
            model_name, n_phys, n_sock = "", None, None
    else:
        model_name = model.group(1).strip()
        n_phys = len(cores) or None
        n_sock = len(sockets) or None
    mem = re.search(r"^MemTotal:\s*(\d+) kB", _read("/proc/meminfo"), re.M)
    numa = [d for d in os.listdir("/sys/devices/system/node")] if os.path.isdir("/sys/devices/system/node") else []
    osr = re.search(r'^PRETTY_NAME="?(.*?)"?$', _read("/etc/os-release"), re.M)
    hostname = socket.gethostname()
    try:
        affinity = len(os.sched_getaffinity(0))
    except AttributeError:
        affinity = os.cpu_count()
    return {
        "label": label or os.environ.get("HDRBENCH_HOST") or hostname.split(".")[0],
        "hostname": hostname,
        "arch": platform.machine(),
        "cpu_model": model_name,
        "sockets": n_sock,
        "physical_cores": n_phys,
        "logical_cpus": os.cpu_count(),
        "cpus_allowed": affinity,
        "numa_nodes": len([n for n in numa if re.fullmatch(r"node\d+", n)]) or None,
        "mem_total_bytes": int(mem.group(1)) * 1024 if mem else None,
        "kernel": platform.release(),
        "os": osr.group(1) if osr else "",
        "governor": _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").strip() or None,
        "smt_active": _read("/sys/devices/system/cpu/smt/active").strip() == "1" if os.path.exists("/sys/devices/system/cpu/smt/active") else None,
        "cpu_max_mhz": int(_read("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq") or 0) // 1000 or None,
        "caches": _caches(),
        "isa": sorted({f for f in re.findall(r"\b(avx2|avx512f|avx512_bf16|amx_tile|sve|sve2|asimd|neon)\b", cpuinfo)}),
        "swap_total_bytes": (lambda m: int(m.group(1)) * 1024 if m else None)(re.search(r"^SwapTotal:\s*(\d+) kB", _read("/proc/meminfo"), re.M)),
        "cgroup_limits": _cgroup_limits(),
        "python": platform.python_version(),
        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
        "slurm_cpus": os.environ.get("SLURM_CPUS_ON_NODE"),
    }


def _cgroup_limits() -> dict:
    """Memory / CPU limits imposed on this process (e.g. by Slurm), cgroup v1 or v2."""
    out = {}
    paths = {}
    for line in _read("/proc/self/cgroup").splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3:
            for c in parts[1].split(",") or [""]:
                paths[c] = parts[2]
    def rd(*cands):
        for c in cands:
            v = _read(c).strip()
            if v:
                return v
        return ""
    if os.path.exists("/sys/fs/cgroup/cgroup.controllers"):  # v2
        base = "/sys/fs/cgroup" + paths.get("", "/")
        mem, cpu = rd(base + "/memory.max"), rd(base + "/cpu.max")
        if mem and mem != "max":
            out["memory_limit_bytes"] = int(mem)
        if cpu and not cpu.startswith("max"):
            q, per = cpu.split()
            out["cpu_quota_cores"] = int(q) / int(per)
    else:  # v1
        mem = rd(f"/sys/fs/cgroup/memory{paths.get('memory', '')}/memory.limit_in_bytes")
        if mem and int(mem) < 2**60:
            out["memory_limit_bytes"] = int(mem)
        q = rd(f"/sys/fs/cgroup/cpu,cpuacct{paths.get('cpu', '')}/cpu.cfs_quota_us")
        per = rd(f"/sys/fs/cgroup/cpu,cpuacct{paths.get('cpu', '')}/cpu.cfs_period_us")
        if q and per and int(q) > 0:
            out["cpu_quota_cores"] = int(q) / int(per)
    return out


def _caches() -> dict:
    out = {}
    base = "/sys/devices/system/cpu/cpu0/cache"
    if os.path.isdir(base):
        for d in sorted(os.listdir(base)):
            lvl, typ, size = (_read(f"{base}/{d}/{x}").strip() for x in ("level", "type", "size"))
            if lvl and size:
                out[f"L{lvl}{'d' if typ == 'Data' else 'i' if typ == 'Instruction' else ''}"] = size
    return out


def run_conditions() -> dict:
    """State of the machine at the start of a run (things that change between runs)."""
    mi = _read("/proc/meminfo")
    def kb(k):
        m = re.search(rf"^{k}:\s*(\d+) kB", mi, re.M)
        return int(m.group(1)) * 1024 if m else None
    return {"loadavg": list(os.getloadavg()), "mem_available_bytes": kb("MemAvailable"),
            "swap_free_bytes": kb("SwapFree"), "page_cache_bytes": kb("Cached"),
            "users": len({l.split()[0] for l in subprocess.run(["who"], capture_output=True, text=True).stdout.splitlines() if l.split()})}


def capture_env(setup: str) -> dict[str, str]:
    """Run `setup` in a bash login shell and return the resulting environment."""
    r, w = os.pipe()
    script = f"{setup}\nenv -0 >&{w}\n"
    p = subprocess.Popen(["bash", "-lc", script], pass_fds=(w,), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        data = f.read()
    out, err = p.communicate()
    if p.returncode != 0 or not data:
        raise RuntimeError(f"build setup failed ({p.returncode}): {setup}\n{err.decode(errors='replace')[-2000:]}")
    env = {}
    for item in data.split(b"\0"):
        if b"=" in item:
            k, _, v = item.partition(b"=")
            env[k.decode()] = v.decode(errors="replace")
    for k in ("BASH_FUNC_module%%", "BASH_FUNC_ml%%", "SHLVL", "_", "OLDPWD", "PWD"):
        env.pop(k, None)
    return env


_BUILD_PROBE = r"""
import json, os, subprocess, sys
out = {"python": sys.version.split()[0], "executable": sys.executable, "packages": {}}
for name in ("dials", "dxtbx", "cctbx", "scitbx", "iotbx"):
    try:
        mod = __import__(name)
    except Exception as e:
        continue
    d = os.path.dirname(os.path.realpath(mod.__file__))
    info = {"path": d}
    try:
        top = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=20).stdout.strip()
        if top:
            info["repo"] = top
            info["commit"] = subprocess.run(["git", "-C", top, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip()
            info["describe"] = subprocess.run(["git", "-C", top, "describe", "--always", "--dirty", "--tags"], capture_output=True, text=True, timeout=20).stdout.strip()
            info["branch"] = subprocess.run(["git", "-C", top, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip()
            st = subprocess.run(["git", "-C", top, "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, timeout=60).stdout
            info["dirty_files"] = len(st.splitlines())
    except Exception:
        pass
    out["packages"][name] = info
try:
    import dials.util.version
    out["dials_version"] = dials.util.version.dials_version()
except Exception:
    pass
print("HDRBENCH_PROBE" + json.dumps(out))
"""


def build_info(name: str, setup: str, env: dict[str, str]) -> dict:
    info: dict = {"name": name, "setup": setup}
    path = env.get("PATH", "")
    py = shutil.which("dials.python", path=path)
    if not py:
        # Source/conda builds (e.g. ../dials) have no dials.python wrapper: their
        # environment's own python3, next to dials.version, is the DIALS python.
        dv = shutil.which("dials.version", path=path)
        cand = os.path.join(os.path.dirname(dv), "python3") if dv else None
        py = cand if cand and os.access(cand, os.X_OK) else None
    info["dials_python"] = py
    if not py:
        info["error"] = "neither dials.python nor a python3 next to dials.version on PATH after setup"
        return info
    try:
        p = subprocess.run([py, "-c", _BUILD_PROBE], env=env, capture_output=True, text=True, timeout=300)
        m = re.search(r"HDRBENCH_PROBE(.*)$", p.stdout, re.M)
        if m:
            info.update(json.loads(m.group(1)))
        else:
            info["error"] = p.stderr[-1000:]
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
    return info
