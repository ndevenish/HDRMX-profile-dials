"""Move results between machines: export run directories to a bundle, import/merge them.

A run is self-contained in results/runs/<run_id>/ and run ids are unique
(timestamp-host-dataset-kind), so merging is: copy runs that are missing, index them.

    bench export -o ws448.tar.gz [--dataset D] [--host H] [--runs a,b] [--with-work]
    bench import ws448.tar.gz            # a bundle
    bench import /other/results          # another results directory (or its index.sqlite)

work/ (the DIALS working directory: large reflection files) is left out unless
--with-work; it is only needed to run new tests on top of a baseline, or to recompare.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
import tempfile
import time

from . import db


def _select(cfg, args) -> list[str]:
    con = db.connect(cfg.results)
    if args.runs:
        ids = args.runs.split(",")
    else:
        q, p = "SELECT run_id FROM runs WHERE 1=1", []
        for col, val in (("dataset", args.dataset), ("host", args.host), ("kind", args.kind)):
            if val:
                q += f" AND {col}=?"
                p.append(val)
        ids = [r[0] for r in con.execute(q + " ORDER BY started", p)]
    # tests need their baselines
    out = list(dict.fromkeys(ids))
    for rid in list(out):
        row = con.execute("SELECT parent FROM runs WHERE run_id=?", (rid,)).fetchone()
        if row and row[0] and row[0] not in out:
            out.append(row[0])
    return out


def export(cfg, args) -> str:
    ids = _select(cfg, args)
    if not ids:
        raise SystemExit("no runs selected")
    out = args.output
    n_bytes = 0
    with tarfile.open(out, "w:gz") as tar:
        for rid in ids:
            src = db.run_path(cfg.results, rid)
            for dp, dn, fn in os.walk(src):
                rel = os.path.relpath(dp, src)
                if not args.with_work and (rel == "work" or rel.startswith("work" + os.sep)):
                    dn[:] = []
                    continue
                for f in fn:
                    full = os.path.join(dp, f)
                    arc = os.path.join("runs", rid, os.path.relpath(full, src))
                    tar.add(full, arcname=arc, recursive=False)
                    n_bytes += os.path.getsize(full) if not os.path.islink(full) else 0
        manifest = {"exported": time.strftime("%Y-%m-%d %H:%M:%S"), "from": cfg.results, "runs": ids,
                    "with_work": bool(args.with_work)}
        data = json.dumps(manifest, indent=1).encode()
        ti = tarfile.TarInfo("manifest.json")
        ti.size = len(data)
        tar.addfile(ti, io.BytesIO(data))
    return f"exported {len(ids)} runs ({n_bytes / 1e6:.1f} MB before compression) to {out}"


def _runs_in(root: str) -> list[str]:
    d = os.path.join(root, "runs")
    return sorted(x for x in os.listdir(d) if os.path.exists(os.path.join(d, x, "run.json"))) if os.path.isdir(d) else []


def _same(a: str, b: str) -> bool:
    try:
        with open(os.path.join(a, "run.json")) as f1, open(os.path.join(b, "run.json")) as f2:
            return json.load(f1) == json.load(f2)
    except (OSError, ValueError):
        return False


def import_(cfg, args) -> str:
    con = db.connect(cfg.results)
    added, same, conflict = [], 0, []
    for src in args.sources:
        tmp = None
        if os.path.isfile(src) and src.endswith(".sqlite"):
            src = os.path.dirname(os.path.abspath(src))
        if os.path.isfile(src):
            tmp = tempfile.mkdtemp(prefix="hdrbench-import-", dir=cfg.results)
            with tarfile.open(src) as tar:
                tar.extractall(tmp, filter="data")
            root = tmp
        else:
            root = src
        try:
            for rid in _runs_in(root):
                s = os.path.join(root, "runs", rid)
                d = db.run_path(cfg.results, rid)
                if os.path.exists(d):
                    if _same(s, d):
                        same += 1
                    else:
                        conflict.append(rid)
                    continue
                ignore = None if args.with_work else shutil.ignore_patterns("work")
                if tmp:
                    shutil.move(s, d)
                else:
                    shutil.copytree(s, d, symlinks=True, ignore=ignore)
                os.makedirs(os.path.join(d, "work"), exist_ok=True)
                db.index_run(con, d)
                added.append(rid)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
    msg = f"imported {len(added)} runs; {same} already present"
    if conflict:
        msg += f"; {len(conflict)} skipped: same run id but different content: {', '.join(conflict)}"
    hosts = {r[0] for r in con.execute(
        f"SELECT DISTINCT host FROM runs WHERE run_id IN ({','.join('?' * len(added))})", added)} if added else set()
    if hosts:
        msg += f"\nhosts in imported runs: {', '.join(sorted(hosts))}"
    return msg
