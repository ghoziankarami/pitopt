"""Reduced precedence is valid only when its abstract paths exist in the model."""
import numpy as np
import pandas as pd
import pytest

from pitopt.core.precedence import (
    add_grid_indices,
    build_precedence,
    precedence_arc_upper_bound,
    reduced_template_is_safe,
    reduced_template_safe_rows,
)


def blocks(cells, domains=None):
    frame = pd.DataFrame(
        [{"x": i * 10.0 + 5, "y": j * 10.0 + 5, "z": k * 10.0 + 5,
          "dx": 10.0, "dy": 10.0, "dz": 10.0}
         for i, j, k in cells]
    )
    if domains is not None:
        frame["domain"] = domains
    return add_grid_indices(frame)


def closure(arcs, n):
    graph = [set() for _ in range(n)]
    for source, predecessor in arcs:
        graph[source].add(predecessor)
    result = []
    for origin in range(n):
        seen, todo = set(), list(graph[origin])
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                todo.extend(graph[node])
        result.append(seen)
    return result


def test_dense_uniform_grid_keeps_reduction_and_matches_full_closure():
    df = blocks([(i, j, k) for k in range(4) for i in range(4) for j in range(4)])
    safe = reduced_template_safe_rows(df, 45.0, max_levels=3)
    assert safe.any() and (~safe).any()
    reduced = build_precedence(df, 45.0, max_levels=3, reduce_template=True)
    full = build_precedence(df, 45.0, max_levels=3, reduce_template=False)
    assert closure(reduced, len(df)) == closure(full, len(df))
    assert precedence_arc_upper_bound(df, 45.0, max_levels=3) == len(reduced)


def test_sparse_three_level_hole_restores_direct_cone_arc_and_closure():
    # (2,-1,0) is represented as two abstract level-one moves, but there is
    # no actual level-one block. The full cone still has the direct arc.
    df = blocks([(0, 0, 0), (-1, 0, 2)])
    assert not reduced_template_is_safe(df, 45.0)
    reduced_mode = build_precedence(df, 45.0, max_levels=3, reduce_template=True)
    full = build_precedence(df, 45.0, max_levels=3, reduce_template=False)
    assert set(map(tuple, reduced_mode)) == set(map(tuple, full))
    assert closure(reduced_mode, len(df)) == closure(full, len(df))
    assert precedence_arc_upper_bound(df, 45.0, max_levels=3) == len(full)


def test_layered_angle_change_breaks_reduced_path_even_with_intermediate_cell():
    # Bottom's 45-degree cone reaches the upper block through the level-one
    # cell in the abstract reduction. The actual midpoint's 20-degree cone
    # is too steep to move horizontally, so bottom needs the direct arc.
    df = blocks([(0, 0, 0), (0, 0, 1), (-1, 0, 2)], ["base", "steeper", "steeper"])
    angles = {"base": 45.0, "steeper": 70.0}
    assert not reduced_template_is_safe(df, 45.0, angles)
    reduced_mode = build_precedence(df, 45.0, max_levels=3, domain_angles=angles)
    full = build_precedence(df, 45.0, max_levels=3, reduce_template=False, domain_angles=angles)
    assert set(map(tuple, reduced_mode)) == set(map(tuple, full))
    assert closure(reduced_mode, len(df)) == closure(full, len(df))
    assert precedence_arc_upper_bound(df, 45.0, 3, True, angles) == len(reduced_mode)


def test_duplicate_grid_coordinates_are_not_mistaken_for_a_dense_safe_grid():
    df = blocks([(0, 0, 0), (1, 0, 0), (1, 0, 0)])
    with pytest.raises(ValueError, match="duplicate centres"):
        build_precedence(df, 45.0, max_levels=3)
    with pytest.raises(ValueError, match="duplicate centres"):
        precedence_arc_upper_bound(df, 45.0, max_levels=3)


def test_random_sparse_and_layered_grids_match_full_transitive_closure():
    for seed in range(20):
        rng = np.random.default_rng(seed)
        cells = [(i, j, k) for k in range(4) for i in range(4) for j in range(4)]
        chosen = [cell for cell in cells if rng.random() < 0.68]
        if len(chosen) < 2:
            chosen = cells[:2]
        domains = rng.choice(["A", "B"], size=len(chosen)).tolist()
        df = blocks(chosen, domains)
        angles = {"A": 35.0, "B": 55.0}
        reduced = build_precedence(df, 45.0, max_levels=3, domain_angles=angles)
        full = build_precedence(df, 45.0, max_levels=3, reduce_template=False, domain_angles=angles)
        assert closure(reduced, len(df)) == closure(full, len(df)), f"seed={seed}"
        assert precedence_arc_upper_bound(df, 45.0, 3, True, angles) == len(reduced), f"seed={seed}"


def test_exact_arc_count_matches_auto_level_build_for_sparse_and_layered_grids():
    for seed in range(8):
        rng = np.random.default_rng(seed + 100)
        cells = [(i, j, k) for k in range(3) for i in range(3) for j in range(3)]
        chosen = [cell for cell in cells if rng.random() < 0.72]
        if len(chosen) < 2:
            chosen = cells[:2]
        domains = rng.choice(["A", "B"], size=len(chosen)).tolist()
        df = blocks(chosen, domains)
        angles = {"A": 32.0, "B": 57.0}
        arcs = build_precedence(df, 45.0, domain_angles=angles)
        assert precedence_arc_upper_bound(df, 45.0, domain_angles=angles) == len(arcs), f"seed={seed}"
        full = build_precedence(df, 45.0, reduce_template=False, domain_angles=angles)
        assert closure(arcs, len(df)) == closure(full, len(df)), f"seed={seed}"


def _rect_cfg(
    dx: float = 20.0,
    dy: float = 5.0,
    dz: float = 5.0,
    slope_deg: float = 45.0,
    domain_angles: dict | None = None,
    sector_angles: list[dict] | None = None,
):
    from pitopt.config import (
        BlockModelConfig,
        DesignConfig,
        EconomicsConfig,
        FinalPitConfig,
        OutputConfig,
        ProjectConfig,
        PushbackConfig,
        ScheduleConfig,
        SensitivityConfig,
        ShellsConfig,
        SlopeConfig,
        SurfaceConfig,
    )

    return ProjectConfig(
        name="rect_verify",
        block_model=BlockModelConfig("dummy.csv", dx=dx, dy=dy, dz=dz),
        surface=SurfaceConfig(),
        economics=EconomicsConfig(products=[]),
        slope=SlopeConfig(
            overall_angle_deg=slope_deg,
            domain_angles=domain_angles or {},
            sector_angles=sector_angles or [],
        ),
        design=DesignConfig(),
        shells=ShellsConfig(),
        final_pit=FinalPitConfig(),
        pushbacks=PushbackConfig(),
        schedule=ScheduleConfig(),
        sensitivity=SensitivityConfig(),
        output=OutputConfig(),
    )


def _rect_blocks(coords, dx: float, dy: float, dz: float, *, in_pit=None, period=None, domain=None):
    frame = pd.DataFrame(
        [{"x": x, "y": y, "z": z, "dx": dx, "dy": dy, "dz": dz} for x, y, z in coords]
    )
    if in_pit is not None:
        frame["in_pit"] = in_pit
    if period is not None:
        frame["period"] = period
    if domain is not None:
        frame["domain"] = domain
    return add_grid_indices(frame)


def test_rectangular_cone_rotation():
    from pitopt.core.verify import cone_check, schedule_check, wall_check

    # Audit R1: 20x5x5 and 90-degree rotated 5x20x5 must yield identical violations.
    cases = [
        (20.0, 5.0, 5.0, [(0.0, 0.0, 0.0), (0.0, 10.0, 35.0)]),
        (5.0, 20.0, 5.0, [(0.0, 0.0, 0.0), (10.0, 0.0, 35.0)]),
    ]
    for dx, dy, dz, coords in cases:
        cfg = _rect_cfg(dx=dx, dy=dy, dz=dz, slope_deg=45.0)
        df_cone = _rect_blocks(coords, dx, dy, dz, in_pit=[True, False])
        arcs = build_precedence(df_cone, 45.0, max_levels=7)
        assert len(arcs) == 1

        cone = cone_check(cfg, df_cone)
        assert cone["in_pit_blocks_with_unmined_block_inside_cone"] == 1

        df_late = _rect_blocks(coords, dx, dy, dz, in_pit=[True, True], period=[1, 2])
        schedule = schedule_check(cfg, df_late)
        assert schedule["blocks_mined_before_a_block_in_their_cone"] == 1

        df_zero = _rect_blocks(coords, dx, dy, dz, in_pit=[True, True], period=[1, 0])
        assert schedule_check(cfg, df_zero)["blocks_mined_before_a_block_in_their_cone"] == 1

        df_ok = _rect_blocks(coords, dx, dy, dz, in_pit=[True, True], period=[1, 1])
        assert schedule_check(cfg, df_ok)["blocks_mined_before_a_block_in_their_cone"] == 0

        # Empty cell control: no actual block exists at the upper coordinate.
        df_empty = _rect_blocks([coords[0]], dx, dy, dz, in_pit=[True], period=[1])
        assert cone_check(cfg, df_empty)["in_pit_blocks_with_unmined_block_inside_cone"] == 0
        assert schedule_check(cfg, df_empty)["blocks_mined_before_a_block_in_their_cone"] == 0

    # Vertical 5x5x5 control for period=[1, 0] vs period=[1, 1].
    v_coords = [(0.0, 0.0, 0.0), (0.0, 0.0, 5.0)]
    v_cfg = _rect_cfg(dx=5.0, dy=5.0, dz=5.0, slope_deg=45.0)
    assert schedule_check(
        v_cfg, _rect_blocks(v_coords, 5.0, 5.0, 5.0, in_pit=[True, True], period=[1, 0])
    )["blocks_mined_before_a_block_in_their_cone"] == 1
    assert schedule_check(
        v_cfg, _rect_blocks(v_coords, 5.0, 5.0, 5.0, in_pit=[True, True], period=[1, 1])
    )["blocks_mined_before_a_block_in_their_cone"] == 0

    # Wall check rectangular symmetry and hand-computed distance/excess.
    # d = 5 m, rise = 40 + 5 = 45 m, allowed = 5*1 + 5 + 20*1 = 30 m -> excess = 15 m.
    wall_cases = [
        (20.0, 5.0, 5.0, [(0.0, 0.0, 0.0), (0.0, 5.0, 40.0)]),
        (5.0, 20.0, 5.0, [(0.0, 0.0, 0.0), (5.0, 0.0, 40.0)]),
    ]
    for dx, dy, dz, coords in wall_cases:
        w_cfg = _rect_cfg(dx=dx, dy=dy, dz=dz, slope_deg=45.0)
        df_wall = _rect_blocks(coords, dx, dy, dz, in_pit=[True, False])
        walls = wall_check(w_cfg, df_wall, elevation=None)
        assert walls["violations"] == 1
        assert walls["worst_excess_m"] == pytest.approx(15.0)

    # Non-axial bearing sector check on 20x5x5 cells:
    # di=1, dj=2 -> East=20 m, North=10 m -> physical bearing atan2(20, 10) = 63.43 deg, dist = 22.36 m.
    # 60 deg sector covers 0..45 deg; 45 deg sector covers 45..360 deg.
    # At 45 deg: radius = 60/tan(45) - 20 = 40 m >= 22.36 m -> 1 violation.
    sectors = [
        {"azimuth_from": 0, "azimuth_to": 45, "angle_deg": 60.0},
        {"azimuth_from": 45, "azimuth_to": 360, "angle_deg": 45.0},
    ]
    sec_cfg = _rect_cfg(dx=20.0, dy=5.0, dz=5.0, slope_deg=45.0, sector_angles=sectors)
    df_sec = _rect_blocks([(0.0, 0.0, 0.0), (20.0, 10.0, 60.0)], 20.0, 5.0, 5.0, in_pit=[True, False])
    assert cone_check(sec_cfg, df_sec)["in_pit_blocks_with_unmined_block_inside_cone"] == 1

    # Domain angle override on rectangular cells against hand-computed radius.
    # WEAK=35 deg, level=6 (dz=30): r = 30/tan(35) - 20 = 22.84 m -> catches (0, 20, 30), misses (0, 25, 30).
    dom_cfg = _rect_cfg(dx=20.0, dy=5.0, dz=5.0, slope_deg=60.0, domain_angles={"WEAK": 35.0})
    df_dom_hit = _rect_blocks([(0.0, 0.0, 0.0), (0.0, 20.0, 30.0)], 20.0, 5.0, 5.0, in_pit=[True, False], domain=["WEAK", "WEAK"])
    assert cone_check(dom_cfg, df_dom_hit)["in_pit_blocks_with_unmined_block_inside_cone"] == 1
    df_dom_miss = _rect_blocks([(0.0, 0.0, 0.0), (0.0, 25.0, 30.0)], 20.0, 5.0, 5.0, in_pit=[True, False], domain=["WEAK", "WEAK"])
    assert cone_check(dom_cfg, df_dom_miss)["in_pit_blocks_with_unmined_block_inside_cone"] == 0
