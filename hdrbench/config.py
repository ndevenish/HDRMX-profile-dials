"""Load bench.toml and resolve datasets, approaches, builds and tests."""

from __future__ import annotations

import json
import os
import re
import shlex
import tomllib
from dataclasses import dataclass, field

from .inputs import find_inputs

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class Step:
    name: str
    cmd: str
    outputs: list[str] = field(default_factory=list)


class ConfigError(Exception):
    pass


class Config:
    def __init__(self, path: str | None = None):
        self.path = os.path.abspath(path or os.environ.get("HDRBENCH_CONFIG") or os.path.join(HERE, "bench.toml"))
        with open(self.path, "rb") as f:
            self.raw = tomllib.load(f)
        base = os.path.dirname(self.path)
        paths = self.raw.get("paths", {})
        self.data_root = os.path.normpath(os.path.join(base, paths.get("data_root", "..")))
        self.results = os.path.normpath(os.path.join(base, os.environ.get("HDRBENCH_RESULTS") or paths.get("results", "results")))
        self.defaults = self.raw.get("defaults", {})
        self.builds = self.raw.get("builds", {})
        self.approaches = self.raw.get("approaches", {})
        self.datasets = self.raw.get("datasets", {})
        self.tests = self.raw.get("tests", {})
        self.slurm = self.raw.get("slurm", {})
        self.sets = self.raw.get("sets", {})
        self.converted = self._converted_datasets()

    def _converted_datasets(self) -> dict[str, dict]:
        """<D>_NXS for every dataset D with <data_root>/<D>_NXS/convert.json (`bench convert`):
        D's settings with the converted data, so every command takes it as a dataset."""
        out = {}
        for name, d in self.datasets.items():
            nxs = f"{name}_NXS"
            report = os.path.join(self.data_root, nxs, "convert.json")
            if nxs in self.datasets or not os.path.exists(report):
                continue
            with open(report) as f:
                rep = json.load(f)
            c = {k: v for k, v in d.items() if k not in ("source", "link", "import", "data")}
            c["data"] = rep["data"]
            c["converted_from"] = name
            c["extra_files"] = rep.get("extra_files", [])
            c["note"] = f"NXmx of {name} ({rep['mode']}); {d.get('note', '')}"
            out[nxs] = c
        return out

    # ------------------------------------------------------------ lookups
    def default(self, key, fallback=None):
        return self.defaults.get(key, fallback)

    def dataset_names(self) -> list[str]:
        """The datasets in bench.toml (the default when a command names none)."""
        return list(self.datasets)

    def expand_sets(self, names: list[str]) -> list[str]:
        """Replace each [sets] name with its datasets, keeping order and dropping repeats."""
        out: list[str] = []
        for n in names:
            for d in self.sets.get(n, [n]):
                if d not in out:
                    out.append(d)
        return out

    def converted_names(self) -> list[str]:
        """The <D>_NXS datasets made by `bench convert`, in bench.toml order."""
        return list(self.converted)

    def dataset(self, name: str) -> dict:
        if name in self.datasets:
            return self.datasets[name]
        if name in self.converted:
            return self.converted[name]
        hint = f" (run `bench convert {name[:-4]}`)" if name.endswith("_NXS") and name[:-4] in self.datasets else ""
        raise ConfigError(f"unknown dataset {name!r}{hint}; known: {', '.join([*self.datasets, *self.converted])}")

    def extra_files(self, dataset: str) -> list[str]:
        """Files outside the data directory that a dataset reads (the original data behind
        the linked masters of a conversion)."""
        return list(self.dataset(dataset).get("extra_files", []))

    def approach_name(self, dataset: str, override: str | None = None) -> str:
        return override or self.dataset(dataset).get("approach") or self.default("approach", "rotation")

    def steps(self, approach: str) -> list[Step]:
        if approach not in self.approaches:
            raise ConfigError(f"unknown approach {approach!r}")
        return [Step(s["name"], s["cmd"], list(s.get("outputs", []))) for s in self.approaches[approach]["steps"]]

    def build_setup(self, name: str) -> str:
        if name not in self.builds:
            raise ConfigError(f"unknown build {name!r}; add [builds.{name}] setup = \"...\" to {self.path}, or use --build-setup")
        return self.builds[name]["setup"]

    def test(self, name: str) -> dict:
        if name not in self.tests:
            raise ConfigError(f"unknown test {name!r}; known: {', '.join(self.tests) or '(none)'}")
        return self.tests[name]

    def data_dir(self, dataset: str) -> str:
        d = self.dataset(dataset)
        return os.path.normpath(os.path.join(self.data_root, d.get("data", os.path.join(dataset, "data"))))

    def import_args(self, dataset: str) -> list[str]:
        d = self.dataset(dataset)
        spec = d.get("import", "auto")
        if spec == "auto":
            # a conversion used as-is has the original's data directory: same rule, same entry name
            args = find_inputs(self.data_dir(dataset), d.get("converted_from", dataset))
            if not args:
                raise ConfigError(f"{dataset}: no importable images found under {self.data_dir(dataset)}")
            return args
        return list(spec) if isinstance(spec, list) else shlex.split(spec)


_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render(cmd: str, values: dict[str, str]) -> str:
    """Substitute {name} placeholders that are known; leave other braces alone."""
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), cmd)


def plan_test(steps: list[Step], test: dict) -> tuple[int, int, dict[str, str]]:
    """-> (first index, last index, replacements) for a test definition."""
    names = [s.name for s in steps]
    repl = dict(test.get("replace", {}))
    for k in repl:
        if k not in names:
            raise ConfigError(f"test replaces unknown step {k!r}; steps are {names}")
    idx = [names.index(k) for k in repl]
    first = names.index(test["from"]) if "from" in test else (min(idx) if idx else None)
    last = names.index(test["to"]) if "to" in test else (max(idx) if idx else None)
    if first is None or last is None:
        raise ConfigError("a test needs replace.<step>, or from/to")
    if first > last:
        raise ConfigError("from is after to")
    # Replacements outside from..to are not run (e.g. a full-pipeline test run --from a later step).
    repl = {k: v for k, v in repl.items() if first <= names.index(k) <= last}
    return first, last, repl
