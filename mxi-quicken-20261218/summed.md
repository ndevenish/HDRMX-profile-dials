# mxi 1.3.5 and quicken vs DIALS: find_spots, scale, merge (2026-12-18)

Each tool replaces one step on top of the hdrmx_dev DIALS baselines (DIALS 3.dev.1590-gac15cbd8d),
on ws448 (Xeon W-2275, 14 cores used; GPU: Quadro RTX 5000), for the 15 rotation datasets.
Sums are over the datasets where every tool of that step completed, so the columns compare
like with like.

| Step | Tool | Datasets | Wall s | Speedup | CPU s | Peak mem (GB, summed) |
|---|---|---|---|---|---|---|
| find_spots | DIALS (baseline) | 14 (not 36GK) | 1,557 | | 11,514 | 100 |
| | quicken-rot-find_spots | | 839 | 1.9× | 1,756 | 11 |
| | mxi-find_spots-cpu | | 808 | 1.9× | 4,879 | 62 |
| | mxi-find_spots-gpu | | 272 | 5.7× | 1,607 | 18 |
| scale | DIALS (baseline) | 15 | 2,711 | | 2,677 | 126 |
| | quicken-rot-scale | | 137 | 19.7× | 323 | 17 |
| | mxi-scale | | 254 | 10.7× | 510 | 38 |
| merge | DIALS (baseline) | 14 (not 3OUT) | 430 | | 434 | 43 |
| | quicken-rot-merge | | 32 | 13.4× | 27 | 3 |
| | mxi-merge | | 156 | 2.7× | 78 | 47 |

## Notes

- **mxi** (github.com/graeme-winter/mxi, v1.3.5) built from source: GCC 13, CUDA 12.9, FFTW.
  `mxi-find_spots-cpu` is a build without CUDA; `mxi-find_spots-gpu` is `mxi find --gpu`.
  mxi scale and merge have no GPU code.
- **mxi reads NXmx only**, so mxi find read NXmx copies of the data (bitshuffle/LZ4 where
  converted), while the DIALS baselines and quicken read the original CBF/SMV/HDF5. Both
  were page-cache warm.
- **mxi reads DIALS `.refl` only as msgpack**: scale and merge read msgpack copies of the
  baselines' HDF5 `.refl`, made before and outside the timing.
- **mxi merge does not apply dials.scale's resolution cut**, so it merges more reflections than
  dials.merge (9XYK: 547k unique against 173k), and its times are not like for like. On the
  reflections both merge, IMEAN agrees exactly (CC 1.000000).
- **mxi find ignores the detector gain**: on the CCD datasets (6DKM and 1VQR, ADSC, gain 2.4;
  3OUT, Rayonix, gain 1.5) it finds 14–45% more spots than DIALS. Elsewhere its spots
  match DIALS at 98.4–100%.
- quicken failed on 36GK find_spots (its Eiger master is not NXmx); quicken and mxi merge
  both refuse 3OUT (two wavelengths). Those runs are left out of the charts and the sums.
- `table.md` has every dataset; `report.html` the full report, charts on a log axis.
