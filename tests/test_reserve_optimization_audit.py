# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Independent mathematical & engineering audit of PitOpt pit optimization and reserve accuracy.

Self-contained (uses tmp_path, never skips when outputs/ is empty). Verifies:
1. Exact Lerchs-Grossmann / max-closure optimality against an exhaustive brute-force
   closed-set oracle across all three solver backends (scipy_dinic, edmonds_karp, preflow_push).
2. Zero slope-precedence violations and monotonic nested pit shells across revenue factors.
3. End-to-end reserve mass balance and reconciliation on the bundled `example_tin` project:
   - ore_tonnes + waste_tonnes == total_rock_tonnes
   - strip_ratio == waste_tonnes / ore_tonnes
   - bench-by-bench sum == final pit shell reserves
   - production schedule sum == final pit shell reserves (zero lost/double-counted tonnes)
   - best-case NPV >= worst-case NPV
   - every mined block satisfies all slope precedence arcs.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pitopt.config import EconomicsConfig, ProductConfig, ProjectConfig
from pitopt.core.economics import ORE, value_blocks
from pitopt.core.precedence import add_grid_indices, build_precedence
from pitopt.core.shells import run_nested_shells
from pitopt.core.solver import solve_max_closure
from pitopt.pipeline import run as run_project

ROOT = Path(__file__).resolve().parents[1]


def _brute_force_max_closure(values: np.ndarray, arcs: np.ndarray) -> tuple[float, np.ndarray]:
    """Exhaustive exact oracle for small graphs (<= 18 nodes)."""
    n = len(values)
    assert n <= 18
    pred_mask = [0] * n
    for b, p in arcs:
        pred_mask[int(b)] |= 1 << int(p)

    best_val = 0.0
    best_mask = 0
    for mask in range(1, 1 << n):
        valid = True
        for i in range(n):
            if (mask >> i) & 1:
                if (mask & pred_mask[i]) != pred_mask[i]:
                    valid = False
                    break
        if not valid:
            continue
        val = sum(float(values[i]) for i in range(n) if (mask >> i) & 1)
        if val > best_val + 1e-12:
            best_val = val
            best_mask = mask
    chosen = np.array([bool((best_mask >> i) & 1) for i in range(n)], dtype=bool)
    return best_val, chosen


def test_max_closure_matches_exact_brute_force_oracle_all_backends() -> None:
    """Every solver backend must achieve the exact global maximum-closure value with zero precedence violations."""
    # 3x3 top bench (z=0), 2x2 middle bench (z=-10), 1x1 bottom ore block (z=-20) -> 14 blocks
    rows = []
    # Top bench (9 waste overburden blocks, -10 each)
    for ix in range(3):
        for iy in range(3):
            rows.append((ix * 10.0, iy * 10.0, 0.0, -10.0))
    # Middle bench (4 blocks: 1 rich ore +45, 3 waste -12)
    for ix, iy, val in ((0, 0, -12.0), (1, 0, 45.0), (0, 1, -12.0), (1, 1, -12.0)):
        rows.append((ix * 10.0, iy * 10.0, -10.0, val))
    # Deep rich ore block at (10, 10, -20) worth +180 (requires overburden cone above)
    rows.append((10.0, 10.0, -20.0, 180.0))

    df = pd.DataFrame(rows, columns=["x", "y", "z", "val"])
    df["dx"] = 10.0
    df["dy"] = 10.0
    df["dz"] = 10.0
    df = add_grid_indices(df)
    arcs = build_precedence(df, slope_angle_deg=45.0, max_levels=3)
    values = df["val"].to_numpy(dtype=float)

    oracle_val, _ = _brute_force_max_closure(values, arcs)
    assert oracle_val > 0.0

    for method in ("scipy_dinic", "edmonds_karp", "preflow_push"):
        in_pit = solve_max_closure(values, arcs, method=method)
        # Verify zero precedence violations
        for b, p in arcs:
            if in_pit[b]:
                assert in_pit[p], f"{method}: block {b} mined without predecessor {p}"
        achieved = float(values[in_pit].sum())
        assert np.isclose(achieved, oracle_val, rtol=1e-9, atol=1e-6), (
            f"{method}: achieved {achieved} != exact oracle {oracle_val}"
        )


def test_reserve_valuation_and_nested_shell_monotonicity() -> None:
    """Nested pit shells must satisfy exact mass balance, monotonic growth, and zero nesting violations."""
    xs = np.arange(9) * 10.0
    ys = np.arange(9) * 10.0
    zs = -np.arange(5) * 10.0
    gx, gy, gz = np.meshgrid(xs, ys, zs, indexing="ij")
    cx, cy = 40.0, 40.0
    dist = np.hypot(gx - cx, gy - cy)
    grade = np.where(gz <= -10.0, np.clip(2.2 - 0.045 * dist, 0.0, None), 0.0)
    df = add_grid_indices(
        pd.DataFrame(
            {
                "x": gx.ravel(),
                "y": gy.ravel(),
                "z": gz.ravel(),
                "CU_PCT": grade.ravel(),
                "dx": 10.0,
                "dy": 10.0,
                "dz": 10.0,
                "density": 2.6,
            }
        )
    )
    econ = EconomicsConfig(
        grade_basis="mass_percent",
        mining_recovery=0.95,
        dilution=0.05,
        royalty_rate=0.03,
        mining_cost_per_tonne=2.5,
        processing_cost_per_tonne=12.0,
        products=[
            ProductConfig(
                name="CU",
                grade_col="CU_PCT",
                price=9000.0,
                plant_recovery=0.88,
                selling_cost_per_tonne=400.0,
            )
        ],
    )
    arcs = build_precedence(df, slope_angle_deg=45.0, max_levels=5)
    factors = [0.5, 0.75, 1.0, 1.25]
    solved, report, violations = run_nested_shells(df, arcs, econ, factors)

    assert violations == 0
    assert report["blocks"].is_monotonic_increasing
    assert (report["ore_tonnes"] + report["waste_tonnes"]).is_monotonic_increasing

    # Verify RF=1.0 shell reserves match direct block-by-block recomputation
    valued = value_blocks(df, econ, revenue_factor=1.0)
    rf1_row = report.loc[np.isclose(report["revenue_factor"], 1.0)].iloc[0]
    in_rf1 = solved["in_pit"].to_numpy()
    assert int(in_rf1.sum()) == int(rf1_row["blocks"])

    pit_blocks = valued[in_rf1]
    is_ore = pit_blocks["destination"].to_numpy() == ORE
    ore_t = float(pit_blocks.loc[is_ore, "ore_tonnes"].sum())
    waste_t = float(pit_blocks.loc[~is_ore, "rock_tonnes"].sum())
    assert np.isclose(ore_t, float(rf1_row["ore_tonnes"]), rtol=1e-6)
    assert np.isclose(waste_t, float(rf1_row["waste_tonnes"]), rtol=1e-6)
    if ore_t > 0:
        assert np.isclose(waste_t / ore_t, float(rf1_row["strip_ratio"]), rtol=1e-6)
    # Every mined block must satisfy precedence
    for b, p in arcs:
        if in_rf1[b]:
            assert in_rf1[p], f"precedence violation: block {b} mined without predecessor {p}"


def test_example_tin_end_to_end_reserve_reconciliation(tmp_path: Path) -> None:
    """Full pipeline run on bundled example_tin must reconcile reserves across shell, benches, and schedule."""
    src_proj = ROOT / "projects" / "example_tin"
    if not (src_proj / "project.yaml").is_file():
        pytest.skip("bundled example_tin project not present")

    work_proj = tmp_path / "example_tin"
    shutil.copytree(src_proj, work_proj)
    cfg = ProjectConfig.from_yaml(str(work_proj / "project.yaml"))
    res = run_project(cfg, verbose=False)

    assert res.nesting_violations == 0, f"nesting violations: {res.nesting_violations}"
    assert res.closure.get("ok") is True or res.closure.get("violations", 0) == 0, (
        f"pit closure failed: {res.closure}"
    )

    # Final pit shell row from report
    final_row = res.report.iloc[res.final_shell - 1]
    final_ore = float(final_row["ore_tonnes"])
    final_waste = float(final_row["waste_tonnes"])
    final_rock = final_ore + final_waste
    assert final_ore > 0 and final_rock > 0

    # Bench summary mass balance must equal final pit shell exactly
    assert res.bench is not None and len(res.bench) > 0
    assert np.isclose(float(res.bench["ore_tonnes"].sum()), final_ore, rtol=1e-5), (
        f"bench ore {res.bench['ore_tonnes'].sum()} != final pit ore {final_ore}"
    )
    assert np.isclose(float(res.bench["waste_tonnes"].sum()), final_waste, rtol=1e-5), (
        f"bench waste {res.bench['waste_tonnes'].sum()} != final pit waste {final_waste}"
    )

    # Production schedule mass balance must equal final pit shell exactly (zero lost/extra tonnes)
    assert res.schedule is not None and len(res.schedule) > 0
    sched_ore = float(res.schedule["ore_tonnes"].sum())
    sched_waste = float(res.schedule["waste_tonnes"].sum())
    assert np.isclose(sched_ore, final_ore, rtol=1e-5), (
        f"schedule ore {sched_ore} != final pit ore {final_ore}"
    )
    assert np.isclose(sched_waste, final_waste, rtol=1e-5), (
        f"schedule waste {sched_waste} != final pit waste {final_waste}"
    )

    # Economic dominance: best-case NPV >= worst-case NPV
    if res.schedule_best is not None and res.schedule_worst is not None:
        best_npv = float(res.schedule_best["discounted_cash_flow"].sum())
        worst_npv = float(res.schedule_worst["discounted_cash_flow"].sum())
        assert best_npv >= worst_npv - 1e-6, f"best NPV {best_npv} < worst NPV {worst_npv}"


def test_porphyry_multidomain_reserve_sanity_and_domain_geometries(tmp_path: Path) -> None:
    """Compact synthetic porphyry deposit (OXIDE/TRANS/FRESH) must reconcile reserves and honor domain slope angles."""
    import yaml

    xs = 500_000.0 + np.arange(11) * 20.0
    ys = 9_150_000.0 + np.arange(11) * 20.0
    zs = 1150.0 - np.arange(6) * 15.0
    gx, gy, gz = np.meshgrid(xs, ys, zs, indexing="ij")
    dist = np.hypot(gx - 500_100.0, gy - 9_150_100.0)
    depth = 1150.0 - gz
    domain = np.where(depth < 30.0, "OXIDE", np.where(depth < 60.0, "TRANS", "FRESH"))
    density = np.where(domain == "OXIDE", 2.45, np.where(domain == "TRANS", 2.65, 2.78))
    grade_factor = np.where(domain == "OXIDE", 0.35, np.where(domain == "TRANS", 1.80, 1.0))
    grade = np.clip(1.1 * np.exp(-((dist / 55.0) ** 2)) * grade_factor, 0.0, None)

    bm_path = tmp_path / "porphyry_small.csv"
    pd.DataFrame(
        {
            "EAST": gx.ravel(),
            "NORTH": gy.ravel(),
            "RL": gz.ravel(),
            "CU_PCT": grade.ravel(),
            "DENSITY": density.ravel(),
            "DOMAIN": domain.ravel(),
        }
    ).to_csv(bm_path, index=False)

    cfg_path = tmp_path / "project.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "project": {"name": "porphyry_small", "title": "Porphyry Small"},
                "block_model": {
                    "path": "porphyry_small.csv",
                    "x_col": "EAST",
                    "y_col": "NORTH",
                    "z_col": "RL",
                    "density_col": "DENSITY",
                    "domain_col": "DOMAIN",
                    "dx": 20.0,
                    "dy": 20.0,
                    "dz": 15.0,
                },
                "economics": {
                    "grade_basis": "mass_percent",
                    "mining_recovery": 0.95,
                    "dilution": 0.05,
                    "royalty_rate": 0.04,
                    "mining_cost_per_tonne": 2.2,
                    "processing_cost_per_tonne": 9.0,
                    "products": [
                        {
                            "name": "CU",
                            "grade_col": "CU_PCT",
                            "price": 9000.0,
                            "plant_recovery": 0.88,
                            "selling_cost_per_tonne": 700.0,
                        }
                    ],
                },
                "slope": {
                    "overall_angle_deg": 42.0,
                    "domain_angles": {"OXIDE": 35.0, "TRANS": 40.0, "FRESH": 45.0},
                },
                "design": {"enabled": True, "bench_height": 15.0, "bench_face_angle_deg": 70.0, "cell": 5.0},
                "shells": {"revenue_factors": [0.5, 0.75, 1.0, 1.2]},
                "final_pit": {"criterion": "average", "tolerance": 0.01},
                "pushbacks": {"method": "shells", "duration_years": "auto", "min_width": 40.0},
                "schedule": {"enabled": True, "ore_capacity": 600_000.0, "basis": "tonnes", "discount_rate": 0.10},
                "output": {
                    "directory": "out",
                    "write_dxf": False,
                    "write_excel": False,
                    "write_pdf": False,
                    "write_plot": False,
                    "write_3d": False,
                },
            }
        ),
        encoding="utf-8",
    )

    cfg = ProjectConfig.from_yaml(str(cfg_path))
    res = run_project(cfg, verbose=False)

    assert res.nesting_violations == 0
    assert res.closure.get("ok") is True or res.closure.get("violations", 0) == 0

    final_row = res.report.iloc[res.final_shell - 1]
    final_ore = float(final_row["ore_tonnes"])
    final_waste = float(final_row["waste_tonnes"])
    assert final_ore > 0 and final_waste > 0
    assert np.isclose(float(final_row["strip_ratio"]), final_waste / final_ore, rtol=1e-6)

    assert np.isclose(float(res.bench["ore_tonnes"].sum()), final_ore, rtol=1e-5)
    assert np.isclose(float(res.bench["waste_tonnes"].sum()), final_waste, rtol=1e-5)
    assert np.isclose(float(res.schedule["ore_tonnes"].sum()), final_ore, rtol=1e-5)
    assert np.isclose(float(res.schedule["waste_tonnes"].sum()), final_waste, rtol=1e-5)

    best_npv = float(res.schedule_best["discounted_cash_flow"].sum())
    worst_npv = float(res.schedule_worst["discounted_cash_flow"].sum())
    assert best_npv >= worst_npv - 1e-6

    assert res.design is not None and "schedule_reconciliation" in res.design
    from pitopt.core.design import domain_geometries

    dom_geoms = domain_geometries(
        cfg.slope.overall_angle_deg,
        cfg.design.bench_height,
        cfg.design.bench_face_angle_deg,
        cfg.design.berm_width,
        cfg.slope.domain_angles,
    )
    assert set(dom_geoms) == {"OXIDE", "TRANS", "FRESH"}
    assert dom_geoms["OXIDE"].berm_width > dom_geoms["TRANS"].berm_width > dom_geoms["FRESH"].berm_width


def test_jorc_kcmi_reserve_statement_waterfall_lom_cap_area_ha_and_downgrade(tmp_path: Path) -> None:
    """CP-ACM / JORC / KCMI audit: Proved + Probable == Plant Feed, Inferred == 0 reserve,
    diluted ROM head grade, area (ha) waterfall, IUP max_periods truncation, and Measured->Probable downgrade."""
    import json

    import openpyxl
    import yaml

    rows = []
    for ix in range(8):
        for iy in range(8):
            for iz in range(4):
                x, y, z = ix * 10.0 + 5.0, iy * 10.0 + 5.0, -iz * 5.0 - 2.5
                dist = np.hypot(x - 40.0, y - 40.0)
                au = float(np.clip(3.2 - 0.06 * dist - 0.15 * iz, 0.0, None))
                if dist <= 18.0:
                    cls = "TERUKUR"
                elif dist <= 32.0:
                    cls = "TERTUNJUK1" if ix % 2 == 0 else "TERTUNJUK2"
                else:
                    cls = "TEREKA"
                    au = max(au, 2.5) if iz == 1 else au  # high-grade Inferred inside cone must stay waste!
                rows.append((x, y, z, round(au, 4), 2.5, "ORE_ZONE", cls))

    bm_path = tmp_path / "blocks.csv"
    pd.DataFrame(rows, columns=["X", "Y", "Z", "AU_GPT", "SG", "DOMAIN", "CLASS"]).to_csv(bm_path, index=False)

    def make_cfg(downgrade: bool = False, lom_limit: int | None = 2) -> Path:
        p = tmp_path / f"proj_{downgrade}_{lom_limit}.yaml"
        p.write_text(
            yaml.safe_dump(
                {
                    "project": {"name": "cp_audit"},
                    "block_model": {
                        "path": "blocks.csv",
                        "x_col": "X",
                        "y_col": "Y",
                        "z_col": "Z",
                        "density_col": "SG",
                        "domain_col": "DOMAIN",
                        "class_col": "CLASS",
                        "dx": 10.0,
                        "dy": 10.0,
                        "dz": 5.0,
                        "include_classes": ["TERUKUR", "TERTUNJUK1", "TERTUNJUK2"],
                        "downgrade_measured_to_probable": downgrade,
                    },
                    "economics": {
                        "grade_basis": "gpt",
                        "mining_recovery": 0.95,
                        "dilution": 0.05,
                        "royalty_rate": 0.04,
                        "mining_cost_per_tonne": 3.0,
                        "processing_cost_per_tonne": 18.0,
                        "products": [{"name": "AU", "grade_col": "AU_GPT", "price": 2200.0, "price_unit": "oz", "plant_recovery": 0.90}],
                    },
                    "slope": {"overall_angle_deg": 45.0},
                    "design": {"enabled": True, "bench_height": 5.0, "bench_face_angle_deg": 65.0, "cell": 2.5},
                    "shells": {"revenue_factors": [0.6, 0.8, 1.0]},
                    "final_pit": {"criterion": "average", "tolerance": 0.01},
                    "pushbacks": {"method": "shells", "duration_years": "auto", "min_width": 20.0},
                    "schedule": {
                        "enabled": True,
                        "ore_capacity": 12_000.0,
                        "lom_limit_periods": lom_limit,
                        "basis": "tonnes",
                        "discount_rate": 0.10,
                    },
                    "output": {
                        "directory": f"out_{downgrade}_{lom_limit}",
                        "write_dxf": False,
                        "write_excel": True,
                        "write_pdf": True,
                        "write_plot": False,
                        "write_3d": False,
                    },
                }
            ),
            encoding="utf-8",
        )
        return p

    cfg = ProjectConfig.from_yaml(str(make_cfg(downgrade=False, lom_limit=2)))
    res = run_project(cfg, verbose=False)

    stmt = res.reserve_statement
    assert stmt is not None
    shell_tbl = {r["category"]: r for r in stmt["shell"]["categories"]}
    assert shell_tbl["Proved"]["rom_tonnes"] > 0
    assert shell_tbl["Probable"]["rom_tonnes"] > 0
    total_rom = shell_tbl["Total"]["rom_tonnes"]
    assert total_rom == pytest.approx(shell_tbl["Proved"]["rom_tonnes"] + shell_tbl["Probable"]["rom_tonnes"], rel=1e-9)

    # Analytical ROM head grade check: rom_grade == insitu_grade / (1 + dilution)
    for cat in ("Proved", "Probable", "Total"):
        row = shell_tbl[cat]
        assert row["rom_grades"]["AU"] == pytest.approx(row["insitu_grades"]["AU"] / 1.05, rel=1e-9)

    # Inferred inside pit must carry zero reserve and be tracked as In-Pit Inferred Waste
    assert stmt["shell"]["in_pit_inferred_waste"]["insitu_tonnes"] > 0

    # Area (ha) & LoM IUP truncation waterfall check
    wf = stmt["waterfall"]
    assert wf["model_area_ha"] == pytest.approx(64 * 100.0 / 10_000.0, rel=1e-9)  # 8x8 x 100 m2 = 0.64 ha
    assert wf["model_area_ha"] >= wf["pit_shell_area_ha"] >= wf["scheduled_lom_area_ha"] > 0
    assert wf["less_beyond_lom_iup_limit"]["insitu_tonnes"] > 0
    assert stmt["scheduled_lom"]["categories"][2]["rom_tonnes"] < total_rom
    assert len(stmt["resources_exclusive_of_reserves"]) >= 2

    # Verify JSON, Excel sheets, and PDF presence
    doc = json.loads(Path(res.outputs["results_json"]).read_text(encoding="utf-8"))
    assert "reserve_statement" in doc
    wb = openpyxl.load_workbook(res.outputs["excel_report"], read_only=True)
    assert "Reserve Statement" in wb.sheetnames
    assert "Resource Reconciliation" in wb.sheetnames
    wb.close()
    assert Path(res.outputs["pdf_report"]).stat().st_size > 1000

    # Downgrade Measured -> Probable check
    cfg_dg = ProjectConfig.from_yaml(str(make_cfg(downgrade=True, lom_limit=None)))
    res_dg = run_project(cfg_dg, verbose=False)
    dg_tbl = {r["category"]: r for r in res_dg.reserve_statement["shell"]["categories"]}
    assert dg_tbl["Proved"]["rom_tonnes"] == 0.0
    assert dg_tbl["Probable"]["rom_tonnes"] == pytest.approx(dg_tbl["Total"]["rom_tonnes"], rel=1e-9)
    assert res_dg.reserve_statement["downgraded_measured_to_probable"] is True

