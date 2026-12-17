"""Convert one dataset's sweeps to NXmx.  Runs under a DIALS build's python (`bench convert`
starts it); needs dxtbx's NXmxWriter with compression=bslz4 and nproc (dxtbx branch
nxmx-writer-bslz4).

  convert_nxmx.py --expt imported.expt --out-dir DIR --name NAME --report report.json
                  [--nproc N] [--compression bslz4]

For the imagesets in imported.expt (one per sweep):
  * every sweep already NXmx (a FormatNXmx class reads it): nothing is written; the
    report says mode "as-is" and the original files are used.
  * otherwise each sweep k becomes DIR/NAME_k.nxs:
      - HDF5 whose frame data is usable as it is (whole-frame chunks, u16/u32 pixels,
        unfiltered or bitshuffle/LZ4): a new master holding dxtbx's models of the sweep,
        whose entry/data/data is a virtual dataset over the original data files
        ("linked"; relative paths, so the tree can move as a whole).
      - anything else: every image is read through dxtbx and written (NXmxWriter,
        "converted").
    The detector's static mask (the format's mask and the panels' masked rectangles,
    as dxtbx applies them) is written as pixel_mask.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import h5py
import numpy as np

BSLZ4_FILTER = 32008
LZ4 = 2


def frame_sources(master: str) -> tuple[list[dict] | None, str]:
    """The datasets holding the frames behind an HDF5 file's entry/data, in order, if
    they can be mapped as they are -> (sources, "") or (None, reason)."""
    with h5py.File(master, "r") as f:
        data = f.get("entry/data")
        if not isinstance(data, h5py.Group):
            return None, "no entry/data group"
        sources = []
        for name in sorted(data):
            try:
                ds = data[name]
            except KeyError:  # a link to a data file that is not there
                continue
            if not isinstance(ds, h5py.Dataset) or ds.ndim != 3:
                continue
            if ds.is_virtual:
                return None, f"entry/data/{name} is already a virtual dataset"
            frame = ds.shape[1:]
            if ds.dtype not in (np.uint16, np.uint32):
                return None, f"entry/data/{name}: {ds.dtype} pixels (u16 or u32 needed)"
            if ds.chunks != (1, *frame):
                return None, f"entry/data/{name}: chunks {ds.chunks}, not whole frames"
            plist = ds.id.get_create_plist()
            filters = [plist.get_filter(i) for i in range(plist.get_nfilters())]
            if filters and not (
                len(filters) == 1 and filters[0][0] == BSLZ4_FILTER and len(filters[0][2]) > 4 and filters[0][2][4] == LZ4
            ):
                return None, f"entry/data/{name}: HDF5 filters {[x[0] for x in filters]} (none or bitshuffle/LZ4 needed)"
            sources.append({"file": os.path.realpath(ds.file.filename), "path": ds.name,
                            "shape": list(ds.shape), "dtype": ds.dtype.str})
        if not sources:
            return None, "no 3-D frame datasets under entry/data"
        if len({tuple(s["shape"][1:]) for s in sources}) != 1 or len({s["dtype"] for s in sources}) != 1:
            return None, "frame datasets differ in frame size or type"
        return sources, ""


def static_mask(iset):
    """The detector's static mask as dxtbx applies it (True = good), one flex.bool per
    panel, or None when nothing is masked."""
    from dxtbx import flumpy

    fmt = iset.get_format_class()
    try:
        instance = fmt.get_instance(iset.get_path(0), **iset.params())
    except Exception:  # noqa: BLE001
        instance = fmt.get_instance(iset.get_path(0))
    fmask = instance.get_static_mask()
    out, any_masked = [], False
    for i, panel in enumerate(iset.get_detector()):
        fast, slow = panel.get_image_size()
        m = flumpy.to_numpy(fmask[i]).copy() if fmask else np.ones((slow, fast), dtype=bool)
        for f0, s0, f1, s1 in panel.get_mask():
            m[s0:s1, f0:f1] = False
        any_masked |= not m.all()
        out.append(flumpy.from_numpy(np.ascontiguousarray(m)))
    return tuple(out) if any_masked else None


def make_linking_writer(writer_module):
    class LinkingWriter(writer_module.NXmxWriter):
        """NXmxWriter whose entry/data/data maps the original frames (a virtual dataset)."""

        def __init__(self, params, sources, indices, out_dir):
            super().__init__(params)
            self.sources, self.indices, self.out_dir = sources, list(indices), out_dir

        def append_all_frames(self):
            frame = tuple(self.sources[0]["shape"][1:])
            dtype = np.dtype(self.sources[0]["dtype"])
            starts = np.cumsum([0] + [s["shape"][0] for s in self.sources])
            if self.indices and self.indices[-1] >= starts[-1]:
                raise ValueError(f"image {self.indices[-1]} beyond the {starts[-1]} frames in the data files")
            layout = h5py.VirtualLayout(shape=(len(self.indices), *frame), dtype=dtype)
            pos, i = 0, 0
            while i < len(self.indices):  # runs of consecutive frames within one source
                g = self.indices[i]
                src = int(np.searchsorted(starts, g, side="right")) - 1
                j = i
                while j + 1 < len(self.indices) and self.indices[j + 1] == self.indices[j] + 1 and self.indices[j + 1] < starts[src + 1]:
                    j += 1
                s = self.sources[src]
                vs = h5py.VirtualSource(os.path.relpath(s["file"], self.out_dir), s["path"], shape=tuple(s["shape"]), dtype=dtype)
                a = g - starts[src]
                n = j - i + 1
                layout[pos:pos + n] = vs[a:a + n]
                pos, i = pos + n, j + 1
            group = self.handle["entry"].create_group("data")
            group.attrs["NX_class"] = "NXdata"
            group.create_virtual_dataset("data", layout, fillvalue=0)
            det = self.handle["entry/instrument/detector"]
            if "bit_depth_readout" not in det:
                self._create_scalar(det, "bit_depth_readout", "i", dtype.itemsize * 8)

    return LinkingWriter


def dxtbx_info(dxtbx_module) -> dict:
    path = os.path.dirname(dxtbx_module.__file__)
    info = {"path": path}
    for key, cmd in (("commit", ["rev-parse", "HEAD"]), ("branch", ["rev-parse", "--abbrev-ref", "HEAD"]),
                     ("dirty", ["status", "--porcelain", "--untracked-files=no"])):
        try:
            out = subprocess.run(["git", "-C", path, *cmd], capture_output=True, text=True, timeout=60).stdout.strip()
            info[key] = bool(out) if key == "dirty" else out
        except Exception:  # noqa: BLE001
            pass
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--expt", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--nproc", type=int, default=None)
    ap.add_argument("--compression", default="bslz4")
    args = ap.parse_args()

    import logging

    import dxtbx
    from dxtbx.format import nxmx_writer as W
    from dxtbx.format.FormatHDF5 import FormatHDF5
    from dxtbx.format.FormatNXmx import FormatNXmx
    from dxtbx.model.experiment_list import ExperimentList
    from libtbx import easy_pickle

    if not hasattr(W, "compression_kwargs") or not hasattr(W.phil_scope.extract(), "nproc"):
        print("error: this build's dxtbx NXmxWriter has no compression=bslz4/nproc "
              "(dxtbx branch nxmx-writer-bslz4)", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, format="  %(levelname)s: %(message)s")

    isets = ExperimentList.from_file(args.expt).imagesets()
    formats = [i.get_format_class() for i in isets]
    report = {"name": args.name, "dxtbx": dxtbx_info(dxtbx), "sweeps": []}
    if all(issubclass(f, FormatNXmx) for f in formats):
        report["mode"] = "as-is"
        report["formats"] = sorted({f.__name__ for f in formats})
        print(f"{args.name}: already NXmx ({', '.join(report['formats'])}): using the original files", flush=True)
        with open(args.report, "w") as fh:
            json.dump(report, fh, indent=1)
        return 0

    report["mode"] = "converted"
    os.makedirs(args.out_dir, exist_ok=True)
    width = len(str(len(isets)))
    LinkingWriter = make_linking_writer(W)
    for k, (iset, fmt) in enumerate(zip(isets, formats), start=1):
        out = os.path.join(args.out_dir, f"{args.name}_{k:0{width}d}.nxs")
        params = W.phil_scope.extract()
        params.output_file = out
        params.compression = args.compression
        if args.nproc:
            params.nproc = args.nproc
        params.nexus_details.sample_name = f"{args.name}_{k}"
        params.nexus_details.instrument_name = "unknown"
        params.nexus_details.source_name = "unknown"
        rec = {"file": os.path.basename(out), "format": fmt.__name__, "images": len(iset)}

        mask = static_mask(iset)
        mask_file = None
        if mask is not None:
            mask_file = out + ".mask.pickle"
            easy_pickle.dump(mask_file, mask)
            params.mask_file = mask_file
            rec["masked_pixels"] = int(sum(m.count(False) for m in mask))

        sources, why = (None, "not HDF5")
        if issubclass(fmt, FormatHDF5):
            sources, why = frame_sources(iset.get_path(0))
        t = time.perf_counter()
        try:
            if sources:
                rec["mode"] = "linked"
                rec["sources"] = sorted({s["file"] for s in sources})
                LinkingWriter(params, sources, iset.indices(), args.out_dir)(imageset=iset)
                rec["bytes_read"] = 0
            else:
                rec["mode"] = "converted"
                rec["why_not_linked"] = why
                W.NXmxWriter(params)(imageset=iset)
                rec["bytes_read"] = sum(os.path.getsize(p) for p in {iset.get_path(i) for i in range(len(iset))})
        finally:
            if mask_file and os.path.exists(mask_file):
                os.remove(mask_file)
        rec["seconds"] = round(time.perf_counter() - t, 1)
        rec["bytes_written"] = os.path.getsize(out)
        report["sweeps"].append(rec)
        extra = f" ({why})" if rec["mode"] == "converted" and why != "not HDF5" else ""
        print(f"{args.name} sweep {k}: {rec['mode']}{extra}, {rec['images']} images from {fmt.__name__}, "
              f"{rec['seconds']} s, {rec['bytes_read'] / 1e9:.1f} GB read, {rec['bytes_written'] / 1e9:.2f} GB written"
              + (f", {rec['masked_pixels']} pixels masked" if "masked_pixels" in rec else ""), flush=True)
    report["extra_files"] = sorted({f for s in report["sweeps"] for f in s.get("sources", [])})
    with open(args.report, "w") as fh:
        json.dump(report, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
