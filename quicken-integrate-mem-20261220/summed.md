# quicken integrate under a 2 GB memory limit (2026-12-20)

`quicken integrate` in place of `dials.integrate`, on the DIALS baseline's `refined.expt`/`refined.refl`
(quickening 4b357d4), once with no limit and once with `memory_limit=2GB`. Against the hdrmx_dev DIALS
baselines (warm-cache reruns where there is one) on ws448 (Xeon W-2275, 14 cores, 62 GB). Peak memory is
the step's peak PSS. 36GK is left out (quicken cannot read its images).

| Dataset | DIALS | quicken, no limit | quicken, 2 GB | 2 GB vs no limit | Schedule at 2 GB |
|---|---|---|---|---|---|
| 6DKM | 54 s, 9.72 GB | 10.0 s, 1.48 GB | 12.5 s, 0.68 GB | 1.25× time, 0.46× memory | strips (1) |
| 9RP2 | 30 s, 2.79 GB | 5.6 s, 0.64 GB | 5.6 s, 0.65 GB | 1.00× time, 1.01× memory | single pass |
| 1VQR | 34 s, 4.61 GB | 3.1 s, 0.52 GB | 3.1 s, 0.52 GB | 1.00× time, 1.01× memory | single pass |
| 7PD5 | 73 s, 5.81 GB | 13.0 s, 1.06 GB | 19.5 s, 0.65 GB | 1.50× time, 0.61× memory | two passes |
| 5SP6 | 234 s, 23.31 GB | 49.2 s, 5.71 GB | 57.6 s, 1.38 GB | 1.17× time, 0.24× memory | strips (2) |
| 9CN2 | 185 s, 6.50 GB | 18.2 s, 1.87 GB | 21.0 s, 0.36 GB | 1.15× time, 0.19× memory | strips (1) |
| 8BXT | 176 s, 8.44 GB | 21.5 s, 2.05 GB | 25.6 s, 0.46 GB | 1.19× time, 0.23× memory | strips (1) |
| 5K7M | 366 s, 7.51 GB | 24.8 s, 2.32 GB | 29.3 s, 0.59 GB | 1.18× time, 0.26× memory | strips (1) |
| 9PBX | 226 s, 10.90 GB | 35.4 s, 1.97 GB | 55.4 s, 0.89 GB | 1.56× time, 0.45× memory | strips (1) |
| 9XYK | 591 s, 36.86 GB | 87.6 s, 8.63 GB | 108.3 s, 1.47 GB | 1.24× time, 0.17× memory | strips (4) |
| 9HG3 | 1,092 s, 35.97 GB | 212.5 s, 10.61 GB | 255.0 s, 1.51 GB | 1.20× time, 0.14× memory | strips (5) |
| 9S04 | 715 s, 14.97 GB | 65.1 s, 4.64 GB | 83.4 s, 1.19 GB | 1.28× time, 0.26× memory | strips (1) |
| 3OUT | 901 s, 14.31 GB | 69.4 s, 7.11 GB | 86.8 s, 1.17 GB | 1.25× time, 0.16× memory | strips (1+1+1+1) |
| 6NKQ | 5,391 s, 31.09 GB | 547.3 s, 16.11 GB | failed | | failed: rotation needs at least 2817051866 bytes including one predi |
| **13 that fit** | **4,676 s** | **615 s** | **763 s** | **1.24× time** | |

## Notes

- **How the limit works.** quicken takes the smallest of `memory_limit`, `QUICKEN_MEMORY_LIMIT`, 80% of
  MemAvailable and any cgroup, Slurm or HTCondor limit, then picks each sweep's schedule from its estimated
  needs: a single pass when everything fits, two passes (the second for reflections deferred from the
  first), or a reference pass followed by row strips. Strips split the predicted reflections into bands of
  detector rows, sized so the shoeboxes open on any image stay in budget; each strip is a further pass over
  the images, with results spooled to disk. Without a limit, every dataset ran in a single pass.
- **Cost.** Each extra pass re-decodes every image (from the page cache here). One strip already means two
  passes; 9HG3 ran five strips, six passes over 3,600 images, for 1.2× the time.
- **6NKQ does not fit in 2 GB.** quicken's preflight asks for at least 2.82 GB: reading DIALS's
  `refined.refl` reserves 256 MiB + 2 × 1.27 GB for its strong-spot shoeboxes before any schedule. The
  input reader, not integration, sets the floor.
- **Masks are DIALS's.** With DIALS's refined models as input the predictions are identical, and on
  6DKM the foreground, background and valid pixel counts match DIALS on every reflection with the same
  bbox (383,907 of 383,921; the other 14 have a different bbox); summation intensities match exactly on
  unsplit reflections. (DIALS splits 4,664 shoeboxes at job boundaries; the comparator now sums their
  pixel counts over the pieces.) The mask differences in the end-to-end runs come from quicken's own
  refinement moving the predictions by ~0.02 px.

