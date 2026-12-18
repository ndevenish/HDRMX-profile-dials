# mxi 1.3.5 and quicken vs DIALS: find_spots, scale, merge (2026-12-18)

Each tool replaces one step on top of the hdrmx_dev DIALS baselines (DIALS 3.dev.1590-gac15cbd8d),
on ws448 (Xeon W-2275, 14 cores used; GPU: Quadro RTX 5000). Sums are over the datasets
where every tool of that step completed, so the columns compare like with like.

| Step | Tool | Datasets | Wall s | Speedup | CPU s | Peak mem (GB, summed) |
|---|---|---|---|---|---|---|
| find_spots | DIALS (baseline) | 10 (not 36GK, 3OUT, 6NKQ, 9HG3, 9S04) | 584 | | 5,729 | 65 |
| | quicken-rot-find_spots | | 270 | 2.2× | 764 | 7 |
| | mxi-find_spots-cpu | | 318 | 1.8× | 2,432 | 41 |
| | mxi-find_spots-gpu | | 89 | 6.6× | 729 | 9 |
| scale | DIALS (baseline) | 11 (not 3OUT, 6NKQ, 9HG3, 9S04) | 967 | | 955 | 70 |
| | quicken-rot-scale | | 67 | 14.4× | 110 | 9 |
| | mxi-scale | | 133 | 7.2× | 227 | 20 |
| merge | DIALS (baseline) | 11 (not 3OUT, 6NKQ, 9HG3, 9S04) | 267 | | 270 | 25 |
| | quicken-rot-merge | | 22 | 12.2× | 16 | 2 |
| | mxi-merge | | 95 | 2.8× | 47 | 29 |

## Notes

- **mxi** (github.com/graeme-winter/mxi, v1.3.5) built from source: GCC 13, CUDA 12.9, FFTW.
  `mxi-find_spots-cpu` is a build without CUDA; `mxi-find_spots-gpu` is `mxi find --gpu`.
  mxi scale and merge have no GPU code. mxi ran on 11 of the 15 datasets, those with an
  NXmx copy at the time.
- **mxi reads NXmx only**, so mxi find read bitshuffle/LZ4 NXmx copies of the data, while the
  DIALS baselines and quicken read the original CBF/SMV/HDF5. Both were page-cache warm.
- **mxi reads DIALS `.refl` only as msgpack**: scale and merge read msgpack copies of the
  baselines' HDF5 `.refl`, made before and outside the timing.
- **mxi merge does not apply dials.scale's resolution cut**, so it merges more reflections than
  dials.merge (9XYK: 547k unique against 173k), and its times are not like for like. On the
  reflections both merge, IMEAN agrees exactly (CC 1.000000).
- **mxi find ignores the detector gain**: on the ADSC datasets (6DKM, 1VQR, gain 2.4) it
  finds 30–45% more spots than DIALS. Elsewhere its spots match DIALS at 99.7–100%.
- quicken failed on 36GK find_spots (its Eiger master is not NXmx) and 3OUT merge (two
  wavelengths); those runs are left out of the charts and the sums.
- `table.md` has every dataset; `report.html` the full report, charts on a log axis.
