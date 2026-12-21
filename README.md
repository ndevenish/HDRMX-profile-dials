# hdrbench reports

Generated benchmark reports (not code). Open `index.html` via GitHub Pages:
https://ndevenish.github.io/HDRMX-profile-dials/

- `quicken-integrate-mem-20261221/`: the same after quickening 63dd420 (reference shoeboxes streamed): all 14
  datasets integrate at `memory_limit=2GB`, 6NKQ included.
  - `report.html`: full hdrbench report
  - `summed.md`: time, memory and schedule per dataset, against the 2026-12-20 run, with notes
  - `table.md`: per-dataset table
- `quicken-integrate-mem-20261220/`: quicken integrate alone on the DIALS baselines' refined models, with no
  memory limit and with `memory_limit=2GB`, 14 rotation datasets (not 36GK).
  - `report.html`: full hdrbench report
  - `summed.md`: time, memory and schedule per dataset, with notes
  - `table.md`: per-dataset table
- `quicken-full-20261220/`: quicken for every rotation step but dials.export (symmetry included),
  end to end against the hdrmx_dev baselines (warm-cache reruns where there is one), 14 rotation datasets (not 36GK).
  - `report.html`: full hdrbench report
  - `summed.md`: per dataset and per step, with notes
  - `table.md`: per-dataset table
- `gpu-20261218/`: dials_gpu (github.com/toastisme/dials_gpu) find_spots and scale added to the
  mxi 1.3.5 and quicken comparison, each replacing one step on top of the hdrmx_dev baselines,
  15 rotation datasets.
  - `report.html`: full hdrbench report
  - `summed.md`: per step, summed over the datasets common to all tools, with notes
  - `table.md`: per-dataset table
- `mxi-quicken-20261218/`: mxi 1.3.5 (find on CPU and GPU, scale, merge) and quicken, each
  replacing one step on top of the hdrmx_dev baselines, 15 rotation datasets.
  - `report.html`: full hdrbench report
  - `summed.md`: per step, summed over the datasets common to all tools, with notes
  - `table.md`: per-dataset table
- `quicken-20261218/`: quicken find_spots / scale / merge, each replacing one step on top of the hdrmx_dev baselines, 15 rotation datasets, 14 cores.
  - `report.html`: full hdrbench report
  - `summed.md`: per step, summed over datasets
  - `table.md`: per-dataset table
