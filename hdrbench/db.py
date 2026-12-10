"""SQLite index over results/runs/*/ (the JSON files there are the source of truth).

Rebuild at any time with `bench reindex`; runs copied in from other machines are
picked up the same way.
"""

from __future__ import annotations

import glob
import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, kind TEXT, dataset TEXT, approach TEXT, test TEXT, parent TEXT,
  host TEXT, hostname TEXT, cpu_model TEXT, arch TEXT, build TEXT, dials_version TEXT,
  nproc INTEGER, status TEXT, failed_step TEXT, started REAL, finished REAL,
  first_step TEXT, last_step TEXT, label TEXT, path TEXT
);
CREATE TABLE IF NOT EXISTS steps (
  run_id TEXT, idx INTEGER, step TEXT, program TEXT, cmd TEXT, replaced INTEGER, linked INTEGER,
  exit_code INTEGER, killed TEXT, wall_s REAL, user_s REAL, sys_s REAL, cpu_s REAL, cpu_util REAL,
  peak_pss_bytes INTEGER, peak_rss_sum_bytes INTEGER, max_rss_single_bytes INTEGER,
  io_read_bytes INTEGER, io_write_bytes INTEGER, io_rchar INTEGER, io_wchar INTEGER,
  majflt INTEGER, peak_procs INTEGER, loadavg1 REAL, stats TEXT, hw TEXT,
  PRIMARY KEY (run_id, step)
);
CREATE TABLE IF NOT EXISTS comparisons (
  run_id TEXT, step TEXT, file TEXT, verdict TEXT, summary TEXT, details TEXT,
  PRIMARY KEY (run_id, step, file)
);
CREATE INDEX IF NOT EXISTS runs_lookup ON runs (dataset, kind, host, build, approach, nproc);
"""

VERDICT_RANK = {"identical": 0, "equivalent": 1, "minor": 2, "different": 3, "missing": 4, "error": 5}


def run_path(results: str, run_id: str) -> str:
    """Run directory; the index stores paths relative to the results directory, so a
    results directory (or a copy of it) can live anywhere."""
    return os.path.join(results, "runs", run_id)


def connect(results: str) -> sqlite3.Connection:
    os.makedirs(results, exist_ok=True)
    con = sqlite3.connect(os.path.join(results, "index.sqlite"), timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(steps)")}
    if "hw" not in cols:  # databases made before hardware counters existed
        con.execute("ALTER TABLE steps ADD COLUMN hw TEXT")
    return con


def _load(path: str):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def index_run(con: sqlite3.Connection, run_dir: str) -> bool:
    run = _load(os.path.join(run_dir, "run.json"))
    if not run:
        return False
    rid = run["run_id"]
    host, build = run.get("host", {}), run.get("build", {})
    con.execute("DELETE FROM runs WHERE run_id=?", (rid,))
    con.execute("DELETE FROM steps WHERE run_id=?", (rid,))
    con.execute("DELETE FROM comparisons WHERE run_id=?", (rid,))
    con.execute(
        "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, run["kind"], run["dataset"], run["approach"], (run.get("test") or {}).get("name"),
         run.get("parent"), host.get("label"), host.get("hostname"), host.get("cpu_model"), host.get("arch"),
         build.get("name"), build.get("dials_version"), run.get("nproc"), run.get("status"),
         run.get("failed_step"), run.get("started"), run.get("finished"),
         run.get("first_step"), run.get("last_step"), run.get("label"), os.path.join("runs", os.path.basename(os.path.normpath(run_dir)))),
    )
    for sj in sorted(glob.glob(os.path.join(run_dir, "steps", "*.json"))):
        s = _load(sj)
        if not s:
            continue
        m = s.get("metrics", {})
        con.execute(
            "INSERT OR REPLACE INTO steps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, s["index"], s["name"], s.get("program"), s.get("cmd"), int(bool(s.get("replaced"))),
             int(bool(s.get("linked"))), m.get("exit_code"), m.get("killed"), m.get("wall_s"), m.get("user_s"),
             m.get("sys_s"), m.get("cpu_s"), m.get("cpu_util"), m.get("peak_pss_bytes"),
             m.get("peak_rss_sum_bytes"), m.get("max_rss_single_bytes"), m.get("io_read_bytes"),
             m.get("io_write_bytes"), m.get("io_rchar"), m.get("io_wchar"), m.get("majflt"),
             m.get("peak_procs"), (m.get("loadavg_before") or [None])[0], json.dumps(s.get("stats") or {}),
             json.dumps({"perf": m.get("perf"), "dram_system": m.get("dram_system"), "vm_system": m.get("vm_system")})),
        )
    for cj in sorted(glob.glob(os.path.join(run_dir, "compare", "*.json"))):
        c = _load(cj)
        if not c:
            continue
        for f in c.get("files", []):
            con.execute(
                "INSERT OR REPLACE INTO comparisons VALUES (?,?,?,?,?,?)",
                (rid, c["step"], f.get("file"), f.get("verdict"), f.get("summary"), json.dumps(f)),
            )
        if c.get("stats"):
            con.execute(
                "INSERT OR REPLACE INTO comparisons VALUES (?,?,?,?,?,?)",
                (rid, c["step"], "(log statistics)", c["stats"].get("verdict"), c["stats"].get("summary"), json.dumps(c["stats"])),
            )
    con.commit()
    return True


def reindex(con: sqlite3.Connection, results: str) -> int:
    con.executescript("DELETE FROM runs; DELETE FROM steps; DELETE FROM comparisons;")
    n = 0
    for d in sorted(glob.glob(os.path.join(results, "runs", "*"))):
        n += index_run(con, d)
    return n


def worst(verdicts) -> str | None:
    vs = [v for v in verdicts if v]
    return max(vs, key=lambda v: VERDICT_RANK.get(v, 9)) if vs else None
