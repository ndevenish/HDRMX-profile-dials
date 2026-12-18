"""Dumbbell charts: one row per dataset, baseline vs test(s), "a → b" labels on the right.

    bench dumbbell -o out.svg                                  # pipeline wall + integrate peak memory
    bench dumbbell -o out.svg --chart wall --chart mem:integrate --chart cpu --tests stack

A chart is METRIC or METRIC:STEP.  Without a step the value is for the whole pipeline
*with the test applied*: the test's steps replace the baseline's, the other steps keep
their baseline values (sums for time/I/O, maximum for memory).

The value axis is linear, or logarithmic where a chart's values span more than LOG_SPAN
(10x), so a given speedup is the same distance on every row (--scale auto|log|linear).
Each chart's legend lists only the baseline and tests it has values for, coloured in that
order, so every series in a chart has a key and a colour of its own. Hovering a point or a
legend key picks out its series in every row (points enlarged, the rest faded, its values
bold in the right-hand labels), with a tooltip for a point; clicking pins the series until
clicked again (or the chart's background).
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
.pt,.lg{cursor:pointer}.pt{transition:r .08s,opacity .08s}.lg{transition:opacity .08s}
.panel.sel .pt:not(.on){opacity:.22}.panel.sel .lg:not(.on){opacity:.4}.panel.sel .conn{opacity:.45}
.pt.on{r:8}.pt.hov{r:9.5}.lg.pin text{text-decoration:underline}
.v.on{font-weight:700}.v.on:not([class*=" d"]){fill:#0b0b0b}
.tip rect{fill:#fcfcfb;stroke:#c3c2b7}.tip text{fill:#0b0b0b}
@media (prefers-color-scheme:dark){.bg{fill:#1a1a19}.ink{fill:#f0efec}.ink2{fill:#c3c2b7}.grid{stroke:#2c2c2a}
.axis{stroke:#383835}.bdot{fill:#6d6c66}.tip rect{fill:#1a1a19;stroke:#4a4945}.tip text{fill:#f0efec}
.v.on:not([class*=" d"]){fill:#f0efec}.conn{stroke:#4a4945}.row:hover .hl{fill:rgba(255,255,255,0.05)}}
"""
)


# Hover: a styled tooltip in place of the points' <title>s (kept for viewers without scripts),
# the point enlarged and its value in the row's right-hand label picked out. One handler per
# SVG, found from the script element itself, so several charts on one page work alone.
SCRIPT = """(function(){
var s=document.currentScript,svg=s&&s.closest?s.closest('svg'):document.documentElement;
if(!svg||svg.__db)return;svg.__db=1;
var tip=svg.querySelector('g.tip'),tr=tip.querySelector('rect'),tt=tip.querySelector('text'),NS='http://www.w3.org/2000/svg';
svg.querySelectorAll('circle.pt').forEach(function(c){var t=c.querySelector('title');if(t){c.setAttribute('data-tip',t.textContent);t.remove();}});
function colourOf(el){return (el.getAttribute('class')||'').split(' ').filter(function(x){return /^(d[0-9]+|bdot)$/.test(x);})[0];}
// show series k (or none) in a panel; pin is what it falls back to when the pointer leaves
function show(panel,k){
 panel.querySelectorAll('.on').forEach(function(e){e.classList.remove('on');});
 panel.querySelectorAll('tspan.v').forEach(function(e){e.setAttribute('class','v');});
 panel.classList.toggle('sel',k!=null);
 if(k==null)return;
 var col=null;
 panel.querySelectorAll('[data-k="'+k+'"]').forEach(function(e){
  if(e.matches('circle.pt')){e.classList.add('on');col=col||colourOf(e);}
  else if(e.matches('.lg'))e.classList.add('on');});
 col=col==='bdot'?null:col;
 panel.querySelectorAll('tspan.v[data-k="'+k+'"]').forEach(function(e){e.setAttribute('class','v on'+(col?' '+col:''));});
}
function pinOf(p){return p.hasAttribute('data-pin')?p.getAttribute('data-pin'):null;}
function hideTip(){tip.setAttribute('visibility','hidden');svg.querySelectorAll('.hov').forEach(function(e){e.classList.remove('hov');});}
function showTip(c){
 c.classList.add('hov');
 while(tt.firstChild)tt.removeChild(tt.firstChild);
 c.getAttribute('data-tip').split('\\n').forEach(function(line,i){var ts=document.createElementNS(NS,'tspan');
  ts.setAttribute('x',0);ts.setAttribute('dy',i?'1.35em':0);if(i)ts.setAttribute('font-weight','600');ts.textContent=line;tt.appendChild(ts);});
 tip.setAttribute('visibility','visible');
 var bb=tt.getBBox(),p=6,cx=+c.getAttribute('cx'),cy=+c.getAttribute('cy'),W=svg.viewBox.baseVal.width||svg.width.baseVal.value;
 var x=Math.min(Math.max(cx-bb.width/2,8+p),W-bb.width-8-p),y=cy-14-bb.height-bb.y-p;
 if(y+bb.y-p<4)y=cy+16-bb.y+p;
 tt.setAttribute('transform','translate('+x+','+y+')');
 tr.setAttribute('x',x+bb.x-p);tr.setAttribute('y',y+bb.y-p);tr.setAttribute('width',bb.width+2*p);tr.setAttribute('height',bb.height+2*p);
}
function target(e){return e.target.closest&&e.target.closest('circle.pt,g.lg');}
svg.addEventListener('mouseover',function(e){var t=target(e);if(!t)return;
 hideTip();show(t.closest('g.panel'),t.getAttribute('data-k'));if(t.matches('circle.pt'))showTip(t);});
svg.addEventListener('mouseout',function(e){var t=target(e);if(!t||(e.relatedTarget&&t.contains(e.relatedTarget)))return;
 hideTip();var p=t.closest('g.panel');show(p,pinOf(p));});
svg.addEventListener('click',function(e){var p=e.target.closest&&e.target.closest('g.panel');
 if(!p){svg.querySelectorAll('g.panel').forEach(function(q){q.removeAttribute('data-pin');q.querySelectorAll('.lg.pin').forEach(function(x){x.classList.remove('pin');});show(q,null);});return;}
 var t=target(e),k=t?t.getAttribute('data-k'):null;
 p.querySelectorAll('.lg.pin').forEach(function(x){x.classList.remove('pin');});
 if(k==null||pinOf(p)===k){p.removeAttribute('data-pin');show(p,k);}
 else{p.setAttribute('data-pin',k);var l=p.querySelector('.lg[data-k="'+k+'"]');if(l)l.classList.add('pin');show(p,k);}
});
})();"""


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
        # a failed step has no time worth plotting (the tables say FAILED)
        if (step and (step not in t["steps"] or t["steps"][step].get("failed"))) or \
                (not step and any(m.get("failed") for m in t["steps"].values())):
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


LOG_SPAN = 10  # auto: a log axis when the chart's positive values span more than this factor


def _use_log(values, mode: str) -> bool:
    pos = [v for v in values if v is not None and v > 0]
    if mode == "linear" or not pos:
        return False
    return mode == "log" or max(pos) / min(pos) > LOG_SPAN


def _log_ticks(vmin: float, vmax: float):
    """Axis ends at 1-2-5 values around [vmin, vmax]; ticks at 1, 2 and 5 times each decade,
    or, when the axis spans more than three decades, at whole decades alone."""
    seq = lambda e: [m * 10.0 ** e for m in (1, 2, 5)]  # noqa: E731
    e0, e1 = math.floor(math.log10(vmin)), math.ceil(math.log10(vmax))
    cands = [v for e in range(e0, e1 + 1) for v in seq(e)]
    lo = max(v for v in cands if v <= vmin * (1 + 1e-9))
    hi = min(v for v in cands if v >= vmax * (1 - 1e-9))
    ticks = [v for v in cands if lo <= v <= hi]
    if math.log10(hi / lo) > 3:
        # whole decades, and the axis ends only where they are a factor of 3 or more from
        # the nearest decade (a 2000 beside 1000 crowds it)
        decades = [v for v in ticks if math.isclose(math.log10(v), round(math.log10(v)))]
        ticks = sorted(set(decades) | {v for v in (lo, hi) if min(abs(math.log10(v / d)) for d in decades) >= math.log10(3)})
    return lo, hi, ticks


def _fmt(v: float, unit: str) -> str:
    if unit.endswith("s"):
        return f"{v:,.0f}" if v >= 10 else f"{v:.1f}"
    return f"{v:.1f}" if v < 1000 else f"{v:,.0f}"


def _fmt_tick(v: float) -> str:
    if v == int(v):
        return f"{v:,.0f}"
    return f"{v:,.1f}" if v >= 0.1 else f"{v:g}"


def _panel(groups, tests, metric, step, y0, width, multi_host, scale="auto"):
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
    allv = [v for r in rows for v in [r[1], *r[2]] if v is not None]
    log = _use_log(allv, scale)
    L, R = 118, 250
    pw = width - L - R
    if log:
        pos = [v for v in allv if v > 0]
        ax_lo, ax_hi, ticks = _log_ticks(min(pos), max(pos))
        ax_span = math.log10(ax_hi / ax_lo)
        X = lambda v: L + pw * math.log10(max(v, ax_lo) / ax_lo) / ax_span  # noqa: E731  (zero at the axis minimum)
    else:
        ticks = _nice_ticks(max(allv + [0]))
        X = lambda v: L + pw * v / ticks[-1]  # noqa: E731
    if log:
        axis += f" ({unit}, log scale)"
    else:
        axis += f" ({unit})"
    row_h = 30
    out = [f'<text class="ink" x="24" y="{y0 + 26}" font-size="20" font-weight="700">{html.escape(title)}</text>']
    # legend: keys only for what this chart shows, coloured in that order (the palette has
    # len(SLOTS) colours, more than any one chart's series), wrapped to the chart's width
    shown = [i for i in range(len(tests)) if any(r[2][i] is not None for r in rows)]
    colour = {i: f"d{k % len(SLOTS)}" for k, i in enumerate(shown)}
    # k: the series' index in the right-hand labels (0 baseline, then `shown` from 1), shared by
    # its legend key, its points and its values, for the hover/pin script
    items = ([("bdot", "Baseline", 0)] if any(r[1] is not None for r in rows) else []) + [
        (colour[i], tests[i], k) for k, i in enumerate(shown, 1)]
    lx, ly = 30.0, y0 + 52
    for cls, txt, k in items:
        w = 34 + 8.2 * len(txt)
        if lx > 30 and lx + w - 20 > width - 24:
            lx, ly = 30.0, ly + 24
        out.append(f'<g class="lg" data-k="{k}"><rect x="{lx - 9}" y="{ly - 11}" width="{w - 14:.0f}" height="22" fill="transparent"/>'
                   f'<circle class="{cls}" cx="{lx}" cy="{ly}" r="6"/>'
                   f'<text class="ink" x="{lx + 14}" y="{ly + 5}" font-size="14">{html.escape(txt)}</text></g>')
        lx += w
    top = ly + 22
    bottom = top + row_h * len(rows)
    for tv in ticks:
        x = X(tv)
        out.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{top - 12}" y2="{bottom}" stroke-width="1"/>'
                   f'<text class="ink2" x="{x:.1f}" y="{bottom + 22}" font-size="13" text-anchor="middle">{_fmt_tick(tv)}</text>')
    out.append(f'<line class="axis" x1="{L}" x2="{L + pw}" y1="{bottom}" y2="{bottom}" stroke-width="1.5"/>')
    out.append(f'<text class="ink2" x="{L + pw / 2}" y="{bottom + 46}" font-size="14" text-anchor="middle">'
               f'{html.escape(axis)}</text>')
    for i, (name, b, tv) in enumerate(rows):
        y = top + row_h * i + row_h / 2 - 6
        parts = [f'<rect class="hl" x="20" y="{y - row_h / 2}" width="{width - 40}" height="{row_h}"/>',
                 f'<text class="ink" x="{L - 12}" y="{y + 5}" font-size="15" text-anchor="end">{html.escape(name)}</text>']
        vals = [v for v in tv if v is not None]
        if b is not None and vals:
            lo, hi = min([b] + vals), max([b] + vals)
            parts.append(f'<line class="conn" x1="{X(lo):.1f}" x2="{X(hi):.1f}" y1="{y}" y2="{y}" stroke-width="3" stroke-linecap="round"/>')
        # each point carries its tooltip (a <title>, which the script turns into a styled tip)
        # and the index k of its value in the right-hand label, which hovering highlights
        def point(cls, x, k, tip, ring=""):
            return (f'<circle class="pt {cls}" data-k="{k}" cx="{x:.1f}" cy="{y}" r="6"{ring}>'
                    f'<title>{html.escape(tip)}</title></circle>')
        if b is not None:
            parts.append(point("bdot", X(b), 0, f"{name}\nBaseline: {_fmt(b, unit)} {unit}"))
        for k, j in enumerate(shown, 1):
            v = tv[j]
            if v is None:
                continue
            ch = f" ({(v - b) / b * 100:+.0f}%)" if b else ""
            parts.append(point(colour[j], X(v), k, f"{name}\n{tests[j]}: {_fmt(v, unit)} {unit}{ch}",
                               ' stroke="var(--ring,#fcfcfb)" stroke-width="1.5"'))
        vals_txt = [_fmt(b, unit) if b is not None else "–"] + [_fmt(tv[j], unit) if tv[j] is not None else "–" for j in shown]
        spans = " → ".join(f'<tspan class="v" data-k="{k}">{html.escape(t)}</tspan>' for k, t in enumerate(vals_txt))
        parts.append(f'<text class="ink2" x="{L + pw + 14}" y="{y + 5}" font-size="14">{spans} {html.escape(unit)}</text>')
        out.append(f'<g class="row">{"".join(parts)}</g>')
    return ['<g class="panel">', *out, '</g>'], bottom + 62 - y0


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
        parts, h = _panel(groups, tests, metric, step or None, y, width, multi_host, getattr(args, "scale", "auto"))
        body += parts
        y += h + 24
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y:.0f}" viewBox="0 0 {width} {y:.0f}" '
            f'style="max-width:100%;height:auto" '
            f'role="img" aria-label="Baseline versus test per dataset"><style>{CSS}'
            f':root{{--ring:#fcfcfb}}@media (prefers-color-scheme:dark){{:root{{--ring:#1a1a19}}}}</style>'
            f'<rect class="bg" width="100%" height="100%"/>' + "".join(body)
            + '<g class="tip" visibility="hidden" pointer-events="none"><rect rx="5"/><text font-size="13"/></g>'
            + f"<script><![CDATA[{SCRIPT}]]></script></svg>\n")
