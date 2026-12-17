"""`bench convert`: make an NXmx copy of datasets, <data_root>/<D>_NXS.

Each sweep becomes its own .nxs: HDF5 frame data that can be used as it is gets a new
master pointing at it (a virtual dataset), anything else is read and written as
bitshuffle/LZ4 (hdrbench/convert_nxmx.py, under the convert build's python).  Data that
is NXmx already is used as it is.  <data_root>/<D>_NXS/convert.json records what was
done; its presence makes dataset <D>_NXS available to every other command (config.py).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

from .config import Config, ConfigError
from .envinfo import capture_env

PKG = os.path.dirname(os.path.abspath(__file__))


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def _python(env: dict) -> str:
    path = env.get("PATH", "")
    py = shutil.which("dials.python", path=path) or shutil.which("python", path=path)
    if not py:
        raise ConfigError("no dials.python or python on PATH after the build setup")
    return py


def _run(cmd: list[str], env: dict, cwd: str, logfile) -> int:
    p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert p.stdout is not None
    for line in p.stdout:
        logfile.write(line)
        logfile.flush()
        print("  " + line, end="", flush=True)
    return p.wait()


def convert(cfg: Config, args) -> int:
    name = args.build or cfg.default("convert_build") or cfg.default("build", "nightly")
    setup = args.build_setup or cfg.build_setup(name)
    log(f"build {name}: {setup}")
    env = capture_env(setup)
    py = _python(env)
    if not shutil.which("dials.import", path=env.get("PATH", "")):
        raise ConfigError(f"build {name}: dials.import not found on PATH after setup")
    nproc = args.nproc or cfg.default("nproc")
    datasets = args.datasets or cfg.dataset_names()
    failed = []
    for ds in datasets:
        if ds.endswith("_NXS"):
            raise ConfigError(f"{ds}: name the original dataset, not its conversion")
        cfg.dataset(ds)
        root = os.path.join(cfg.data_root, f"{ds}_NXS")
        report_path = os.path.join(root, "convert.json")
        if os.path.exists(report_path) and not args.force:
            log(f"{ds}: already converted ({report_path}); --force to redo")
            continue
        out_dir = os.path.join(root, "data")
        if os.path.exists(report_path):
            # --force: remove only what a previous conversion wrote
            with open(report_path) as f:
                old = json.load(f)
            for s in old.get("sweeps", []):
                p = os.path.join(out_dir, s["file"])
                if os.path.exists(p):
                    os.remove(p)
            os.remove(report_path)
        work = os.path.join(root, "work")
        os.makedirs(work, exist_ok=True)
        import_args = cfg.import_args(ds)
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        t0 = time.monotonic()
        log(f"{ds}: dials.import {' '.join(import_args)}")
        with open(os.path.join(root, "convert.log"), "w") as lf:
            rc = _run(["dials.import", *import_args, "output.experiments=imported.expt"], env, work, lf)
            if rc == 0:
                log(f"{ds}: converting to {out_dir}")
                cmd = [py, os.path.join(PKG, "convert_nxmx.py"), "--expt", os.path.join(work, "imported.expt"),
                       "--out-dir", out_dir, "--name", ds, "--report", os.path.join(work, "report.json"),
                       "--compression", args.compression]
                if nproc:
                    cmd += ["--nproc", str(nproc)]
                rc = _run(cmd, env, work, lf)
        if rc != 0:
            log(f"{ds}: FAILED (exit {rc}); see {root}/convert.log")
            failed.append(ds)
            continue
        with open(os.path.join(work, "report.json")) as f:
            report = json.load(f)
        data = cfg.data_dir(ds) if report["mode"] == "as-is" else out_dir
        report.update({
            "dataset": ds,
            "data": os.path.relpath(data, cfg.data_root),
            "import_args": import_args,
            "build": {"name": name, "setup": setup, "python": py},
            "started": started,
            "seconds": round(time.monotonic() - t0, 1),
        })
        tmp = report_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(report, f, indent=1)
        os.replace(tmp, report_path)
        shutil.rmtree(work, ignore_errors=True)
        sweeps = report.get("sweeps", [])
        written = sum(s.get("bytes_written", 0) for s in sweeps)
        log(f"{ds}: {report['mode']}, {len(sweeps)} file(s), {written / 1e9:.1f} GB, {report['seconds']} s "
            f"-> dataset {ds}_NXS")
    if failed:
        log(f"failed: {' '.join(failed)}")
    return 1 if failed else 0
