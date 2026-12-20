"""Branch diagram: one horizontal stick per dataset baseline, tests as spurs below.

    import      find_spots   index ...
    20 s 100 MB 300 s 2.4 GB
    *-----------*------------*------------*
                \\___________*____________*
                 mxi  20 s ×15  1.1 GB −54%   (continuing steps follow on the same branch)

Hover any segment for the full numbers (SVG <title> tooltips).
"""

from __future__ import annotations

import html
import math
import os

from .report import fmt_bytes, fmt_s, gather

# tokens (light / dark) — status colours carry a text label as well, never colour alone
CSS = """
.bg{fill:#fcfcfb}.ink{fill:#0b0b0b}.ink2{fill:#52514e}.muted{fill:#898781}
.base{stroke:#898781}.lane{stroke:#52514e}.node{fill:#fcfcfb;stroke:#52514e}
.good{fill:#006300}.bad{fill:#d03b3b}.flat{fill:#52514e}
.v-identical,.v-equivalent{fill:#0ca30c}.v-minor{fill:#fab219}.v-different,.v-missing{fill:#d03b3b}.v-error{fill:#ec835a}.v-none{fill:#c3c2b7}
.rule{stroke:#e1e0d9}
text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
.hit{fill:transparent}.seg:hover .hit{fill:rgba(11,11,11,0.04)}
@media (prefers-color-scheme:dark){
.bg{fill:#1a1a19}.ink{fill:#f0efec}.ink2{fill:#c3c2b7}.base{stroke:#898781}.lane{stroke:#c3c2b7}
.node{fill:#1a1a19;stroke:#c3c2b7}.good{fill:#0ca30c}.flat{fill:#c3c2b7}.rule{stroke:#2c2c2a}
.seg:hover .hit{fill:rgba(255,255,255,0.05)}}
"""

VERDICT_WORD = {"identical": "identical", "equivalent": "≈ rounding", "minor": "minor diff",
                "different": "DIFFERENT", "missing": "missing", "error": "compare error"}

LEFT, RIGHT, LANE_H, BASE_TOP = 16, 24, 84, 58


def _cls_delta(new, old, tol=0.03):
    if not new or not old:
        return "flat"
    r = (new - old) / old
    return "good" if r < -tol else "bad" if r > tol else "flat"


def _speed_text(new, old):
    """Speedup in brackets, e.g. "(x2.3)"; >1 = faster than the baseline."""
    if not new or not old:
        return ""
    sp = old / new
    return f"(x{sp:.0f})" if sp >= 10 else f"(x{sp:.2g})" if sp < 1 else f"(x{sp:.1f})"


def _pct(new, old):
    if not new or not old:
        return ""
    r = 100 * (new - old) / old
    return "±0%" if abs(r) < 0.5 else f"{r:+.0f}%".replace("-", "−")


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


def _widths(g, scale: str, metric: str, total: float = 1100.0, min_w: float = 112.0) -> list[float]:
    n = len(g["steps"])
    if scale == "uniform" or not g["base"]:
        return [max(min_w, total / n)] * n
    key = "wall_s" if metric == "wall" else "cpu_s"
    vals = [max((g["base"].get(s) or {}).get(key) or 0.0, 0.01) for s in g["steps"]]
    if scale == "sqrt":
        vals = [math.sqrt(v) for v in vals]
    free = total - min_w * n
    tot = sum(vals)
    return [min_w + max(free, 0) * v / tot for v in vals]


def _panel(g, y0: float, scale: str, metric: str) -> tuple[list[str], float, float]:
    key = "wall_s" if metric == "wall" else "cpu_s"
    unit = "s" if metric == "wall" else "CPU s"
    widths = _widths(g, scale, metric)
    xs: list[float] = [float(LEFT)]
    for w in widths:
        xs.append(xs[-1] + w)
    out = []
    base_tot = sum((g["base"].get(s) or {}).get(key) or 0 for s in g["steps"])
    base_mem = max(((g["base"].get(s) or {}).get("mem") or 0) for s in g["steps"]) if g["base"] else 0
    title = (f"{g['dataset']}  ·  {g['host']}  ·  {g['build']} ({g['dials_version'] or '?'})  ·  nproc {g['nproc']}"
             f"  ·  baseline {fmt_s(base_tot)} {unit}, peak {fmt_bytes(base_mem)}"
             + (f"  ·  median of {len(g['baseline_runs'])} runs" if len(g["baseline_runs"]) > 1 else ""))
    out.append(f'<text class="ink" x="{LEFT}" y="{y0 + 18}" font-size="14" font-weight="600">{_esc(title)}</text>')
    yb = y0 + BASE_TOP
    # baseline stick
    out.append(f'<line class="base" x1="{xs[0]}" y1="{yb}" x2="{xs[-1]}" y2="{yb}" stroke-width="2" stroke-linecap="round"/>')
    for i, s in enumerate(g["steps"]):
        b = g["base"].get(s) or {}
        cx = (xs[i] + xs[i + 1]) / 2
        tip = (f"{g['dataset']} baseline {s}\nwall {fmt_s(b.get('wall_s'))} s, CPU {fmt_s(b.get('cpu_s'))} s "
               f"(user {fmt_s(b.get('user_s'))}, sys {fmt_s(b.get('sys_s'))})\npeak mem (PSS) {fmt_bytes(b.get('mem'))}, "
               f"largest process {fmt_bytes(b.get('max_rss_single_bytes'))}\nread {fmt_bytes(b.get('io_rchar'))}, "
               f"written {fmt_bytes(b.get('io_wchar'))}\nruns: {b.get('n', 0)}  walls: "
               + ", ".join(fmt_s(w) for w in b.get("walls", [])))
        out.append(f'<g class="seg"><title>{_esc(tip)}</title>'
                   f'<rect class="hit" x="{xs[i]}" y="{yb - 38}" width="{widths[i]}" height="46"/>'
                   f'<text class="ink2" x="{cx}" y="{yb - 24}" font-size="12" text-anchor="middle">{_esc(s)}</text>'
                   f'<text class="muted" x="{cx}" y="{yb - 9}" font-size="11" text-anchor="middle">'
                   f'{fmt_s(b.get(key))}{" CPU s" if metric == "cpu" else "s"}  {fmt_bytes(b.get("mem"))}</text></g>')
    for x in xs:
        out.append(f'<circle class="node" cx="{x}" cy="{yb}" r="4" stroke-width="2"/>')

    # test lanes
    max_x = xs[-1]
    # later branch points nearest the baseline, so every spur passes left of the lanes above it
    lanes = sorted(g["tests"], key=lambda t: (-min([g["steps"].index(s) for s in t["steps"] if s in g["steps"]] or [-1]), t["name"]))
    for li, t in enumerate(lanes):
        yl = yb + LANE_H * (li + 1)
        idx = [g["steps"].index(s) for s in g["steps"] if s in t["steps"]]
        if not idx:
            continue
        i0, i1 = min(idx), max(idx)
        xa, xe = xs[i0], xs[i1 + 1]
        bend = min(26.0, widths[i0] * 0.3)
        out.append(f'<path class="lane" d="M{xa},{yb} C{xa + bend * 0.2},{yl} {xa + bend * 0.5},{yl} {xa + bend},{yl} L{xe},{yl}" '
                   f'fill="none" stroke-width="2" stroke-linecap="round"/>')
        tot_b = tot_t = 0.0
        for i in range(i0, i1 + 1):
            s = g["steps"][i]
            m = t["steps"].get(s)
            b = g["base"].get(s) or {}
            if not m:
                continue
            tot_b += b.get(key) or 0
            tot_t += m.get(key) or 0
            c = t["compare"].get(s, {})
            v = c.get("verdict") or "none"
            left = xs[i] + (bend if i == i0 else 0)
            cx = (left + xs[i + 1]) / 2
            name = os.path.basename(m["program"] or s) if m["replaced"] else s
            tcls = _cls_delta(m.get(key), b.get(key))
            mcls = _cls_delta(m.get("mem"), b.get("mem"))
            tip = (f"{t['name']}: {s}{' (replaced)' if m['replaced'] else ' (rerun on test outputs)'}\n"
                   f"program {m['program']}  build {t['build']} ({t['dials_version']})\n"
                   f"wall {fmt_s(m.get('wall_s'))} s vs {fmt_s(b.get('wall_s'))} s {_speed_text(m.get('wall_s'), b.get('wall_s'))}\n"
                   f"CPU {fmt_s(m.get('cpu_s'))} s vs {fmt_s(b.get('cpu_s'))} s\n"
                   f"peak mem {fmt_bytes(m.get('mem'))} vs {fmt_bytes(b.get('mem'))} ({_pct(m.get('mem'), b.get('mem'))})\n"
                   f"read {fmt_bytes(m.get('io_rchar'))} vs {fmt_bytes(b.get('io_rchar'))}, "
                   f"written {fmt_bytes(m.get('io_wchar'))} vs {fmt_bytes(b.get('io_wchar'))}\n"
                   f"accuracy: {v}{': ' + c['summary'] if c.get('summary') else ''}\nruns: {m['n']}"
                   + ("\nFAILED" if m["failed"] else ""))
            weight = ' font-weight="600"' if m["replaced"] else ""
            style = "" if m["replaced"] else ' font-style="italic"'
            out.append(
                f'<g class="seg"><title>{_esc(tip)}</title>'
                f'<rect class="hit" x="{left}" y="{yl - 52}" width="{xs[i + 1] - left}" height="76"/>'
                f'<text class="{tcls}" x="{cx}" y="{yl - 24}" font-size="11.5" text-anchor="middle">'
                f'{fmt_s(m.get(key))}s {_speed_text(m.get(key), b.get(key))}</text>'
                f'<text class="{mcls}" x="{cx}" y="{yl - 10}" font-size="11" text-anchor="middle">'
                f'{fmt_bytes(m.get("mem"))}  {_pct(m.get("mem"), b.get("mem"))}</text>'
                f'<text class="ink" x="{cx}" y="{yl - 39}" font-size="11.5" text-anchor="middle"{weight}{style}>'
                f'{_esc(name)}{" ✗ failed" if m["failed"] else ""}</text>'
                f'<circle class="v-{v}" cx="{left + 8 if i != i0 else left + 2}" cy="{yl + 14}" r="4"/>'
                f'<text class="muted" x="{(left + 16) if i != i0 else left + 10}" y="{yl + 18}" font-size="10.5">{_esc(VERDICT_WORD.get(v, "not compared"))}</text>'
                f"</g>")
            out.append(f'<circle class="node" cx="{xs[i + 1]}" cy="{yl}" r="4" stroke-width="2"/>')
        # test name at the end of its branch
        lab = t["name"] + (f" [{t['build']}]" if t["build"] != g["build"] else "")
        tcls = _cls_delta(tot_t, tot_b)
        out.append(f'<text class="ink" x="{xe + 12}" y="{yl + 4}" font-size="12.5" font-weight="600">{_esc(lab)}</text>')
        sub = (f"{fmt_s(tot_t)}s {_speed_text(tot_t, tot_b)} over {i1 - i0 + 1} steps" if i1 > i0 else "")
        if sub:
            out.append(f'<text class="{tcls}" x="{xe + 12}" y="{yl + 19}" font-size="11">{_esc(sub)}</text>')
        max_x = max(max_x, xe + 12 + 7.2 * max(len(lab), len(sub)))
    height = BASE_TOP + LANE_H * len(g["tests"]) + 40
    return out, height, max_x + RIGHT


def render_svg(cfg, args) -> str:
    groups = gather(cfg, args)
    if not groups:
        raise SystemExit("nothing to draw: no matching test runs (run `bench test ...`, or name datasets to draw baselines)")
    return render_groups(groups, args.scale, args.metric)


def render_groups(groups, scale: str = "uniform", metric: str = "wall", title: bool = True) -> str:
    """The branch diagram for these report groups (one panel each), as a standalone SVG element."""
    body, y, width = [], 8.0, 600.0
    for gi, g in enumerate(groups):
        if gi:
            body.append(f'<line class="rule" x1="{LEFT}" y1="{y - 6}" x2="{width - 16}" y2="{y - 6}" stroke-width="1"/>')
        parts, h, w = _panel(g, y, scale, metric)
        if not title:  # the panel's first element is its title line
            parts = parts[1:]
        body += parts
        y += h + 12
        width = max(width, w)
    # legend
    lx, ly = LEFT, y + 6
    leg = [f'<text class="muted" x="{lx}" y="{ly}" font-size="11">Accuracy of each step\'s output vs the baseline:</text>']
    x = lx + 268
    for v in ("identical", "equivalent", "minor", "different", "error"):
        leg.append(f'<circle class="v-{v}" cx="{x}" cy="{ly - 4}" r="4"/>'
                   f'<text class="muted" x="{x + 8}" y="{ly}" font-size="11">{_esc(VERDICT_WORD[v])}</text>')
        x += 96
    leg.append(f'<text class="muted" x="{lx}" y="{ly + 16}" font-size="11">'
               f'Bold = replaced step; italic = baseline step rerun on the test\'s outputs. (xN) = speedup vs baseline; '
               f'green = faster / less memory, red = slower / more (±3% grey). Memory = peak PSS of the step\'s process tree. '
               f'Hover for details.</text>')
    height = ly + 28
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="hdrbench branch diagram">'
            f"<style>{CSS}</style><rect class=\"bg\" width=\"100%\" height=\"100%\"/>"
            + "".join(body) + "".join(leg) + "</svg>\n")
