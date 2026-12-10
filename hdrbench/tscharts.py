"""Inline time-series charts (HTML report): busy cores, memory, read and write rate per step.

Series = the baseline and each test that ran the step (latest run of each), on a
shared time axis so durations compare directly.  Crosshair tooltip lists every
series at the pointer's time.
"""

from __future__ import annotations

import html
import json
import math
import os

# categorical slots in fixed order (light / dark); slot 1 = baseline
SLOTS = [("#2a78d6", "#3987e5"), ("#eb6834", "#d95926"), ("#1baf7a", "#199e70"), ("#eda100", "#c98500"),
         ("#e87ba4", "#d55181"), ("#008300", "#0ca30c"), ("#6250d6", "#9085e9"), ("#e34948", "#e66767")]

CSS = "\n".join(
    [f".s{i}{{stroke:{lt}}}.k{i}{{background:{lt}}}" for i, (lt, _) in enumerate(SLOTS)]
    + ["@media (prefers-color-scheme:dark){" + "".join(f".s{i}{{stroke:{dk}}}.k{i}{{background:{dk}}}" for i, (_, dk) in enumerate(SLOTS)) + "}"]
) + """
.tsrow{display:flex;flex-wrap:wrap;gap:6px 18px;margin:6px 0 14px}
.tsc{position:relative}.tsc svg{display:block;overflow:visible}
.tsc .t{font-size:12px;fill:var(--ink2);font-weight:600}.tsc .ax{font-size:10.5px;fill:var(--muted)}
.tsc .grid{stroke:var(--rule)}.tsc .base{stroke:var(--rule)}.tsc path{fill:none;stroke-width:1.75;stroke-linejoin:round}
.tsc .xh{stroke:var(--muted);stroke-width:1;visibility:hidden}
.tslegend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12.5px;color:var(--ink2);margin-top:6px}
.tslegend span.key,.tstip span.key{display:inline-block;width:14px;height:2.5px;border-radius:2px;vertical-align:middle;margin-right:6px}
.tstip{position:fixed;pointer-events:none;background:var(--bg);border:1px solid var(--rule);border-radius:6px;padding:6px 8px;
 font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.12);display:none;z-index:9;font-variant-numeric:tabular-nums}
.tstip b{font-weight:600;color:var(--ink)}.tstip div{white-space:nowrap;color:var(--ink2)}
"""

JS = """
(function(){
const tip=document.createElement('div');tip.className='tstip';document.body.appendChild(tip);
function near(a,x){let lo=0,hi=a.length-1;while(hi-lo>1){const m=(lo+hi)>>1;if(a[m]<x)lo=m;else hi=m;}return Math.abs(a[lo]-x)<=Math.abs(a[hi]-x)?lo:hi;}
document.querySelectorAll('.tsc').forEach(function(c){
  const d=JSON.parse(c.querySelector('script').textContent),svg=c.querySelector('svg'),xh=svg.querySelector('.xh');
  function move(ev){
    const r=svg.getBoundingClientRect(),px=(ev.clientX-r.left)*(d.w/r.width);
    if(px<d.l||px>d.w-d.r){leave();return;}
    const t=(px-d.l)/(d.w-d.l-d.r)*d.tmax;
    xh.setAttribute('x1',px);xh.setAttribute('x2',px);xh.style.visibility='visible';
    tip.replaceChildren();const h=document.createElement('div');h.textContent=t.toFixed(1)+' s';tip.appendChild(h);
    d.s.forEach(function(s,i){const row=document.createElement('div');const k=document.createElement('span');
      k.className='key k'+s.slot;row.appendChild(k);const b=document.createElement('b');
      if(t>s.t[s.t.length-1]+d.dt){b.textContent='finished';}else{const j=near(s.t,t);b.textContent=s.v[j].toFixed(d.dp)+' '+d.unit;}
      row.appendChild(b);row.appendChild(document.createTextNode('  '+s.name));tip.appendChild(row);});
    tip.style.display='block';
    const x=ev.clientX+14,y=ev.clientY+12,w=tip.offsetWidth;
    tip.style.left=(x+w>window.innerWidth?ev.clientX-w-14:x)+'px';tip.style.top=y+'px';}
  function leave(){xh.style.visibility='hidden';tip.style.display='none';}
  svg.addEventListener('pointermove',move);svg.addEventListener('pointerleave',leave);
});
})();
"""

W, H, L, R, T, B = 300, 128, 42, 10, 22, 22

METRICS = [
    ("cores", "Busy cores", "cores", 1),
    ("mem", "Memory (PSS)", "GB", 2),
    ("read", "Read rate", "MB/s", 0),
    ("write", "Write rate", "MB/s", 0),
]


def load_ts(path: str) -> dict[str, list[float]] | None:
    try:
        with open(path) as f:
            head = f.readline().rstrip("\n").split("\t")
            rows = [line.rstrip("\n").split("\t") for line in f]
    except OSError:
        return None
    if len(rows) < 2:
        return None
    col = {h: i for i, h in enumerate(head)}
    t = [float(r[col["t"]]) for r in rows]
    rss = [float(r[col["rss_sum"]]) for r in rows]
    pss = [float(r[col["pss_sum"]]) if r[col["pss_sum"]] else None for r in rows]
    # PSS is sampled less often when it is expensive: carry the last value forward, else RSS
    mem, last = [], None
    for p, q in zip(pss, rss):
        last = p if p is not None else last
        mem.append((last if last is not None else q) / 1e9)
    cores = [float(r[col["cpu_pct"]]) / 100 for r in rows]

    def rate(name):
        v = [float(r[col[name]]) for r in rows]
        out = [0.0]
        for i in range(1, len(v)):
            dt = t[i] - t[i - 1]
            out.append(max(0.0, (v[i] - v[i - 1]) / dt / 1e6) if dt > 0 else 0.0)
        return out

    return {"t": t, "cores": cores, "mem": mem, "read": rate("rchar"), "write": rate("wchar")}


def _downsample(t, v, kind, n=300):
    if len(t) <= n:
        return t, v
    step = len(t) / n
    to, vo = [], []
    for k in range(n):
        a, b = int(k * step), max(int((k + 1) * step), int(k * step) + 1)
        seg = v[a:b]
        to.append(t[(a + b - 1) // 2])
        vo.append(max(seg) if kind == "mem" else sum(seg) / len(seg))
    return to, vo


def _nice(x):
    if x <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(x))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * e >= x:
            return m * e
    return 10 * e


def _fmt_tick(v):
    if v >= 10 or v == int(v):
        return f"{v:.0f}"
    return f"{v:.1f}" if v >= 1 else f"{v:.2g}"


def chart(series: list[dict], key: str, title: str, unit: str, dp: int, tmax: float) -> str:
    """series: [{'name', 'slot', 'ts'}] -> one small line chart."""
    data = []
    vmax = 0.0
    for s in series:
        t, v = _downsample(s["ts"]["t"], s["ts"][key], key)
        data.append({"name": s["name"], "slot": s["slot"], "t": [round(x, 2) for x in t], "v": [round(x, 4) for x in v]})
        vmax = max(vmax, max(v) if v else 0)
    ymax = _nice(vmax * 1.05)
    pw, ph = W - L - R, H - T - B

    def X(t):
        return L + pw * t / tmax if tmax else L

    def Y(v):
        return T + ph * (1 - v / ymax)

    parts = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{html.escape(title)} over time">',
             f'<text class="t" x="{L}" y="13">{html.escape(title)} ({html.escape(unit)})</text>']
    for frac in (0.5, 1.0):
        y = Y(ymax * frac)
        parts.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y:.1f}" y2="{y:.1f}" stroke-width="1"/>'
                     f'<text class="ax" x="{L - 5}" y="{y + 3.5:.1f}" text-anchor="end">{_fmt_tick(ymax * frac)}</text>')
    parts.append(f'<line class="base" x1="{L}" x2="{W - R}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" stroke-width="1"/>'
                 f'<text class="ax" x="{L - 5}" y="{Y(0) + 3.5:.1f}" text-anchor="end">0</text>'
                 f'<text class="ax" x="{L}" y="{H - 6}">0 s</text>'
                 f'<text class="ax" x="{W - R}" y="{H - 6}" text-anchor="end">{_fmt_tick(tmax)} s</text>')
    for d in data:
        pts = " ".join(f"{X(t):.1f},{Y(v):.1f}" for t, v in zip(d["t"], d["v"]))
        parts.append(f'<path class="s{d["slot"]}" d="M{pts.replace(" ", " L")}"/>')
    parts.append(f'<line class="xh" x1="0" x2="0" y1="{T}" y2="{Y(0):.1f}"/></svg>')
    dt = max((s["ts"]["t"][-1] - s["ts"]["t"][-2]) for s in series if len(s["ts"]["t"]) > 1) if series else 0.5
    meta = {"w": W, "l": L, "r": R, "tmax": tmax, "unit": unit, "dp": dp, "dt": dt,
            "s": [{"name": d["name"], "slot": d["slot"], "t": d["t"], "v": d["v"]} for d in data]}
    payload = json.dumps(meta, separators=(",", ":")).replace("</", "<\\/")
    return f'<div class="tsc">{"".join(parts)}<script type="application/json">{payload}</script></div>'


def step_charts(variants: list[tuple[str, str]], step: str) -> str:
    """variants: [(name, run_dir)] in slot order -> legend + four charts, or ''."""
    series = []
    for slot, (name, rdir) in enumerate(variants[: len(SLOTS)]):
        ts = load_ts(os.path.join(rdir, "timeseries", f"{step}.tsv"))
        if ts:
            series.append({"name": name, "slot": slot, "ts": ts})
    if not series:
        return ""
    tmax = _nice(max(s["ts"]["t"][-1] for s in series))
    legend = "".join(f'<span><span class="key k{s["slot"]}"></span>{html.escape(s["name"])}</span>' for s in series)
    charts = "".join(chart(series, k, t, u, dp, tmax) for k, t, u, dp in METRICS)
    return (f'<div class="tslegend">{legend if len(series) > 1 else ""}</div>'
            f'<div class="tsrow">{charts}</div>')
