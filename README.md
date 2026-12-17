# hdrbench

Benchmark DIALS processing step by step on the 15 HDRMX datasets of
[dials/dials#3360](https://github.com/dials/dials/issues/3360), swap in other
programs for individual steps, check their outputs against the baseline, and
report time / CPU / memory / I/O and accuracy as tables or branch diagrams.

Pure Python ≥ 3.11 standard library for the harness; output comparisons run
under the build's own `dials.python`.

```
./bench baseline 6DKM 9RP2           # full pipeline, sequentially, measuring each step
./bench test fs-dispersion 6DKM      # replacement step(s) on top of that baseline + comparisons
./bench table 6DKM                   # comparison table (md / csv / html)
./bench svg -o report.svg            # branch diagram
```

## Data

```
./bench download                 # fetch all 15 datasets (or name some), unpack, verify
./bench download --verify-only   # check what is on disk
```

Each dataset's repository and link are in `bench.toml` (`source`, `link`): proteindiffraction.org,
SBGrid (rsync), Zenodo, MX-RDR. Data goes to `<data_root>/<DATASET>/data`. Archives are unpacked
and removed. Data that already verifies is skipped; a partial download is resumed.

Verification uses `manifests/<DATASET>.sha256`, the SHA-256 of every unpacked file as first
downloaded for this benchmark (December 2026). The format works with `sha256sum -c`. Where the
repository publishes its own checksums they are checked too: Zenodo md5 during the download,
SBGrid `files.sha` (SHA-1) on disk. `./bench manifest [DATASET] --overwrite` rewrites a manifest
from the data on disk.

### NXmx copies

```
./bench convert                  # every dataset (or name some) -> <data_root>/<D>_NXS
./bench baseline $(./bench datasets --nxs --names)
```

`bench convert` gives each dataset an NXmx version, dataset `<D>_NXS`, so tools that read only
NXmx can run on all of them. Every sweep becomes its own `<D>_NXS/data/<D>_<k>.nxs`:

* data already NXmx (dxtbx reads it with a `FormatNXmx` class) is used as it is: `<D>_NXS`
  points at the original files;
* HDF5 whose frames can be used as they are (whole-frame chunks, u16/u32 pixels, no filter or
  bitshuffle/LZ4), e.g. Eiger files that are not quite NXmx (36GK): a new master holding
  dxtbx's models of the sweep, with `entry/data/data` a virtual dataset over the original data
  files (relative paths; nothing is copied);
* everything else (CBF, SMV, ...): every image is read through dxtbx and written as
  bitshuffle/LZ4, in parallel (`--nproc`, `--compression`).

The masters hold dxtbx's view of the data (geometry, scan, trusted range, and the static mask as
`pixel_mask`), so they import as the originals do. Conversion uses the build in
`[defaults] convert_build`, which needs dxtbx's NXmxWriter with `compression=bslz4` and `nproc`
(dxtbx branch `nxmx-writer-bslz4`). `<D>_NXS/convert.json` records what was done (mode per sweep,
source files, timings, sizes, build, dxtbx commit); its presence is what makes `<D>_NXS` a
dataset for every other command, with `<D>`'s approach and arguments. `--force` converts again.
`bench datasets` lists them; warming the page cache also reads the files a linked master points at.

## Concepts

| | |
|---|---|
| **build** | how to get a DIALS environment: a shell `setup` line (`module load dials/nightly`, `source ~/dials/dials`). Captured once per run; `dials.version` and git commits of dials/dxtbx/cctbx are recorded. `--build NAME` or ad hoc `--build NAME --build-setup "source ..."`. |
| **approach** | the pipeline: ordered steps, each a command template and the output files it produces. `rotation` (the tldr.sh pipeline from the issue) and a starting-point `stills` (SSX) are defined. A dataset picks one with `approach = "..."`. |
| **dataset** | `<data_root>/<NAME>/data`; `import = "auto"` applies the HDRMX benchmark's fixed input rule. Extra per-step args: `args.integrate = "..."`. |
| **baseline run** | one approach on one dataset with one build on one host at one `nproc`. Repeat with `--repeat N`: reports use medians. |
| **test** | replaces one or more steps (`replace.<step> = "cmd"`) and runs `from`..`to` on top of a baseline run: earlier outputs are symlinked from the baseline, later steps rerun with the approach's own commands so effects propagate. Each step's outputs are compared with the same files of the baseline. A test with only `build`/`from`/`to` compares builds. Ad hoc: `./bench test --name X --replace 'find_spots=mxi ...' --to index 6DKM`. |

Named sets of datasets go in `[sets]` in bench.toml (e.g. `hdrmx-15-entry-subset`, the 15 rotation
datasets of dials/dials#3360); a set's name works wherever a command takes datasets.

Placeholders in commands: `{nproc}`, `{import_args}`, `{data}`, `{dataset}`.

## What is measured per step

Every process the step starts is tracked as one tree (new session; the harness is
a child subreaper, so orphaned workers such as forkserver children are counted).

| field | source | exact? |
|---|---|---|
| `wall_s` | monotonic clock | exact |
| `user_s`, `sys_s`, `cpu_s`, `cpu_util` (= busy cores) | wait4 rusage of every reaped process | exact |
| `peak_pss_bytes` | Σ PSS over the tree (`smaps_rollup`), sampled | sampled (0.5 s) |
| `peak_rss_sum_bytes` | Σ RSS over the tree (overcounts shared pages) | sampled |
| `max_rss_single_bytes` | largest single process (rusage) | exact |
| `io_rchar`/`io_wchar` | bytes through read/write syscalls, whole tree | exact |
| `io_read_bytes`/`io_write_bytes` | bytes that hit block storage (0 on many network filesystems) | exact |
| page faults, context switches, process/thread peaks, load average before | rusage, /proc | |
| `timeseries/<step>.tsv` | procs, threads, RSS, PSS, CPU %, I/O every sample | |

Hardware counters and memory system (whatever each host allows, probed per host and
recorded in `run.json` under `host.perf`; `perf = false` or `--no-perf` to switch off):

| field | source | scope |
|---|---|---|
| `perf.ipc`, instructions, cycles, cache / branch / dTLB misses | `perf stat` wrapping the step (counts children) | the step's processes; user space only where `perf_event_paranoid >= 2` |
| `perf.dram_read_bytes_est`, `dram_read_gbps_est` | last-level-cache misses × 64 B | the step's processes; reads only |
| `dram_system.dram_read_bytes` / `dram_write_bytes` | memory-controller counters (`uncore_imc`, or `perf_system_events`), `perf stat -a` alongside the step | whole machine; only where system-wide perf is allowed (paranoid ≤ 0, CAP_PERFMON, root) |
| `vm_system`: swap in/out, direct reclaim, major faults, NUMA misses, PSI memory stall (if enabled) | `/proc/vmstat`, `/proc/pressure/memory` deltas | whole machine |

On ws448 (paranoid 2, no PSI) the per-process counters and vmstat are collected; on a
host that allows more, the system-wide DRAM read/write traffic and kernel-mode counts
are collected too, with no configuration change.

Before a run the dataset is read once so steps start from a warm page cache
(`warm_cache = true`; `--no-warm` to skip). A step whose memory exceeds
`mem_limit_fraction` × RAM (or `--mem-limit GB`) is killed and the run marked failed.

## Accuracy

`compare/<step>.json` holds, for every output file, a verdict and the numbers behind it:

* `.refl`: rows matched positionally if identical, otherwise mutual nearest neighbours
  on observed (or predicted) centroids per imageset and panel; per-column max abs/rel
  differences; differing flag bits by name; intensity differences in units of the
  baseline σ (sum, prf, scale).
* `.expt`: every number in the JSON (identifiers ignored), plus space group, unit cell
  and misorientation per crystal.
* `.mtz`: column-by-column bit check; intensities on common reflections (merged first if
  unmerged): correlation and ΔI/σ.
* log statistics (spots found, % indexed, RMSDs, CC½, completeness, I/σ, Rpim, …) are
  compared as well.

Verdicts: **identical** (bitwise) < **equivalent** (≤ 1e-6 relative, ≤ 1e-3 σ) <
**minor** (≥ 99.5 % of rows match, median ≤ 0.05 σ) < **different**.

## Looking things up

* `./bench list [--dataset D] [--kind test] [--test T]` and `./bench show RUN`
* `./bench query "SELECT dataset, step, wall_s FROM steps JOIN runs USING (run_id) WHERE kind='baseline'"`
  (tables `runs`, `steps`, `comparisons`)
* everything is in `results/runs/<run>/`: `run.json` (host, build, settings, import args),
  `steps/*.json`, `compare/*.json`, `logs/`, `timeseries/`, `work/` (the DIALS directory).
  `results/index.sqlite` is an index of those files: `./bench reindex` rebuilds it, which
  is also how runs copied from other machines are merged in.

## Reports

* `./bench report [DATASETS] [--tests a,b] [--host H] [--format html|md] -o report.html`: the full
  report. Per dataset: host/build/import details; every metric per step for the baseline and each
  test (wall, user/sys CPU, busy cores, peak PSS / Σ RSS / largest process, read()/write() bytes,
  disk read/write); then per test and step, each output file's verdict with full details
  (row matching, per-column differences, differing flag bits, ΔI/σ distribution, unit cell and
  orientation side by side, MTZ intensity agreement) and log statistics before/after. In HTML,
  steps that are not identical are expanded.
  The HTML version also has per-step time-series charts (busy cores, memory, read and write rate;
  baseline and tests overlaid, hover for values).
* `./bench table [DATASETS] [--tests a,b] [--host H] [--format md|csv|html] [-o FILE] [--all-steps]`:
  each step's baseline row followed by each test's row: wall, Δ, speedup, CPU, peak memory,
  I/O, n, accuracy verdict + summary; then each test's total over its steps.
* `./bench dumbbell -o out.svg [--chart METRIC[:STEP] ...] [--tests a,b] [DATASETS]`: one row per
  dataset, baseline dot vs each test's dot with "a → b" on the right, like the plots in
  dials/dials#3360. Metrics: `wall`, `cpu`, `mem` (peak PSS), `read`, `write`, `dram`; without a step
  the value is for the whole pipeline with the test applied (test steps replace the baseline's).
  Default: `--chart wall --chart mem:integrate`. Time charts sort fastest first, the others largest first.
* `./bench hosts [--by host|build|nproc]`: baseline timings side by side, e.g. x86 workstation
  vs a large ARM machine, with ratios.
* `./bench svg -o out.svg [--scale uniform|time|sqrt] [--metric wall|cpu]`: per dataset, the
  baseline as a stick with each step's time and memory above it; each test branches off
  at its first step and continues for the steps it ran, with times, speedups and memory
  deltas coloured (green better, red worse) and an accuracy dot per step. Hover for details.

## What is recorded about the machine

Every `run.json` has `host`: hostname and label, architecture, CPU model, sockets, physical
cores, logical CPUs, CPUs usable by the run, SMT, max clock, cache sizes, ISA extensions
(AVX2/AVX-512/SVE/…), NUMA nodes, RAM, swap, cgroup memory/CPU limits (e.g. under Slurm),
OS, kernel, frequency governor, Slurm job, Python, and the perf counters available. Also
`conditions` at the start of the run: load average, available memory, page cache, users
logged in. `./bench hostinfo` prints the host part.

## Moving and merging results

The index (`index.sqlite`) is only a lookup table over the run directories and stores
paths relative to the results directory, so a results directory can be moved or copied
as a whole. To bring runs from another machine:

```
other$ ./bench export -o other.tar.gz [--host H] [--dataset D] [--runs a,b] [--with-work]
here$  ./bench import other.tar.gz [more.tar.gz ...]     # or: ./bench import /path/to/other/results
```

Run ids are unique (timestamp-host-dataset-kind), so merging only copies runs that are not
present yet (re-importing is a no-op; a same-id run with different content is reported and
skipped). Exporting a test includes its baseline. `work/` (DIALS outputs) is left out
unless `--with-work`; it is only needed to run new tests on top of those baselines or to
recompare. Reports then show every host side by side (`./bench hosts`).

## Other machines and Slurm

Copy or mount this directory and the data, adjust `[paths]` (or `HDRBENCH_RESULTS`) and
`[builds.*]`, then run as usual; `--host-label` (or `HDRBENCH_HOST`) names the machine.
`./bench submit --profile P -- baseline [ARGS] [DATASETS]` writes one sbatch script per
dataset from `[slurm.P]` and submits it (`--dry-run` to only write). Results from
elsewhere: copy `results/runs/<run>` directories in and `./bench reindex`.

Tests are matched to baselines on the same host, approach and `nproc` (latest complete
one, or `--baseline RUN`); timings are only compared within one host.
