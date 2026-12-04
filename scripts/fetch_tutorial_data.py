# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Download, SHA256-verify, and convert the MineLib ``marvin`` dataset for the PitOpt tutorial.

Source:
  MineLib (Espinoza, Goycoolea, Moreno & Newman, 2013), ``marvin`` Cu-Au deposit
  https://minelib.org/v1/marvin.xhtml
  License: Creative Commons Attribution-ShareAlike 3.0 Unported (CC BY-SA 3.0)

Raw MineLib files are never committed to Git; this script fetches ``marvin.blocks`` into
``<project-dir>/raw/marvin.blocks``, checks its SHA256 digest, and converts it into a
PitOpt-ready metric block model CSV at ``<project-dir>/data/marvin_blocks.csv``.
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

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT_DIR = ROOT / "projects" / "tutorial_marvin"

PRIMARY_URL = "https://minelib.org/v1/data/marvin.blocks"
MIRROR_URL = "https://raw.githubusercontent.com/douglasmazzinghy/2026-MME/main/06_marvin/marvin.blocks"
EXPECTED_SHA256 = "3d83fa827faf90ec5e71dd8b0d83ec4928052e1881a00f78d3eadbe64dd83538"
EXPECTED_BLOCKS = 53_271
BLOCK_SIZE_M = 30.0
BLOCK_VOLUME_M3 = BLOCK_SIZE_M**3
BASE_WASTE_TONN = 61_200.012
BASE_WASTE_DENSITY = BASE_WASTE_TONN / BLOCK_VOLUME_M3

MARVIN_COLS = ["id", "x", "y", "z", "tonn", "au_ppm", "cu_pct", "proc_profit"]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65_536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_marvin_blocks(
    raw_path: Path,
    *,
    urls: tuple[str, ...] = (PRIMARY_URL, MIRROR_URL),
    expected_sha256: str = EXPECTED_SHA256,
    force: bool = False,
    timeout: float = 30.0,
) -> tuple[Path, str]:
    """Download ``marvin.blocks`` (or reuse verified local copy) and verify SHA256."""
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    if raw_path.is_file() and not force:
        actual = sha256_file(raw_path)
        if actual == expected_sha256:
            return raw_path, actual

    errors: list[str] = []
    tmp_path = raw_path.with_suffix(".blocks.tmp")
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PitOpt-Tutorial-Fetcher/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out:
                shutil.copyfileobj(resp, out)
            actual = sha256_file(tmp_path)
            if actual != expected_sha256:
                tmp_path.unlink(missing_ok=True)
                raise ValueError(
                    f"SHA256 mismatch from {url}: expected {expected_sha256}, got {actual}"
                )
            tmp_path.replace(raw_path)
            return raw_path, actual
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            tmp_path.unlink(missing_ok=True)
            errors.append(f"{url}: {exc}")

    raise ConnectionError("Unable to download marvin.blocks from any configured source:\n  " + "\n  ".join(errors))


def convert_marvin_to_csv(raw_path: Path, csv_path: Path) -> dict:
    """Convert MineLib ``marvin.blocks`` into PitOpt CSV with exact tonnage conservation."""
    df = pd.read_csv(raw_path, sep=r"\s+", header=None, names=MARVIN_COLS)
    if len(df) != EXPECTED_BLOCKS:
        raise ValueError(f"Expected {EXPECTED_BLOCKS} blocks in {raw_path.name}, got {len(df)}")
    if (df["tonn"] <= 0).any():
        raise ValueError("Found non-positive block tonnage in marvin.blocks")

    # MineLib marvin uses 30x30x30 m blocks (z=0 at bottom, z=16 at surface peak).
    # Surface blocks cut by topography carry tonn < 61,200.012 t; preserve exact block tonnage
    # by assigning partial VOLUME at the base waste density (2.266667 t/m3), and full
    # 27,000 m3 volume with rock density (tonn / 27,000) for intact subsurface blocks.
    partial = df["tonn"].to_numpy(dtype=float) < BASE_WASTE_TONN
    tonn = df["tonn"].to_numpy(dtype=float)
    volume = np.where(partial, tonn / BASE_WASTE_DENSITY, BLOCK_VOLUME_M3)
    density = tonn / volume

    out = pd.DataFrame(
        {
            "X": df["x"].to_numpy(dtype=float) * BLOCK_SIZE_M + BLOCK_SIZE_M / 2.0,
            "Y": df["y"].to_numpy(dtype=float) * BLOCK_SIZE_M + BLOCK_SIZE_M / 2.0,
            "Z": df["z"].to_numpy(dtype=float) * BLOCK_SIZE_M + BLOCK_SIZE_M / 2.0,
            "DENSITY": np.round(density, 6),
            "VOLUME": np.round(volume, 4),
            "AU_PCT": np.round(df["au_ppm"].to_numpy(dtype=float) / 10_000.0, 10),
            "CU_PCT": np.round(df["cu_pct"].to_numpy(dtype=float), 8),
        }
    )

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_csv = csv_path.with_suffix(".csv.tmp")
    header_comments = (
        "# Source: MineLib marvin (Espinoza, Goycoolea, Moreno & Newman, 2013; CC BY-SA 3.0)\n"
        "# CRS: MineLib local grid (30x30x30 m) | Vertical_datum: Local bench index * 30 m\n"
    )
    with tmp_csv.open("w", encoding="utf-8", newline="") as handle:
        handle.write(header_comments)
        out.to_csv(handle, index=False)
    tmp_csv.replace(csv_path)

    return {
        "blocks": int(len(out)),
        "total_tonnes": float(tonn.sum()),
        "total_volume_m3": float(out["VOLUME"].sum()),
        "au_ppm_max": float(df["au_ppm"].max()),
        "cu_pct_max": float(df["cu_pct"].max()),
        "csv_path": str(csv_path),
    }


def prepare_tutorial_data(
    project_dir: Path = DEFAULT_PROJECT_DIR,
    *,
    source_file: Path | None = None,
    urls: tuple[str, ...] = (PRIMARY_URL, MIRROR_URL),
    force: bool = False,
    quiet: bool = False,
) -> dict:
    """Fetch/verify ``marvin.blocks``, convert to ``data/marvin_blocks.csv``, and run PitOpt ``inspect_csv``."""
    from pitopt.ui.onboard import inspect_csv

    raw_path = project_dir / "raw" / "marvin.blocks"
    csv_path = project_dir / "data" / "marvin_blocks.csv"

    if source_file is not None:
        src = Path(source_file).resolve()
        digest = sha256_file(src)
        if digest != EXPECTED_SHA256:
            raise ValueError(f"SHA256 mismatch for {src}: expected {EXPECTED_SHA256}, got {digest}")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        if src != raw_path.resolve():
            shutil.copy2(src, raw_path)
    else:
        _, digest = download_marvin_blocks(raw_path, urls=urls, force=force)

    summary = convert_marvin_to_csv(raw_path, csv_path)
    summary["sha256"] = digest
    summary["raw_path"] = str(raw_path)

    info = inspect_csv(csv_path)
    if not info.get("regular"):
        raise ValueError(f"Converted CSV failed regular-grid check: {info.get('warnings')}")
    summary["inspect"] = {
        "rows": info["rows"],
        "regular": info["regular"],
        "spacing": info["spacing"],
        "warnings": info["warnings"],
    }

    if not quiet:
        print(f"Verified marvin.blocks SHA256 : {digest}")
        print(f"Converted CSV                 : {csv_path} ({summary['blocks']:,} blocks)")
        print(f"Total tonnage / volume        : {summary['total_tonnes']:,.0f} t / {summary['total_volume_m3']:,.0f} m3")
        print(f"PitOpt inspect_csv            : regular={info['regular']}, spacing={info['spacing']}, warnings={len(info['warnings'])}")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", type=Path, default=DEFAULT_PROJECT_DIR, help="target project directory")
    parser.add_argument("--source-file", type=Path, help="optional local marvin.blocks file (still SHA256-verified)")
    parser.add_argument("--url", help="override download URL")
    parser.add_argument("--force", action="store_true", help="re-download even if raw/marvin.blocks already matches SHA256")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    urls = (args.url,) if args.url else (PRIMARY_URL, MIRROR_URL)
    try:
        prepare_tutorial_data(
            args.project_dir.resolve(),
            source_file=args.source_file,
            urls=urls,
            force=args.force,
            quiet=args.quiet,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
