# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""End-to-end check of the local web app on a copy of the bundled example.

Runs the same API calls the browser makes (run, poll the job, download each
export) against a throwaway project root, then opens every export and checks
that it parses. Marked ``slow``: it solves the example and writes reports.
The browser-driven path is covered by tests/test_app_screens.py.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from pitopt.ui.server import App, UIServer, make_handler

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "projects" / "example_tin"
PROJECT = "example_tin"
SCENARIO = "project"

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("e2e")
    shutil.copytree(EXAMPLE, root / "projects" / PROJECT)
    server = UIServer(("127.0.0.1", 0), make_handler(App(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    yield url
    server.shutdown()


def _req(url: str, data: dict | bytes | None = None, *, content_type: str = "application/json"):
    origin = "/".join(url.split("/")[:3])  # scheme://host:port
    headers = {"Origin": origin, "X-PitOpt": "1"}  # the app's own pages send X-PitOpt; _guard requires it on POST
    body = None
    if data is not None:
        if isinstance(data, (bytes, bytearray)):
            body = bytes(data)
        else:
            body = json.dumps(data).encode()
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        raise AssertionError(f"{exc.code} {url}: {exc.read().decode(errors='replace')[:400]}") from None


def _verify_exports(base_url: str, project: str, scenario: str, prefix: str) -> None:
    import openpyxl

    files = {
        f"{prefix}_report.xlsx": None,
        f"{prefix}_report.pdf": b"%PDF",
        f"{prefix}_3d_viewer.html": b"<",
        f"{prefix}_pit_shell.dxf": None,
    }
    for name, magic in files.items():
        data = _req(f"{base_url}/api/download?project={project}&scenario={scenario}&file={name}")
        assert len(data) > 0, f"{name} empty"
        if magic:
            assert data.startswith(magic), f"{name} bad header"
        if name.endswith(".xlsx"):
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
            assert wb.sheetnames, "xlsx has no sheets"
        if name.endswith(".html"):
            # Bundled JS carries library URLs as strings (logos, attributions); only markup that the
            # browser fetches or navigates to on load counts, so check the HTML outside <script> blocks.
            markup = re.sub(rb"<script\b.*?</script>", b"", data, flags=re.S | re.I)
            loaded = re.findall(rb'(?:src|href)\s*=\s*["\']?https?://', markup)
            assert not loaded, f"viewer loads external resource: {loaded[:3]}"
        if name.endswith(".dxf"):
            assert b"EOF" in data[-64:] or b"ENDSEC" in data, "dxf missing terminator"

    pkg = _req(f"{base_url}/api/package?project={project}&scenario={scenario}")
    with zipfile.ZipFile(io.BytesIO(pkg)) as z:
        assert z.testzip() is None
        assert len(z.namelist()) > 0


def test_run_completes_and_every_export_parses(site):
    job = json.loads(_req(f"{site}/api/run", {"project": PROJECT, "scenario": SCENARIO, "overrides": {}}))
    deadline = time.time() + 900
    status = "running"
    while time.time() < deadline:
        snap = json.loads(_req(f"{site}/api/job?id={job['job']}"))
        status = snap["status"]
        if status != "running" and status != "queued":
            break
        time.sleep(2)
    assert status == "done", f"job ended as {status}: {snap.get('error')}"

    results = json.loads(_req(f"{site}/api/results?project={PROJECT}&scenario={SCENARIO}"))
    assert results["verification"], "verification block missing"
    _verify_exports(site, PROJECT, SCENARIO, PROJECT)


def test_upload_save_run_design_and_export_roundtrip(tmp_path: Path) -> None:
    """Upload CSV + DXF to an empty local server, save an override scenario, run, build detailed design, and verify exports."""
    (tmp_path / "projects").mkdir()
    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        proj = "tin_upload_e2e"
        bm_bytes = (EXAMPLE / "example_block_model.csv").read_bytes()
        dxf_bytes = (EXAMPLE / "example_surface.dxf").read_bytes()

        up_bm = json.loads(
            _req(
                f"{base}/api/upload?project={proj}&name=example_block_model.csv",
                bm_bytes,
                content_type="text/csv",
            )
        )
        assert up_bm["inspect"]["rows"] == 1800
        assert up_bm["inspect"]["regular"] is True

        up_dxf = json.loads(
            _req(
                f"{base}/api/upload?project={proj}&name=example_surface.dxf",
                dxf_bytes,
                content_type="application/octet-stream",
            )
        )
        assert up_dxf["inspect"]["format"] == "dxf"

        created = json.loads(
            _req(
                f"{base}/api/create-project",
                {
                    "title": "Tin Upload E2E",
                    "slug": proj,
                    "block_model": {
                        "file": up_bm["file"],
                        "x_col": "XC",
                        "y_col": "YC",
                        "z_col": "ZC",
                        "dx": 10.0,
                        "dy": 10.0,
                        "dz": 5.0,
                        "density": 1.8,
                    },
                    "surface": {"file": up_dxf["file"], "format": "dxf"},
                    "economics": {
                        "grade_basis": "mass_percent",
                        "mining_recovery": 0.95,
                        "dilution": 0.05,
                        "royalty_rate": 0.03,
                        "mining_cost_per_tonne": 2.5,
                        "processing_cost_per_tonne": 9.5,
                        "products": [
                            {
                                "name": "SN",
                                "grade_col": "SN_PCT",
                                "price": 30000.0,
                                "price_unit": "t",
                                "plant_recovery": 0.85,
                                "selling_cost_per_tonne": 1500.0,
                            }
                        ],
                    },
                    "slope_angle": 38.0,
                    "capacity": 250000.0,
                    "discount_rate": 0.10,
                    "bench_height": 5.0,
                    "bench_face_angle": 65.0,
                    "touched": ["slope_angle", "capacity", "mining_cost_per_tonne"],
                },
            )
        )
        assert created["project"] == proj

        saved = json.loads(
            _req(
                f"{base}/api/save",
                {
                    "project": proj,
                    "scenario": created["scenario"],
                    "overrides": {"economics.products.SN.price": 31000.0},
                    "save_as": "edited_price",
                },
            )
        )
        scen = saved["scenario"]
        cfg_doc = json.loads(_req(f"{base}/api/config?project={proj}&scenario={scen}"))
        assert cfg_doc["resolved"]["economics"]["products"][0]["price"] == pytest.approx(31000.0)

        job = json.loads(_req(f"{base}/api/run", {"project": proj, "scenario": scen, "overrides": {}}))
        deadline = time.time() + 900
        snap = {}
        while time.time() < deadline:
            snap = json.loads(_req(f"{base}/api/job?id={job['job']}"))
            if snap["status"] not in ("running", "queued"):
                break
            time.sleep(1)
        assert snap.get("status") == "done", f"run failed: {snap}"

        results = json.loads(_req(f"{base}/api/results?project={proj}&scenario={scen}"))
        assert results["kpis"]["ore_t"] > 0
        assert results["kpis"]["npv_plan"] > 0
        assert results["has_grids3d"] is True
        grids = json.loads(_req(f"{base}/api/grids3d?project={proj}&scenario={scen}"))
        assert grids and "topo" in grids

        djob = json.loads(
            _req(
                f"{base}/api/design/run",
                {"project": proj, "scenario": scen, "params": {"ramp.truck_width_m": 6.5}},
            )
        )
        d_deadline = time.time() + 180
        dsnap = {}
        while time.time() < d_deadline:
            dsnap = json.loads(_req(f"{base}/api/design/job?id={djob['job']}"))
            if dsnap["status"] != "running":
                break
            time.sleep(0.5)
        assert dsnap.get("status") == "done", f"design job failed: {dsnap}"
        dres = json.loads(_req(f"{base}/api/design/result?project={proj}&scenario={scen}"))
        assert dres["benches"]

        prefix = f"{proj}__{scen}"
        _verify_exports(base, proj, scen, prefix)
    finally:
        server.shutdown()


def test_wheel_clean_install_cli_and_golden_parity(tmp_path: Path) -> None:
    """Build a wheel, install into an isolated venv outside checkout, run check_installed_package + CLI, and match golden."""
    import os

    from test_regression_gate import GOLDEN, _differences, digest

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    clean_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME")}
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(dist_dir), str(ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=clean_env,
    )
    wheels = list(dist_dir.glob("pitopt-*.whl"))
    assert len(wheels) == 1, f"expected 1 wheel, found {wheels}"

    base_py = getattr(sys, "_base_executable", None) or sys.executable
    venv_dir = tmp_path / "clean_venv"
    subprocess.run([base_py, "-m", "venv", str(venv_dir)], check=True, env=clean_env)
    venv_py = venv_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    venv_cli = venv_dir / ("Scripts/pitopt.exe" if sys.platform == "win32" else "bin/pitopt")

    subprocess.run(
        [str(venv_py), "-m", "pip", "install", "--quiet", str(wheels[0])],
        check=True,
        env=clean_env,
    )

    # Verify installed package outside checkout (with -I)
    subprocess.run(
        [str(venv_py), "-I", str(ROOT / "scripts/check_installed_package.py"), "--source", str(ROOT)],
        cwd=tmp_path,
        check=True,
        env=clean_env,
    )

    for cmd in ([str(venv_cli), "--help"], [str(venv_cli), "reblock", "--help"]):
        res = subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True, text=True, env=clean_env)
        assert "usage:" in res.stdout.lower()

    work_proj = tmp_path / "projects" / "example_tin"
    shutil.copytree(EXAMPLE, work_proj)
    out_dir = tmp_path / "out_tin"
    subprocess.run(
        [str(venv_cli), "validate", "--config", str(work_proj / "project.yaml")],
        cwd=tmp_path,
        check=True,
        env=clean_env,
    )
    subprocess.run(
        [str(venv_cli), "run", "--config", str(work_proj / "project.yaml"), "--outdir", str(out_dir), "--quiet"],
        cwd=tmp_path,
        check=True,
        env=clean_env,
    )

    cli_doc = json.loads(next(out_dir.glob("*_results.json")).read_text(encoding="utf-8"))
    actual = digest(cli_doc)
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    # conftest injects scenario="project"; standalone CLI uses project.name ("example_tin")
    assert actual.pop("meta.scenario") == "example_tin"
    expected.pop("meta.scenario", None)
    diffs = _differences(expected, actual)
    assert not diffs, f"CLI wheel run diverged from golden: {diffs[:20]}"
