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
