"""Key numbers from DIALS log files (stdlib only).

Selected by the program a step ran (first word of its command), so a step
replaced by another program is not parsed with the wrong rules.  Parsing is
tolerant: whatever cannot be found is left out.
"""

from __future__ import annotations

import os
import re


def _read(path: str) -> str:
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _last(pattern: str, text: str):
    m = re.findall(pattern, text, flags=re.M)
    return m[-1] if m else None


def _num(tok: str):
    try:
        return float(tok.rstrip("*"))
    except ValueError:
        return None


SUMMARY_ROWS = {
    "High resolution limit": "d_min",
    "Low resolution limit": "d_max",
    "Completeness": "completeness",
    "Multiplicity": "multiplicity",
    "I/sigma": "i_over_sigma",
    "Rmerge(I)": "rmerge",
    "Rmeas(I)": "rmeas",
    "Rpim(I)": "rpim",
    "CC half": "cc_half",
    "Anomalous completeness": "anom_completeness",
    "Anomalous multiplicity": "anom_multiplicity",
    "Anomalous correlation": "anom_correlation",
    "Total observations": "n_obs",
    "Total unique": "n_unique",
}


def merging_summary(text: str) -> dict:
    """The last 'Summary of merging statistics' table: overall and outer-shell values."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if "Summary of merging statistics" in line]
    if not starts:
        return {}
    i = starts[-1] + 1
    while i < len(lines) and not lines[i].split():
        i += 1
    if i >= len(lines):
        return {}
    headers = lines[i].split()
    n = len(headers)
    out = {}
    for line in lines[i + 1:]:
        t = line.split()
        if not t:
            break
        vals = [_num(x) for x in t[-n:]]
        label = " ".join(t[:-n])
        if len(t) > n and all(v is not None for v in vals) and label in SUMMARY_ROWS:
            row = dict(zip(headers, vals))
            key = SUMMARY_ROWS[label]
            # with d_min=auto, "Suggested" is the data after the cut ("Low"/"High" are its
            # shells) and "Overall" is everything before it
            out[key] = row.get("Suggested", row.get("Overall"))
            if "Suggested" in row:
                out[key + "_uncut"] = row.get("Overall")
            if "High" in row:
                out[key + "_outer"] = row["High"]
    return out


def parse(program: str, workdir: str) -> dict:
    prog = os.path.basename(program)
    text = _read(os.path.join(workdir, prog + ".log"))
    if not text:
        return {}
    s: dict = {}
    if prog == "dials.find_spots":
        v = _last(r"Saved (\d+) reflections to", text)
        if v:
            s["n_strong"] = int(v)
    elif prog in ("dials.index", "dials.ssx_index"):
        # final "% indexed" table(s): | imageset | # indexed | # unindexed | % indexed |
        idx = text.rfind("% indexed")
        if idx >= 0:
            rows = re.findall(r"^\|\s*\d+\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*[\d.]+\s*\|", text[idx:], re.M)
            if rows:
                n_i = sum(int(a) for a, _ in rows)
                n_u = sum(int(b) for _, b in rows)
                s["n_indexed"] = n_i
                s["pct_indexed"] = round(100.0 * n_i / (n_i + n_u), 2) if n_i + n_u else None
        v = _last(r"^Saving refined experiments to", text)
        cells = re.findall(r"Unit cell: \(?([\d.]+), ([\d.]+), ([\d.]+), ([\d.]+), ([\d.]+), ([\d.]+)", text)
        if cells:
            s["unit_cell"] = [float(x) for x in cells[-1]]
    elif prog == "dials.refine":
        idx = text.rfind("RMSDs by experiment")
        if idx >= 0:
            rws = re.findall(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([-\d.eE]+)\s*\|\s*([-\d.eE]+)\s*\|\s*([-\d.eE]+)\s*\|", text[idx:], re.M)
            tot = sum(int(r[1]) for r in rws)
            if tot:
                s["n_refl_refined"] = tot
                for k, j in (("rmsd_x_px", 2), ("rmsd_y_px", 3), ("rmsd_z_img", 4)):
                    s[k] = round(sum(int(r[1]) * float(r[j]) for r in rws) / tot, 5)
    elif prog == "dials.integrate":
        v = _last(r"Saving (\d+) reflections to", text)
        if v:
            s["n_integrated"] = int(v)
    elif prog in ("dials.symmetry", "dials.cosym"):
        v = _last(r"^Best solution: (.+)$", text)
        if v:
            s["laue_group"] = v.strip()
        v = _last(r"^Laue group probability: ([\d.]+)", text)
        if v:
            s["laue_probability"] = float(v)
    elif prog in ("dials.scale", "dials.merge"):
        s.update(merging_summary(text))
        v = _last(r"^Applying auto resolution cut at ([\d.]+)", text)
        if v:
            s["auto_d_min"] = float(v)
        m = re.findall(r"Parameters: a = ([-\d.eE]+), b = ([-\d.eE]+)", text)
        if m:
            s["error_model"] = [float(m[-1][0]), float(m[-1][1])]
    return s


# which statistics are "quality" numbers worth flagging when they move
KEY_STATS = ["n_strong", "pct_indexed", "rmsd_x_px", "rmsd_y_px", "rmsd_z_img", "n_integrated",
             "laue_group", "cc_half", "cc_half_outer", "completeness", "i_over_sigma", "rpim", "n_unique", "d_min"]
