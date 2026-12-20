"""Comparison tables (Markdown / CSV / HTML) built from the index."""

from __future__ import annotations

import csv
import html
import io
import json
import statistics

from . import db
from .config import Config

METRICS = ("wall_s", "cpu_s", "user_s", "sys_s", "peak_pss_bytes", "peak_rss_sum_bytes", "max_rss_single_bytes",
           "io_rchar", "io_wchar", "io_read_bytes", "io_write_bytes", "majflt")


# ------------------------------------------------------------------ formatting
def fmt_bytes(n) -> str:
    if n is None:
        return ""
    for unit, f in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if abs(n) >= f:
            return f"{n / f:.3g} {unit}" if n / f < 100 else f"{n / f:.0f} {unit}"
    return f"{n:.0f} B"


def fmt_s(s) -> str:
    if s is None:
        return ""
    return f"{s:.2f}" if s < 10 else f"{s:.1f}" if s < 100 else f"{s:.0f}"


def fmt_pct(new, old) -> str:
    if new is None or not old:
        return ""
    r = 100.0 * (new - old) / old
    return "0%" if abs(r) < 0.5 else f"{r:+.0f}%"


def speedup(new, old):
    return old / new if new and old else None


def print_table(cols, rows) -> None:
    rows = [["" if v is None else str(v) for v in r] for r in rows]
    w = [max([len(c)] + [len(r[i]) for r in rows]) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w[i]) for i, c in enumerate(cols)))
    print("  ".join("-" * x for x in w))
    for r in rows:
        print("  ".join(v.ljust(w[i]) for i, v in enumerate(r)))


def render(cols, rows, fmt: str, title: str = "", notes: list[str] | None = None) -> str:
    notes = notes or []
    if fmt == "csv":
        buf = io.StringIO()
        wr = csv.writer(buf)
        wr.writerow(cols)
        wr.writerows(rows)
        return buf.getvalue()
    if fmt == "html":
        h = ['<!doctype html><meta charset="utf-8"><title>hdrbench</title><style>',
             "body{font:14px system-ui,sans-serif;margin:16px;color:#0b0b0b;background:#fcfcfb}",
             "table{border-collapse:collapse}td,th{padding:3px 8px;border-bottom:1px solid #e1e0d9;text-align:right;white-space:nowrap}",
             "td:nth-child(-n+3),th:nth-child(-n+3),td:last-child,th:last-child{text-align:left}",
             "td:last-child{white-space:normal;max-width:60ch;color:#52514e}tr.base td{color:#52514e}",
             ".good{color:#006300}.bad{color:#d03b3b}",
             "@media (prefers-color-scheme:dark){body{color:#f0efec;background:#1a1a19}td,th{border-color:#2c2c2a}",
             "tr.base td,td:last-child{color:#c3c2b7}.good{color:#0ca30c}}</style>"]
        if title:
            h.append(f"<h2>{html.escape(title)}</h2>")
        h.append("<table><tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in cols) + "</tr>")
        for r in rows:
            cls = ' class="base"' if len(r) > 2 and str(r[2]).startswith("baseline") else ""
            cells = []
            for c, v in zip(cols, r):
                s = html.escape("" if v is None else str(v))
                k = ""
                if c in ("Speedup",) and v:
                    k = "good" if float(str(v).rstrip("x")) > 1.03 else "bad" if float(str(v).rstrip("x")) < 0.97 else ""
                elif c in ("Δ wall", "Δ mem", "Δ CPU") and v:
                    k = "good" if str(v).startswith("-") and v != "-0%" else "bad" if str(v).startswith("+") and v != "+0%" else ""
                cells.append(f'<td class="{k}">{s}</td>' if k else f"<td>{s}</td>")
            h.append(f"<tr{cls}>" + "".join(cells) + "</tr>")
        h.append("</table>")
        h += [f"<p>{html.escape(n)}</p>" for n in notes]
        return "\n".join(h)
    # markdown
    out = []
    if title:
        out.append(f"## {title}\n")
    out.append("| " + " | ".join(cols) + " |")
    out.append("|" + "|".join("---" for _ in cols) + "|")
    for r in rows:
        out.append("| " + " | ".join(("" if v is None else str(v)).replace("|", "\\|") for v in r) + " |")
    out += ["", *notes]
    return "\n".join(out)


# ------------------------------------------------------------------ data
def _median(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def step_metrics(con, run_ids: list[str]) -> dict[str, dict]:
    """step -> median of each metric over the given runs, plus n and per-run walls."""
    out: dict[str, dict] = {}
    rows = con.execute(f"SELECT * FROM steps WHERE run_id IN ({','.join('?' * len(run_ids))}) ORDER BY idx", run_ids).fetchall()
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["step"], []).append(r)
    for step, rs in by.items():
        ok = [r for r in rs if r["exit_code"] == 0 and not r["killed"]] or rs
        m = {k: _median([r[k] for r in ok]) for k in METRICS}
        m["mem"] = _median([r["peak_pss_bytes"] or r["peak_rss_sum_bytes"] for r in ok])
        hw = [json.loads(r["hw"] or "{}") for r in ok]
        for part in ("perf", "dram_system", "vm_system"):
            vals = [h.get(part) or {} for h in hw]
            keys = {k for v in vals for k, x in v.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}
            m[part] = {k: _median([v.get(k) for v in vals]) for k in keys}
            if any(v.get("llc_event") for v in vals):
                m[part]["llc_event"] = next(v["llc_event"] for v in vals if v.get("llc_event"))
        m.update(n=len(ok), idx=rs[0]["idx"], program=rs[0]["program"], replaced=bool(rs[0]["replaced"]),
                 failed=any(r["exit_code"] != 0 or r["killed"] for r in rs), walls=[r["wall_s"] for r in ok],
                 stats=json.loads(rs[-1]["stats"] or "{}"))
        out[step] = m
    return out


def comparisons(con, run_id: str) -> dict[str, dict]:
    """step -> {'verdict', 'summary', 'stats'} for one test run."""
    out: dict[str, dict] = {}
    for r in con.execute("SELECT * FROM comparisons WHERE run_id=?", (run_id,)):
        d = out.setdefault(r["step"], {"files": [], "stats": None})
        if r["file"] == "(log statistics)":
            d["stats"] = {"verdict": r["verdict"], "summary": r["summary"]}
        else:
            d["files"].append({"file": r["file"], "verdict": r["verdict"], "summary": r["summary"]})
    for d in out.values():
        d["verdict"] = db.worst([f["verdict"] for f in d["files"]])
        worst_f = max(d["files"], key=lambda f: db.VERDICT_RANK.get(f["verdict"], 9), default=None)
        parts = []
        if worst_f and worst_f["verdict"] not in ("identical",):
            parts.append(f"{worst_f['file']}: {worst_f['summary']}")
        if d["stats"] and d["stats"]["verdict"] != "identical":
            parts.append(d["stats"]["summary"])
        d["summary"] = "; ".join(parts)
    return out


def gather(cfg: Config, args) -> list[dict]:
    """Groups of {dataset, host, baseline info, tests[]} for the report filters."""
    con = db.connect(cfg.results)
    want_tests = set(args.tests.split(",")) if getattr(args, "tests", None) else None
    if getattr(args, "runs", None):
        ids = args.runs.split(",")
        tests = con.execute(f"SELECT * FROM runs WHERE run_id IN ({','.join('?' * len(ids))})", ids).fetchall()
    else:
        q, p = "SELECT * FROM runs WHERE kind='test'", []
        for col, val in (("host", args.host), ("nproc", args.nproc)):
            if val:
                q += f" AND {col}=?"
                p.append(val)
        tests = con.execute(q + " ORDER BY started", p).fetchall()
    if args.datasets:
        tests = [t for t in tests if t["dataset"] in args.datasets]
    if want_tests:
        tests = [t for t in tests if t["test"] in want_tests]

    # baseline groups: identical (dataset, approach, build, host, nproc)
    groups: dict[tuple, dict] = {}

    def group_for(base) -> dict:
        # repeats pool only with the same label (so e.g. a "smoke-test" run never mixes in)
        key = (base["dataset"], base["approach"], base["build"], base["host"], base["nproc"], base["label"])
        if key not in groups:
            ids = [r["run_id"] for r in con.execute(
                "SELECT run_id FROM runs WHERE kind='baseline' AND status='complete' AND dataset=? AND approach=? "
                "AND build=? AND host=? AND nproc=? AND label IS ? ORDER BY started", key)]
            if base["run_id"] not in ids:
                ids.append(base["run_id"])
            steps = [s["name"] for s in json.load(open(db.run_path(cfg.results, base["run_id"]) + "/run.json"))["approach_steps"]]
            groups[key] = {"dataset": key[0], "approach": key[1], "build": key[2], "host": key[3], "nproc": key[4],
                           "dials_version": base["dials_version"], "cpu_model": base["cpu_model"], "label": key[5],
                           "baseline_runs": ids, "steps": steps, "base": step_metrics(con, ids), "tests": {}}
        return groups[key]

    for t in tests:
        base = con.execute("SELECT * FROM runs WHERE run_id=?", (t["parent"],)).fetchone()
        if not base or (args.build and base["build"] != args.build):
            continue
        if getattr(args, "baseline_label", None):
            # compare against a relabelled rerun of the same baseline (e.g. warm-cache) where there is one;
            # output comparisons stay those made against the test's own parent
            alt = con.execute(
                "SELECT * FROM runs WHERE kind='baseline' AND status='complete' AND dataset=? AND approach=? AND build=? "
                "AND host=? AND nproc=? AND label=? ORDER BY started DESC LIMIT 1",
                (base["dataset"], base["approach"], base["build"], base["host"], base["nproc"], args.baseline_label)).fetchone()
            if alt:
                base = alt
        g = group_for(base)
        # repeats of the same test (same name and build) over the same baseline group are pooled
        g["tests"].setdefault((t["test"], t["build"]), []).append(t)

    # also show baselines with no tests when datasets were asked for explicitly
    if args.datasets and not getattr(args, "runs", None):
        for ds in args.datasets:
            q, p = "SELECT * FROM runs WHERE kind='baseline' AND status='complete' AND dataset=?", [ds]
            for col, val in (("host", args.host), ("nproc", args.nproc), ("build", args.build)):
                if val:
                    q += f" AND {col}=?"
                    p.append(val)
            b = con.execute(q + " ORDER BY started DESC LIMIT 1", p).fetchone()
            if b:
                group_for(b)

    out = []
    for g in groups.values():
        tl = []
        for (name, build), runs in g["tests"].items():
            ids = [r["run_id"] for r in runs if r["status"] == "complete"] or [runs[-1]["run_id"]]
            latest = runs[-1]
            tl.append({"name": name, "build": build, "dials_version": latest["dials_version"], "runs": ids,
                       "first": latest["first_step"], "last": latest["last_step"], "status": latest["status"],
                       "steps": step_metrics(con, ids), "compare": comparisons(con, latest["run_id"])})
        g["tests"] = tl
        out.append(g)
    order = {d: i for i, d in enumerate(cfg.dataset_names())}
    out.sort(key=lambda g: (order.get(g["dataset"], 999), g["host"], g["build"]))
    return out


# ------------------------------------------------------------------ tables
COLS = ["Dataset", "Step", "Variant", "Wall s", "Δ wall", "Speedup", "CPU s", "Δ CPU", "Peak mem", "Δ mem",
        "Read", "Written", "n", "Accuracy"]


def comparison_table(cfg: Config, args) -> str:
    groups = gather(cfg, args)
    rows = []
    for g in groups:
        ds = f"{g['dataset']} ({g['host']}, nproc {g['nproc']})"
        ran = {s for t in g["tests"] for s, m in t["steps"].items()}
        for step in g["steps"]:
            b = g["base"].get(step)
            if b is None or (not args.all_steps and step not in ran and g["tests"]):
                continue
            rows.append([ds, step, f"baseline ({g['build']})", fmt_s(b["wall_s"]), "", "", fmt_s(b["cpu_s"]), "",
                         fmt_bytes(b["mem"]), "", fmt_bytes(b["io_rchar"]), fmt_bytes(b["io_wchar"]), b["n"], ""])
            for t in g["tests"]:
                m = t["steps"].get(step)
                if not m:
                    continue
                c = t["compare"].get(step, {})
                acc = c.get("verdict") or ""
                if c.get("summary"):
                    acc += ": " + c["summary"]
                if m["failed"]:
                    acc = "FAILED; " + acc
                sp = speedup(m["wall_s"], b["wall_s"])
                variant = f"{t['name']}" + (" *" if m["replaced"] else "") + (f" [{t['build']}]" if t["build"] != g["build"] else "")
                rows.append([ds, step, variant, fmt_s(m["wall_s"]), fmt_pct(m["wall_s"], b["wall_s"]),
                             f"{sp:.2f}x" if sp else "", fmt_s(m["cpu_s"]), fmt_pct(m["cpu_s"], b["cpu_s"]),
                             fmt_bytes(m["mem"]), fmt_pct(m["mem"], b["mem"]), fmt_bytes(m["io_rchar"]),
                             fmt_bytes(m["io_wchar"]), m["n"], acc])
        # totals over the steps each test ran
        for t in g["tests"]:
            steps = [s for s in g["steps"] if s in t["steps"] and s in g["base"]]
            if len(steps) < 2:
                continue
            bw = sum(g["base"][s]["wall_s"] or 0 for s in steps)
            tw = sum(t["steps"][s]["wall_s"] or 0 for s in steps)
            bc = sum(g["base"][s]["cpu_s"] or 0 for s in steps)
            tc = sum(t["steps"][s]["cpu_s"] or 0 for s in steps)
            bm = max(g["base"][s]["mem"] or 0 for s in steps)
            tm = max(t["steps"][s]["mem"] or 0 for s in steps)
            sp = speedup(tw, bw)
            v = db.worst([t["compare"].get(s, {}).get("verdict") for s in steps])
            rows.append([ds, f"{steps[0]}..{steps[-1]}", f"{t['name']} total", fmt_s(tw), fmt_pct(tw, bw),
                         f"{sp:.2f}x" if sp else "", fmt_s(tc), fmt_pct(tc, bc), fmt_bytes(tm), fmt_pct(tm, bm),
                         "", "", "", f"worst: {v}" if v else ""])
    notes = ["Times and memory are medians over repeated runs (n). Peak mem is the peak summed PSS of the step's "
             "whole process tree. Read/Written are bytes through read/write calls (rchar/wchar). * = replaced step; "
             "other test rows are downstream steps rerun on the test's outputs. Accuracy compares each step's output "
             "files with the baseline run the test branched from: identical < equivalent (rounding) < minor < different."]
    title = "hdrbench: tests vs baseline"
    return render(COLS, rows, args.format, title, notes)


def hosts_table(cfg: Config, args) -> str:
    con = db.connect(cfg.results)
    q, p = "SELECT * FROM runs WHERE kind='baseline' AND status='complete'", []
    for col, val in (("host", args.host), ("nproc", args.nproc), ("build", args.build)):
        if val:
            q += f" AND {col}=?"
            p.append(val)
    runs = con.execute(q + " ORDER BY started", p).fetchall()
    if args.datasets:
        runs = [r for r in runs if r["dataset"] in args.datasets]
    by = args.by
    keys = []
    grouped: dict[tuple, list[str]] = {}
    for r in runs:
        k = r[by] if not r["label"] else f"{r[by]} ({r['label']})"
        if k not in keys:
            keys.append(k)
        grouped.setdefault((r["dataset"], k), []).append(r["run_id"])
    order = {d: i for i, d in enumerate(cfg.dataset_names())}
    datasets = sorted({d for d, _ in grouped}, key=lambda d: order.get(d, 999))
    cols = ["Dataset", "Step"] + [f"{k} wall s" for k in keys] + [f"{k} mem" for k in keys]
    if len(keys) > 1:
        cols += [f"{k} / {keys[0]}" for k in keys[1:]]
    rows = []
    for d in datasets:
        ms = {k: step_metrics(con, grouped[(d, k)]) for k in keys if (d, k) in grouped}
        steps = []
        for m in ms.values():
            for s in sorted(m, key=lambda s: m[s]["idx"]):
                if s not in steps:
                    steps.append(s)
        tot = {k: sum(m[s]["wall_s"] or 0 for s in m) for k, m in ms.items()}
        for s in steps + ["TOTAL"]:
            row = [d, s]
            vals = []
            for k in keys:
                v = tot.get(k) if s == "TOTAL" else ms.get(k, {}).get(s, {}).get("wall_s")
                vals.append(v)
                row.append(fmt_s(v))
            for k in keys:
                v = None if s == "TOTAL" else ms.get(k, {}).get(s, {}).get("mem")
                row.append(fmt_bytes(v))
            for i in range(1, len(keys)):
                row.append(f"{vals[i] / vals[0]:.2f}" if vals[i] and vals[0] else "")
            rows.append(row)
    return render(cols, rows, args.format, f"hdrbench: baselines by {by}",
                  ["Medians over repeated baseline runs; ratio < 1 means faster than the first column."])
