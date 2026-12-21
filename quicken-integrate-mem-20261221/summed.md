# quicken integrate under a 2 GB memory limit (2026-12-21)

`quicken integrate` in place of `dials.integrate`, on the DIALS baseline's `refined.expt`/`refined.refl`
(quickening ef84df2, which streams the reference shoeboxes), once with no limit and once with
`memory_limit=2GB`. "2 GB before" is the previous run, at 4b357d4 (2026-12-20). Against the hdrmx_dev DIALS
baselines (warm-cache reruns where there is one) on ws448 (Xeon W-2275, 14 cores, 62 GB). Peak memory is
the step's peak PSS. 36GK is left out (quicken cannot read its images).

| Dataset | DIALS | quicken, no limit | quicken, 2 GB | 2 GB vs no limit | Schedule at 2 GB | 2 GB before |
|---|---|---|---|---|---|---|
| 6DKM | 54 s, 9.72 GB | 9.9 s, 1.54 GB | 11.9 s, 0.68 GB | 1.20× time, 0.44× memory | strips (1) | 12.5 s, 0.68 GB |
| 9RP2 | 30 s, 2.79 GB | 5.7 s, 0.70 GB | 5.7 s, 0.69 GB | 1.00× time, 0.98× memory | single pass | 5.6 s, 0.65 GB |
| 1VQR | 34 s, 4.61 GB | 3.6 s, 0.50 GB | 3.1 s, 0.48 GB | 0.86× time, 0.96× memory | single pass | 3.1 s, 0.52 GB |
| 7PD5 | 73 s, 5.81 GB | 13.0 s, 1.01 GB | 19.5 s, 0.62 GB | 1.50× time, 0.62× memory | two passes | 19.5 s, 0.65 GB |
| 5SP6 | 234 s, 23.31 GB | 48.6 s, 5.67 GB | 56.6 s, 1.50 GB | 1.16× time, 0.27× memory | strips (2) | 57.6 s, 1.38 GB |
| 9CN2 | 185 s, 6.50 GB | 18.1 s, 1.74 GB | 21.0 s, 0.31 GB | 1.16× time, 0.18× memory | strips (1) | 21.0 s, 0.36 GB |
| 8BXT | 176 s, 8.44 GB | 22.0 s, 2.08 GB | 25.1 s, 0.38 GB | 1.14× time, 0.19× memory | strips (1) | 25.6 s, 0.46 GB |
| 5K7M | 366 s, 7.51 GB | 24.7 s, 2.01 GB | 28.7 s, 0.41 GB | 1.16× time, 0.21× memory | strips (1) | 29.3 s, 0.59 GB |
| 9PBX | 226 s, 10.90 GB | 36.2 s, 1.92 GB | 54.9 s, 0.86 GB | 1.51× time, 0.45× memory | strips (1) | 55.4 s, 0.89 GB |
| 9XYK | 591 s, 36.86 GB | 85.6 s, 8.81 GB | 106.0 s, 1.49 GB | 1.24× time, 0.17× memory | strips (4) | 108.3 s, 1.47 GB |
| 9HG3 | 1,092 s, 35.97 GB | 206.3 s, 10.67 GB | 255.9 s, 1.59 GB | 1.24× time, 0.15× memory | strips (5) | 255.0 s, 1.51 GB |
| 9S04 | 715 s, 14.97 GB | 64.4 s, 4.50 GB | 84.8 s, 0.77 GB | 1.32× time, 0.17× memory | strips (1) | 83.4 s, 1.19 GB |
| 3OUT | 901 s, 14.31 GB | 71.2 s, 6.77 GB | 85.5 s, 0.73 GB | 1.20× time, 0.11× memory | strips (1+1+1+1) | 86.8 s, 1.17 GB |
| 6NKQ | 5,391 s, 31.09 GB | 641.2 s, 16.39 GB | 774.2 s, 1.84 GB | 1.21× time, 0.11× memory | strips (4+4+5+6+9+5+6) | failed |
| **all 14** | **10,067 s** | **1,250 s** | **1,533 s** | **1.23× time** | | |

## Notes

- **How the limit works.** quicken takes the smallest of `memory_limit`, `QUICKEN_MEMORY_LIMIT`, 80% of
  MemAvailable and any cgroup, Slurm or HTCondor limit, then picks each sweep's schedule from its estimated
  needs: a single pass when everything fits, two passes (the second for reflections deferred from the
  first), or a reference pass followed by row strips. Strips split the predicted reflections into bands of
  detector rows, sized so the shoeboxes open on any image stay in budget; each strip is a further pass over
  the images, with results spooled to disk. Without a limit, every dataset ran in a single pass.
- **Cost.** Each extra pass re-decodes every image (from the page cache here). One strip already means two
  passes; 9HG3 ran five strips, six passes over 3,600 images, for 1.2× the time.
- **6NKQ now fits in 2 GB.** At 4b357d4 quicken's preflight asked for at least 2.82 GB: it decoded
  every strong-spot shoebox in DIALS's `refined.refl` (1.27 GB) and reserved twice that. ef84df2 reads
  the table without shoeboxes and decodes only the references the profile-width estimate selects, a
  window of about 2 M pixels at a time; the reserve is now 256 MiB + about 500 bytes per input row + a
  64 MiB window (0.52 GB on 6NKQ). At 2 GB 6NKQ runs 4–9 row strips per sweep and peaks at 1.84 GB.
- **Unconstrained speed is unchanged.** All 28 `integrated.refl` files are identical to 4b357d4's, and
  no-limit times are within noise except 6NKQ (547 → 641 s). Its extra time is in sweeps 3 and 4 alone,
  where the frame loop waited on image reads (copy and measure times unchanged) and its CPU time fell
  (6,938 → 6,793 s): page cache, on a dataset whose prewarm took 7 minutes. The changed code runs
  before any image is decoded, and the time outside the frame passes is about 7–8 s in both runs.
- **The next 2 GB breakpoint.** What still grows at 2 GB is 37 bytes per prediction of the current sweep
  (strip planning) and 21 bytes per prediction of earlier sweeps (the summary report's rows). That
  allows roughly 35 M predictions in one sweep, or about 60 M in total over many sweeps (the largest
  here: 4.7 M in one sweep, 6.5 M over 6NKQ's seven). Dense data runs out of time first: each strip is
  another pass over the images.
- **Masks are DIALS's.** With DIALS's refined models as input the predictions are identical, and on
  6DKM the foreground, background and valid pixel counts match DIALS on every reflection with the same
  bbox (383,907 of 383,921; the other 14 have a different bbox); summation intensities match exactly on
  unsplit reflections. (DIALS splits 4,664 shoeboxes at job boundaries; the comparator now sums their
  pixel counts over the pieces.) The mask differences in the end-to-end runs come from quicken's own
  refinement moving the predictions by ~0.02 px.

