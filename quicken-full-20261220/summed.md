# quicken vs DIALS, end to end: every rotation step in quicken but dials.export (2026-12-20)

quicken for import, find_spots, index, refine, integrate (quickening 2660888) and symmetry, scale, merge
(4b357d4, with native symmetry); dials.export is the only DIALS step. Against the hdrmx_dev DIALS
baselines (DIALS 3.dev.1590-gac15cbd8d) on ws448 (Xeon W-2275, 14 cores, 62 GB), 14 of the 15 rotation
datasets. Wall times summed over the steps; peak memory is the largest single step's PSS.

| Dataset | DIALS | quicken | Speedup | DIALS peak | quicken peak without dials.export | quicken peak (step) |
|---|---|---|---|---|---|---|
| 6DKM | 154 s | 21 s | 7.3× | 9.7 GB | 1.5 GB (6.48×) | 1.5 GB (integrate) |
| 9RP2 | 142 s | 19 s | 7.3× | 2.8 GB | 0.7 GB (3.98×) | 1.0 GB (export) |
| 1VQR | 160 s | 16 s | 10.1× | 7.0 GB | 0.6 GB (11.17×) | 0.7 GB (export) |
| 7PD5 | 263 s | 34 s | 7.8× | 5.8 GB | 1.1 GB (5.52×) | 1.1 GB (integrate) |
| 5SP6 | 491 s | 72 s | 6.8× | 23.3 GB | 5.7 GB (4.09×) | 5.7 GB (integrate) |
| 9CN2 | 664 s | 45 s | 14.9× | 6.5 GB | 1.9 GB (3.34×) | 3.4 GB (export) |
| 8BXT † | 605 s | 57 s | 10.6× | 10.8 GB | 2.1 GB (5.09×) | 4.2 GB (export) |
| 5K7M | 1,049 s | 63 s | 16.7× | 9.8 GB | 2.2 GB (4.39×) | 4.0 GB (export) |
| 9PBX † | 696 s | 70 s | 9.9× | 11.0 GB | 2.2 GB (4.96×) | 2.2 GB (find_spots) |
| 9XYK | 970 s | 125 s | 7.8× | 36.9 GB | 8.8 GB (4.17×) | 8.8 GB (integrate) |
| 9HG3 | 1,595 s | 258 s | 6.2× | 36.0 GB | 10.6 GB (3.39×) | 10.6 GB (integrate) |
| 9S04 | 1,798 s | 135 s | 13.3× | 15.0 GB | 4.7 GB (3.16×) | 7.0 GB (export) |
| 3OUT (no merge) † | 2,277 s | 165 s | 13.8× | 14.6 GB | 7.1 GB (2.05×) | 9.4 GB (export) |
| 6NKQ † | 7,890 s | 650 s | 12.1× | 30.1 GB | 16.3 GB (1.85×) | 16.3 GB (integrate) |
| **All 14** | **18,753 s** | **1,730 s** | **10.8×** | **36.9 GB max** | **16.3 GB max (2.26×)** | **16.3 GB max** |

Per step, summed over the same datasets:

| Step | DIALS wall | quicken wall | Speedup | DIALS CPU | quicken CPU | Peak mem (GB, summed) |
|---|---|---|---|---|---|---|
| import | 44 s | 7 s | 6.2× | 37 s | 3 s | 4 → 0 |
| find_spots | 1,557 s | 178 s | 8.8× | 11,514 s | 1,745 s | 100 → 18 |
| index | 1,142 s | 68 s | 16.8× | 1,141 s | 142 s | 70 → 21 |
| refine | 2,170 s | 27 s | 79.7× | 2,384 s | 113 s | 58 → 9 |
| integrate | 10,237 s | 1,135 s | 9.0× | 48,126 s | 13,950 s | 212 → 65 |
| symmetry | 732 s | 81 s | 9.1× | 682 s | 122 s | 69 → 14 |
| scale | 2,385 s | 80 s | 29.8× | 2,361 s | 282 s | 104 → 14 |
| export (DIALS in both) | 115 s | 124 s | 0.9× | 122 s | 129 s | 52 → 53 |
| merge | 370 s | 30 s | 12.5× | 375 s | 28 s | 35 → 3 |

## Notes

- **How the runs were made.** The import..integrate steps are the `quicken-rot-e2e` runs of the same
  afternoon (with dials.symmetry), from a warm page cache: no timed step read images from disk
  (9CN2, 9HG3, 9PBX, 3OUT and 6NKQ were rerun after `prewarm.py` read their images until fincore
  showed them all cached). After quicken gained native symmetry, symmetry..merge were rerun on those runs'
  `integrated.*` (`bench test quicken-rot-full --from symmetry --inputs-from quicken-rot-e2e`); the
  run records of the earlier steps are carried into each `quicken-rot-full` run, marked inherited.
  Run an hour after integrate wrote it, quicken symmetry read its `integrated.refl` from disk
  (0.2–1.2 GB; DIALS's symmetry ran straight after integrate), so its times are if anything high.
- **† DIALS baselines read images from disk** on 8BXT, 9PBX, 3OUT and 6NKQ (find_spots; 6NKQ also
  integrate): hdrbench's single-read warm-up left large datasets on the kernel's inactive page list,
  which evicted them. Their DIALS times, and so the speedups, are too high; these baselines (and
  36GK's) are being rerun with the cache warmed.
- **3OUT merge fails**: it has two wavelengths (0.97856, 0.77483 Å) and `quicken merge` merges one
  (multi-wavelength merge is open work). Its other steps ran; merge is left out on both sides.
- **36GK is not included**: its CLS Eiger masters are not NXmx (dxtbx reads them as
  `FormatHDF5EigerNearlyNexus`) and quicken does not read that format.
- **1VQR**: quicken scale's automatic resolution cut is 2.12 Å against DIALS's 2.07 Å, so its merged
  MTZ has 4% fewer unique reflections (IMEAN CC 0.9985). Integration matches to 0.0008σ and quicken
  scale matched DIALS exactly on DIALS's own input (2026-12-18); being investigated separately.
- **Comparisons**: DIALS (nproc > 1) splits shoeboxes that cross job blocks into extra rows; these
  are combined by partial_id before rows are matched (e.g. 6DKM 390,675 DIALS rows = 383,921
  reflections, against quicken's 383,927). "x->None" log statistics only mean quicken's logs do not
  print that DIALS figure.
- dials.export is now the largest-memory step on 7 datasets; the quicken steps alone peak 1.6–2× lower.
- Wall times are sampled every 0.5 s, so sub-second steps read as 0.5 or 1.0 s.

