# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Independent whole-block capacity and cash timing examples."""
import numpy as np
import pandas as pd
import pytest

from pitopt.core.schedule import schedule_design, schedule_production, schedule_summary


def model():
    return pd.DataFrame({'x': [0, 1, 2], 'y': [0, 0, 0], 'bench': [0, 0, 0], 'shell': [1, 1, 1],
                         'destination': [0, 1, 1], 'ore_tonnes': [0, 6, 6], 'rock_tonnes': [8, 6, 6],
                         'volume': [8, 6, 6], 'value': [-8, 60, 60]})


@pytest.mark.parametrize('basis', ['tonnes', 'volume'])
def test_waste_then_ore_obeys_both_capacities_and_actual_cash(basis):
    report = schedule_production(model(), np.ones(3, dtype=bool), 10, total_capacity=10, capacity_basis=basis)
    assert report.period.tolist() == [1, 2, 3]
    assert report.rock_tonnes.tolist() == [8, 6, 6]
    assert report.ore_tonnes.tolist() == [0, 6, 6]
    assert report.cash_flow.tolist() == [-8, 60, 60]
    assert report.attrs['block_period'].tolist() == [1, 2, 3]
    assert report.discounted_cash_flow.sum() == pytest.approx(-8 / 1.1 + 60 / 1.1**2 + 60 / 1.1**3)


def test_plant_capacity_is_not_allowed_one_block_over():
    report = schedule_production(model(), np.ones(3, dtype=bool), 10)
    assert report.ore_tonnes.tolist() == [6, 6]
    assert report.cash_flow.tolist() == [52, 60]


@pytest.mark.parametrize('options', [{'ore_capacity': 5}, {'total_capacity': 7}, {'max_periods': 1},
                                   {'ore_capacity': float('nan')}, {'total_capacity': 0}])
def test_infeasible_schedule_fails_instead_of_reporting_overload(options):
    kwargs = {'ore_capacity': 10, 'total_capacity': 10}
    kwargs.update(options)
    with pytest.raises(ValueError):
        schedule_production(model(), np.ones(3, dtype=bool), **kwargs)


def test_schedule_design_conserves_tonnage_and_respects_precedence():
    """schedule_design schedules in_design blocks (including shell==0 expansion),
    conserving rock/ore/waste/cash and respecting bench-downward precedence."""
    blocks = pd.DataFrame({
        "x": [0.0, 10.0, 0.0, 10.0],
        "y": [0.0, 0.0, 0.0, 0.0],
        "z": [10.0, 10.0, 0.0, 0.0],
        "bench": [1, 1, 0, 0],
        "shell": [1, 0, 1, 0],
        "pushback": [1, 0, 1, 0],
        "destination": [0, 1, 1, 0],
        "ore_tonnes": [0.0, 5.0, 8.0, 0.0],
        "rock_tonnes": [10.0, 5.0, 8.0, 10.0],
        "volume": [4.0, 2.0, 3.2, 4.0],
        "value": [-10.0, 40.0, 80.0, -10.0],
    })
    in_design = np.array([True, True, True, True])
    report = schedule_design(blocks, in_design, ore_capacity=10.0, total_capacity=15.0, discount_rate=0.10)
    summary = schedule_summary(report)

    assert summary["ore_tonnes"] == pytest.approx(13.0)
    assert summary["waste_tonnes"] == pytest.approx(20.0)
    assert summary["volume"] == pytest.approx(13.2)
    assert summary["total_cash_flow"] == pytest.approx(100.0)
    assert summary["npv"] == pytest.approx(report["discounted_cash_flow"].sum())

    bp = report.attrs["block_period"]
    assert len(bp) == 4
    # Bench 0 (lower) must not be mined in an earlier period than bench 1 (upper) at same (x, y)
    assert bp.loc[2] >= bp.loc[0]
    assert bp.loc[3] >= bp.loc[1]


def test_schedule_design_empty_mask_raises():
    with pytest.raises(ValueError):
        schedule_design(model(), np.zeros(3, dtype=bool), ore_capacity=10.0)


def test_volume_feed_capacity(tmp_path):
    """WP-50 (SCH-01): Volumetric plant feed capacity uses feed_volume = volume * mining_recovery * (1 + dilution),
    total_capacity uses in-situ volume, waste adds 0 to feed, and density_known=False rejects tonnes basis."""
    from pitopt.config import (
        BlockModelConfig,
        DesignConfig,
        EconomicsConfig,
        FinalPitConfig,
        OutputConfig,
        ProductConfig,
        ProjectConfig,
        PushbackConfig,
        ScheduleConfig,
        SensitivityConfig,
        ShellsConfig,
        SlopeConfig,
        SurfaceConfig,
    )
    from pitopt.core.economics import value_blocks
    from pitopt.pipeline import run

    # 1. Two ore blocks 10 m3 each, rho=1, recovery=1, dilution=0.20, ore_capacity=20 m3 -> feed 12 m3 each -> P1 & P2
    econ = EconomicsConfig(
        grade_basis="kgm3",
        mining_recovery=1.0,
        dilution=0.20,
        processing_cost_per_volume=1.0,
        mining_cost_per_volume=1.0,
        products=[ProductConfig(name="sn", grade_col="sn", price=100.0, price_unit="kg", plant_recovery=1.0)],
    )
    raw = pd.DataFrame({
        "x": [0.0, 10.0],
        "y": [0.0, 0.0],
        "z": [0.0, 0.0],
        "dx": [1.0, 1.0],
        "dy": [1.0, 1.0],
        "dz": [10.0, 10.0],
        "volume": [10.0, 10.0],
        "density": [1.0, 1.0],
        "sn": [1.0, 1.0],
        "bench": [0, 0],
        "shell": [1, 1],
    })
    valued = value_blocks(raw, econ)
    assert valued["feed_volume"].tolist() == pytest.approx([12.0, 12.0])
    plan = schedule_production(valued, np.ones(2, dtype=bool), ore_capacity=20.0, capacity_basis="volume")
    assert plan["period"].tolist() == [1, 2]
    assert plan["feed_volume"].tolist() == pytest.approx([12.0, 12.0])
    assert plan["ore_volume"].tolist() == pytest.approx([10.0, 10.0])

    # 2. Waste block + ore block: waste adds 0 to feed, total_capacity binds on in-situ volume
    mixed = pd.DataFrame({
        "x": [0.0, 10.0, 20.0],
        "y": [0.0, 0.0, 0.0],
        "z": [0.0, 0.0, 0.0],
        "dx": [1.0, 1.0, 1.0],
        "dy": [1.0, 1.0, 1.0],
        "dz": [10.0, 10.0, 10.0],
        "volume": [10.0, 10.0, 10.0],
        "density": [1.0, 1.0, 1.0],
        "sn": [0.0, 1.0, 1.0],
        "bench": [0, 0, 0],
        "shell": [1, 1, 1],
    })
    valued_mixed = value_blocks(mixed, econ)
    assert valued_mixed["destination"].tolist() == [0, 1, 1]
    plan_moved = schedule_production(
        valued_mixed, np.ones(3, dtype=bool), ore_capacity=100.0, total_capacity=15.0, capacity_basis="volume"
    )
    assert plan_moved["period"].tolist() == [1, 2, 3]
    assert plan_moved["volume"].tolist() == pytest.approx([10.0, 10.0, 10.0])
    assert plan_moved["feed_volume"].tolist() == pytest.approx([0.0, 12.0, 12.0])
    # Ore (10 m3 in situ, 12 m3 feed) fits with waste (10 m3 in situ) when total_capacity=20 and ore_capacity=12
    plan_wo = schedule_production(
        valued_mixed, np.ones(3, dtype=bool), ore_capacity=12.0, total_capacity=20.0, capacity_basis="volume"
    )
    assert plan_wo["period"].tolist() == [1, 2]
    assert plan_wo["feed_volume"].tolist() == pytest.approx([12.0, 12.0])
    assert plan_wo["volume"].tolist() == pytest.approx([20.0, 10.0])

    # 3. Mining loss (mining_recovery=0.8, dilution=0.25 -> feed_volume = 10 * 0.8 * 1.25 = 10.0, moved = 10.0)
    econ_loss = EconomicsConfig(
        grade_basis="kgm3",
        mining_recovery=0.8,
        dilution=0.25,
        processing_cost_per_volume=1.0,
        mining_cost_per_volume=1.0,
        products=[ProductConfig(name="sn", grade_col="sn", price=100.0, price_unit="kg", plant_recovery=1.0)],
    )
    valued_loss = value_blocks(raw, econ_loss)
    assert valued_loss["feed_volume"].tolist() == pytest.approx([10.0, 10.0])
    plan_loss = schedule_production(
        valued_loss, np.ones(2, dtype=bool), ore_capacity=20.0, total_capacity=15.0, capacity_basis="volume"
    )
    assert plan_loss["period"].tolist() == [1, 2]
    assert plan_loss["feed_volume"].tolist() == pytest.approx([10.0, 10.0])
    assert plan_loss["volume"].tolist() == pytest.approx([10.0, 10.0])
    # Without total_capacity constraint, both 10.0 m3 feed blocks fit in period 1 under ore_capacity=20.0
    plan_loss_feed = schedule_production(valued_loss, np.ones(2, dtype=bool), ore_capacity=20.0, capacity_basis="volume")
    assert plan_loss_feed["period"].tolist() == [1]
    assert plan_loss_feed["feed_volume"].tolist() == pytest.approx([20.0])

    # 4. Minimal DataFrame without feed_volume still works (falls back to volume)
    minimal_plan = schedule_production(model(), np.ones(3, dtype=bool), ore_capacity=10.0, capacity_basis="volume")
    assert minimal_plan["feed_volume"].tolist() == pytest.approx([6.0, 6.0])
    assert minimal_plan["ore_volume"].tolist() == pytest.approx([6.0, 6.0])

    # 5. Config validation rejects tonnes basis for periods-only / total_capacity schedule when density_known=False
    csv_path = tmp_path / "bm.csv"
    raw[["x", "y", "z", "sn"]].to_csv(csv_path, index=False)
    invalid_cfg = ProjectConfig(
        name="nodens",
        block_model=BlockModelConfig(path=str(csv_path), dx=10, dy=10, dz=10, density_known=False),
        surface=SurfaceConfig(),
        economics=econ,
        slope=SlopeConfig(overall_angle_deg=45.0),
        design=DesignConfig(enabled=False),
        shells=ShellsConfig(revenue_factors=[1.0]),
        final_pit=FinalPitConfig(),
        pushbacks=PushbackConfig(),
        schedule=ScheduleConfig(enabled=True, periods=3, ore_capacity=0.0, basis="tonnes", total_capacity=20000.0),
        sensitivity=SensitivityConfig(enabled=False),
        output=OutputConfig(directory=str(tmp_path / "bad_out"), write_excel=False, write_pdf=False, write_3d=False),
    )
    with pytest.raises(ValueError, match="density"):
        invalid_cfg.validate()

    # 6. Full volumetric pipeline (kg/m3 and g/m3 without density, periods-sized capacity, dilution > 0)
    for basis, grade_val, price_val in (("kgm3", 2.0, 100.0), ("gm3", 2000.0, 100.0)):
        bm_dir = tmp_path / f"pipe_{basis}"
        bm_dir.mkdir()
        rows = [{"X": 10.0 * i, "Y": 0.0, "Z": 0.0, "grade": grade_val} for i in range(4)]
        p_csv = bm_dir / "bm.csv"
        pd.DataFrame(rows).to_csv(p_csv, index=False)
        cfg_vol = ProjectConfig(
            name=f"vol_{basis}",
            block_model=BlockModelConfig(path=str(p_csv), dx=10.0, dy=10.0, dz=1.0, density_known=False),
            surface=SurfaceConfig(),
            economics=EconomicsConfig(
                grade_basis=basis,
                mining_recovery=1.0,
                dilution=0.20,
                mining_cost_per_volume=1.0,
                processing_cost_per_volume=1.0,
                products=[ProductConfig(name="sn", grade_col="grade", price=price_val, price_unit="kg", plant_recovery=1.0)],
            ),
            slope=SlopeConfig(overall_angle_deg=45.0),
            design=DesignConfig(enabled=False),
            shells=ShellsConfig(revenue_factors=[1.0]),
            final_pit=FinalPitConfig(),
            pushbacks=PushbackConfig(count=1),
            schedule=ScheduleConfig(enabled=True, periods=2, ore_capacity=0.0, basis="volume", discount_rate=0.10),
            sensitivity=SensitivityConfig(enabled=False),
            output=OutputConfig(directory=str(bm_dir / "out"), write_excel=False, write_pdf=False, write_3d=False),
        )
        cfg_vol.validate()
        res = run(cfg_vol, verbose=False)
        assert res.schedule is not None
        assert res.schedule["feed_volume"].sum() == pytest.approx(4 * 100.0 * 1.20)
        assert res.schedule["ore_volume"].sum() == pytest.approx(4 * 100.0)
        assert res.schedule["period"].tolist() == [1, 2]
        assert res.report["feed_volume"].max() == pytest.approx(4 * 100.0 * 1.20)
        assert res.report["ore_volume"].max() == pytest.approx(4 * 100.0)
