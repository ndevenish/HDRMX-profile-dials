"""Fetch the datasets from their public repositories and verify them.

    bench download [DATASETS]          fetch what is missing or does not verify, unpack, verify
    bench download --verify-only       only verify what is on disk
    bench manifest [DATASETS]          (re)write manifests/<DATASET>.sha256 from what is on disk

Verification:
  * manifests/<DATASET>.sha256 (committed with this tool, `sha256sum -c` format): every
    file of the unpacked dataset, as first downloaded for the benchmark;
  * where the repository publishes checksums, those too: Zenodo md5 (checked during the
    download), SBGrid files.sha (sha1, checked on disk).
Repositories (datasets.<NAME>.source in bench.toml): proteindiffraction, sbgrid, zenodo, mxrdr.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFESTS = os.path.join(HERE, "manifests")
UA = "hdrbench-downloader"
ARCHIVE = re.compile(r"\.(tar|tar\.gz|tgz|tz|tar\.bz2|tbz2?|tar\.xz|txz|tar\.zst|zip)$", re.I)
SKIP = re.compile(r"(^|/)\.hdrbench-")  # our own bookkeeping files inside data dirs


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


# ------------------------------------------------------------------ hashing
def _hash(path: str, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb", buffering=0) as f:
        while blk := f.read(1 << 24):
            h.update(blk)
    return h.hexdigest()


def _files(data_dir: str) -> list[str]:
    out = []
    for dp, dn, fn in os.walk(data_dir):
        dn.sort()
        for f in sorted(fn):
            rel = os.path.relpath(os.path.join(dp, f), data_dir)
            if not SKIP.search(rel):
                out.append(rel)
    return out


def _hash_all(data_dir: str, rels: list[str], jobs: int, algo: str = "sha256") -> dict[str, str]:
    with ThreadPoolExecutor(jobs) as ex:
        return dict(zip(rels, ex.map(lambda r: _hash(os.path.join(data_dir, r), algo), rels)))


def manifest_path(ds: str) -> str:
    return os.path.join(MANIFESTS, f"{ds}.sha256")


def read_manifest(ds: str) -> dict[str, str] | None:
    p = manifest_path(ds)
    if not os.path.exists(p):
        return None
    out = {}
    # newline="": split on \n only, so a file name holding \r (1VQR has one named "\r")
    # survives; universal newlines would split the line there.
    with open(p, newline="") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                h, _, rel = line.rstrip("\n").partition("  ")
                out[rel] = h
    return out


def write_manifest(cfg, ds: str, jobs: int) -> str:
    d = cfg.data_dir(ds)
    rels = _files(d)
    if not rels:
        raise SystemExit(f"{ds}: no files under {d}")
    t0 = time.monotonic()
    hashes = _hash_all(d, rels, jobs)
    size = sum(os.path.getsize(os.path.join(d, r)) for r in rels)
    os.makedirs(MANIFESTS, exist_ok=True)
    with open(manifest_path(ds), "w", newline="") as f:
        f.write(f"# {ds}: {len(rels)} files, {size} bytes, sha256 of the unpacked data as downloaded "
                f"{time.strftime('%Y-%m-%d')}\n")
        for r in rels:
            f.write(f"{hashes[r]}  {r}\n")
    return f"{ds}: {len(rels)} files, {size / 1e9:.2f} GB hashed in {time.monotonic() - t0:.0f} s"


# ------------------------------------------------------------------ verification
def _sbgrid_check(d: str, jobs: int) -> tuple[int, list[str]]:
    """SBGrid ships files.sha (sha1, paths relative to the deposition root)."""
    p = os.path.join(d, "files.sha")
    if not os.path.exists(p):
        return 0, []
    want = {}
    for line in open(p):
        m = re.match(r"([0-9a-f]{40})\s+\*?(.+)$", line.strip())
        if m:
            want[os.path.normpath(m.group(2))] = m.group(1)
    got = _hash_all(d, [r for r in want if os.path.exists(os.path.join(d, r))], jobs, "sha1")
    bad = [r for r, h in want.items() if got.get(r) != h]
    return len(want), bad


def verify(cfg, ds: str, jobs: int) -> tuple[bool, str]:
    d = cfg.data_dir(ds)
    man = read_manifest(ds)
    if not os.path.isdir(d):
        return False, "not downloaded"
    if man is None:
        return False, f"no manifest ({manifest_path(ds)}); run `bench manifest {ds}`"
    have = set(_files(d))
    missing = sorted(set(man) - have)
    extra = sorted(have - set(man))
    present = [r for r in man if r in have]
    got = _hash_all(d, present, jobs)
    bad = sorted(r for r in present if got[r] != man[r])
    parts = [f"{len(man) - len(missing) - len(bad)}/{len(man)} files match manifest"]
    if missing:
        parts.append(f"{len(missing)} missing (e.g. {missing[0]})")
    if bad:
        parts.append(f"{len(bad)} differ (e.g. {bad[0]})")
    if extra:
        parts.append(f"{len(extra)} extra files not in manifest (e.g. {extra[0]})")
    ok = not missing and not bad
    if cfg.dataset(ds).get("source") == "sbgrid":
        n, sb_bad = _sbgrid_check(d, jobs)
        if n:
            parts.append(f"SBGrid files.sha: {n - len(sb_bad)}/{n} ok")
            ok = ok and not sb_bad
    return ok, "; ".join(parts)


# ------------------------------------------------------------------ fetching
def _curl_args() -> list[str]:
    curl = shutil.which("curl") or "curl"
    args = [curl, "-sS", "-f", "-L", "-C", "-", "--retry", "8", "--retry-delay", "30", "-A", UA]
    v = subprocess.run([curl, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"curl (\d+)\.(\d+)", v)
    if m and (int(m.group(1)), int(m.group(2))) >= (7, 71):
        args.insert(-2, "--retry-all-errors")
    return args


def _run(cmd: list[str]) -> None:
    log("  $ " + " ".join(cmd))
    p = subprocess.run(cmd)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} failed with exit code {p.returncode}")


def _get_text(url: str) -> str:
    p = subprocess.run(_curl_args()[:1] + ["-sS", "-f", "-L", "--retry", "5", "-A", UA, url],
                       capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"could not fetch {url}: {p.stderr.strip()}")
    return p.stdout


def _md5(path):
    return _hash(path, "md5")


def _match(pattern: str, link: str) -> str:
    m = re.search(pattern, link)
    if not m:
        raise RuntimeError(f"cannot parse link {link!r}")
    return m.group(1)


def fetch(source: str, link: str, dest: str) -> None:
    curl = _curl_args()
    if source == "sbgrid":
        n = _match(r"(\d+)/?$", link)
        _run(["rsync", "-a", "--partial", "--timeout=600", f"rsync://data.sbgrid.org/10.15785/SBGRID/{n}/", dest + "/"])
    elif source == "zenodo":
        rec = _match(r"(\d+)/?$", link)
        meta = json.loads(_get_text(f"https://zenodo.org/api/records/{rec}"))
        for f in meta["files"]:
            out = os.path.join(dest, f["key"])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            want = f.get("checksum", "").replace("md5:", "")
            if not (os.path.exists(out) and os.path.getsize(out) == f["size"] and (not want or _md5(out) == want)):
                _run(curl + ["-o", out, f["links"]["self"]])
            if want and _md5(out) != want:
                raise RuntimeError(f"md5 mismatch for {f['key']} (Zenodo checksum)")
            log(f"  {f['key']}: Zenodo md5 ok")
    elif source == "proteindiffraction":
        page = _get_text(link)
        urls = sorted(set(re.findall(r'href="(https?://data\.proteindiffraction\.org/[^"]+)"', page)))
        if not urls:
            raise RuntimeError(f"no data links on {link}")
        for u in urls:
            _run(curl + ["-o", os.path.join(dest, u.rstrip("/").split("/")[-1]), u])
    elif source == "mxrdr":
        doi = _match(r"(10\.\d+/.+)$", link)
        base = "https://mxrdr.icm.edu.pl"
        meta = json.loads(_get_text(f"{base}/api/datasets/:persistentId/?persistentId=doi:{doi}"))
        for f in meta["data"]["latestVersion"]["files"]:
            df = f["dataFile"]
            out = os.path.join(dest, f.get("directoryLabel", ""), df["filename"])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            if not (os.path.exists(out) and os.path.getsize(out) == df.get("filesize", -1)):
                _run(curl + ["-o", out, f"{base}/api/access/datafile/{df['id']}?format=original"])
            ck = df.get("checksum") or {}
            if ck.get("type", "").upper() == "MD5" and _md5(out) != ck.get("value"):
                raise RuntimeError(f"md5 mismatch for {df['filename']} (MX-RDR checksum)")
    else:
        raise RuntimeError(f"unknown source {source!r}")


def unpack(dest: str) -> None:
    """Extract every archive next to itself and delete it; repeat for nested archives."""
    for _ in range(5):
        found = [os.path.join(dp, f) for dp, _, fn in os.walk(dest) for f in fn if ARCHIVE.search(f)]
        if not found:
            return
        for a in sorted(found):
            d = os.path.dirname(a)
            log(f"  unpacking {os.path.relpath(a, dest)}")
            if a.lower().endswith(".zip"):
                _run(["unzip", "-q", "-n", a, "-d", d])
            else:
                _run(["tar", "--no-same-owner", "-xf", a, "-C", d])
            os.remove(a)


def download(cfg, args) -> int:
    datasets = args.datasets or cfg.dataset_names()
    jobs = args.jobs
    results = {}
    for ds in datasets:
        conf = cfg.dataset(ds)
        d = cfg.data_dir(ds)
        if os.path.isdir(d) and not args.force:
            log(f"{ds}: verifying existing data")
            ok, msg = verify(cfg, ds, jobs)
            log(f"{ds}: {'OK' if ok else 'FAILED'}: {msg}")
            if ok or args.verify_only:
                results[ds] = (ok, msg)
                continue
            log(f"{ds}: fetching again (existing partial files are resumed)")
        elif args.verify_only:
            results[ds] = (False, "not downloaded")
            log(f"{ds}: not downloaded")
            continue
        if not conf.get("source") or not conf.get("link"):
            results[ds] = (False, "no source/link in bench.toml")
            continue
        os.makedirs(d, exist_ok=True)
        try:
            log(f"{ds}: downloading from {conf['source']} ({conf['link']})")
            fetch(conf["source"], conf["link"], d)
            unpack(d)
            ok, msg = verify(cfg, ds, jobs)
        except Exception as e:  # noqa: BLE001
            ok, msg = False, f"download failed: {e}"
        results[ds] = (ok, msg)
        log(f"{ds}: {'OK' if ok else 'FAILED'}: {msg}")
    print()
    for ds, (ok, msg) in results.items():
        print(f"{ds:6} {'OK    ' if ok else 'FAILED'} {msg}")
    return 0 if all(ok for ok, _ in results.values()) else 1


def manifest(cfg, args) -> int:
    for ds in args.datasets or cfg.dataset_names():
        if os.path.exists(manifest_path(ds)) and not args.overwrite:
            log(f"{ds}: manifest exists (use --overwrite to replace)")
            continue
        log(write_manifest(cfg, ds, args.jobs))
    return 0
