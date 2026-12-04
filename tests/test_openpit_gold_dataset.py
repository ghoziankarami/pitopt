# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Contract and replay tests for the Gunung Kencana open-pit gold dataset (WP-30)."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import ezdxf
import openpyxl
import pytest
from pypdfium2 import PdfDocument

from pitopt.config import ProjectConfig
from pitopt.io.dxf import read_surface_metadata

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = ROOT / "projects" / "openpit_gold"
FETCH_SCRIPT = ROOT / "scripts" / "fetch_openpit_gold.py"

REQUIRED_PROVENANCE_KEYS = {
    "economics.mining_cost_per_tonne",
    "economics.processing_cost_per_tonne",
    "economics.products.AU.price",
    "economics.products.AU.plant_recovery",
    "economics.products.AG.price",
    "economics.products.AG.plant_recovery",
    "economics.mining_recovery",
    "economics.dilution",
    "economics.royalty_rate",
    "slope.overall_angle_deg",
    "design.bench_face_angle_deg",
    "design.detail.sectors",
    "design.detail.ramp.truck_width_m",
    "design.detail.ramp.grade_pct",
    "design.detail.limits.min_mining_width_m",
    "schedule.periods",
    "schedule.discount_rate",
}


def _load_fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_openpit_gold", FETCH_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_local_gold_source() -> Path | None:
    candidates = (
        ROOT.parent / "orebit-datasets-openpit" / "04-emas-open-pit",
        ROOT.parent / "orebit-datasets" / "04-emas-open-pit",
        PROJECT_DIR / "data",
    )
    fetch = _load_fetch_module()
    for candidate in candidates:
        if candidate.is_dir() and all((candidate / name).is_file() for name in fetch.EXPECTED_FILES):
            return candidate
    return None


@pytest.mark.parametrize(
    ("filename", "expected_name", "expect_detail", "expect_domain_angles"),
    [
        ("project.yaml", "openpit_gold", False, {"OXIDE": 35.0, "TRANS": 42.0, "FRESH": 48.0}),
        ("uniform_detail.yaml", "openpit_gold_detail", True, {}),
    ],
)
def test_openpit_gold_scenarios_validate_and_document_provenance(
    filename: str,
    expected_name: str,
    expect_detail: bool,
    expect_domain_angles: dict[str, float],
) -> None:
    cfg_path = PROJECT_DIR / filename
    assert cfg_path.is_file(), f"Missing {cfg_path}"
    cfg = ProjectConfig.from_yaml(str(cfg_path))

    assert cfg.name == expected_name
    assert cfg.block_model.crs == "EPSG:32748"
    assert cfg.block_model.vertical_datum == "MSL"
    assert cfg.block_model.domain_col == "DOMAIN"
    assert cfg.block_model.class_col == "CLASS"
    assert cfg.surface.format == "dxf"
    assert cfg.economics.grade_basis == "gpt"
    assert [p.name for p in cfg.economics.products] == ["AU", "AG"]
    assert cfg.slope.overall_angle_deg == 42.0
    assert cfg.slope.domain_angles == expect_domain_angles
    assert cfg.design.detail.enabled is expect_detail
    assert cfg.design.detail.anchor == "floor"
    assert cfg.design.detail.ramp.multi_part == "primary_lobe"
    assert cfg.design.detail.limits.min_mining_width_m == 30.0
    assert cfg.design.detail.limits.widen_floor_to_min_width is True

    required = set(REQUIRED_PROVENANCE_KEYS)
    if expect_domain_angles:
        required.add("slope.domain_angles")
    missing = sorted(required - set(cfg.provenance))
    assert not missing, f"Missing provenance keys in {filename}: {missing}"
    for key in required:
        entry = cfg.provenance[key]
        assert entry.get("source") == "asumsi", f"{filename}: {key} must have source='asumsi'"
        assert str(entry.get("note", "")).strip(), f"{filename}: {key} must have non-empty note"


def test_openpit_gold_attribution_and_notices() -> None:
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")

    for text in (readme, notices):
        assert "04-emas-open-pit" in text
        assert "CC BY 4.0" in text
        assert "orebit-datasets" in text
    assert "JORC" in readme and "KCMI" in readme
    assert "fetch_openpit_gold.py" in readme


def test_fetch_openpit_gold_verifies_sha256_and_rejects_tampering(tmp_path: Path) -> None:
    source_dir = _find_local_gold_source()
    if source_dir is None:
        pytest.skip("local 04-emas-open-pit source unavailable")

    fetch = _load_fetch_module()
    proj_dir = tmp_path / "openpit_gold"
    summary = fetch.prepare_openpit_gold_data(proj_dir, source_dir=source_dir, quiet=True)
    assert summary["sha256"] == fetch.EXPECTED_FILES
    assert summary["inspect"]["rows"] == 116_056
    assert summary["inspect"]["regular"] is True
    assert summary["inspect"]["spacing"] == {"x": 15.0, "y": 15.0, "z": 10.0}

    bad_src = tmp_path / "tampered_source"
    bad_src.mkdir()
    shutil.copy2(source_dir / "block_model.csv", bad_src / "block_model.csv")
    (bad_src / "surface_topo.dxf").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        fetch.prepare_openpit_gold_data(tmp_path / "bad_proj", source_dir=bad_src, force=True, quiet=True)


@pytest.mark.slow
def test_openpit_gold_uniform_detail_replay_and_exports(tmp_path: Path) -> None:
    fetch = _load_fetch_module()
    proj_dir = tmp_path / "projects" / "openpit_gold"
    proj_dir.mkdir(parents=True)
    shutil.copy2(PROJECT_DIR / "uniform_detail.yaml", proj_dir / "uniform_detail.yaml")

    source_dir = _find_local_gold_source()
    try:
        summary = fetch.prepare_openpit_gold_data(proj_dir, source_dir=source_dir, quiet=True)
    except ConnectionError as exc:
        pytest.skip(f"offline — cannot fetch 04-emas-open-pit dataset: {exc}")

    assert summary["sha256"] == fetch.EXPECTED_FILES

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cfg_path = proj_dir / "uniform_detail.yaml"

    val = subprocess.run(
        [sys.executable, "-m", "pitopt", "validate", "--config", str(cfg_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert val.returncode == 0, f"validate failed:\n{val.stdout}\n{val.stderr}"
    assert "Config OK." in val.stdout

    run_proc = subprocess.run(
        [sys.executable, "-m", "pitopt", "run", "--config", str(cfg_path), "--quiet"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_proc.returncode == 0, f"run failed:\n{run_proc.stdout}\n{run_proc.stderr}"

    out_dir = proj_dir / "outputs"
    prefix = "openpit_gold_detail"

    doc = json.loads((out_dir / f"{prefix}_results.json").read_text(encoding="utf-8"))
    assert (doc["verification"]["walls"], doc["verification"]["cone"], doc["verification"]["schedule"]) == (0, 0, 0)
    assert doc["readiness"]["operational_design_certified"] is False

    dd = json.loads((out_dir / f"{prefix}_design_detail.json").read_text(encoding="utf-8"))
    validation = dd["provenance"]["validation"]
    assert validation["minWidth"] == "OK"
    assert validation["selfIntersection"] == "OK"
    assert validation["ira"] == "OK"
    assert validation["osa"] == "OK"
    assert validation["shapeFit"] == "OK"
    assert validation["ramp"] != "BLOKIR"
    assert dd["floor_width_m"] >= 30.0

    ramp_dxf = ezdxf.readfile(out_dir / f"{prefix}_design_ramp.dxf")
    assert len(ramp_dxf.modelspace()) > 0
    ramp_vars = dict(ramp_dxf.header.custom_vars)
    assert ramp_vars.get("CRS") == "EPSG:32748"
    assert ramp_vars.get("VERTICAL_DATUM") == "MSL"

    pit_meta = read_surface_metadata(str(out_dir / f"{prefix}_pit_shell.dxf"))
    assert pit_meta.get("CRS") == "EPSG:32748"
    assert pit_meta.get("VERTICAL_DATUM") == "MSL"

    wb = openpyxl.load_workbook(out_dir / f"{prefix}_report.xlsx", read_only=True, data_only=True)
    for sheet in ("Input", "Parameters"):
        txt = "\n".join(" ".join(str(c) for c in row if c is not None) for row in wb[sheet].iter_rows(values_only=True))
        assert "EPSG:32748" in txt and "MSL" in txt

    pdf = PdfDocument(str(out_dir / f"{prefix}_report.pdf"))
    pdf_txt = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    assert "EPSG:32748" in pdf_txt and "MSL" in pdf_txt

    html = (out_dir / f"{prefix}_3d_viewer.html").read_text(encoding="utf-8")
    assert not re.findall(r'<script[^>]+src\s*=\s*["\']https?://[^"\']+', html, flags=re.I)
    assert "EPSG:32748" in html and "MSL" in html


def test_openpit_gold_layered_domain_detailed_design_passes_zero_blocked() -> None:
    """WP-34 DoD: openpit_gold (OXIDE 35 deg, TRANS 42 deg, FRESH 48 deg) builds detailed design
    with 0 BLOKIR findings, minWidth == OK, selfIntersection == OK, and connected ramp."""
    from pitopt.config import ProjectConfig
    from pitopt.core.design_detail.builder import build_design
    from pitopt.core.economics import value_blocks
    from pitopt.core.precedence import add_grid_indices, build_precedence
    from pitopt.core.solver import solve_max_closure
    from pitopt.io.blockmodel import load_block_model
    from pitopt.pipeline import clip_to_surface, load_elevation

    data_csv = ROOT / "projects" / "openpit_gold" / "data" / "block_model.csv"
    if not data_csv.is_file():
        pytest.skip("openpit_gold dataset not fetched locally")

    cfg = ProjectConfig.from_yaml(str(ROOT / "projects" / "openpit_gold" / "project.yaml"))
    cfg.design.detail.enabled = True
    blocks = load_block_model(cfg.block_model, cfg.economics)
    elev = load_elevation(cfg)
    blocks = add_grid_indices(clip_to_surface(blocks, elev))
    valued = value_blocks(blocks, cfg.economics, revenue_factor=0.8)
    arcs = build_precedence(valued, cfg.slope.overall_angle_deg, cfg.slope.max_bench_levels, domain_angles=cfg.slope.domain_angles)
    in_pit = solve_max_closure(valued["value"].to_numpy(), arcs)

    dd = build_design(valued, in_pit, cfg)
    by_check = dd.validation.by_check()
    assert by_check["ira"] == "OK", dd.validation.problems()
    assert by_check["osa"] == "OK", dd.validation.problems()
    assert by_check["shape_fit"] == "OK", dd.validation.problems()
    assert by_check["min_width"] == "OK"
    assert by_check["self_intersection"] == "OK"
    assert by_check["ramp"] != "BLOKIR"
    assert dd.ramp is not None and not dd.ramp.broken

