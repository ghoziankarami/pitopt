# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""End-to-end MCP client tests over stdio for WP-130 (honest, actionable MCP answers)."""
from __future__ import annotations

import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import yaml

import pitopt

anyio = pytest.importorskip("anyio")
mcp_client_stdio = pytest.importorskip("mcp.client.stdio")
mcp_session_mod = pytest.importorskip("mcp.client.session")

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def _open_pitopt_client():
    params = mcp_client_stdio.StdioServerParameters(
        command=sys.executable,
        args=["-m", "pitopt.mcp_server"],
        cwd=str(ROOT),
    )
    async with mcp_client_stdio.stdio_client(params) as (read_stream, write_stream):
        async with mcp_session_mod.ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            yield session, init


def _text_of(result) -> str:
    return "\n".join(getattr(block, "text", "") for block in result.content)


def _is_error(result) -> bool:
    val = getattr(result, "is_error", None)
    if val is None:
        val = getattr(result, "isError", False)
    return bool(val)


def _server_version(init) -> str:
    info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
    return getattr(info, "version", "") if info is not None else ""


def _copy_project(tmp_path: Path, name: str, *, fast_outputs: bool = True) -> Path:
    src = ROOT / "projects" / name
    dst = tmp_path / name
    shutil.copytree(src, dst)
    yml = dst / "project.yaml"
    cfg = yaml.safe_load(yml.read_text(encoding="utf-8"))
    cfg.setdefault("output", {})["directory"] = str((tmp_path / f"out_{name}").as_posix())
    if fast_outputs:
        for flag in ("write_dxf", "write_excel", "write_pdf", "write_plot", "write_3d"):
            cfg["output"][flag] = False
    yml.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return yml


def test_mcp_client_version_errors_crs_and_grade_col(tmp_path: Path):
    """F1, F2, F4, F5: serverInfo version, ToolError reasons, missing grade_col, missing CRS warning."""
    tin_yaml = _copy_project(tmp_path, "example_tin")

    bad_grade_yaml = tmp_path / "bad_grade.yaml"
    bad_cfg = yaml.safe_load(tin_yaml.read_text(encoding="utf-8"))
    bad_cfg["block_model"]["path"] = str((tin_yaml.parent / bad_cfg["block_model"]["path"]).resolve())
    if bad_cfg.get("surface", {}).get("path"):
        bad_cfg["surface"]["path"] = str((tin_yaml.parent / bad_cfg["surface"]["path"]).resolve())
    bad_cfg["block_model"]["grade_col"] = "NOPE"
    for p in bad_cfg["economics"]["products"]:
        p["grade_col"] = "NOPE"
    bad_grade_yaml.write_text(yaml.safe_dump(bad_cfg, sort_keys=False), encoding="utf-8")

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")

    no_crs_csv = tmp_path / "no_crs.csv"
    no_crs_csv.write_text(
        "X,Y,Z,NI_PCT\n0,0,0,1.5\n10,0,0,1.2\n0,10,0,1.1\n10,10,0,1.4\n",
        encoding="utf-8",
    )

    async def _run():
        async with _open_pitopt_client() as (client, init):
            # F5: serverInfo exposes package version
            assert _server_version(init) == pitopt.__version__

            # F2: load_project rejects missing grade_col immediately via ToolError
            bad_load = await client.call_tool("load_project", {"config_path": str(bad_grade_yaml)})
            assert _is_error(bad_load) is True
            bad_load_txt = _text_of(bad_load)
            assert "NOPE" in bad_load_txt
            assert "Available columns" in bad_load_txt

            # Load valid project
            ok_load = await client.call_tool("load_project", {"config_path": str(tin_yaml)})
            assert _is_error(ok_load) is False

            # F1: invalid slope surfaces value + bounds
            bad_slope = await client.call_tool("set_slope", {"overall_angle_deg": 95})
            assert _is_error(bad_slope) is True
            slope_txt = _text_of(bad_slope)
            assert "95" in slope_txt and "(0, 90)" in slope_txt

            # F1: negative price surfaces value + fix
            bad_price = await client.call_tool("set_product_price", {"product_name": "SN", "price": -5})
            assert _is_error(bad_price) is True
            price_txt = _text_of(bad_price)
            assert "-5" in price_txt and ("> 0" in price_txt or "greater than 0" in price_txt)

            # F1: empty revenue_factors surfaces value + fix
            bad_rf = await client.call_tool("set_revenue_factors", {"revenue_factors": []})
            assert _is_error(bad_rf) is True
            rf_txt = _text_of(bad_rf)
            assert "[]" in rf_txt and "non-empty" in rf_txt

            # F1: empty CSV import surfaces actionable reason
            bad_csv = await client.call_tool(
                "import_geosuite_resource_csv",
                {"csv_path": str(empty_csv), "project_name": "empty_test"},
            )
            assert _is_error(bad_csv) is True
            csv_txt = _text_of(bad_csv)
            assert "empty.csv" in csv_txt and "empty" in csv_txt.lower()

            # F4: CSV without CRS warns explicitly
            no_crs = await client.call_tool(
                "import_geosuite_resource_csv",
                {"csv_path": str(no_crs_csv), "project_name": "no_crs_test"},
            )
            assert _is_error(no_crs) is False
            no_crs_txt = _text_of(no_crs)
            assert "Warnings:" in no_crs_txt and "CRS" in no_crs_txt

    anyio.run(_run)


def test_mcp_client_inferred_warning_shell_and_npv(tmp_path: Path):
    """B1 & F3: run_pit_optimization and get_pit_report lead with Inferred feed warning, selected shell, and NPV."""
    proj_dir = tmp_path / "inferred_nickel"
    proj_dir.mkdir()
    csv_path = proj_dir / "blocks.csv"
    rows = ["X,Y,Z,NI_PCT,CLASS"]
    # 3x3x2 block grid with high-grade Inferred blocks so plant feed includes Inferred when include_classes is unset
    for z in (0, 10):
        for y in (0, 10, 20):
            for x in (0, 10, 20):
                cls = "INFERRED" if x == 20 else ("MEASURED" if x == 0 else "INDICATED")
                rows.append(f"{x},{y},{z},1.8,{cls}")
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    nickel_yaml = proj_dir / "project.yaml"
    cfg = {
        "project": {"name": "inferred_nickel"},
        "block_model": {
            "path": "blocks.csv",
            "x_col": "X",
            "y_col": "Y",
            "z_col": "Z",
            "class_col": "CLASS",
            "dx": 10.0,
            "dy": 10.0,
            "dz": 10.0,
            "density": 1.6,
        },
        "economics": {
            "grade_basis": "mass_percent",
            "currency": "USD",
            "mining_cost_per_tonne": 2.0,
            "processing_cost_per_tonne": 15.0,
            "products": [
                {
                    "name": "NI",
                    "grade_col": "NI_PCT",
                    "grade_basis": "mass_percent",
                    "price": 15000.0,
                    "price_unit": "t",
                    "plant_recovery": 0.90,
                }
            ],
        },
        "slope": {"overall_angle_deg": 45.0},
        "design": {"enabled": False},
        "shells": {"revenue_factors": [0.7, 0.85, 1.0]},
        "schedule": {"enabled": True, "ore_capacity": 10000.0, "basis": "tonnes", "discount_rate": 0.10},
        "output": {
            "directory": str((tmp_path / "out_inferred").as_posix()),
            "write_dxf": False,
            "write_excel": False,
            "write_pdf": False,
            "write_plot": False,
            "write_3d": False,
        },
    }
    nickel_yaml.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    async def _run():
        async with _open_pitopt_client() as (client, _init):
            loaded = await client.call_tool("load_project", {"config_path": str(nickel_yaml)})
            assert _is_error(loaded) is False

            run_res = await client.call_tool("run_pit_optimization", {})
            assert _is_error(run_res) is False
            run_txt = _text_of(run_res)
            assert "WARNINGS:" in run_txt
            assert "Inferred" in run_txt
            assert "include_classes" in run_txt
            assert "Selected shell:" in run_txt
            assert "NPV" in run_txt

            rep_res = await client.call_tool("get_pit_report", {})
            assert _is_error(rep_res) is False
            rep_txt = _text_of(rep_res)
            assert "WARNINGS:" in rep_txt
            assert "Inferred" in rep_txt
            assert "Selected shell:" in rep_txt
            assert "NPV" in rep_txt

    anyio.run(_run)
