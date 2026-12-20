"""Run baselines and tests; one directory per run under <results>/runs/."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time

from . import db, logstats, perfctr
from .config import Config, ConfigError, Step, plan_test, render
from .envinfo import build_info, capture_env, host_info, run_conditions
from .measure import run_measured

PKG = os.path.dirname(os.path.abspath(__file__))


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def _write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, default=str)
    os.replace(tmp, path)


def _load_json(path: str):
    with open(path) as f:
        return json.load(f)


class Build:
    """A resolved build: name, setup line, captured environment, version info."""

    _cache: dict[tuple[str, str], "Build"] = {}

    def __init__(self, name: str, setup: str):
        self.name, self.setup = name, setup
        log(f"build {name}: {setup}")
        self.env = capture_env(setup)
        self.info = build_info(name, setup, self.env)
        if "error" in self.info:
            raise ConfigError(f"build {name}: {self.info['error']}")
        log(f"build {name}: {self.info.get('dials_version')} ({self.info.get('dials_python')})")

    @classmethod
    def get(cls, cfg: Config, name: str, setup: str | None = None) -> "Build":
        setup = setup or cfg.build_setup(name)
        key = (name, setup)
        if key not in cls._cache:
            cls._cache[key] = Build(name, setup)
        return cls._cache[key]


def _settings(cfg: Config, args) -> dict:
    host = host_info(getattr(args, "host_label", None))
    nproc = args.nproc or cfg.default("nproc", 14)
    frac = cfg.default("mem_limit_fraction", 0.92) if args.mem_limit is None else None
    mem_limit = int(args.mem_limit * 1e9) if args.mem_limit else (
        int(frac * host["mem_total_bytes"]) if frac and host["mem_total_bytes"] else None)
    perf, perf_sys = {}, {}
    if cfg.default("perf", True) and not getattr(args, "no_perf", False):
        perf = perfctr.probe(cfg.default("perf_events") or None)
        perf_sys = perfctr.probe_system(perf.get("perf"), cfg.default("perf_system_events") or None)
    host["perf"] = {"paranoid": perf.get("paranoid"), "events": perf.get("events"), "user_only": perf.get("suffix") == ":u",
                    "system_dram_events": [e for e, _ in perf_sys.get("events", [])]} if perf else None
    if perf:
        log(f"perf counters: {', '.join(perf['events'].values())}{' (user space only)' if perf['suffix'] else ''}; "
            f"system-wide DRAM: {', '.join(e for e, _ in perf_sys.get('events', [])) or 'not available'}")
    return {"host": host, "nproc": int(nproc), "mem_limit_bytes": mem_limit,
            "interval": float(cfg.default("sample_interval", 0.5)), "timeout": args.timeout,
            "perf": perf, "perf_sys": perf_sys}


def _new_run_dir(cfg: Config, host: str, dataset: str, tag: str) -> tuple[str, str]:
    ts = time.strftime("%Y%m%d-%H%M%S")
    rid = f"{ts}-{host}-{dataset}-{tag}"
    d = os.path.join(cfg.results, "runs", rid)
    n = 1
    while os.path.exists(d):
        n += 1
        d = os.path.join(cfg.results, "runs", f"{rid}.{n}")
    rid = os.path.basename(d)
    for sub in ("work", "steps", "logs", "timeseries", "compare"):
        os.makedirs(os.path.join(d, sub))
    return rid, d


def _run_step(run_dir: str, idx: int, step: Step, cmd: str, env: dict, st: dict, replaced: bool) -> dict:
    work = os.path.join(run_dir, "work")
    program = shlex.split(cmd)[0] if cmd.strip() else ""
    log(f"  [{idx}] {step.name}: {cmd}")
    argv = ["bash", "-c", cmd]
    perf_out = os.path.join(run_dir, "logs", f"{step.name}.perf.csv")
    if st.get("perf"):
        argv = perfctr.wrap(argv, perf_out, st["perf"])
    sysproc = None
    if st.get("perf_sys"):
        sys_out = os.path.join(run_dir, "logs", f"{step.name}.perf-system.csv")
        sysproc = perfctr.start_system(st["perf_sys"], sys_out)
    m = run_measured(argv, cwd=work, env=env,
                     log_path=os.path.join(run_dir, "logs", f"{step.name}.log"),
                     timeseries_path=os.path.join(run_dir, "timeseries", f"{step.name}.tsv"),
                     interval=st["interval"], mem_limit_bytes=st["mem_limit_bytes"], timeout=st["timeout"])
    if st.get("perf"):
        m["perf"] = perfctr.parse(perf_out, st["perf"], m["wall_s"])
    if sysproc:
        m["dram_system"] = perfctr.stop_system(sysproc, st["perf_sys"], sys_out, m["wall_s"])
    rec = {"index": idx, "name": step.name, "program": program, "cmd": cmd, "replaced": replaced,
           "outputs": step.outputs, "metrics": m, "stats": logstats.parse(program, work)}
    rec["output_sizes"] = {o: os.path.getsize(os.path.join(work, o)) for o in step.outputs
                           if os.path.exists(os.path.join(work, o))}
    _write_json(os.path.join(run_dir, "steps", f"{idx:02d}-{step.name}.json"), rec)
    mem = m["peak_pss_bytes"] or m["peak_rss_sum_bytes"]
    log(f"      exit {m['exit_code']}{' KILLED ' + m['killed'] if m['killed'] else ''}  wall {m['wall_s']:.1f}s  "
        f"cpu {m['cpu_s']:.1f}s ({m['cpu_util']:.1f} cores)  mem {mem / 1e9:.2f} GB  "
        f"read {m['io_rchar'] / 1e9:.2f} GB  write {m['io_wchar'] / 1e9:.2f} GB")
    pf, ds, vm = m.get("perf") or {}, m.get("dram_system") or {}, m.get("vm_system") or {}
    extra = []
    if pf.get("ipc"):
        extra.append(f"IPC {pf['ipc']:.2f}")
    if pf.get("dram_read_bytes_est") is not None:
        extra.append(f"DRAM read ~{pf['dram_read_bytes_est'] / 1e9:.1f} GB")
    if ds:
        extra.append(f"DRAM (system) read {ds['dram_read_bytes'] / 1e9:.1f} GB write {ds['dram_write_bytes'] / 1e9:.1f} GB")
    if vm.get("swap_in_bytes") or vm.get("swap_out_bytes"):
        extra.append(f"swap in {vm['swap_in_bytes'] / 1e9:.2f} GB out {vm['swap_out_bytes'] / 1e9:.2f} GB")
    if extra:
        log("      " + "  ".join(extra))
    return rec


def _values(cfg: Config, dataset: str, nproc: int, import_args: list[str]) -> dict[str, str]:
    return {"nproc": str(nproc), "import_args": " ".join(shlex.quote(a) for a in import_args),
            "data": cfg.data_dir(dataset), "dataset": dataset}


def _cmd(cfg: Config, dataset: str, step: Step, template: str, values: dict) -> str:
    cmd = render(template, values)
    extra = cfg.dataset(dataset).get("args", {}).get(step.name)
    return f"{cmd} {extra}" if extra else cmd


def warm_cache(cfg: Config, dataset: str) -> dict:
    """Read every file of the dataset once so steps start from a warm page cache
    (reproducible timings; a dataset larger than free RAM cannot be fully cached)."""
    t0, n, nbytes = time.monotonic(), 0, 0
    files = [os.path.join(dp, f) for dp, _, fn in os.walk(cfg.data_dir(dataset), followlinks=True) for f in fn]
    for path in files + cfg.extra_files(dataset):
        try:
            with open(path, "rb", buffering=0) as fh:
                while blk := fh.read(1 << 24):
                    nbytes += len(blk)
            n += 1
        except OSError:
            pass
    r = {"files": n, "bytes": nbytes, "seconds": round(time.monotonic() - t0, 1)}
    log(f"  warmed page cache: {n} files, {nbytes / 1e9:.1f} GB in {r['seconds']} s")
    return r


def _maybe_warm(cfg: Config, args, ds: str, run: dict, tdef: dict | None = None) -> None:
    # A test may set warm_cache = false: no point reading the images for steps that
    # never touch them (scale, merge).
    want = cfg.default("warm_cache", True) if tdef is None else tdef.get("warm_cache", cfg.default("warm_cache", True))
    if want and not getattr(args, "no_warm", False):
        run["warm_cache"] = warm_cache(cfg, ds)
    else:
        run["warm_cache"] = None


def _index(cfg: Config, run_dir: str) -> None:
    con = db.connect(cfg.results)
    db.index_run(con, run_dir)
    con.close()


# ---------------------------------------------------------------------------- baseline
def run_baseline(cfg: Config, args) -> list[str]:
    st = _settings(cfg, args)
    build_name = args.build or cfg.default("build")
    build = Build.get(cfg, build_name, args.build_setup)
    datasets = args.datasets or cfg.dataset_names()
    done = []
    for ds in datasets:
        for rep in range(args.repeat):
            done.append(_baseline_one(cfg, args, st, build, ds, rep))
    return done


def _baseline_one(cfg: Config, args, st: dict, build: Build, ds: str, rep: int) -> str:
    approach = cfg.approach_name(ds, args.approach)
    steps = cfg.steps(approach)
    names = [s.name for s in steps]
    last = names.index(args.to) if args.to else len(steps) - 1
    import_args = cfg.import_args(ds)
    rid, rdir = _new_run_dir(cfg, st["host"]["label"], ds, "base")
    run = {"run_id": rid, "kind": "baseline", "dataset": ds, "approach": approach, "label": args.label,
           "approach_steps": [vars(s) for s in steps], "import_args": import_args,
           "build": build.info, "host": st["host"], "nproc": st["nproc"],
           "mem_limit_bytes": st["mem_limit_bytes"], "repeat_index": rep, "started": time.time(),
           "status": "running", "first_step": names[0], "last_step": names[last],
           "argv": sys.argv, "config": cfg.path, "conditions": run_conditions()}
    _write_json(os.path.join(rdir, "run.json"), run)
    log(f"baseline {ds} ({approach}, {build.name}, nproc={st['nproc']}) -> {rid}")
    _maybe_warm(cfg, args, ds, run)
    values = _values(cfg, ds, st["nproc"], import_args)
    env = dict(build.env)
    for i, step in enumerate(steps[: last + 1]):
        rec = _run_step(rdir, i, step, _cmd(cfg, ds, step, step.cmd, values), env, st, False)
        if rec["metrics"]["exit_code"] != 0 or rec["metrics"]["killed"]:
            run.update(status="failed", failed_step=step.name)
            break
    else:
        run["status"] = "complete"
    run["finished"] = time.time()
    _write_json(os.path.join(rdir, "run.json"), run)
    _index(cfg, rdir)
    log(f"baseline {ds}: {run['status']}  ({run['finished'] - run['started']:.0f} s)")
    return rid


# ---------------------------------------------------------------------------- tests
def find_baseline(cfg: Config, dataset: str, approach: str, host: str, nproc: int,
                  build: str | None, explicit: str | None) -> dict:
    if explicit:
        p = os.path.join(cfg.results, "runs", explicit, "run.json")
        if not os.path.exists(p):
            raise ConfigError(f"no run {explicit}")
        return _load_json(p)
    con = db.connect(cfg.results)
    q = ("SELECT run_id FROM runs WHERE kind='baseline' AND status='complete' AND dataset=? AND approach=? "
         "AND host=? AND nproc=?")
    params = [dataset, approach, host, nproc]
    if build:
        q += " AND build=?"
        params.append(build)
    row = con.execute(q + " ORDER BY started DESC LIMIT 1", params).fetchone()
    con.close()
    if not row:
        raise ConfigError(f"no complete baseline for {dataset} (approach {approach}, host {host}, nproc {nproc}"
                          f"{', build ' + build if build else ''}); run `bench baseline {dataset}` first or pass --baseline RUN")
    return _load_json(os.path.join(cfg.results, "runs", row["run_id"], "run.json"))


def run_test(cfg: Config, args) -> list[str]:
    st = _settings(cfg, args)
    tdef = dict(cfg.test(args.test)) if args.test else {}
    if args.replace:
        tdef.setdefault("replace", {})
        for r in args.replace:
            k, _, v = r.partition("=")
            tdef["replace"][k.strip()] = v.strip()
    if args.from_step:
        tdef["from"] = args.from_step
    if args.to:
        tdef["to"] = args.to
    name = args.test or args.name
    if not name:
        raise ConfigError("give a test name (from bench.toml) or --name with --replace")
    datasets = args.datasets or cfg.expand_sets(tdef.get("datasets") or []) or cfg.dataset_names()
    out = []
    for ds in datasets:
        for rep in range(args.repeat):
            out.append(_test_one(cfg, args, st, name, tdef, ds, rep))
    return out


def _link_inputs(base_work: str, work: str, steps: list[Step], first: int) -> list[str]:
    linked = []
    for s in steps[:first]:
        for o in s.outputs:
            src = os.path.join(base_work, o)
            if os.path.exists(src):
                os.symlink(src, os.path.join(work, o))
                linked.append(o)
    return linked


def _find_inputs_run(cfg: Config, spec: str, ds: str, base_id: str, steps: list[Step], first: int) -> dict:
    """The run named by --inputs-from: a run id, or a test name resolved to the dataset's latest run of
    that test over `base_id` in which every step before `first` ran and exited 0."""
    if os.path.exists(os.path.join(cfg.results, "runs", spec, "run.json")):
        src = _load_json(os.path.join(cfg.results, "runs", spec, "run.json"))
        candidates = [src]
    else:
        con = db.connect(cfg.results)
        ids = [r["run_id"] for r in con.execute(
            "SELECT run_id FROM runs WHERE kind='test' AND test=? AND dataset=? AND parent=? ORDER BY started DESC",
            (spec, ds, base_id))]
        con.close()
        if not ids:
            raise ConfigError(f"--inputs-from {spec}: no run of that test on {ds} over baseline {base_id}")
        candidates = [_load_json(os.path.join(cfg.results, "runs", i, "run.json")) for i in ids]
    need = [s.name for s in steps[:first]]
    for src in candidates:
        sdir = os.path.join(cfg.results, "runs", src["run_id"])
        recs = {}
        for f in os.listdir(os.path.join(sdir, "steps")):
            r = _load_json(os.path.join(sdir, "steps", f))
            recs[r["name"]] = r
        if all(n in recs and recs[n]["metrics"].get("exit_code") == 0 and not recs[n]["metrics"].get("killed")
               for n in need):
            if src["dataset"] != ds:
                raise ConfigError(f"--inputs-from {src['run_id']} is a run on {src['dataset']}, not {ds}")
            return src
    raise ConfigError(f"--inputs-from {spec}: no run on {ds} completed the steps before {steps[first].name}")


def _inherit_steps(src_dir: str, rdir: str, names: list[str], src_id: str) -> None:
    """Copy the source run's records of `names` (step record, comparison, logs, time series) into rdir,
    each step record marked inherited_from, so the run holds the whole pipeline."""
    import shutil

    for f in sorted(os.listdir(os.path.join(src_dir, "steps"))):
        rec = _load_json(os.path.join(src_dir, "steps", f))
        if rec["name"] in names:
            rec["inherited_from"] = src_id
            _write_json(os.path.join(rdir, "steps", f), rec)
    for sub in ("compare", "logs", "timeseries"):
        d = os.path.join(src_dir, sub)
        if not os.path.isdir(d):
            continue
        os.makedirs(os.path.join(rdir, sub), exist_ok=True)
        for f in os.listdir(d):
            if f.split(".")[0] in names:
                shutil.copy2(os.path.join(d, f), os.path.join(rdir, sub, f))


def _test_one(cfg: Config, args, st: dict, name: str, tdef: dict, ds: str, rep: int) -> str:
    approach = cfg.approach_name(ds, args.approach)
    steps = cfg.steps(approach)
    first, last, repl = plan_test(steps, tdef)
    base = find_baseline(cfg, ds, approach, st["host"]["label"], st["nproc"], args.baseline_build, args.baseline)
    if base["approach"] != approach:
        raise ConfigError(f"baseline {base['run_id']} used approach {base['approach']}, not {approach}")
    bname = base["build"]["name"]
    build_name = args.build or tdef.get("build") or bname
    setup = args.build_setup or (base["build"]["setup"] if build_name == bname else None)
    build = Build.get(cfg, build_name, setup)
    base_dir = os.path.join(cfg.results, "runs", base["run_id"])
    base_steps = {s["name"]: s for s in (_load_json(os.path.join(base_dir, "steps", f)) for f in os.listdir(os.path.join(base_dir, "steps")))}
    missing = [s.name for s in steps[: last + 1] if s.name not in base_steps]
    if missing:
        raise ConfigError(f"baseline {base['run_id']} has no {missing}")
    if st["host"]["label"] != base["host"]["label"]:
        log(f"WARNING: baseline ran on {base['host']['label']}, this test on {st['host']['label']}: timings not comparable")

    spec = getattr(args, "inputs_from", None)
    src = _find_inputs_run(cfg, spec, ds, base["run_id"], steps, first) if spec and first else None
    rid, rdir = _new_run_dir(cfg, st["host"]["label"], ds, name)
    work = os.path.join(rdir, "work")
    if src:
        src_dir = os.path.join(cfg.results, "runs", src["run_id"])
        # Step outputs are linked through to the files themselves, not to the source's links.
        linked = _link_inputs(os.path.realpath(os.path.join(src_dir, "work")), work, steps, first)
        _inherit_steps(src_dir, rdir, [s.name for s in steps[:first]], src["run_id"])
        log(f"inputs and records of {steps[0].name}..{steps[first - 1].name} from {src['run_id']}")
    else:
        linked = _link_inputs(os.path.join(base_dir, "work"), work, steps, first)
    run = {"run_id": rid, "kind": "test", "dataset": ds, "approach": approach, "label": args.label,
           "test": {"name": name, **tdef}, "parent": base["run_id"],
           "inputs_from": src["run_id"] if src else None,
           "approach_steps": [vars(s) for s in steps], "import_args": base["import_args"],
           "build": build.info, "host": st["host"], "nproc": st["nproc"], "mem_limit_bytes": st["mem_limit_bytes"],
           "repeat_index": rep, "started": time.time(), "status": "running",
           "first_step": steps[0 if src else first].name, "last_step": steps[last].name, "linked_inputs": linked,
           "ran_from": steps[first].name,
           "argv": sys.argv, "config": cfg.path, "conditions": run_conditions()}
    _write_json(os.path.join(rdir, "run.json"), run)
    log(f"test {name} on {ds}: steps {steps[first].name}..{steps[last].name} "
        f"(replacing {', '.join(repl) or 'nothing'}) over baseline {base['run_id']} -> {rid}")
    _maybe_warm(cfg, args, ds, run, tdef)
    values = _values(cfg, ds, st["nproc"], base["import_args"])
    env = dict(build.env)
    env.update({k: str(v) for k, v in tdef.get("env", {}).items()})
    cmp_build = _compare_build(cfg, base, args)
    for i in range(first, last + 1):
        step = steps[i]
        template = repl.get(step.name, step.cmd)
        rec = _run_step(rdir, i, step, _cmd(cfg, ds, step, template, values), env, st, step.name in repl)
        ok = rec["metrics"]["exit_code"] == 0 and not rec["metrics"]["killed"]
        if not args.no_compare:
            compare_step(cfg, rdir, base_dir, step, base_steps[step.name], rec, cmp_build)
        if not ok:
            run.update(status="failed", failed_step=step.name)
            break
    else:
        run["status"] = "complete"
    run["finished"] = time.time()
    _write_json(os.path.join(rdir, "run.json"), run)
    _index(cfg, rdir)
    log(f"test {name} on {ds}: {run['status']}")
    return rid


def _compare_build(cfg: Config, base: dict, args) -> Build:
    name = getattr(args, "compare_build", None) or cfg.default("compare_build") or base["build"]["name"]
    setup = base["build"]["setup"] if name == base["build"]["name"] else None
    return Build.get(cfg, name, setup)


def compare_stats(a: dict, b: dict) -> dict:
    keys = [k for k in logstats.KEY_STATS if k in a or k in b]
    diffs = {}
    for k in keys:
        x, y = a.get(k), b.get(k)
        if x != y:
            diffs[k] = [x, y]
    if not keys:
        return {}
    parts = []
    for k, (x, y) in diffs.items():
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
            parts.append(f"{k} {x:g}->{y:g}")
        else:
            parts.append(f"{k} {x}->{y}")
    return {"verdict": "identical" if not diffs else "different", "differs": diffs,
            "summary": "; ".join(parts) if parts else "same log statistics", "base": a, "test": b}


def compare_step(cfg: Config, rdir: str, base_dir: str, step: Step, base_rec: dict, rec: dict, cmp_build: Build,
                 only: str | None = None) -> dict:
    """Compare a step's outputs; with only (a glob), compare just the matching files and keep the earlier
    results for the others."""
    out = os.path.join(rdir, "compare", f"{step.name}.json")
    files = step.outputs
    kept = []
    if only:
        import fnmatch

        files = [f for f in files if fnmatch.fnmatch(f, only)]
        if not files:
            return {}
        if os.path.exists(out):
            kept = [f for f in _load_json(out).get("files", []) if f["file"] not in files]
    tmp = out + ".files.json"
    res = {"step": step.name, "files": [], "stats": compare_stats(base_rec.get("stats") or {}, rec.get("stats") or {})}
    if files:
        py = cmp_build.info["dials_python"]
        p = subprocess.run([py, os.path.join(PKG, "compare_dials.py"), os.path.join(base_dir, "work"),
                            os.path.join(rdir, "work"), tmp, *files],
                           env=cmp_build.env, cwd=rdir, capture_output=True, text=True)
        if p.returncode == 0 and os.path.exists(tmp):
            res["files"] = _load_json(tmp)["files"]
            os.remove(tmp)
        else:
            res["files"] = [{"file": f, "verdict": "error", "summary": "comparator failed",
                             "error": (p.stderr or p.stdout)[-3000:]} for f in files]
    order = {f: i for i, f in enumerate(step.outputs)}
    res["files"] = sorted(kept + res["files"], key=lambda f: order.get(f["file"], len(order)))
    res["verdict"] = db.worst([f["verdict"] for f in res["files"]] + ([res["stats"]["verdict"]] if res["stats"] and not res["files"] else []))
    _write_json(out, res)
    for f in res["files"]:
        log(f"      {f['file']}: {f['verdict']}: {f.get('summary', '')}")
    if res["stats"] and res["stats"]["verdict"] != "identical":
        log(f"      log statistics: {res['stats']['summary']}")
    return res


def recompare(cfg: Config, args) -> None:
    for rid in args.runs:
        rdir = os.path.join(cfg.results, "runs", rid)
        run = _load_json(os.path.join(rdir, "run.json"))
        if run["kind"] != "test":
            log(f"{rid} is a baseline; nothing to compare")
            continue
        base_dir = os.path.join(cfg.results, "runs", run["parent"])
        base = _load_json(os.path.join(base_dir, "run.json"))
        cmp_build = _compare_build(cfg, base, args)
        steps = [Step(**s) for s in run["approach_steps"]]
        recs = {}
        for d in (rdir, base_dir):
            for f in os.listdir(os.path.join(d, "steps")):
                r = _load_json(os.path.join(d, "steps", f))
                recs[(d, r["name"])] = r
        log(f"compare {rid} against {run['parent']}")
        for s in steps:
            if (rdir, s.name) in recs and (base_dir, s.name) in recs:
                log(f"  {s.name}")
                compare_step(cfg, rdir, base_dir, s, recs[(base_dir, s.name)], recs[(rdir, s.name)], cmp_build,
                             getattr(args, "files", None))
        _index(cfg, rdir)
