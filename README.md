# hdrbench reports

Generated benchmark reports (not code). Open `index.html` via GitHub Pages:
https://ndevenish.github.io/HDRMX-profile-dials/

- `mxi-quicken-20261218/`: mxi 1.3.5 (find on CPU and GPU, scale, merge) and quicken, each
  replacing one step on top of the hdrmx_dev baselines; mxi on the 11 datasets with NXmx copies.
  - `report.html`: full hdrbench report
  - `summed.md`: per step, summed over the datasets common to all tools, with notes
  - `table.md`: per-dataset table
- `quicken-20261218/`: quicken find_spots / scale / merge, each replacing one step on top of the hdrmx_dev baselines, 15 rotation datasets, 14 cores.
  - `report.html`: full hdrbench report
  - `summed.md`: per step, summed over datasets
  - `table.md`: per-dataset table
