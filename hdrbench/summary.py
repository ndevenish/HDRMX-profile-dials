"""Summary tables for a report: per test, each step summed over the datasets, and each dataset's whole pipeline.

The layout follows the tables in dials/dials#3360: "baseline → test (change, speedup)". A dataset's pipeline
is the baseline's steps with the test's in their place, as in the overview charts.
"""
from __future__ import annotations

import json

GB = 1e9


def _change(b, t, fmt="{:,.0f}", ratio=True):
    if b is None or t is None:
        return "–"
    s = f"{fmt.format(b)} → {fmt.format(t)}"
    if not b:
        return s
    pct = f"{(t - b) / b * 100:+.0f}%".replace("-", "−")
    return s + (f" ({pct}, {b / t:.1f}×)" if ratio and t else f" ({pct})")


def _merged(con, run_id):
    """IMEAN comparison of merged.mtz for one test run, or None."""
    r = con.execute("SELECT summary, details FROM comparisons WHERE run_id=? AND file='merged.mtz'", (run_id,)).fetchone()
    if not r:
        return None
    try:
        return json.loads(r["details"] or "{}").get("intensity") or {"summary": r["summary"]}
    except ValueError:
        return {"summary": r["summary"]}


def _merged_cells(m):
    if not m:
        return "–", "–"
    if "correlation" not in m:
        return "–", m.get("summary") or "–"
    mx = m["max_dI_sigma"]
    return (f"{m['unique_base']:,} → {m['unique_test']:,}",
            f"CC {m['correlation']:.6f}; {m['median_dI_sigma']:.2g} σ median, "
            f"{f'{mx:,.0f}' if mx >= 10 else f'{mx:.2g}'} σ max")


def _ok(m):
    return m is not None and not m.get("failed") and m.get("wall_s") is not None


def summary_tables(doc, groups, con) -> None:
    tests = list(dict.fromkeys(t["name"] for g in groups for t in g["tests"]))
    for name in tests:
        pairs = [(g, t) for g in groups for t in g["tests"] if t["name"] == name]
        steps = list(dict.fromkeys(s for g, _ in pairs for s in g["steps"]))
        ran = [s for s in steps if any(_ok(t["steps"].get(s)) for _, t in pairs)]
        n = len(pairs)
        doc.h(3, f"{name}: per step, summed over the {n} dataset{'s' * (n != 1)}")
        doc.p("Baseline → test (change, speedup). A step counts on a dataset only where it completed on both sides; "
              "steps the test ran with the baseline's program are marked. Peak memory is summed over datasets.", "note")
        rows, tot = [], [0.0, 0.0, 0.0, 0.0]
        for s in ran:
            v = [(g["base"][s], t["steps"][s]) for g, t in pairs
                 if _ok(g["base"].get(s)) and _ok(t["steps"].get(s))]
            if not v:
                continue
            bw, tw = sum(b["wall_s"] for b, _ in v), sum(x["wall_s"] for _, x in v)
            bc, tc = sum(b["cpu_s"] or 0 for b, _ in v), sum(x["cpu_s"] or 0 for _, x in v)
            bm, tm = sum(b["mem"] or 0 for b, _ in v) / GB, sum(x["mem"] or 0 for _, x in v) / GB
            tot = [tot[0] + bw, tot[1] + tw, tot[2] + bc, tot[3] + tc]
            label = s if any(x.get("replaced") for _, x in v) else f"{s} (baseline program in both)"
            if len(v) < n:
                label += f" ({len(v)}/{n})"
            rows.append([label, _change(bw, tw), _change(bc, tc), _change(bm, tm)])
        whole = all(s in ran for s in steps)
        if len(rows) > 1:
            rows.append(["Pipeline" if whole else "Total", _change(tot[0], tot[1]), _change(tot[2], tot[3]), ""])
        doc.table(["Step", "Wall (s)", "CPU (s)", "Peak memory, summed over datasets (GB)"], rows,
                  row_classes=[""] * (len(rows) - 1) + ["total" if len(rows) > 1 else ""])

        span = "whole pipeline" if whole else (ran[0] if len(ran) == 1 else f"{ran[0]}..{ran[-1]}")
        doc.h(3, f"{name}: per dataset, {span}")
        doc.p(("The baseline's pipeline against the same pipeline with the test's steps in place, over the steps that "
               "completed on both sides. Peak memory is the highest of any step. Merged intensities: IMEAN of "
               "merged.mtz on common indices, differences in units of σ.") if whole else
              (f"The baseline's {span} against the test's. Peak memory is the highest of any step."), "note")
        rows, any_merged = [], False
        for g, t in pairs:
            pipe, missing = {}, []
            for s in (g["steps"] if whole else [x for x in g["steps"] if x in ran]):
                b, x = g["base"].get(s), t["steps"].get(s)
                if x is not None and not _ok(x):
                    missing.append(s)
                elif _ok(b):
                    pipe[s] = (b, x or b)
            label = g["dataset"] + (f" [{g['label']} baseline]" if g.get("label") else "")
            if missing and not whole:
                rows.append([label, f"{', '.join(missing)} failed", "–", "–", "–", "–", "–"])
                continue
            if not pipe:
                continue
            bw, tw = sum(b["wall_s"] for b, _ in pipe.values()), sum(x["wall_s"] for _, x in pipe.values())
            bc, tc = sum(b["cpu_s"] or 0 for b, _ in pipe.values()), sum(x["cpu_s"] or 0 for _, x in pipe.values())
            bm, tm = (max(b["mem"] or 0 for b, _ in pipe.values()) / GB, max(x["mem"] or 0 for _, x in pipe.values()) / GB)
            integ = pipe.get("integrate")
            ip = f"{integ[0]['mem'] / GB:.1f} → {integ[1]['mem'] / GB:.1f}" if integ else "–"
            m = _merged(con, t["runs"][-1])
            any_merged |= bool(m)
            uniq, cmp = _merged_cells(m)
            if missing:
                label += f" (without {', '.join(missing)})"
            rows.append([label, _change(bw, tw), _change(bc, tc), _change(bm, tm, "{:.1f}"), ip, uniq, cmp])
        cols = ["Dataset", "Wall (s)", "CPU (s)", "Peak memory (GB)", "Integrate peak (GB)", "Unique reflections",
                "Merged intensities vs baseline"]
        keep = [0, 1, 2, 3] + ([4] if whole and "integrate" in ran else []) + ([5, 6] if any_merged else [])
        doc.table([cols[i] for i in keep], [[r[i] for i in keep] for r in rows])
