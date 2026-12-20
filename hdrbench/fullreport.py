"""Full report: every measured number and every difference, per dataset.

    bench report [DATASETS] [--tests a,b] [--format html|md] -o report.html

Per dataset (one baseline group): host and build, then
  1. performance: one row per step for the baseline and each test
     (wall, CPU user/sys, busy cores, memory three ways, I/O four ways, faults);
  2. per test and step: each output file's verdict and its full details
     (row matching, per-column differences, intensity differences in sigma,
     flag bits, model differences, log statistics before/after).
"""

from __future__ import annotations

import html
import json
import time

from . import db
from .report import fmt_bytes, fmt_pct, fmt_s, gather, speedup
from .tscharts import CSS as TS_CSS, JS as TS_JS, step_charts


class Doc:
    """Minimal writer that emits either Markdown or HTML."""

    def __init__(self, fmt: str):
        self.fmt, self.out = fmt, []

    def h(self, level: int, text: str, anchor: str | None = None):
        if self.fmt == "html":
            a = f' id="{html.escape(anchor)}"' if anchor else ""
            self.out.append(f"<h{level}{a}>{html.escape(text)}</h{level}>")
        else:
            self.out.append(f"\n{'#' * level} {text}\n")

    def p(self, text: str, cls: str = ""):
        if self.fmt == "html":
            c = f' class="{cls}"' if cls else ""
            self.out.append(f"<p{c}>{html.escape(text)}</p>")
        else:
            self.out.append(text + "\n")

    def kv(self, pairs: list[tuple[str, str]]):
        if self.fmt == "html":
            self.out.append('<dl class="kv">' + "".join(
                f"<dt>{html.escape(k)}</dt><dd>{html.escape(str(v))}</dd>" for k, v in pairs) + "</dl>")
        else:
            self.out += [f"- **{k}**: {v}" for k, v in pairs] + [""]

    def table(self, cols, rows, num_from: int = 1, row_classes=None):
        if not rows:
            return
        if self.fmt == "html":
            t = ["<table><tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in cols) + "</tr>"]
            for ri, r in enumerate(rows):
                rc = f' class="{row_classes[ri]}"' if row_classes and row_classes[ri] else ""
                cells = []
                for i, v in enumerate(r):
                    s = "" if v is None else str(v)
                    cls = []
                    if i >= num_from:
                        cls.append("n")
                    if s.startswith("-") and s.endswith("%") and s != "0%":
                        cls.append("good")
                    elif s.startswith("+") and s.endswith("%"):
                        cls.append("bad")
                    elif s in VERDICTS:
                        cls.append("v-" + s)
                    c = f' class="{" ".join(cls)}"' if cls else ""
                    cells.append(f"<td{c}>{html.escape(s)}</td>")
                t.append(f"<tr{rc}>" + "".join(cells) + "</tr>")
            self.out.append("\n".join(t) + "</table>")
        else:
            self.out.append("| " + " | ".join(cols) + " |")
            self.out.append("|" + "|".join("---" for _ in cols) + "|")
            for r in rows:
                self.out.append("| " + " | ".join(("" if v is None else str(v)).replace("|", "\\|") for v in r) + " |")
            self.out.append("")

    def details(self, summary: str, open_: bool = False):
        if self.fmt == "html":
            self.out.append(f"<details{' open' if open_ else ''}><summary>{html.escape(summary)}</summary>")
        else:
            self.out.append(f"\n**{summary}**\n")

    def end_details(self):
        if self.fmt == "html":
            self.out.append("</details>")

    def text(self) -> str:
        body = "\n".join(self.out)
        if self.fmt != "html":
            return body + "\n"
        return HTML_HEAD.replace("</style>", TS_CSS + "</style>") + body + f"<script>{TS_JS}</script></body></html>\n"


VERDICTS = {"identical", "equivalent", "minor", "different", "missing", "error"}

HTML_HEAD = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>hdrbench report</title><style>
:root{--bg:#fcfcfb;--panel:#f5f5f2;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;--rule:#e1e0d9;--good:#006300;--bad:#d03b3b;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#1a1a19;--panel:#212120;--ink:#f0efec;--ink2:#c3c2b7;--rule:#2c2c2a;--good:#0ca30c;--warn:#fab219}}
body{font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--bg);margin:16px auto;max-width:1500px;padding:0 16px}
h1{font-size:22px}h2{font-size:18px;margin-top:2em;border-bottom:1px solid var(--rule);padding-bottom:4px}h3{font-size:15px;margin-top:1.4em}
table{border-collapse:collapse;margin:6px 0 12px;font-variant-numeric:tabular-nums;display:block;overflow-x:auto}
td,th{padding:3px 8px;border-bottom:1px solid var(--rule);text-align:left;white-space:nowrap;vertical-align:top}
th{color:var(--ink2);font-weight:600}td.n{text-align:right}tr.base td{color:var(--ink2)}
.good{color:var(--good)}.bad{color:var(--bad)}.v-identical,.v-equivalent{color:var(--good)}.v-minor{color:var(--warn)}
.v-different,.v-missing,.v-error{color:var(--bad);font-weight:600}
details{margin:4px 0 4px 4px}summary{cursor:pointer;padding:2px 0}details details{margin-left:18px}
dl.kv{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;color:var(--ink2)}dl.kv dt{font-weight:600}dl.kv dd{margin:0}
p.note{color:var(--muted);font-size:12.5px}nav a{margin-right:12px}
nav button{font:inherit;font-size:12.5px;color:var(--ink2);background:none;border:1px solid var(--rule);border-radius:5px;padding:1px 8px;margin-right:6px;cursor:pointer}
details.grp{margin:16px 0;padding:0 16px 8px;border:1px solid var(--rule);border-radius:8px;background:var(--panel)}
details.grp>summary{list-style:none;display:flex;align-items:baseline;gap:10px;padding:10px 0 9px}
details.grp>summary::-webkit-details-marker{display:none}
details.grp>summary::before{content:"";flex:none;width:7px;height:7px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);transform:translateY(-3px) rotate(-45deg);transition:transform .12s;margin-right:2px}
details.grp:not([open]){padding-bottom:0}
details.grp[open]>summary::before{transform:translateY(-5px) rotate(45deg)}
details.grp[open]>summary{border-bottom:1px solid var(--rule);margin-bottom:6px}
details.grp>summary h2{margin:0;border:0;padding:0;display:inline}
details.grp>summary .gsum{color:var(--muted);font-size:12.5px}
.branch{overflow-x:auto;margin:6px 0 12px}tr.total td{font-weight:600}
</style></head><body>
"""


def _perf_rows(g):
    cols = ["Step", "Variant", "Wall s", "Δ wall", "Speedup", "User s", "Sys s", "Busy cores", "Peak PSS", "Δ PSS",
            "Σ RSS", "Largest proc", "read() bytes", "write() bytes", "Disk read", "Disk write", "n"]
    rows, classes = [], []
    for step in g["steps"]:
        b = g["base"].get(step)
        if not b:
            continue
        def row(name, m, ref=None):
            sp = speedup(m["wall_s"], ref["wall_s"]) if ref else None
            cores = (m["cpu_s"] / m["wall_s"]) if m.get("cpu_s") and m.get("wall_s") else None
            return [step, name, fmt_s(m["wall_s"]), fmt_pct(m["wall_s"], ref["wall_s"]) if ref else "",
                    f"x{sp:.2f}" if sp else "", fmt_s(m["user_s"]), fmt_s(m["sys_s"]),
                    f"{cores:.1f}" if cores else "", fmt_bytes(m["mem"]), fmt_pct(m["mem"], ref["mem"]) if ref else "",
                    fmt_bytes(m["peak_rss_sum_bytes"]), fmt_bytes(m["max_rss_single_bytes"]),
                    fmt_bytes(m["io_rchar"]), fmt_bytes(m["io_wchar"]), fmt_bytes(m["io_read_bytes"]),
                    fmt_bytes(m["io_write_bytes"]), m["n"]]
        rows.append(row(f"baseline ({g['build']})", b))
        classes.append("base")
        for t in g["tests"]:
            m = t["steps"].get(step)
            if m:
                rows.append(row(t["name"] + (" *" if m["replaced"] else "") + (" FAILED" if m["failed"] else ""), m, b))
                classes.append("")
    tot = {"wall_s": sum((g["base"][s]["wall_s"] or 0) for s in g["steps"] if s in g["base"]),
           "cpu_s": sum((g["base"][s]["cpu_s"] or 0) for s in g["steps"] if s in g["base"])}
    return cols, rows, classes, tot


def _num(v, f="{:.3g}"):
    if v is None:
        return ""
    if isinstance(v, float):
        return f.format(v)
    return f"{v:,}" if isinstance(v, int) else str(v)


def _file_details(doc: Doc, f: dict):
    d = f.get("details") or {}
    name = f["file"]
    if name.endswith(".refl") and "rows_base" in d:
        rows_note = ""
        if d.get("partial_pieces_combined_base") or d.get("partial_pieces_combined_test"):
            rows_note = (f" after combining split partials (rows on disk {d['rows_base_raw']:,} baseline, "
                         f"{d['rows_test_raw']:,} test)")
        doc.kv([("rows", f"{d['rows_base']:,} baseline, {d['rows_test']:,} test{rows_note}"),
                ("matched", f"{d['matched']:,} ({d['match_method']}); unmatched {d['unmatched_base']:,} baseline-only, {d['unmatched_test']:,} test-only"),
                ("miller indices differing", _num(d.get("miller_index_mismatch", "n/a"))),
                ("columns only in baseline / test", f"{d['columns_only_base'] or '-'} / {d['columns_only_test'] or '-'}")])
        cols = d.get("columns", {})
        rows = []
        for c, info in sorted(cols.items()):
            if not info.get("compared"):
                rows.append([c, "not compared", "", "", "", ""])
                continue
            if not info.get("rows_differ"):
                continue
            extra = ""
            if info.get("flag_bits_differ"):
                extra = ", ".join(f"{k} {v:,}" for k, v in sorted(info["flag_bits_differ"].items(), key=lambda x: -x[1]))
            rows.append([c, f"{info['rows_differ']:,}", _num(info.get("max_abs")), _num(info.get("max_rel"), "{:.2e}"),
                         _num(info.get("rms")), extra])
        same = [c for c, i in cols.items() if i.get("compared") and not i.get("rows_differ")]
        if rows:
            doc.table(["Column", "Matched rows differing", "Max |Δ|", "Max rel", "RMS Δ", "Flag bits differing"], rows, num_from=1)
        doc.p(f"Identical on all matched rows: {', '.join(sorted(same)) or 'none'}", "note")
        sig = d.get("intensity_sigma") or {}
        if sig:
            doc.table(["Intensity", "n", "median |ΔI|/σ", "99th pct", "max"],
                      [[k, f"{v['n']:,}", f"{v['median']:.3g}", f"{v['p99']:.3g}", f"{v['max']:.3g}"] for k, v in sig.items()])
    elif name.endswith((".expt", ".json")) and "numbers_compared" in d:
        doc.kv([("experiments", f"{d['experiments_base']} baseline, {d['experiments_test']} test"),
                ("numbers differing", f"{d['numbers_differ']:,} of {d['numbers_compared']:,}"),
                ("largest relative difference", f"{d['max_rel']:.3e} at {d['max_rel_where']}"),
                ("non-numeric differences", ", ".join(d.get("other_differs") or []) or "-"),
                ("structural differences", ", ".join(d.get("structure_differs") or []) or "-")])
        xt = d.get("crystals") or []
        if xt:
            rows = []
            for i, c in enumerate(xt):
                rows.append([i, "baseline", c["space_group_base"]] + [f"{x:.4f}" for x in c["cell_base"]] + ["", ""])
                rows.append([i, "test", c["space_group_test"]] + [f"{x:.4f}" for x in c["cell_test"]] +
                            [f"{c['max_cell_length_diff_A']:.3g} Å / {c['max_cell_angle_diff_deg']:.3g}°",
                             f"{c['misorientation_deg']:.3g}°"])
            doc.table(["Crystal", "", "Space group", "a", "b", "c", "α", "β", "γ", "Max Δ cell", "Misorientation"], rows, num_from=3)
    elif name.endswith(".mtz") and "rows_base" in d:
        pairs = [("rows", f"{d['rows_base']:,} baseline, {d['rows_test']:,} test"),
                 ("space group", f"{d['space_group_base']} / {d['space_group_test']}"),
                 ("columns only in baseline / test", f"{d['columns_only_base'] or '-'} / {d['columns_only_test'] or '-'}")]
        it = d.get("intensity")
        if it:
            pairs += [("intensities", it["label"]),
                      ("unique reflections", f"{it['unique_base']:,} baseline, {it['unique_test']:,} test, {it['common']:,} common"),
                      ("correlation", f"{it['correlation']:.8f}"),
                      ("|ΔI|/σ", f"median {it['median_dI_sigma']:.3g}, 99th pct {it['p99_dI_sigma']:.3g}, max {it['max_dI_sigma']:.3g}")]
        doc.kv(pairs)
    elif d.get("error"):
        doc.p(d["error"][-1500:], "note")


def _stats_table(doc: Doc, st: dict):
    base, test = st.get("base") or {}, st.get("test") or {}
    keys = [k for k in dict.fromkeys(list(base) + list(test))]
    rows = []
    for k in keys:
        a, b = base.get(k), test.get(k)
        if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
            a, b = json.dumps(a), json.dumps(b)
        change = ""
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a != b:
            change = f"{b - a:+.4g}"
        rows.append([k, _num(a, "{:.5g}"), _num(b, "{:.5g}"), change if a != b else "same"])
    doc.table(["Log statistic", "Baseline", "Test", "Change"], rows, num_from=1)


def _hw_table(doc: Doc, g) -> None:
    """Hardware counters and memory-system activity, when any host collected them."""
    def cell(m, ref, key, part, fmt, pct=False):
        v = (m.get(part) or {}).get(key)
        if v is None:
            return ""
        txt = fmt(v)
        r = (ref.get(part) or {}).get(key) if ref else None
        return f"{txt} ({fmt_pct(v, r)})" if pct and r else txt

    any_hw = any(m.get("perf") or m.get("dram_system") or m.get("vm_system")
                 for v in [g["base"]] + [t["steps"] for t in g["tests"]] for m in v.values())
    if not any_hw:
        return
    cols = ["Step", "Variant", "IPC", "Instructions", "Cycles", "Cache miss %", "Branch miss %",
            "DRAM read (est.)", "DRAM read GB/s", "DRAM read (sys)", "DRAM write (sys)",
            "Swap in", "Swap out", "Direct reclaim", "Major faults"]
    rows, classes = [], []
    def G(v):
        for unit, f in (("T", 1e12), ("G", 1e9), ("M", 1e6), ("k", 1e3)):
            if abs(v) >= f:
                return f"{v / f:.3g} {unit}"
        return f"{v:.0f}"
    for step in g["steps"]:
        b = g["base"].get(step)
        if not b:
            continue
        variants = [(f"baseline ({g['build']})", b, None)] + [(t["name"], t["steps"][step], b) for t in g["tests"] if step in t["steps"]]
        for name, m, ref in variants:
            rows.append([step, name,
                         cell(m, ref, "ipc", "perf", lambda v: f"{v:.2f}"),
                         cell(m, ref, "instructions", "perf", G, True),
                         cell(m, ref, "cycles", "perf", G, True),
                         cell(m, ref, "cache_miss_pct", "perf", lambda v: f"{v:.1f}"),
                         cell(m, ref, "branch_miss_pct", "perf", lambda v: f"{v:.2f}"),
                         cell(m, ref, "dram_read_bytes_est", "perf", fmt_bytes, True),
                         cell(m, ref, "dram_read_gbps_est", "perf", lambda v: f"{v:.2f}"),
                         cell(m, ref, "dram_read_bytes", "dram_system", fmt_bytes),
                         cell(m, ref, "dram_write_bytes", "dram_system", fmt_bytes),
                         cell(m, ref, "swap_in_bytes", "vm_system", fmt_bytes),
                         cell(m, ref, "swap_out_bytes", "vm_system", fmt_bytes),
                         cell(m, ref, "direct_reclaim_pages", "vm_system", lambda v: f"{v:,.0f} pages"),
                         f"{m['majflt']:,.0f}" if m.get("majflt") is not None else ""])
            classes.append("base" if ref is None else "")
    doc.h(3, "Hardware counters and memory system")
    doc.table(cols, rows, num_from=2, row_classes=classes)
    ev = next((m["perf"].get("llc_event") for m in g["base"].values() if m.get("perf")), None)
    doc.p("IPC, instructions, cycles and miss rates: `perf stat` on the step's processes (user space only where "
          "perf_event_paranoid >= 2). DRAM read (est.) = last-level-cache misses"
          + (f" ({ev})" if ev else "") + " x 64 B: reads only, no write-backs. DRAM (sys) = memory-controller "
          "counters, collected only where the host allows system-wide perf; they cover the whole machine. Swap and "
          "reclaim come from /proc/vmstat and are also machine-wide; major faults are the step's own.", "note")


def _timeseries(doc: Doc, results: str, g) -> None:
    """Collapsible per-step charts: baseline (latest run) and each test that ran the step."""
    path = {rid: db.run_path(results, rid) for rid in g["baseline_runs"] + [r for t in g["tests"] for r in t["runs"]]}
    doc.p("Time series (latest run of each variant; sampled every 0.5 s; hover for values):", "note")
    for step in g["steps"]:
        variants = [(f"baseline ({g['build']})", path[g["baseline_runs"][-1]])]
        variants += [(t["name"], path[t["runs"][-1]]) for t in g["tests"] if step in t["steps"]]
        block = step_charts(variants, step)
        if block:
            names = ", ".join(n for n, _ in variants)
            doc.out.append(f"<details><summary>{html.escape(step)} — {html.escape(names)}</summary>{block}</details>")


def full_report(cfg, args) -> str:
    groups = gather(cfg, args)
    if not groups:
        raise SystemExit("nothing to report: no matching runs (name datasets to include baselines without tests)")
    con = db.connect(cfg.results)
    doc = Doc(args.format)
    doc.h(1, "hdrbench report")
    doc.p(f"Generated {time.strftime('%Y-%m-%d %H:%M')} from {cfg.results}", "note")
    doc.p("Times and memory are medians over repeated runs (n). Peak PSS = peak summed proportional set size of the step's "
          "whole process tree (shared pages split between processes); Σ RSS double-counts shared pages; Largest proc = max RSS "
          "of a single process. read()/write() bytes go through system calls (rchar/wchar, includes cached reads); Disk "
          "read/write reach block storage (often 0 on network filesystems). * = replaced step. Verdicts: identical (bitwise) "
          "< equivalent (≤1e-6 relative, ≤1e-3 σ) < minor (≥99.5% rows match, median ≤0.05 σ) < different.", "note")
    if args.format == "html" and any(g["tests"] for g in groups):
        from .dumbbell import render_dumbbell

        doc.h(2, "Overview")
        doc.p("Baseline (grey) against each test, one row per dataset. Pipeline values are for the whole pipeline "
              "with the test applied (its steps replace the baseline's). Hover a point or legend key to pick out "
              "that series in every row, with the point's value; click to keep it picked out.", "note")
        try:
            doc.out.append('<div class="dumbbell">' + render_dumbbell(cfg, args, groups) + "</div>")
        except SystemExit as e:
            doc.p(f"(no overview chart: {e})", "note")
    if any(g["tests"] for g in groups):
        from .summary import summary_tables

        doc.h(2, "Summary")
        summary_tables(doc, groups, con)
    if args.format == "html" and len(groups) > 1:
        doc.out.append("<nav>" + "".join(f'<a href="#g{i}">{html.escape(g["dataset"])}</a>' for i, g in enumerate(groups))
                       + ' <button type="button" data-grp="1">Expand all</button><button type="button" data-grp="0">Collapse all</button></nav>')
    if args.format == "html":
        # per-dataset panels: the buttons above open or close them all; following a link to one opens it
        doc.out.append("""<script>(function(){
function openFor(h){var t=h&&document.getElementById(h.slice(1));var d=t&&t.closest('details.grp');if(d)d.open=true;}
document.addEventListener('click',function(e){var b=e.target.closest('button[data-grp]');
 if(b){document.querySelectorAll('details.grp').forEach(function(d){d.open=b.getAttribute('data-grp')==='1';});return;}
 var a=e.target.closest('a[href^="#"]');if(a)openFor(a.getAttribute('href'));});
window.addEventListener('hashchange',function(){openFor(location.hash);});openFor(location.hash);
})();</script>""")

    for gi, g in enumerate(groups):
        base_run = con.execute("SELECT * FROM runs WHERE run_id=?", (g["baseline_runs"][-1],)).fetchone()
        heading = f"{g['dataset']} — {g['host']}, {g['build']}, nproc {g['nproc']}"
        if doc.fmt == "html":
            # one collapsible panel per dataset (open by default), so each ends visibly
            nt = len(g["tests"])
            doc.out.append(f'<details class="grp" open id="g{gi}"><summary><h2>{html.escape(heading)}</h2>'
                           f'<span class="gsum">{nt} test{"s" if nt != 1 else ""}</span></summary>')
        else:
            doc.h(2, heading, f"g{gi}")
        run = json.load(open(db.run_path(cfg.results, base_run["run_id"]) + "/run.json"))
        h = run["host"]
        warm = run.get("warm_cache")
        doc.kv([("host", f"{h['hostname']}: {h['cpu_model']}, {h['physical_cores']} cores / {h['logical_cpus']} threads, "
                         f"{h['mem_total_bytes'] / 2**30:.0f} GiB, {h['os']}, kernel {h['kernel']}, governor {h.get('governor')}"),
                ("cpu detail", ", ".join(x for x in [
                    f"{h['arch']}", f"max {h['cpu_max_mhz']} MHz" if h.get("cpu_max_mhz") else "",
                    "SMT on" if h.get("smt_active") else "SMT off" if h.get("smt_active") is False else "",
                    " ".join(f"{k} {v}" for k, v in (h.get("caches") or {}).items()),
                    " ".join(h.get("isa") or []), f"{h.get('numa_nodes')} NUMA node(s)" if h.get("numa_nodes") else "",
                    f"swap {h['swap_total_bytes'] / 2**30:.0f} GiB" if h.get("swap_total_bytes") else "",
                    "limits " + ", ".join(f"{k} {v}" for k, v in h["cgroup_limits"].items()) if h.get("cgroup_limits") else "",
                    f"Slurm job {h['slurm_job_id']}" if h.get("slurm_job_id") else ""] if x)),
                ("at start", (lambda c: f"load {c['loadavg'][0]:.2f}, {c['mem_available_bytes'] / 2**30:.0f} GiB available, "
                              f"{c['users']} user(s) logged in" if c else "not recorded")(run.get("conditions"))),
                ("build", f"{g['build']}: {g['dials_version']} [{run['build']['setup']}]"),
                ("approach", g["approach"]),
                ("import", " ".join(run.get("import_args", []))),
                ("baseline runs", ", ".join(g["baseline_runs"])),
                ("page cache", f"warmed: {warm['bytes'] / 1e9:.1f} GB in {warm['seconds']} s" if warm else "not warmed")])
        if doc.fmt == "html" and g["tests"]:
            from .svg import render_groups

            doc.h(3, "Pipeline")
            doc.out.append('<div class="branch">' + render_groups([g], scale="uniform") + "</div>")
        cols, rows, classes, tot = _perf_rows(g)
        doc.h(3, f"Performance (baseline total {fmt_s(tot['wall_s'])} s wall, {fmt_s(tot['cpu_s'])} s CPU)")
        doc.table(cols, rows, num_from=2, row_classes=classes)
        _hw_table(doc, g)
        if doc.fmt == "html":
            _timeseries(doc, cfg.results, g)

        for t in g["tests"]:
            label = t["name"] + (f" [{t['build']}, {t['dials_version']}]" if t["build"] != g["build"] else "")
            doc.h(3, f"Differences: {label} ({t['first']}..{t['last']}, runs {', '.join(t['runs'])})")
            latest = t["runs"][-1]
            for step in g["steps"]:
                if step not in t["steps"]:
                    continue
                m = t["steps"][step]
                c = t["compare"].get(step)
                frows = con.execute("SELECT * FROM comparisons WHERE run_id=? AND step=?", (latest, step)).fetchall()
                verdict = (c or {}).get("verdict") or "not compared"
                doc.details(f"{step}{' (replaced: ' + m['program'] + ')' if m['replaced'] else ''} — {verdict}"
                            f"{': ' + c['summary'] if c and c.get('summary') else ''}", open_=verdict not in ("identical", "equivalent"))
                files = [dict(r) for r in frows if r["file"] != "(log statistics)"]
                doc.table(["File", "Verdict", "Summary"], [[f["file"], f["verdict"], f["summary"]] for f in files], num_from=99)
                for f in files:
                    f["details"] = json.loads(f["details"] or "{}")
                    doc.details(f"{f['file']} details", open_=f["verdict"] not in ("identical",))
                    _file_details(doc, f)
                    doc.end_details()
                st = [r for r in frows if r["file"] == "(log statistics)"]
                if st:
                    _stats_table(doc, json.loads(st[0]["details"] or "{}"))
                doc.end_details()
        if doc.fmt == "html":
            doc.out.append("</details>")
    return doc.text()
