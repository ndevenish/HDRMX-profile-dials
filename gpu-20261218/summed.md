# dials_gpu, mxi 1.3.5 and quicken vs DIALS: find_spots, scale, merge (2026-12-18)

Each tool replaces one step on top of the hdrmx_dev DIALS baselines (DIALS 3.dev.1590-gac15cbd8d),
on ws448 (Xeon W-2275, 14 cores used; GPU: Quadro RTX 5000, 16 GB), for the 15 rotation datasets.
Sums are over the datasets where every tool of that step completed, so the columns compare
like with like. Peak memory is host memory, not GPU memory.

| Step | Tool | Datasets | Wall s | Speedup | CPU s | Peak mem (GB, summed) |
|---|---|---|---|---|---|---|
| find_spots | DIALS (baseline) | 10 (not 36GK, 3OUT, 8BXT, 9PBX, 9S04) | 857 | | 6,175 | 55 |
| | quicken-rot-find_spots | | 387 | 2.2× | 928 | 6 |
| | mxi-find_spots-cpu | | 482 | 1.8× | 2,994 | 32 |
| | mxi-find_spots-gpu | | 198 | 4.3× | 1,019 | 10 |
| | dials_gpu-find_spots | | 198 | 4.3× | 406 | 56 |
| scale | DIALS (baseline) | 14 (not 36GK) | 2,385 | | 2,361 | 104 |
| | quicken-rot-scale | | 115 | 20.7× | 285 | 14 |
| | mxi-scale | | 209 | 11.4× | 442 | 31 |
| | dials_gpu-scale | | 638 | 3.7× | 700 | 73 |
| merge | DIALS (baseline) | 14 (not 3OUT) | 430 | | 434 | 43 |
| | quicken-rot-merge | | 32 | 13.4× | 27 | 3 |
| | mxi-merge | | 156 | 2.7× | 78 | 47 |

## Notes

- **dials_gpu** (github.com/toastisme/dials_gpu, d62262d): PyTorch/Triton drop-ins
  `dials_gpu.find_spots` and `dials_gpu.scale` over the same DIALS, torch 2.11.0+cu128. It has no
  merge. Each timed run followed an untimed run of the same step, so Triton compilation and CUDA
  start-up are not in the timings.
- **dials_gpu find_spots runs out of GPU memory** on 8BXT, 9PBX, 9S04 and 3OUT: it processes
  32 frames per batch, with no option to make that smaller, and needs more than the RTX 5000's
  16 GB on these detectors. On the other 11 its spots match DIALS (equivalent or minor
  differences, e.g. 6DKM 5,558 against 5,556).
- **dials_gpu find_spots has no fast reader for ADSC SMV images**, so it is slower than DIALS
  on 6DKM and 1VQR (21 s against 15–17 s). Its largest gain is on 6NKQ (74 s against 470 s).
- **dials_gpu scale fails on 36GK**: the scaling report needs an `intensity.scale.value`
  column that its reflection table doesn't have (KeyError). On the other 14 its output
  matches dials.scale.
- mxi and quicken notes as in `../mxi-quicken-20261218/summed.md`: mxi find reads NXmx copies
  and ignores the detector gain (CCD datasets 6DKM, 1VQR and 3OUT); mxi merge applies no
  resolution cut, so its times are not like for like; quicken fails on 36GK find_spots;
  quicken and mxi merge both refuse 3OUT.
- `table.md` has every dataset; `report.html` the full report, charts on a log axis.
