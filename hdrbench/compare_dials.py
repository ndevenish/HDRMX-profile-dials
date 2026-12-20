"""Compare DIALS output files between a baseline and a test working directory.

    dials.python compare_dials.py BASE_DIR TEST_DIR OUT_JSON FILE [FILE ...]

Every file gets a verdict, from best to worst:
    identical    same rows/values bit for bit (experiment identifiers ignored)
    equivalent   same rows; every float agrees to RTOL relative (or ATOL absolute);
                 integer columns equal; intensities within 1e-3 sigma
    minor        >= 99.5% of rows match one to one, intensities within 0.05 sigma
                 at the median, models within small tolerances
    different    anything larger
    missing      file absent in one of the runs
    error        the comparison itself failed (message in "error")
and a one-line human summary plus the numbers behind it.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import traceback

import numpy as np

RTOL = 1e-6
ATOL = 1e-9
SKIP_COLUMNS = {"shoebox"}
RANK = {"identical": 0, "equivalent": 1, "minor": 2, "different": 3, "missing": 4, "error": 5}


def worst(vs):
    return max(vs, key=lambda v: RANK[v]) if vs else "identical"


# ---------------------------------------------------------------------- reflections
def _to_np(col, n):
    """flex column -> float/int numpy array of shape (n, k), or None if unsupported."""
    tn = type(col).__name__
    if tn in ("shoebox", "std_string", "string"):
        return None
    for conv in (
        lambda c: c.as_numpy_array(),
        lambda c: c.as_vec3_double().as_numpy_array(),
        lambda c: c.as_double().as_numpy_array(),
    ):
        try:
            a = np.asarray(conv(col))
        except Exception:
            continue
        if a.size == 0 and n == 0:
            return a.reshape(0, 1)
        if a.shape[0] != n:
            if a.size % n == 0 and n:
                a = a.reshape(n, -1)
            else:
                continue
        return a.reshape(n, -1)
    try:
        a = np.array([tuple(x) if hasattr(x, "__len__") else x for x in col])
        return a.reshape(n, -1)
    except Exception:
        return None


def _coords(t, n):
    """Coordinate column used to match rows: observed centroids when nearly all rows
    have one, else predicted positions."""
    for name in ("xyzobs.px.value", "xyzcal.px"):
        if name in t:
            a = _to_np(t[name], n)
            if a is not None and (np.count_nonzero(np.any(a != 0, axis=1)) >= 0.99 * n or name == "xyzcal.px"):
                return name, a.astype(float)
    return None, None


def _group_key(t, n):
    parts = []
    for name in ("imageset_id", "panel"):
        if name in t:
            parts.append(_to_np(t[name], n)[:, 0].astype(np.int64))
    if not parts:
        return np.zeros(n, dtype=np.int64)
    k = parts[0]
    for p in parts[1:]:
        k = k * 100003 + p
    return k


def _match(ta, tb, na, nb):
    """-> (ia, ib, method): indices of matched rows in a and b."""
    ca_name, ca = _coords(ta, na)
    cb_name, cb = _coords(tb, nb)
    if na == nb:
        same = ca_name is not None and ca_name == cb_name and np.array_equal(ca, cb)
        if same and "miller_index" in ta and "miller_index" in tb:
            same = np.array_equal(_to_np(ta["miller_index"], na), _to_np(tb["miller_index"], nb))
        if same or ca_name is None:
            idx = np.arange(na)
            return idx, idx, "positional"
    if ca_name is None or cb_name is None or ca_name != cb_name:
        return np.array([], int), np.array([], int), "unmatched (no common coordinate column)"
    from scipy.spatial import cKDTree

    ga, gb = _group_key(ta, na), _group_key(tb, nb)
    ia_all, ib_all = [], []
    for g in np.intersect1d(np.unique(ga), np.unique(gb)):
        sa, sb = np.nonzero(ga == g)[0], np.nonzero(gb == g)[0]
        A, B = ca[sa], cb[sb]
        da, ja = cKDTree(B).query(A, k=1)
        db, jb = cKDTree(A).query(B, k=1)
        mutual = jb[ja] == np.arange(len(sa))
        ok = mutual & (da <= 1.0)
        ia_all.append(sa[ok])
        ib_all.append(sb[ja[ok]])
    if not ia_all:
        return np.array([], int), np.array([], int), f"nearest {ca_name}"
    ia, ib = np.concatenate(ia_all), np.concatenate(ib_all)
    method = f"nearest {ca_name} (mutual, <= 1 px/image)"
    # Second pass on the predicted positions for rows still unmatched: a reflection combined from
    # split partials has a mean observed centroid that can sit pixels from its single-piece twin.
    if ca_name != "xyzcal.px" and "xyzcal.px" in ta and "xyzcal.px" in tb:
        ra, rb = np.setdiff1d(np.arange(na), ia), np.setdiff1d(np.arange(nb), ib)
        if len(ra) and len(rb):
            pa, pb = _to_np(ta["xyzcal.px"], na).astype(float), _to_np(tb["xyzcal.px"], nb).astype(float)
            n0 = len(ia)
            for g in np.intersect1d(np.unique(ga[ra]), np.unique(gb[rb])):
                sa, sb = ra[ga[ra] == g], rb[gb[rb] == g]
                da, ja = cKDTree(pb[sb]).query(pa[sa], k=1)
                _, jb = cKDTree(pa[sa]).query(pb[sb], k=1)
                ok = (jb[ja] == np.arange(len(sa))) & (da <= 1.0)
                ia, ib = np.concatenate([ia, sa[ok]]), np.concatenate([ib, sb[ja[ok]]])
            if len(ia) > n0:
                method += f", then {len(ia) - n0:,} more by nearest xyzcal.px"
    return ia, ib, method


def _flag_names():
    try:
        from dials.array_family import flex

        return {int(v): str(k) for k, v in flex.reflection_table.flags.names.items()}
    except Exception:
        return {}


def _combine_partials(t):
    """Merge rows that share (id, partial_id) into one row per reflection -> (table, rows removed).

    dials.integrate with nproc > 1 splits a shoebox crossing a job-block boundary into one row per
    piece, all with the same partial_id; a program that integrates each shoebox whole writes one row.
    The pieces are combined as dials.util.filter_reflections.sum_partial_reflections does (DIALS'
    export and merge): summation intensities and variances add; profile-fitted ones are averaged
    with weight I^2/var, scaled ones with weight 1/var; partialities add. The kept row is the piece
    with the largest partiality (its flags and other columns stand for the reflection), with the
    bounding box widened to cover every piece and the observed centroid the summed-intensity-weighted
    mean of the pieces'. Rows that are alone in their group are not touched."""
    from dials.array_family import flex

    n = len(t)
    if "partial_id" not in t or n == 0:
        return t, 0
    pid = np.asarray(t["partial_id"].as_numpy_array()).astype(np.int64)
    eid = np.asarray(t["id"].as_numpy_array()).astype(np.int64) if "id" in t else np.zeros(n, np.int64)
    _, gid, counts = np.unique(np.stack([eid, pid], axis=1), axis=0, return_inverse=True, return_counts=True)
    gid = gid.ravel()
    if counts.max() < 2:
        return t, 0
    ng = len(counts)
    part = np.asarray(t["partiality"].as_numpy_array(), float) if "partiality" in t else np.ones(n)
    order = np.lexsort((-part, gid))                      # by group, largest partiality first
    first = np.r_[True, gid[order][1:] != gid[order][:-1]]
    rep = np.empty(ng, np.int64)
    rep[gid[order][first]] = order[first]                 # representative row of each group
    multi = np.nonzero(counts > 1)[0]
    rows = rep[multi]
    sel = flex.size_t(rows.astype(np.uint64))

    def gsum(w):
        return np.bincount(gid, weights=w, minlength=ng)[multi]

    def put(name, values):
        t[name].set_selected(sel, flex.double(np.ascontiguousarray(values, float)))

    if "partiality" in t:
        put("partiality", gsum(part))
    sum_w = None
    for kind in ("sum", "prf", "scale"):
        vn, varn = f"intensity.{kind}.value", f"intensity.{kind}.variance"
        if vn not in t or varn not in t:
            continue
        v = np.asarray(t[vn].as_numpy_array(), float)
        var = np.asarray(t[varn].as_numpy_array(), float)
        if kind == "sum":
            put(vn, gsum(v))
            put(varn, gsum(var))
            sum_w = np.clip(v, 0, None)
            continue
        ok = var > 0
        w = np.zeros(n)
        if kind == "prf":
            w[ok] = v[ok] ** 2 / var[ok]
            tw = gsum(w)
            has = tw > 0
            value = np.where(has, gsum(w * v) / np.where(has, tw, 1), 0.0)
            variance = np.where(has, gsum(w * var) / np.where(has, tw, 1), gsum(var))
        else:
            w[ok] = 1.0 / var[ok]
            tw = gsum(w)
            has = tw > 0
            value = np.where(has, gsum(w * v) / np.where(has, tw, 1), v[rows])
            variance = np.where(has, 1.0 / np.where(has, tw, 1), var[rows])
        put(vn, value)
        put(varn, variance)
    if "xyzobs.px.value" in t:
        xyz = np.asarray(t["xyzobs.px.value"].as_numpy_array(), float).reshape(n, 3)
        w = sum_w if sum_w is not None else np.ones(n)
        tw = gsum(w)
        cnt = gsum(np.ones(n))
        mean = np.stack([np.where(tw > 0, gsum(w * xyz[:, k]) / np.where(tw > 0, tw, 1), gsum(xyz[:, k]) / cnt)
                         for k in range(3)], axis=1)
        t["xyzobs.px.value"].set_selected(sel, flex.vec3_double([tuple(r) for r in mean]))
    for name in [k for k in t.keys() if k.startswith("num_pixels.")]:
        # the pieces split the shoebox by image, so their pixel counts add
        c = np.asarray(t[name].as_numpy_array(), float)
        t[name].set_selected(sel, flex.int(np.rint(gsum(c)).astype(np.int32)))
    if "bbox" in t:
        bb = np.array([tuple(b) for b in t["bbox"]], np.int64).reshape(n, 6)
        out = bb[rows].copy()
        for k, f in ((0, np.minimum), (2, np.minimum), (4, np.minimum), (1, np.maximum), (3, np.maximum), (5, np.maximum)):
            acc = np.full(ng, bb[:, k].max() if f is np.minimum else bb[:, k].min(), np.int64)
            f.at(acc, gid, bb[:, k])
            out[:, k] = acc[multi]
        t["bbox"].set_selected(sel, flex.int6([tuple(int(x) for x in r) for r in out]))
    keep = np.sort(rep)
    return t.select(flex.size_t(keep.astype(np.uint64))), n - ng


def compare_refl(pa, pb):
    from dials.array_family import flex

    ta = flex.reflection_table.from_file(pa)
    tb = flex.reflection_table.from_file(pb)
    raw_a, raw_b = len(ta), len(tb)
    ta, comb_a = _combine_partials(ta)
    tb, comb_b = _combine_partials(tb)
    na, nb = len(ta), len(tb)
    cols_a, cols_b = set(ta.keys()), set(tb.keys())
    res = {"rows_base": na, "rows_test": nb, "rows_base_raw": raw_a, "rows_test_raw": raw_b,
           "partial_pieces_combined_base": comb_a, "partial_pieces_combined_test": comb_b,
           "columns_only_base": sorted(cols_a - cols_b), "columns_only_test": sorted(cols_b - cols_a)}
    ia, ib, method = _match(ta, tb, na, nb)
    nm = len(ia)
    res.update(match_method=method, matched=nm, unmatched_base=na - nm, unmatched_test=nb - nm)
    positional = method == "positional"

    if "miller_index" in cols_a & cols_b and nm:
        ha = _to_np(ta["miller_index"], na)[ia]
        hb = _to_np(tb["miller_index"], nb)[ib]
        res["miller_index_mismatch"] = int(np.count_nonzero(np.any(ha != hb, axis=1)))

    columns = {}
    max_rel_all, int_diff_rows = 0.0, 0
    for name in sorted(cols_a & cols_b):
        if name in SKIP_COLUMNS:
            continue
        a = _to_np(ta[name], na)
        b = _to_np(tb[name], nb)
        if a is None or b is None:
            columns[name] = {"compared": False}
            continue
        a, b = a[ia], b[ib]
        info = {"compared": True}
        if np.issubdtype(a.dtype, np.floating) or np.issubdtype(b.dtype, np.floating):
            a = a.astype(float)
            b = b.astype(float)
            both_nan = np.isnan(a) & np.isnan(b)
            d = np.where(both_nan, 0.0, np.abs(a - b))
            d = np.nan_to_num(d, nan=np.inf)
            scale = np.maximum(np.abs(a), np.abs(b))
            rel = np.where(d <= ATOL, 0.0, d / np.where(scale > 0, scale, 1.0))
            row_diff = np.any(d != 0, axis=1)
            info.update(rows_differ=int(np.count_nonzero(row_diff)),
                        max_abs=float(d.max()) if d.size else 0.0,
                        max_rel=float(rel.max()) if rel.size else 0.0,
                        rms=float(np.sqrt(np.mean(d[np.isfinite(d)] ** 2))) if d.size else 0.0)
            if name not in ("intensity.sum.variance", "intensity.prf.variance", "intensity.scale.variance"):
                max_rel_all = max(max_rel_all, info["max_rel"])
        else:
            row_diff = np.any(a != b, axis=1)
            info["rows_differ"] = int(np.count_nonzero(row_diff))
            if name == "flags" and info["rows_differ"]:
                x = (a[:, 0].astype(np.int64) ^ b[:, 0].astype(np.int64))
                names = _flag_names()
                bits = {}
                for bit in range(48):
                    c = int(np.count_nonzero(x & (1 << bit)))
                    if c:
                        bits[names.get(1 << bit, f"bit{bit}")] = c
                info["flag_bits_differ"] = bits
            elif name not in ("id",):
                int_diff_rows = max(int_diff_rows, info["rows_differ"])
        columns[name] = info
    res["columns"] = columns
    res["max_rel_float"] = max_rel_all
    res["max_int_rows_differ"] = int_diff_rows

    # intensities in units of the baseline sigma
    sig = {}
    for p in ("intensity.sum", "intensity.prf", "intensity.scale"):
        v, var = p + ".value", p + ".variance"
        if {v, var} <= cols_a & cols_b and nm:
            a = _to_np(ta[v], na)[ia, 0]
            b = _to_np(tb[v], nb)[ib, 0]
            s = np.sqrt(np.clip(_to_np(ta[var], na)[ia, 0], 0, None))
            ok = (s > 0) & np.isfinite(a) & np.isfinite(b)
            if ok.any():
                dz = np.abs(a[ok] - b[ok]) / s[ok]
                sig[p] = {"n": int(ok.sum()), "median": float(np.median(dz)),
                          "p99": float(np.percentile(dz, 99)), "max": float(dz.max())}
    res["intensity_sigma"] = sig
    max_sig = max((x["max"] for x in sig.values()), default=0.0)
    med_sig = max((x["median"] for x in sig.values()), default=0.0)

    all_matched = nm == na == nb
    any_diff = any(c.get("rows_differ") for c in columns.values()) or res["columns_only_base"] or res["columns_only_test"]
    flags_diff = columns.get("flags", {}).get("rows_differ", 0)
    if all_matched and positional and not any_diff:
        v = "identical"
    elif all_matched and max_rel_all <= RTOL and int_diff_rows == 0 and flags_diff == 0 and max_sig <= 1e-3 \
            and not res.get("miller_index_mismatch"):
        v = "equivalent"
    elif min(na, nb) and nm >= 0.995 * max(na, nb) and med_sig <= 0.05:
        v = "minor"
    else:
        v = "different"
    res["verdict"] = v

    parts = []
    for side, c in (("base", comb_a), ("test", comb_b)):
        if c:
            parts.append(f"{c:,} split partial rows combined in {side}")
    if na != nb:
        parts.append(f"rows {na:,}->{nb:,} ({nb - na:+,})")
    else:
        parts.append(f"{na:,} rows")
    if nm != max(na, nb):
        parts.append(f"{100.0 * nm / max(na, nb, 1):.2f}% matched")
    if res.get("miller_index_mismatch"):
        parts.append(f"{res['miller_index_mismatch']:,} hkl differ")
    if v != "identical":
        if max_rel_all:
            worst_col = max(((k, c.get("max_rel", 0)) for k, c in columns.items()), key=lambda x: x[1])
            parts.append(f"max rel diff {max_rel_all:.1e} ({worst_col[0]})")
        if sig:
            k = max(sig, key=lambda k: sig[k]["max"])
            parts.append(f"dI {sig[k]['median']:.2g} sigma median, {sig[k]['max']:.2g} max ({k.split('.')[1]})")
        if flags_diff:
            fb = columns["flags"].get("flag_bits_differ", {})
            top = sorted(fb.items(), key=lambda x: -x[1])[:3]
            parts.append("flags differ on %d rows (%s)" % (flags_diff, ", ".join(f"{k} {c}" for k, c in top)))
        if res["columns_only_base"] or res["columns_only_test"]:
            parts.append("columns -%s +%s" % (res["columns_only_base"], res["columns_only_test"]))
    res["summary"] = "; ".join(parts)
    return res


# ---------------------------------------------------------------------- experiments
def _walk(a, b, path, out, ids=None, ignore=("identifier", "__id__", "history")):
    """Compare two JSON trees. ids maps the test's experiment identifiers to the baseline's, so dicts keyed by
    identifier (e.g. scan valid_image_ranges) pair up; such keys show as {id} in paths."""
    ids = ids or {}
    if isinstance(a, dict) and isinstance(b, dict):
        bk = {ids.get(k, k): k for k in b}
        base_ids = set(ids.values())
        for k in set(a) | set(bk):
            if k in ignore:
                continue
            p = f"{path}/{'{id}' if k in base_ids else k}"
            if k not in a:
                out["structure"].append(("test", p))
            elif k not in bk:
                out["structure"].append(("base", p))
            else:
                _walk(a[k], b[bk[k]], p, out, ids)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out["structure"].append(("len", f"{path} ({len(a)} vs {len(b)})"))
        for i, (x, y) in enumerate(zip(a, b)):
            _walk(x, y, f"{path}[{i}]", out, ids)
    elif isinstance(a, bool) or isinstance(b, bool) or not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        if a != b:
            out["other"].append(path)
    else:
        out["n"] += 1
        if a != b:
            d = abs(a - b)
            rel = d / max(abs(a), abs(b))
            out["n_diff"] += 1
            if rel > out["max_rel"]:
                out["max_rel"], out["max_rel_path"] = rel, path


def _strip_index(path):
    import re

    return re.sub(r"\[\d+\]", "[]", path)


def compare_expt(pa, pb):
    from dxtbx.model.experiment_list import ExperimentListFactory
    from scitbx import matrix

    with open(pa) as f:
        ja = json.load(f)
    with open(pb) as f:
        jb = json.load(f)
    tree = {"n": 0, "n_diff": 0, "max_rel": 0.0, "max_rel_path": None, "structure": [], "other": []}
    ids_a = [e.get("identifier") for e in ja.get("experiment", [])]
    ids_b = [e.get("identifier") for e in jb.get("experiment", [])]
    ids = {y: x for x, y in zip(ids_a, ids_b) if x and y}
    _walk(ja, jb, "", tree, ids)
    tree["other"] = sorted({_strip_index(p) for p in tree["other"]})[:20]
    st = list(dict.fromkeys((side, _strip_index(p)) for side, p in tree["structure"]))
    tree["structure"] = [p for side, p in st if side == "len"][:20]
    only_base = [p for side, p in st if side == "base"][:20]
    only_test = [p for side, p in st if side == "test"][:20]
    if tree["max_rel_path"]:
        tree["max_rel_path"] = _strip_index(tree["max_rel_path"])
    res = {"numbers_compared": tree["n"], "numbers_differ": tree["n_diff"], "max_rel": tree["max_rel"],
           "max_rel_where": tree["max_rel_path"], "structure_differs": tree["structure"], "other_differs": tree["other"],
           "only_in_base": only_base, "only_in_test": only_test,
           "identifiers_differ": sum(x != ids_b[i] for i, x in enumerate(ids_a) if i < len(ids_b))}

    ea = ExperimentListFactory.from_json_file(pa, check_format=False)
    eb = ExperimentListFactory.from_json_file(pb, check_format=False)
    res["experiments_base"], res["experiments_test"] = len(ea), len(eb)
    xt = []
    for a, b in zip(ea, eb):
        if a.crystal is None or b.crystal is None:
            continue
        ca, cb = a.crystal.get_unit_cell().parameters(), b.crystal.get_unit_cell().parameters()
        Ua, Ub = matrix.sqr(a.crystal.get_U()), matrix.sqr(b.crystal.get_U())
        R = Ua.transpose() * Ub
        cosang = max(-1.0, min(1.0, (R.trace() - 1) / 2))
        xt.append({
            "space_group_base": a.crystal.get_space_group().type().lookup_symbol(),
            "space_group_test": b.crystal.get_space_group().type().lookup_symbol(),
            "cell_base": list(ca), "cell_test": list(cb),
            "max_cell_length_diff_A": max(abs(x - y) for x, y in zip(ca[:3], cb[:3])),
            "max_cell_angle_diff_deg": max(abs(x - y) for x, y in zip(ca[3:], cb[3:])),
            "misorientation_deg": math.degrees(math.acos(cosang)),
        })
    res["crystals"] = xt
    sg_change = any(c["space_group_base"] != c["space_group_test"] for c in xt)
    dl = max((c["max_cell_length_diff_A"] for c in xt), default=0.0)
    da = max((c["max_cell_angle_diff_deg"] for c in xt), default=0.0)
    mis = max((c["misorientation_deg"] for c in xt), default=0.0)

    # graded on the models that matter downstream: experiment count, space group, cell and orientation.
    # Fields present on one side only are listed, not graded (e.g. a writer that leaves one out).
    shape = tree["structure"] or only_base or only_test
    if len(ea) != len(eb) or sg_change:
        v = "different"
    elif tree["n_diff"] == 0 and not tree["other"] and not shape:
        v = "identical"
    elif tree["max_rel"] <= RTOL and not tree["other"] and not shape:
        v = "equivalent"
    elif dl <= 0.01 and da <= 0.01 and mis <= 0.01:
        v = "minor"
    else:
        v = "different"
    res["verdict"] = v
    parts = [f"{len(ea)} expt" if len(ea) == len(eb) else f"experiments {len(ea)}->{len(eb)}"]
    if sg_change:
        parts.append("space group %s->%s" % (xt[0]["space_group_base"], xt[0]["space_group_test"]))
    if v != "identical":
        if xt:
            parts.append(f"cell max d {dl:.2g} A / {da:.2g} deg, misorientation {mis:.2g} deg")
        if tree["n_diff"]:
            parts.append(f"{tree['n_diff']:,}/{tree['n']:,} model numbers differ, largest relative {tree['max_rel']:.1e} "
                         f"({tree['max_rel_path']})")
        if tree["other"]:
            parts.append("non-numeric differ: " + ", ".join(tree["other"][:3]))
        if only_base:
            parts.append("only in baseline: " + ", ".join(only_base[:3]))
        if only_test:
            parts.append("only in test: " + ", ".join(only_test[:3]))
        if tree["structure"]:
            parts.append("lengths differ: " + ", ".join(tree["structure"][:3]))
    res["summary"] = "; ".join(parts)
    return res


# ---------------------------------------------------------------------- MTZ
def _intensity_array(m):
    arrays = m.as_miller_arrays()
    for want in ("IMEAN", "I", "IPR"):
        for a in arrays:
            if a.info().labels and a.info().labels[0] == want and a.is_xray_intensity_array():
                return a
    for a in arrays:
        if a.is_xray_intensity_array():
            return a
    return None


def compare_mtz(pa, pb):
    from iotbx import mtz
    from scitbx.array_family import flex

    ma, mb = mtz.object(pa), mtz.object(pb)
    res = {"rows_base": ma.n_reflections(), "rows_test": mb.n_reflections()}
    la, lb = list(ma.column_labels()), list(mb.column_labels())
    res["columns_only_base"] = sorted(set(la) - set(lb))
    res["columns_only_test"] = sorted(set(lb) - set(la))
    sga, sgb = ma.space_group().type().lookup_symbol(), mb.space_group().type().lookup_symbol()
    res["space_group_base"], res["space_group_test"] = sga, sgb

    # bitwise check of every common column
    identical = res["rows_base"] == res["rows_test"] and not res["columns_only_base"] and not res["columns_only_test"]
    if identical:
        for c in la:
            if not mb.get_column(c).extract_values().all_eq(ma.get_column(c).extract_values()):
                identical = False
                break

    ia, ib = _intensity_array(ma), _intensity_array(mb)
    if ia is not None and ib is not None:
        label = ia.info().labels[0]
        if not ia.is_unique_set_under_symmetry():
            ia = ia.merge_equivalents().array()
            ib = ib.merge_equivalents().array()
            label += " (merged here)"
        ca, cb = ia.common_sets(ib)
        a, b = ca.data(), cb.data()
        s = ca.sigmas()
        ok = s > 0
        dz = (flex.abs(a - b).select(ok) / s.select(ok)).as_numpy_array() if ok.count(True) else np.array([0.0])
        corr = flex.linear_correlation(a, b).coefficient() if len(a) > 1 else 1.0
        res["intensity"] = {
            "label": label, "unique_base": ia.size(), "unique_test": ib.size(), "common": ca.size(),
            "correlation": corr, "median_dI_sigma": float(np.median(dz)), "max_dI_sigma": float(dz.max()),
            "p99_dI_sigma": float(np.percentile(dz, 99)),
        }
        it = res["intensity"]
        if identical:
            v = "identical"
        elif sga != sgb:
            v = "different"
        elif it["unique_base"] == it["unique_test"] == it["common"] and it["max_dI_sigma"] <= 1e-3:
            v = "equivalent"
        elif it["common"] >= 0.995 * max(it["unique_base"], it["unique_test"]) and it["median_dI_sigma"] <= 0.05:
            v = "minor"
        else:
            v = "different"
        parts = []
        if it["unique_base"] != it["unique_test"]:
            parts.append(f"unique {it['unique_base']:,}->{it['unique_test']:,}")
        else:
            parts.append(f"{it['unique_base']:,} unique")
        if v != "identical":
            parts.append(f"{label}: CC {corr:.6f}, dI {it['median_dI_sigma']:.2g} sigma median / {it['max_dI_sigma']:.2g} max")
    else:
        v = "identical" if identical else "different"
        parts = [f"{res['rows_base']:,}->{res['rows_test']:,} rows"]
    if sga != sgb:
        parts.append(f"space group {sga}->{sgb}")
    res["verdict"] = v
    res["summary"] = "; ".join(parts)
    return res


# ---------------------------------------------------------------------- other files
def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 22), b""):
            h.update(blk)
    return h.hexdigest()


def compare_bytes(pa, pb):
    same = _sha(pa) == _sha(pb)
    return {"verdict": "identical" if same else "different", "summary": "bytes identical" if same else "bytes differ"}


def main():
    base, test, out = sys.argv[1:4]
    files = sys.argv[4:]
    results = []
    for name in files:
        pa, pb = os.path.join(base, name), os.path.join(test, name)
        r = {"file": name}
        if not os.path.exists(pa) or not os.path.exists(pb):
            r.update(verdict="missing", summary="missing in " + ("baseline" if not os.path.exists(pa) else "test"))
        else:
            try:
                if name.endswith(".refl"):
                    r.update(compare_refl(pa, pb))
                elif name.endswith((".expt", ".json")):
                    r.update(compare_expt(pa, pb))
                elif name.endswith(".mtz"):
                    r.update(compare_mtz(pa, pb))
                else:
                    r.update(compare_bytes(pa, pb))
            except Exception as e:  # noqa: BLE001
                r.update(verdict="error", summary=f"comparison failed: {e}", error=traceback.format_exc()[-3000:])
        results.append(r)
        print(f"{name}: {r['verdict']}: {r['summary']}", flush=True)
    with open(out, "w") as f:
        json.dump({"files": results, "verdict": worst([r["verdict"] for r in results])}, f, indent=1, default=float)


if __name__ == "__main__":
    main()
