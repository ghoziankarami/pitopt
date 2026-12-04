# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Canonical Orebit Datasets connector with SHA-256 verification.

Resolves synthetic open-pit reference datasets from:
  1. Cached project ``data/`` directory (if SHA-256 matches)
  2. Bundled desktop app directory (``sys._MEIPASS``)
  3. Sibling local checkout ``../orebit-datasets/<folder>``
  4. Verified HTTPS download from ``github.com/ghoziankarami/orebit-datasets``
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

REMOTE_BASES = (
    "https://raw.githubusercontent.com/ghoziankarami/orebit-datasets/main",
    "https://raw.githubusercontent.com/ghoziankarami/orebit-datasets/feat/open-pit-surface-blockmodels",
)

OREBIT_DATASETS: dict[str, dict] = {
    "openpit_gold": {
        "id": "openpit_gold",
        "folder": "04-emas-open-pit",
        "title": "Open-Pit Gold — Gunung Kencana (Au-Ag)",
        "commodity": "Au-Ag",
        "crs": "EPSG:32748",
        "vertical_datum": "MSL",
        "block_size": "15 × 15 × 10 m",
        "license": "CC BY 4.0",
        "description": "Endapan emas-perak open-pit sintetis dengan domain pelapukan OXIDE / TRANS / FRESH dan topografi DXF.",
        "files": {
            "block_model.csv": "dcee87b2c2c01c1972e73cd8baad66c618892f2be64cc1b320975edc0a8f9dcd",
            "surface_topo.dxf": "7bd26b536c22467682f0cb43be3ca4c3e9c13e557bc77667f51849680a439157",
        },
    },
    "openpit_nickel": {
        "id": "openpit_nickel",
        "folder": "05-nikel-laterit-open-pit",
        "title": "Open-Pit Nickel Laterite (Ni-Co)",
        "commodity": "Ni-Co",
        "crs": "EPSG:32751",
        "vertical_datum": "MSL",
        "block_size": "25 × 25 × 2 m",
        "license": "CC BY 4.0",
        "description": "Endapan nikel laterit sintetis (LIM / SAP / BRK) untuk uji optimasi dangkal dan desain detail anchor: shell.",
        "files": {
            "block_model.csv": "456dd843fe1f78c98d17e4afed4661c2da3744c7e70c364b4b304104cd8ed001",
            "surface_topo.dxf": "0888824b667435a4112d5c43d6eb20d17448d859b3152ceb9985dbb4e08742e1",
        },
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65_536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate_local_dirs(folder: str, dataset_id: str) -> list[Path]:
    dirs: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "projects" / dataset_id / "data")
    dirs.extend([
        ROOT / "projects" / dataset_id / "data",
        ROOT.parent / "orebit-datasets" / folder,
        ROOT.parent / "orebit-datasets-openpit" / folder,
    ])
    return dirs


def _is_installed(spec: dict, projects_dir: Path) -> bool:
    data_dir = projects_dir / spec["id"] / "data"
    for fname, expected in spec["files"].items():
        p = data_dir / fname
        if not p.is_file() or sha256_file(p) != expected:
            return False
    return (projects_dir / spec["id"] / "project.yaml").is_file()


def list_orebit_datasets(projects_dir: Path) -> list[dict]:
    out = []
    for ds_id, spec in OREBIT_DATASETS.items():
        local_available = any(
            d.is_dir() and all((d / f).is_file() for f in spec["files"])
            for d in _candidate_local_dirs(spec["folder"], ds_id)
        )
        out.append({
            "id": ds_id,
            "folder": spec["folder"],
            "title": spec["title"],
            "commodity": spec["commodity"],
            "crs": spec["crs"],
            "vertical_datum": spec["vertical_datum"],
            "block_size": spec["block_size"],
            "license": spec["license"],
            "description": spec["description"],
            "installed": _is_installed(spec, projects_dir),
            "local_source_available": local_available,
        })
    return out


def install_orebit_dataset(
    dataset_id: str,
    projects_dir: Path,
    *,
    source_dir: Path | None = None,
    allow_remote: bool = True,
    timeout: float = 30.0,
) -> dict:
    if dataset_id not in OREBIT_DATASETS:
        raise ValueError(f"Dataset Orebit tidak dikenal: {dataset_id!r}")
    spec = OREBIT_DATASETS[dataset_id]
    proj_dir = projects_dir / dataset_id
    data_dir = proj_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Ensure project.yaml exists (copy template from repo/bundle if missing)
    yaml_dest = proj_dir / "project.yaml"
    if not yaml_dest.is_file():
        meipass = getattr(sys, "_MEIPASS", None)
        candidates = ([Path(meipass) / "projects" / dataset_id / "project.yaml"] if meipass else []) + [
            ROOT / "projects" / dataset_id / "project.yaml",
        ]
        for src_yml in candidates:
            if src_yml.is_file():
                shutil.copy2(src_yml, yaml_dest)
                break
        if not yaml_dest.is_file():
            raise FileNotFoundError(f"Template project.yaml tidak ditemukan untuk {dataset_id}")

    local_dirs = ([Path(source_dir).resolve()] if source_dir else []) + _candidate_local_dirs(spec["folder"], dataset_id)
    sources: dict[str, str] = {}
    digests: dict[str, str] = {}

    for fname, expected in spec["files"].items():
        dest = data_dir / fname
        if dest.is_file() and sha256_file(dest) == expected:
            digests[fname] = expected
            sources[fname] = f"cached:{dest}"
            continue

        copied = False
        for ldir in local_dirs:
            src = ldir / fname
            if src.is_file():
                actual = sha256_file(src)
                if actual == expected:
                    if src.resolve() != dest.resolve():
                        tmp = dest.with_name(f".{dest.name}.tmp")
                        shutil.copy2(src, tmp)
                        tmp.replace(dest)
                    digests[fname] = actual
                    sources[fname] = str(src)
                    copied = True
                    break
        if copied:
            continue

        if not allow_remote:
            raise FileNotFoundError(f"Berkas dataset lokal {spec['folder']}/{fname} tidak ditemukan dan unduhan remote nonaktif.")

        errors: list[str] = []
        for base in REMOTE_BASES:
            url = f"{base.rstrip('/')}/{spec['folder']}/{fname}"
            tmp = dest.with_name(f".{dest.name}.tmp")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "PitOpt-Datasets/1.1"})
                with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
                    shutil.copyfileobj(resp, out)
                actual = sha256_file(tmp)
                if actual != expected:
                    tmp.unlink(missing_ok=True)
                    raise ValueError(f"SHA-256 tidak cocok untuk {url}")
                tmp.replace(dest)
                digests[fname] = actual
                sources[fname] = url
                copied = True
                break
            except (urllib.error.URLError, OSError, ValueError) as exc:
                tmp.unlink(missing_ok=True)
                errors.append(f"{url}: {exc}")
        if not copied:
            raise ConnectionError(f"Gagal mengunduh {fname}:\n" + "\n".join(errors))

    return {
        "ok": True,
        "project": dataset_id,
        "scenario": "project",
        "title": spec["title"],
        "sources": sources,
        "sha256": digests,
    }
