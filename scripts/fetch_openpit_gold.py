# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Fetch and SHA256-verify the Gunung Kencana synthetic open-pit gold dataset.

Source:
  Orebit Open-Pit Datasets, ``04-emas-open-pit`` (Gunung Kencana Au-Ag, EPSG:32748, MSL)
  https://github.com/ghoziankarami/orebit-datasets/tree/main/04-emas-open-pit
  License: Creative Commons Attribution 4.0 International (CC BY 4.0)

Raw dataset files are never committed to Git; this script resolves ``block_model.csv``
and ``surface_topo.dxf`` from ``--source-dir``, a sibling ``orebit-datasets`` checkout, or
GitHub raw URLs, verifies exact SHA-256 digests, and places them into ``<project-dir>/data/``.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT_DIR = ROOT / "projects" / "openpit_gold"

REMOTE_BASES = (
    "https://raw.githubusercontent.com/ghoziankarami/orebit-datasets/main/04-emas-open-pit",
    "https://raw.githubusercontent.com/ghoziankarami/orebit-datasets/feat/open-pit-surface-blockmodels/04-emas-open-pit",
)

EXPECTED_FILES: dict[str, str] = {
    "block_model.csv": "dcee87b2c2c01c1972e73cd8baad66c618892f2be64cc1b320975edc0a8f9dcd",
    "surface_topo.dxf": "7bd26b536c22467682f0cb43be3ca4c3e9c13e557bc77667f51849680a439157",
}


def sha256_file(path: Path) -> str:
    """Return lowercase hexadecimal SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65_536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sibling_dirs() -> tuple[Path, ...]:
    return (
        ROOT.parent / "orebit-datasets-openpit" / "04-emas-open-pit",
        ROOT.parent / "orebit-datasets" / "04-emas-open-pit",
    )


def _copy_verified(src: Path, dest: Path, expected_sha256: str) -> str:
    actual = sha256_file(src)
    if actual != expected_sha256:
        raise ValueError(f"SHA256 mismatch for {src}: expected {expected_sha256}, got {actual}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dest.resolve():
        return actual
    tmp = dest.with_name(f".{dest.name}.tmp")
    shutil.copy2(src, tmp)
    tmp.replace(dest)
    return actual


def _download_verified(urls: tuple[str, ...], dest: Path, expected_sha256: str, timeout: float = 30.0) -> tuple[str, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    errors: list[str] = []
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PitOpt-Gold-Fetcher/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
                shutil.copyfileobj(resp, out)
            actual = sha256_file(tmp)
            if actual != expected_sha256:
                tmp.unlink(missing_ok=True)
                raise ValueError(f"SHA256 mismatch from {url}: expected {expected_sha256}, got {actual}")
            tmp.replace(dest)
            return actual, url
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as exc:
            tmp.unlink(missing_ok=True)
            errors.append(f"{url}: {exc}")
    raise ConnectionError(f"Unable to fetch {dest.name} from any configured source:\n  " + "\n  ".join(errors))


def _resolve_local_dir(source_dir: Path | None) -> Path | None:
    if source_dir is not None:
        resolved = Path(source_dir).resolve()
        if not resolved.is_dir():
            raise FileNotFoundError(f"Source directory does not exist: {resolved}")
        return resolved
    for candidate in _sibling_dirs():
        if candidate.is_dir() and all((candidate / name).is_file() for name in EXPECTED_FILES):
            return candidate.resolve()
    return None


def prepare_openpit_gold_data(
    project_dir: Path = DEFAULT_PROJECT_DIR,
    *,
    source_dir: Path | None = None,
    remote_bases: tuple[str, ...] = REMOTE_BASES,
    force: bool = False,
    quiet: bool = False,
    timeout: float = 30.0,
) -> dict:
    """Resolve, SHA256-verify, and install ``04-emas-open-pit`` files into ``<project_dir>/data/``."""
    from pitopt.ui.onboard import inspect_csv

    data_dir = Path(project_dir) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    local_dir = _resolve_local_dir(source_dir)

    digests: dict[str, str] = {}
    sources: dict[str, str] = {}
    for filename, expected_sha in EXPECTED_FILES.items():
        dest = data_dir / filename
        if dest.is_file() and not force and source_dir is None:
            actual = sha256_file(dest)
            if actual == expected_sha:
                digests[filename] = actual
                sources[filename] = f"cached:{dest}"
                continue

        if local_dir is not None:
            src = local_dir / filename
            if not src.is_file():
                raise FileNotFoundError(f"Missing expected dataset file: {src}")
            digests[filename] = _copy_verified(src, dest, expected_sha)
            sources[filename] = str(src)
        else:
            urls = tuple(f"{base.rstrip('/')}/{filename}" for base in remote_bases)
            actual, used_url = _download_verified(urls, dest, expected_sha, timeout=timeout)
            digests[filename] = actual
            sources[filename] = used_url

    csv_path = data_dir / "block_model.csv"
    info = inspect_csv(csv_path)
    if not info.get("regular"):
        raise ValueError(f"block_model.csv failed regular-grid check: {info.get('warnings')}")

    summary = {
        "data_dir": str(data_dir),
        "files": {name: str(data_dir / name) for name in EXPECTED_FILES},
        "sha256": digests,
        "sources": sources,
        "inspect": {
            "rows": info["rows"],
            "regular": info["regular"],
            "spacing": info["spacing"],
            "warnings": info["warnings"],
        },
    }
    if not quiet:
        for filename, digest in digests.items():
            print(f"Verified {filename:18s} SHA256: {digest} ({sources[filename]})")
        print(
            f"PitOpt inspect_csv            : rows={info['rows']:,}, "
            f"regular={info['regular']}, spacing={info['spacing']}, warnings={len(info['warnings'])}"
        )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", type=Path, default=DEFAULT_PROJECT_DIR, help="target project directory")
    parser.add_argument(
        "--source-dir",
        type=Path,
        help="optional local 04-emas-open-pit directory containing block_model.csv and surface_topo.dxf",
    )
    parser.add_argument("--force", action="store_true", help="re-copy or re-download even if data/ already matches SHA256")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    try:
        prepare_openpit_gold_data(
            args.project_dir.resolve(),
            source_dir=args.source_dir,
            force=args.force,
            quiet=args.quiet,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
