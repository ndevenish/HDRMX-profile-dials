"""hdrbench command line."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time

from . import db
from .config import Config, ConfigError

BENCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bench")


def _common_run(p):
    p.add_argument("datasets", nargs="*", help="datasets (default: all in bench.toml, in order)")
    p.add_argument("--approach", help="override the dataset's approach")
    p.add_argument("--build", help="build name from [builds.*]")
    p.add_argument("--build-setup", help="ad-hoc shell setup for --build (e.g. 'source ~/dials/dials')")
    p.add_argument("--nproc", type=int, help="value for {nproc} (default from bench.toml)")
    p.add_argument("--mem-limit", type=float, help="kill a step whose memory exceeds this many GB "
                   "(default: mem_limit_fraction of RAM)")
    p.add_argument("--timeout", type=float, help="kill a step after this many seconds")
    p.add_argument("--repeat", type=int, default=1, help="run each dataset this many times")
    p.add_argument("--to", help="stop after this step")
    p.add_argument("--label", help="free-text label stored with the run")
    p.add_argument("--host-label", help="host name to record (default: short hostname or $HDRBENCH_HOST)")
    p.add_argument("--no-warm", action="store_true", help="do not pre-read the dataset into the page cache")
    p.add_argument("--no-perf", action="store_true", help="do not collect hardware performance counters")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bench", description="DIALS step benchmarking: baselines, step replacements, comparisons, reports")
    ap.add_argument("--config", help="bench.toml (default: next to this tool, or $HDRBENCH_CONFIG)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("baseline", help="run the full approach on datasets, sequentially, measuring each step")
    _common_run(p)

    p = sub.add_parser("test", help="run replacement step(s) on top of a baseline and compare outputs")
    p.add_argument("test", nargs="?", help="test name from [tests.*]")
    _common_run(p)
    p.add_argument("--name", help="name for an ad-hoc test given with --replace")
    p.add_argument("--replace", action="append", metavar="STEP=CMD", help="replace a step (repeatable)")
    p.add_argument("--from", dest="from_step", help="first step to run")
    p.add_argument("--baseline", help="baseline run id (default: latest complete one on this host)")
    p.add_argument("--baseline-build", help="pick the latest baseline made with this build")
    p.add_argument("--inputs-from", metavar="RUN_OR_TEST",
                   help="take the outputs of the steps before --from from this run (or, given a test name, the "
                        "dataset's latest run of that test over the same baseline) instead of the baseline, and "
                        "copy that run's records of those steps into this run, so it holds the whole pipeline; "
                        "comparisons are still against the baseline")
    p.add_argument("--compare-build", help="build whose dials.python runs the comparisons")
    p.add_argument("--no-compare", action="store_true")

    p = sub.add_parser("compare", help="(re)compare test runs against their baselines")
    p.add_argument("runs", nargs="+")
    p.add_argument("--compare-build")
    p.add_argument("--files", metavar="GLOB",
                   help="recompare only output files matching this pattern (e.g. '*.expt'); keep the other files' results")

    p = sub.add_parser("submit", help="submit a baseline/test command to Slurm (one job per dataset)")
    p.add_argument("--profile", required=True, help="[slurm.<profile>] in bench.toml")
    p.add_argument("--dry-run", action="store_true", help="write the job scripts but do not submit")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- baseline|test ARGS...")

    p = sub.add_parser("list", help="list runs")
    p.add_argument("--dataset")
    p.add_argument("--kind", choices=["baseline", "test"])
    p.add_argument("--host")
    p.add_argument("--test")
    p.add_argument("-n", type=int, default=50)

    p = sub.add_parser("show", help="show one run: steps, metrics, comparisons")
    p.add_argument("run")

    p = sub.add_parser("query", help="run SQL against the index (tables: runs, steps, comparisons)")
    p.add_argument("sql")

    p = sub.add_parser("export", help="bundle runs (without DIALS work dirs) to move to another machine")
    p.add_argument("-o", "--output", required=True, help="bundle file, e.g. ws448.tar.gz")
    p.add_argument("--dataset")
    p.add_argument("--host")
    p.add_argument("--kind", choices=["baseline", "test"])
    p.add_argument("--runs", help="comma-separated run ids (their baselines are included)")
    p.add_argument("--with-work", action="store_true", help="include work/ (needed to test on top of these baselines)")

    p = sub.add_parser("import", help="merge runs from bundles or other results directories")
    p.add_argument("sources", nargs="+", help="bundle .tar.gz, results directory, or its index.sqlite")
    p.add_argument("--with-work", action="store_true", help="also copy work/ from a results directory")

    p = sub.add_parser("download", help="fetch datasets from their repositories, unpack, verify hashes")
    p.add_argument("datasets", nargs="*")
    p.add_argument("--verify-only", action="store_true", help="only verify what is on disk")
    p.add_argument("--force", action="store_true", help="fetch even if the data on disk verifies")
    p.add_argument("--jobs", type=int, default=8, help="parallel hashing threads")

    p = sub.add_parser("manifest", help="write manifests/<DATASET>.sha256 from the data on disk")
    p.add_argument("datasets", nargs="*")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--jobs", type=int, default=8)

    p = sub.add_parser("convert", help="make NXmx copies of datasets as <D>_NXS: one .nxs per sweep; "
                       "HDF5 data linked by a new master, other formats rewritten (bitshuffle/LZ4)")
    p.add_argument("datasets", nargs="*", help="original datasets (default: all in bench.toml)")
    p.add_argument("--build", help="build whose dxtbx converts (default: [defaults] convert_build)")
    p.add_argument("--build-setup", help="ad-hoc shell setup for --build")
    p.add_argument("--nproc", type=int, help="processes reading and compressing images (default from bench.toml)")
    p.add_argument("--compression", default="bslz4", help="for rewritten data: bslz4, gzip, lzf or none")
    p.add_argument("--force", action="store_true", help="convert again even if <D>_NXS exists")

    sub.add_parser("reindex", help="rebuild the index from results/runs/*")
    sub.add_parser("hostinfo", help="print what would be recorded about this host")
    p = sub.add_parser("datasets", help="list datasets with their resolved dials.import arguments")
    p.add_argument("--nxs", action="store_true", help="only the <D>_NXS conversions")
    p.add_argument("--names", action="store_true", help="names only, on one line (for $(...))")

    p = sub.add_parser("table", help="comparison table: tests vs their baselines")
    _report_filters(p)
    p.add_argument("--format", choices=["md", "csv", "html"], default="md")
    p.add_argument("-o", "--output")
    p.add_argument("--all-steps", action="store_true", help="include baseline steps the tests did not run")

    p = sub.add_parser("report", help="full report: all metrics incl. I/O, and detailed differences per file")
    _report_filters(p)
    p.add_argument("--chart", action="append", metavar="METRIC[:STEP]",
                   help="overview dumbbell charts (HTML; default: wall and mem:integrate)")
    p.add_argument("--scale", choices=["auto", "log", "linear"], default="auto",
                   help="dumbbell value axis: log, linear, or auto (log when a chart's values span more than 10x)")
    p.add_argument("--format", choices=["html", "md"], default="html")
    p.add_argument("-o", "--output")

    p = sub.add_parser("dumbbell", help="per-dataset baseline vs test chart (SVG), e.g. pipeline wall time")
    _report_filters(p)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--chart", action="append", metavar="METRIC[:STEP]",
                   help="wall, cpu, mem, read, write or dram, optionally for one step (repeatable; "
                        "default: wall and mem:integrate)")
    p.add_argument("--scale", choices=["auto", "log", "linear"], default="auto",
                   help="dumbbell value axis: log, linear, or auto (log when a chart's values span more than 10x)")

    p = sub.add_parser("hosts", help="baseline timings across hosts/builds side by side")
    _report_filters(p)
    p.add_argument("--by", choices=["host", "build", "nproc"], default="host")
    p.add_argument("--format", choices=["md", "csv", "html"], default="md")
    p.add_argument("-o", "--output")

    p = sub.add_parser("svg", help="branch diagram: baseline stick per dataset, tests as spurs")
    _report_filters(p)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--scale", choices=["uniform", "time", "sqrt"], default="uniform",
                   help="segment length: equal, proportional to baseline wall time, or to its square root")
    p.add_argument("--metric", choices=["wall", "cpu"], default="wall")

    args = ap.parse_args(argv)
    cfg = Config(args.config)
    if getattr(args, "datasets", None):
        args.datasets = cfg.expand_sets(args.datasets)
    try:
        return _dispatch(cfg, args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _report_filters(p):
    p.add_argument("datasets", nargs="*")
    p.add_argument("--host", help="host label (default: all)")
    p.add_argument("--build", help="baseline build")
    p.add_argument("--tests", help="comma-separated test names (default: all)")
    p.add_argument("--runs", help="comma-separated test run ids (default: latest per test/dataset)")
    p.add_argument("--nproc", type=int)
    p.add_argument("--baseline-label", help="measure tests against the latest baseline rerun with this label where "
                   "one exists (same dataset, build, host and nproc); output comparisons stay against the test's parent")


def _dispatch(cfg: Config, args) -> int:
    if args.cmd == "baseline":
        from .runner import run_baseline

        run_baseline(cfg, args)
    elif args.cmd == "test":
        from .runner import run_test

        run_test(cfg, args)
    elif args.cmd == "compare":
        from .runner import recompare

        recompare(cfg, args)
    elif args.cmd == "submit":
        return _submit(cfg, args)
    elif args.cmd == "export":
        from .transfer import export

        print(export(cfg, args))
    elif args.cmd == "import":
        from .transfer import import_

        print(import_(cfg, args))
    elif args.cmd == "download":
        from .download import download

        return download(cfg, args)
    elif args.cmd == "manifest":
        from .download import manifest

        return manifest(cfg, args)
    elif args.cmd == "reindex":
        con = db.connect(cfg.results)
        print(f"indexed {db.reindex(con, cfg.results)} runs into {cfg.results}/index.sqlite")
    elif args.cmd == "hostinfo":
        from .envinfo import host_info

        print(json.dumps(host_info(), indent=1))
    elif args.cmd == "convert":
        from .convert import convert

        return convert(cfg, args)
    elif args.cmd == "datasets":
        names = cfg.converted_names() if args.nxs else cfg.dataset_names() + cfg.converted_names()
        if args.names:
            print(" ".join(names))
            return 0
        for ds in names:
            try:
                a = cfg.import_args(ds)
            except ConfigError as e:
                a = [f"({e})"]
            print(f"{ds:9} {cfg.approach_name(ds):9} {' '.join(a)}")
    elif args.cmd == "list":
        _list(cfg, args)
    elif args.cmd == "show":
        _show(cfg, args.run)
    elif args.cmd == "query":
        con = db.connect(cfg.results)
        cur = con.execute(args.sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchall()
        from .report import print_table

        print_table(cols, [list(r) for r in rows])
    elif args.cmd in ("table", "hosts", "svg", "report", "dumbbell"):
        from . import report

        if args.cmd == "dumbbell":
            from .dumbbell import render_dumbbell

            out = render_dumbbell(cfg, args)
        elif args.cmd == "report":
            from .fullreport import full_report

            out = full_report(cfg, args)
        elif args.cmd == "table":
            out = report.comparison_table(cfg, args)
        elif args.cmd == "hosts":
            out = report.hosts_table(cfg, args)
        else:
            from .svg import render_svg

            out = render_svg(cfg, args)
        if getattr(args, "output", None):
            with open(args.output, "w") as f:
                f.write(out)
            print(f"wrote {args.output}")
        else:
            print(out)
    return 0


def _list(cfg: Config, args) -> None:
    con = db.connect(cfg.results)
    q, params = "SELECT * FROM runs WHERE 1=1", []
    for col, val in (("dataset", args.dataset), ("kind", args.kind), ("host", args.host), ("test", args.test)):
        if val:
            q += f" AND {col}=?"
            params.append(val)
    rows = con.execute(q + " ORDER BY started DESC LIMIT ?", params + [args.n]).fetchall()
    from .report import print_table

    out = []
    for r in rows:
        tot = con.execute("SELECT SUM(wall_s), SUM(cpu_s), MAX(peak_pss_bytes) FROM steps WHERE run_id=?", (r["run_id"],)).fetchone()
        v = db.worst([x[0] for x in con.execute("SELECT verdict FROM comparisons WHERE run_id=? AND file!='(log statistics)'", (r["run_id"],))])
        out.append([r["run_id"], r["kind"], r["test"] or "", r["dataset"], r["build"], r["nproc"],
                    f"{r['first_step']}..{r['last_step']}", r["status"] + (f" @{r['failed_step']}" if r["failed_step"] else ""),
                    f"{tot[0]:.0f}" if tot[0] else "", f"{tot[2] / 1e9:.1f}" if tot[2] else "", v or ""])
    print_table(["run", "kind", "test", "dataset", "build", "nproc", "steps", "status", "wall s", "peak GB", "worst verdict"], out)


def _show(cfg: Config, rid: str) -> None:
    rdir = os.path.join(cfg.results, "runs", rid)
    with open(os.path.join(rdir, "run.json")) as f:
        run = json.load(f)
    h, b = run["host"], run["build"]
    print(f"{run['run_id']}  [{run['kind']}{' ' + run['test']['name'] if run.get('test') else ''}]  {run['status']}")
    print(f"dataset {run['dataset']}  approach {run['approach']}  nproc {run['nproc']}")
    print(f"host {h['label']} ({h['hostname']}, {h['cpu_model']}, {h['physical_cores']} cores, {h['mem_total_bytes'] / 2**30:.0f} GiB)")
    print(f"build {b['name']}: {b.get('dials_version')}  [{b['setup']}]")
    if run.get("parent"):
        print(f"baseline {run['parent']}")
    print(f"directory {rdir}")
    from .report import fmt_bytes, print_table

    rows = []
    for f in sorted(os.listdir(os.path.join(rdir, "steps"))):
        with open(os.path.join(rdir, "steps", f)) as fh:
            s = json.load(fh)
        m = s["metrics"]
        cmpf = os.path.join(rdir, "compare", s["name"] + ".json")
        verdict = ""
        if os.path.exists(cmpf):
            with open(cmpf) as fh:
                verdict = json.load(fh).get("verdict", "")
        rows.append([s["name"] + (" *" if s.get("replaced") else ""), m["exit_code"], f"{m['wall_s']:.1f}",
                     f"{m['cpu_s']:.1f}", f"{m['cpu_util']:.1f}", fmt_bytes(m["peak_pss_bytes"] or m["peak_rss_sum_bytes"]),
                     fmt_bytes(m["io_rchar"]), fmt_bytes(m["io_wchar"]), verdict,
                     ", ".join(f"{k}={v}" for k, v in (s.get("stats") or {}).items() if not isinstance(v, (list, dict)))[:80]])
    print_table(["step (* replaced)", "exit", "wall s", "cpu s", "cores", "peak mem", "read", "written", "verdict", "log stats"], rows)
    for f in sorted(os.listdir(os.path.join(rdir, "compare"))):
        with open(os.path.join(rdir, "compare", f)) as fh:
            c = json.load(fh)
        for x in c["files"]:
            print(f"  {c['step']:11} {x['file']:18} {x['verdict']:10} {x.get('summary', '')}")
        if c.get("stats") and c["stats"].get("verdict") != "identical":
            print(f"  {c['step']:11} {'(log statistics)':18} {c['stats']['verdict']:10} {c['stats']['summary']}")


def _submit(cfg: Config, args) -> int:
    prof = cfg.slurm.get(args.profile)
    if prof is None:
        raise ConfigError(f"no [slurm.{args.profile}] in {cfg.path}")
    rest = args.rest[1:] if args.rest[:1] == ["--"] else args.rest
    if not rest or rest[0] not in ("baseline", "test"):
        raise ConfigError("usage: bench submit --profile P -- baseline|test [ARGS] [DATASETS]")
    # one job per dataset: split positional datasets out of the args
    known = set(cfg.dataset_names()) | set(cfg.converted_names()) | set(cfg.sets)
    datasets = cfg.expand_sets([a for a in rest[1:] if a in known]) or cfg.dataset_names()
    others = [a for a in rest[1:] if a not in known]
    outdir = os.path.join(cfg.results, "slurm")
    os.makedirs(outdir, exist_ok=True)
    label = prof.get("host_label", args.profile)
    ts = time.strftime("%Y%m%d-%H%M%S")
    for ds in datasets:
        lines = ["#!/bin/bash", f"#SBATCH --job-name=hdrbench-{ds}", f"#SBATCH --output={outdir}/%j-{ds}.out"]
        for key in ("partition", "time", "mem", "cpus-per-task", "nodes", "account", "qos", "constraint"):
            if key.replace("-", "_") in prof:
                lines.append(f"#SBATCH --{key}={prof[key.replace('-', '_')]}")
        if prof.get("exclusive", True):
            lines.append("#SBATCH --exclusive")
        for extra in prof.get("sbatch", []):
            lines.append(f"#SBATCH {extra}")
        cmd = [sys.executable, os.path.join(os.path.dirname(BENCH), "bench.py"), "--config", cfg.path, rest[0], *others,
               "--host-label", label, ds]
        lines += [f"export HDRBENCH_HOST={shlex.quote(label)}", prof.get("job_setup", ""), "exec " + shlex.join(cmd), ""]
        path = os.path.join(outdir, f"{ts}-{ds}.sh")
        with open(path, "w") as f:
            f.write("\n".join(lines))
        if args.dry_run:
            print(f"wrote {path}")
            continue
        p = subprocess.run(["bash", "-lc", f"{prof.get('setup', '')}\nsbatch {shlex.quote(path)}"], capture_output=True, text=True)
        print(f"{ds}: {(p.stdout or p.stderr).strip()}")
    return 0
