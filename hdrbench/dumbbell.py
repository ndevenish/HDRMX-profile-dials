"""Dumbbell charts: one row per dataset, baseline vs test(s), "a → b" labels on the right.

    bench dumbbell -o out.svg                                  # pipeline wall + integrate peak memory
    bench dumbbell -o out.svg --chart wall --chart mem:integrate --chart cpu --tests stack

A chart is METRIC or METRIC:STEP.  Without a step the value is for the whole pipeline
*with the test applied*: the test's steps replace the baseline's, the other steps keep
their baseline values (sums for time/I/O, maximum for memory).
"""

from __future__ import annotations

import html
import math

from .report import gather
from .tscharts import SLOTS

METRICS = {
    # key: (label, unit, step field, combine over steps, scale, sort descending)
    "wall": ("wall time", "s", "wall_s", "sum", 1.0, False),
    "cpu": ("CPU time", "CPU s", "cpu_s", "sum", 1.0, False),
    "mem": ("peak memory", "GB", "mem", "max", 1e-9, True),
    "read": ("data read", "GB", "io_rchar", "sum", 1e-9, True),
    "write": ("data written", "GB", "io_wchar", "sum", 1e-9, True),
    "dram": ("DRAM read (est.)", "GB", ("perf", "dram_read_bytes_est"), "sum", 1e-9, True),
}

CSS = (
    "".join(f".d{i}{{fill:{lt}}}" for i, (lt, _) in enumerate(SLOTS))
    + "@media (prefers-color-scheme:dark){" + "".join(f".d{i}{{fill:{dk}}}" for i, (_, dk) in enumerate(SLOTS)) + "}"
    + """
.bg{fill:#fcfcfb}.ink{fill:#0b0b0b}.ink2{fill:#52514e}.muted{fill:#898781}.grid{stroke:#e1e0d9}.axis{stroke:#c3c2b7}
.bdot{fill:#a9a8a1}.conn{stroke:#c3c2b7}
text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
.row:hover .hl{fill:rgba(11,11,11,0.04)}.hl{fill:transparent}
@media (prefers-color-scheme:dark){.bg{fill:#1a1a19}.ink{fill:#f0efec}.ink2{fill:#c3c2b7}.grid{stroke:#2c2c2a}
.axis{stroke:#383835}.bdot{fill:#6d6c66}.conn{stroke:#4a4945}.row:hover .hl{fill:rgba(255,255,255,0.05)}}
"""
)


def _val(m: dict | None, field):
    if not m:
        return None
    if isinstance(field, tuple):
        return (m.get(field[0]) or {}).get(field[1])
    return m.get(field)


def _combine(vals, how):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return sum(vals) if how == "sum" else max(vals)


def _values(g: dict, metric: str, step: str | None) -> tuple[float | None, list[float | None]]:
    """-> (baseline value, [value per test]) for one dataset group."""
    _, _, field, how, scale, _ = METRICS[metric]

    def one(src):
        if step:
            v = _val(src.get(step), field)
        else:
            v = _combine([_val(src.get(s), field) for s in g["steps"]], how)
        return v * scale if v is not None else None

    base = one(g["base"])
    tests = []
    for t in g["tests"]:
        if step and step not in t["steps"]:
            tests.append(None)
            continue
        merged = {s: t["steps"].get(s) or g["base"].get(s) for s in g["steps"]}
        tests.append(one(merged))
    return base, tests


def _nice_ticks(vmax: float):
    if vmax <= 0:
        return [0, 1]
    raw = vmax / 5
    e = 10 ** math.floor(math.log10(raw))
    step = min((m * e for m in (1, 2, 2.5, 5, 10) if m * e >= raw), default=10 * e)
    n = math.ceil(vmax / step)
    return [i * step for i in range(n + 1)]


def _fmt(v: float, unit: str) -> str:
    if unit.endswith("s"):
        return f"{v:,.0f}" if v >= 10 else f"{v:.1f}"
    return f"{v:.1f}" if v < 1000 else f"{v:,.0f}"


def _fmt_tick(v: float) -> str:
    return f"{v:,.0f}" if v == int(v) else f"{v:,.1f}"


def _panel(groups, tests, metric, step, y0, width, multi_host):
    label, unit, _, _, _, desc = METRICS[metric]
    subject = (step if "." in step else "dials." + step) if step else "Pipeline"
    title = f"{subject} {label} per dataset"
    axis = f"{subject} {label}" + (", PSS" if metric == "mem" else "")
    rows = []
    for g in groups:
        b, ts = _values(g, metric, step)
        if b is None and not any(v is not None for v in ts):
            continue
        name = g["dataset"] + (f" ({g['host']})" if multi_host else "")
        # tests are identified by name across groups
        tv = []
        for t in tests:
            idx = next((i for i, x in enumerate(g["tests"]) if x["name"] == t), None)
            tv.append(ts[idx] if idx is not None else None)
        rows.append((name, b, tv))
    if not rows:
        return [], 0
    rows.sort(key=lambda r: (r[1] if r[1] is not None else 0), reverse=desc)
    vmax = max(max([r[1] or 0] + [v or 0 for v in r[2]]) for r in rows)
    ticks = _nice_ticks(vmax)
    L, R = 118, 250
    pw = width - L - R
    X = lambda v: L + pw * v / ticks[-1]  # noqa: E731
    row_h = 30
    top = y0 + 74
    out = [f'<text class="ink" x="24" y="{y0 + 26}" font-size="20" font-weight="700">{html.escape(title)}</text>']
    # legend
    lx = L + 10
    items = [("bdot", "Baseline")] + [(f"d{i}", t) for i, t in enumerate(tests)]
    for cls, txt in items:
        out.append(f'<circle class="{cls}" cx="{lx}" cy="{y0 + 52}" r="6"/>'
                   f'<text class="ink" x="{lx + 14}" y="{y0 + 57}" font-size="14">{html.escape(txt)}</text>')
        lx += 34 + 8.2 * len(txt)
    bottom = top + row_h * len(rows)
    for tv in ticks:
        x = X(tv)
        out.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{top - 12}" y2="{bottom}" stroke-width="1"/>'
                   f'<text class="ink2" x="{x:.1f}" y="{bottom + 22}" font-size="13" text-anchor="middle">{_fmt_tick(tv)}</text>')
    out.append(f'<line class="axis" x1="{L}" x2="{L + pw}" y1="{bottom}" y2="{bottom}" stroke-width="1.5"/>')
    out.append(f'<text class="ink2" x="{L + pw / 2}" y="{bottom + 46}" font-size="14" text-anchor="middle">'
               f'{html.escape(axis)} ({html.escape(unit)})</text>')
    for i, (name, b, tv) in enumerate(rows):
        y = top + row_h * i + row_h / 2 - 6
        parts = [f'<rect class="hl" x="20" y="{y - row_h / 2}" width="{width - 40}" height="{row_h}"/>',
                 f'<text class="ink" x="{L - 12}" y="{y + 5}" font-size="15" text-anchor="end">{html.escape(name)}</text>']
        vals = [v for v in tv if v is not None]
        if b is not None and vals:
            lo, hi = min([b] + vals), max([b] + vals)
            parts.append(f'<line class="conn" x1="{X(lo):.1f}" x2="{X(hi):.1f}" y1="{y}" y2="{y}" stroke-width="3" stroke-linecap="round"/>')
        tip = [f"{name}: baseline {_fmt(b, unit) if b is not None else '–'} {unit}"]
        if b is not None:
            parts.append(f'<circle class="bdot" cx="{X(b):.1f}" cy="{y}" r="6"/>')
        for j, v in enumerate(tv):
            if v is None:
                continue
            parts.append(f'<circle class="d{j}" cx="{X(v):.1f}" cy="{y}" r="6" stroke="var(--ring,#fcfcfb)" stroke-width="1.5"/>')
            ch = f" ({(v - b) / b * 100:+.0f}%)" if b else ""
            tip.append(f"{tests[j]}: {_fmt(v, unit)} {unit}{ch}")
        lab = " → ".join([_fmt(b, unit) if b is not None else "–"] + [_fmt(v, unit) if v is not None else "–" for v in tv])
        parts.append(f'<text class="ink2" x="{L + pw + 14}" y="{y + 5}" font-size="14">{html.escape(lab)} {html.escape(unit)}</text>')
        out.append(f'<g class="row"><title>{html.escape(chr(10).join(tip))}</title>{"".join(parts)}</g>')
    return out, bottom + 62 - y0


def render_dumbbell(cfg, args, groups=None) -> str:
    groups = groups if groups is not None else gather(cfg, args)
    if not groups:
        raise SystemExit("no matching test runs")
    tests = args.tests.split(",") if args.tests else list(dict.fromkeys(t["name"] for g in groups for t in g["tests"]))
    if not tests:
        raise SystemExit("no tests to compare against the baselines")
    multi_host = len({g["host"] for g in groups}) > 1
    charts = getattr(args, "chart", None) or ["wall", "mem:integrate"]
    width = 780
    body, y = [], 12
    for c in charts:
        metric, _, step = c.partition(":")
        if metric not in METRICS:
            raise SystemExit(f"unknown metric {metric!r}; choose from {', '.join(METRICS)}")
        parts, h = _panel(groups, tests, metric, step or None, y, width, multi_host)
        body += parts
        y += h + 24
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y:.0f}" viewBox="0 0 {width} {y:.0f}" '
            f'style="max-width:100%;height:auto" '
            f'role="img" aria-label="Baseline versus test per dataset"><style>{CSS}'
            f':root{{--ring:#fcfcfb}}@media (prefers-color-scheme:dark){{:root{{--ring:#1a1a19}}}}</style>'
            f'<rect class="bg" width="100%" height="100%"/>' + "".join(body) + "</svg>\n")
