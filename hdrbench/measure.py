"""Run one command and measure it: wall, CPU, memory, I/O, as a whole process tree.

The command is started in a new session; every process in that session (the
command, its multiprocessing workers, any subprocesses) is sampled from /proc.

Exact (wait4 rusage of every reaped descendant; we are a child subreaper, so
orphans such as multiprocessing forkserver workers are reaped by us too):
    user/sys CPU seconds, max RSS of the largest single process, page faults,
    context switches, block I/O operations.
Sampled every `interval` seconds (may miss the last < interval of activity):
    peak summed RSS, peak summed PSS (shared pages split fairly between processes:
    the best "memory used by the whole tree" figure), process/thread counts,
    CPU utilisation over time, bytes read/written (rchar/wchar/read_bytes/write_bytes).

Each live process's /proc counters include its reaped children, so the sum over
live processes is the running total for the whole tree.  The peak of that sum is
reported.
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import time

PAGE = os.sysconf("SC_PAGE_SIZE")
TICK = os.sysconf("SC_CLK_TCK")


def _read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def _stat(pid: int):
    """-> (session, utime+stime+cutime+cstime ticks, threads, rss bytes) or None."""
    s = _read(f"/proc/{pid}/stat")
    if not s:
        return None
    f = s[s.rfind(")") + 2 :].split()
    # f[0] = field 3 (state) ... field n is f[n-3]
    try:
        return int(f[3]), sum(int(x) for x in f[11:15]), int(f[17]), int(f[21]) * PAGE
    except (IndexError, ValueError):
        return None


def _io(pid: int) -> dict[str, int]:
    s = _read(f"/proc/{pid}/io")
    out = {}
    if s:
        for line in s.splitlines():
            k, _, v = line.partition(":")
            if k in ("rchar", "wchar", "read_bytes", "write_bytes", "syscr", "syscw"):
                out[k] = int(v)
    return out


def _pss(pid: int) -> int | None:
    s = _read(f"/proc/{pid}/smaps_rollup")
    if not s:
        return None
    for line in s.splitlines():
        if line.startswith("Pss:"):
            return int(line.split()[1]) * 1024
    return None


def _session_pids(sid: int) -> dict[int, tuple]:
    out = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            st = _stat(int(name))
            if st and st[0] == sid:
                out[int(name)] = st
    return out


IO_KEYS = ("rchar", "wchar", "read_bytes", "write_bytes", "syscr", "syscw")

# system-wide memory-system counters (/proc/vmstat): only attributable to the step on a quiet host
VM_KEYS = ("pswpin", "pswpout", "pgpgin", "pgpgout", "pgmajfault", "pgscan_direct", "pgsteal_direct",
           "pgscan_kswapd", "pgsteal_kswapd", "thp_fault_alloc", "numa_miss", "numa_foreign")


def _vmstat() -> dict[str, int]:
    s = _read("/proc/vmstat") or ""
    out = _psi()
    for line in s.splitlines():
        k, _, v = line.partition(" ")
        if k in VM_KEYS or k.startswith("allocstall"):
            out[k] = int(v)
    return out


def _psi() -> dict[str, int]:
    """Memory pressure stall time (microseconds), if the kernel has PSI enabled."""
    s = _read("/proc/pressure/memory")
    out = {}
    for line in (s or "").splitlines():
        kind, _, rest = line.partition(" ")
        for tok in rest.split():
            if tok.startswith("total="):
                out[f"psi_mem_{kind}_us"] = int(tok[6:])
    return out


def _vm_delta(a: dict, b: dict) -> dict:
    d = {k: b[k] - a.get(k, 0) for k in b}
    out = {k: d[k] for k in VM_KEYS if k in d}
    out.update({k: d[k] for k in d if k.startswith("psi_")})
    out["allocstall"] = sum(v for k, v in d.items() if k.startswith("allocstall"))
    # pswp* count pages, pgpg* count kB
    out["swap_in_bytes"] = out.get("pswpin", 0) * PAGE
    out["swap_out_bytes"] = out.get("pswpout", 0) * PAGE
    out["direct_reclaim_pages"] = out.get("pgsteal_direct", 0)
    return out

_SUBREAPER = False


def _become_subreaper() -> bool:
    """Orphaned descendants (e.g. multiprocessing forkserver workers) get reparented
    to us, so their CPU (wait4 rusage) and I/O (our /proc/self/io) are counted."""
    global _SUBREAPER
    if not _SUBREAPER:
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            _SUBREAPER = libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
        except Exception:
            _SUBREAPER = False
    return _SUBREAPER


def _children_io() -> dict[str, int]:
    """I/O of all processes reaped by us so far: process total minus our own thread."""
    me, mine = _io(os.getpid()), _read(f"/proc/self/task/{os.getpid()}/io")
    own = {}
    if mine:
        for line in mine.splitlines():
            k, _, v = line.partition(":")
            own[k] = int(v)
    return {k: me.get(k, 0) - own.get(k, 0) for k in IO_KEYS}


def run_measured(
    cmd: list[str],
    cwd: str,
    env: dict[str, str],
    log_path: str,
    timeseries_path: str | None = None,
    interval: float = 0.5,
    mem_limit_bytes: int | None = None,
    timeout: float | None = None,
) -> dict:
    """Run cmd; return a metrics dict.  stdout+stderr go to log_path."""
    t_start_epoch = time.time()
    load_before = os.getloadavg()
    exact_tree = _become_subreaper() and os.cpu_count() is not None
    io0 = _children_io()
    vm0 = _vmstat()
    with open(log_path, "ab", buffering=0) as log:
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    sid = proc.pid
    peak = {"rss_sum": 0, "pss_sum": 0, "procs": 0, "threads": 0}
    io_peak = {k: 0 for k in IO_KEYS}
    ts_rows = []
    killed = None
    n_samples = 0
    last_pss = None
    last_cpu_ticks, last_t = 0, t0
    pss_every = 1
    main_status = None
    wall = None
    acc = {"user": 0.0, "sys": 0.0, "maxrss": 0, "minflt": 0, "majflt": 0,
           "nvcsw": 0, "nivcsw": 0, "inblock": 0, "oublock": 0, "reaped": 0}
    drain_deadline = None
    stragglers = 0

    def reap() -> bool:
        """Reap every finished child; False once we have no children left."""
        nonlocal main_status, wall
        while True:
            try:
                # only our step's process group (orphans keep it when reparented to us), so
                # helpers such as a system-wide `perf stat` are left alone
                pid, status, ru = os.wait4(-sid, os.WNOHANG)
            except ChildProcessError:
                return False
            if pid == 0:
                return True
            acc["user"] += ru.ru_utime
            acc["sys"] += ru.ru_stime
            acc["maxrss"] = max(acc["maxrss"], ru.ru_maxrss)
            for k in ("minflt", "majflt", "nvcsw", "nivcsw", "inblock", "oublock"):
                acc[k] += getattr(ru, "ru_" + k)
            acc["reaped"] += 1
            if pid == sid:
                main_status = status
                wall = time.monotonic() - t0
                proc.returncode = os.waitstatus_to_exitcode(status)

    while True:
        alive = reap()
        if not alive:
            break
        now = time.monotonic()
        if main_status is not None:
            # main command finished; wait a little for orphaned helpers to exit
            if drain_deadline is None:
                drain_deadline = now + 30
            elif now > drain_deadline:
                stragglers = len(_session_pids(sid))
                _kill_tree(sid)
                reap()
                break
            time.sleep(0.05)
            continue
        pids = _session_pids(sid)
        rss = sum(st[3] for st in pids.values())
        thr = sum(st[2] for st in pids.values())
        ticks = sum(st[1] for st in pids.values())
        io = {k: 0 for k in IO_KEYS}
        for p in pids:
            for k, v in _io(p).items():
                io[k] += v
        pss = None
        if n_samples % pss_every == 0:
            c0 = time.monotonic()
            vals = [_pss(p) for p in pids]
            if vals and None not in vals:
                pss = sum(v for v in vals if v is not None)
            pss_cost = time.monotonic() - c0
            # keep PSS sampling below ~20% of the sampling interval
            pss_every = max(1, min(20, int(pss_cost / (0.2 * interval)) + 1))
        n_samples += 1
        peak["rss_sum"] = max(peak["rss_sum"], rss)
        peak["procs"] = max(peak["procs"], len(pids))
        peak["threads"] = max(peak["threads"], thr)
        if pss is not None:
            peak["pss_sum"] = max(peak["pss_sum"], pss)
        for k in IO_KEYS:
            io_peak[k] = max(io_peak[k], io[k])
        dt = now - last_t
        cpu_pct = 100.0 * (ticks - last_cpu_ticks) / TICK / dt if dt > 0 and n_samples > 1 else 0.0
        last_cpu_ticks, last_t = ticks, now
        ts_rows.append((now - t0, len(pids), thr, rss, pss, max(cpu_pct, 0.0),
                        io["rchar"], io["wchar"], io["read_bytes"], io["write_bytes"]))

        # Kill on PSS only, carrying the last sample forward between PSS samples. Σ RSS
        # counts pages shared by forked workers once per process (e.g. dials.refine's
        # MCD outlier workers: 74 GB of Σ RSS on a 62 GB machine with no swap), so
        # it is no measure of memory in use.
        if pss is not None:
            last_pss = pss
        used = last_pss
        if mem_limit_bytes and used is not None and used > mem_limit_bytes and not killed:
            killed = f"memory {used / 1e9:.1f} GB > limit {mem_limit_bytes / 1e9:.1f} GB"
            _kill_tree(sid)
        if timeout and now - t0 > timeout and not killed:
            killed = f"timeout {timeout:.0f} s"
            _kill_tree(sid)
        time.sleep(interval)

    if wall is None:  # should not happen
        wall = time.monotonic() - t0
    io1 = _children_io()
    vm = _vm_delta(vm0, _vmstat())
    io_exact = {k: io1[k] - io0[k] for k in IO_KEYS} if exact_tree else None

    if timeseries_path:
        with open(timeseries_path, "w") as f:
            f.write("t\tprocs\tthreads\trss_sum\tpss_sum\tcpu_pct\trchar\twchar\tread_bytes\twrite_bytes\n")
            for r in ts_rows:
                f.write("%.2f\t%d\t%d\t%d\t%s\t%.1f\t%d\t%d\t%d\t%d\n" % (r[0], r[1], r[2], r[3], "" if r[4] is None else r[4], *r[5:]))

    user, sys_ = acc["user"], acc["sys"]
    io_final = io_exact if io_exact else io_peak
    return {
        "exit_code": proc.returncode,
        "killed": killed,
        "started": t_start_epoch,
        "wall_s": wall,
        "user_s": user,
        "sys_s": sys_,
        "cpu_s": user + sys_,
        "cpu_util": (user + sys_) / wall if wall > 0 else None,  # average busy cores
        "max_rss_single_bytes": acc["maxrss"] * 1024,
        "peak_rss_sum_bytes": peak["rss_sum"],
        "peak_pss_bytes": peak["pss_sum"] or None,
        "peak_procs": peak["procs"],
        "peak_threads": peak["threads"],
        "minflt": acc["minflt"],
        "majflt": acc["majflt"],
        "nvcsw": acc["nvcsw"],
        "nivcsw": acc["nivcsw"],
        "inblock": acc["inblock"],
        "oublock": acc["oublock"],
        "io_rchar": io_final["rchar"],
        "io_wchar": io_final["wchar"],
        "io_read_bytes": io_final["read_bytes"],
        "io_write_bytes": io_final["write_bytes"],
        "io_syscr": io_final["syscr"],
        "io_syscw": io_final["syscw"],
        "io_exact": bool(io_exact),
        "processes_reaped": acc["reaped"],
        "stragglers_killed": stragglers,
        "samples": n_samples,
        "sample_interval_s": interval,
        "loadavg_before": load_before,
        "vm_system": vm,
    }


def _kill_tree(sid: int) -> None:
    try:
        os.killpg(sid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not _session_pids(sid):
            return
        time.sleep(0.5)
    try:
        os.killpg(sid, signal.SIGKILL)
    except ProcessLookupError:
        pass
