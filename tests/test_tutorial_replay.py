# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""End-to-end replay test for docs/TUTORIAL.md using the public MineLib ``marvin`` dataset.

Downloads (or verifies) MineLib ``marvin.blocks`` via ``scripts/fetch_tutorial_data.py``,
runs ``python -m pitopt validate`` and ``python -m pitopt run`` in a temporary workspace,
and asserts that the resulting KPIs, MineLib UPIT reference parity, warnings, exports,
and detailed-design build match the numbers documented in ``docs/TUTORIAL.md``.

Marked ``slow``; skips cleanly if offline and no local cache is available.
"""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import openpyxl
import pytest

from pitopt.ui.design_service import DesignService
from pitopt.ui.server import App

ROOT = Path(__file__).resolve().parents[1]
FETCH_SCRIPT = ROOT / "scripts" / "fetch_tutorial_data.py"
TEMPLATE_YAML = ROOT / "projects" / "tutorial_marvin" / "project.yaml"

pytestmark = pytest.mark.slow


def _load_fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_tutorial_data", FETCH_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tutorial_marvin_replay_matches_documented_kpis(tmp_path: Path) -> None:
    fetch = _load_fetch_module()

    proj_dir = tmp_path / "projects" / "tutorial_marvin"
    proj_dir.mkdir(parents=True)
    shutil.copy2(TEMPLATE_YAML, proj_dir / "project.yaml")

    # Reuse repo-local cached raw/marvin.blocks if already fetched, otherwise download live.
    cached_raw = ROOT / "projects" / "tutorial_marvin" / "raw" / "marvin.blocks"
    source_file = cached_raw if cached_raw.is_file() and fetch.sha256_file(cached_raw) == fetch.EXPECTED_SHA256 else None

    try:
        fetch_summary = fetch.prepare_tutorial_data(proj_dir, source_file=source_file, quiet=True)
    except ConnectionError as exc:
        pytest.skip(f"offline — cannot fetch MineLib marvin dataset: {exc}")

    assert fetch_summary["sha256"] == fetch.EXPECTED_SHA256
    assert fetch_summary["blocks"] == 53_271
    assert fetch_summary["inspect"]["regular"] is True
    assert fetch_summary["inspect"]["warnings"] == []

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cfg_path = proj_dir / "project.yaml"
    out_dir = tmp_path / "outputs" / "tutorial_marvin"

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
    assert run_proc.returncode == 0, f"pitopt run failed:\n{run_proc.stdout}\n{run_proc.stderr}"

    results_path = out_dir / "tutorial_marvin_results.json"
    assert results_path.is_file(), "tutorial_marvin_results.json missing"
    doc = json.loads(results_path.read_text(encoding="utf-8"))
    kpis = doc["kpis"]

    # Selected final pit KPIs (criterion: average, tolerance: 0.01 -> RF 0.80)
    assert kpis["final_shell"] == 4
    assert kpis["final_rf"] == pytest.approx(0.80, abs=1e-6)
    assert kpis["value_undiscounted"] == pytest.approx(1_362_535_140.0, abs=1.0)
    assert kpis["npv_plan"] == pytest.approx(610_232_204.0, abs=5.0)
    assert kpis["npv_best"] == pytest.approx(687_868_257.0, abs=5.0)
    assert kpis["npv_worst"] == pytest.approx(602_842_891.0, abs=5.0)
    assert kpis["periods"] == 14
    assert kpis["pushbacks"] == 2
    assert kpis["rock_t"] == pytest.approx(417_001_783.0, abs=5.0)
    assert kpis["ore_t"] == pytest.approx(269_692_216.0, abs=5.0)
    assert kpis["waste_t"] == pytest.approx(147_309_566.0, abs=5.0)
    assert kpis["strip_ratio"] == pytest.approx(0.5462, abs=1e-3)
    assert kpis["products"]["AU"]["tonnes"] == pytest.approx(92.32, abs=0.05)
    assert kpis["products"]["CU"]["tonnes"] == pytest.approx(1_349_439.0, abs=5.0)

    # Sanity check ("Cek kewajaran"): RF 1.00 shell matches published MineLib UPIT optimum ($1,415,655,436)
    pit_by_pit_csv = out_dir / "tutorial_marvin_pit_by_pit.csv"
    assert pit_by_pit_csv.is_file()
    with pit_by_pit_csv.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    rf100 = next(r for r in rows if abs(float(r["revenue_factor"]) - 1.0) < 1e-6)
    assert int(float(rf100["blocks"])) == 8_516
    assert float(rf100["rock_tonnes"]) == pytest.approx(527_146_586.0, abs=5.0)
    assert float(rf100["ore_tonnes"]) == pytest.approx(308_863_768.0, abs=5.0)
    assert float(rf100["value"]) == pytest.approx(1_415_655_436.0, abs=1.0)

    # Expected warnings & verification pass
    tags = {w["tag"] for w in doc["warnings"]}
    assert {"BASIS DESAIN RASTER", "PIT TIDAK TERTUTUP", "ASUMSI"} <= tags
    assert "DESAIN BELUM DIREKONSILIASI" not in tags
    assert (
        doc["verification"]["walls"],
        doc["verification"]["cone"],
        doc["verification"]["schedule"],
    ) == (0, 0, 0)

    # Exports exist and parse cleanly (0-CDN HTML, valid XLSX, PDF, DXF)
    xlsx_bytes = (out_dir / "tutorial_marvin_report.xlsx").read_bytes()
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    assert wb.sheetnames

    pdf_bytes = (out_dir / "tutorial_marvin_report.pdf").read_bytes()
    assert pdf_bytes.startswith(b"%PDF")

    html_bytes = (out_dir / "tutorial_marvin_3d_viewer.html").read_bytes()
    markup = re.sub(rb"<script\b.*?</script>", b"", html_bytes, flags=re.S | re.I)
    assert not re.findall(rb'(?:src|href)\s*=\s*["\']?https?://', markup)

    dxf_bytes = (out_dir / "tutorial_marvin_pit_shell.dxf").read_bytes()
    assert b"EOF" in dxf_bytes[-64:] or b"ENDSEC" in dxf_bytes

    # Detailed design (06 Desain Detail) builds cleanly on the solved run
    ds = DesignService(App(tmp_path))
    state = ds.state("tutorial_marvin", "project", {})
    assert state["has_results"] is True and "params_error" not in state
    job = ds.start("tutorial_marvin", "project", {})
    deadline = time.monotonic() + 60.0
    snap = ds.job(job.id)
    while snap["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.1)
        snap = ds.job(job.id)
    assert snap["status"] == "done", snap
    design_res = ds.result("tutorial_marvin", "project")
    assert len(design_res["benches"]) == 15
