# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Slope precedence: which blocks must come out before a given block can.

The pattern is the usual fixed cone template on a regular block model —
block b's predecessors are the blocks in the benches above whose
horizontal offset falls inside the slope cone,
    offset <= (levels_above * dz) / tan(slope_angle)

Two things make this usable on a real model rather than a toy:

1. The template can be *reduced*. Each source uses reduced offsets only when
   every omitted full-cone edge has a real intermediate path through cells
   with the same effective angle. Topographic holes or domain contacts use
   full offsets for affected sources. Set reduce_template=False to request
   the full cone for every source.

2. Arc generation is vectorised over the grid instead of looping per
   block, which is the difference between seconds and hours at 10^5+
   blocks.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MAX_LOOKUP_CELLS = 200_000_000
TEMPLATE_REACH_BLOCKS = 3


def auto_bench_levels(slope_angle_deg: float, dx: float, dz: float, minimum: int = 8) -> int:
    """
    How many benches the cone template has to span.

    The cone at n benches up has radius n * dz / tan(slope). Until that
    radius reaches the diagonal neighbour (dx * sqrt 2), diagonal walls are
    only constrained through two axis steps chained together, which makes
    them much steeper than the design angle. The fixed "8 levels" rule of
    thumb assumes roughly cubic blocks; on flat blocks — 10 m wide, 1 m
    high — 8 levels reach 14 m and leave the diagonal at ~40 degrees for a
    30 degree design. Sizing the template to reach a few blocks out keeps
    every direction within a couple of degrees of the target.
    """
    tan = math.tan(math.radians(slope_angle_deg))
    return max(minimum, int(math.ceil(TEMPLATE_REACH_BLOCKS * dx * tan / dz)))


def effective_slope(
    slope_angle_deg: float, dx: float, dz: float, max_levels: int, reduce_template: bool = True, height: int = 36
) -> dict:
    """
    Wall angle the template actually produces, measured by growing the
    closure of a single block `height` benches up and reading off how far
    it spreads along the grid axis and along the diagonal.
    """
    offsets = cone_offsets(slope_angle_deg, dx, dx, dz, max_levels, reduce_template)
    reach = int(height * dz / math.tan(math.radians(min(slope_angle_deg, 89.0))) / dx) + 4
    size = 2 * reach + 1
    required = np.zeros((height + 1, size, size), dtype=bool)
    required[0, reach, reach] = True
    for k in range(height):
        layer = np.argwhere(required[k])
        if not len(layer):
            continue
        for level, di, dj in offsets:
            if k + level > height:
                continue
            ii, jj = layer[:, 0] + di, layer[:, 1] + dj
            ok = (ii >= 0) & (ii < size) & (jj >= 0) & (jj < size)
            required[k + level, ii[ok], jj[ok]] = True

    top = np.argwhere(required[height]) - reach
    rise = height * dz
    axis = top[top[:, 1] == 0][:, 0]
    diagonal = top[top[:, 0] == top[:, 1]][:, 0]
    axis_run = float(np.abs(axis).max()) * dx if len(axis) else 0.0
    diagonal_run = float(np.abs(diagonal).max()) * dx * math.sqrt(2) if len(diagonal) else 0.0
    return {
        "offsets": len(offsets),
        "axis_deg": math.degrees(math.atan2(rise, axis_run)) if axis_run else 90.0,
        "diagonal_deg": math.degrees(math.atan2(rise, diagonal_run)) if diagonal_run else 90.0,
    }


def sector_angle_at_bearing(bearing_deg: float, sector_angles: list[dict], default_angle: float) -> float:
    """Resolve slope angle (deg) at compass bearing `bearing_deg` in [0, 360)."""
    b = bearing_deg % 360.0
    for sec in sector_angles:
        az_from = float(sec["azimuth_from"]) % 360.0
        az_to = float(sec["azimuth_to"])
        az_to_mod = 360.0 if az_to == 360.0 else (az_to % 360.0)
        span = (az_to_mod - az_from) % 360.0 or 360.0
        if ((b - az_from) % 360.0) < span:
            return float(sec["angle_deg"])
    return float(default_angle)


def cone_offsets_sectored(
    base_angle_deg: float,
    sector_angles: list[dict],
    dx: float,
    dy: float,
    dz: float,
    max_levels: int,
    combine_min: bool = False,
) -> list[tuple[int, int, int]]:
    """Full precedence cone offsets when slope varies by wall azimuth."""
    min_ang = min([float(base_angle_deg), *(float(s["angle_deg"]) for s in sector_angles)])
    tan_min = math.tan(math.radians(min_ang))
    full: list[tuple[int, int, int]] = []
    for n in range(1, max_levels + 1):
        max_radius = (n * dz) / tan_min
        ri, rj = int(math.ceil(max_radius / dx)), int(math.ceil(max_radius / dy))
        for di in range(-ri, ri + 1):
            for dj in range(-rj, rj + 1):
                dist = math.hypot(di * dx, dj * dy)
                if dist == 0.0:
                    full.append((n, 0, 0))
                    continue
                brg = math.degrees(math.atan2(di * dx, dj * dy)) % 360.0
                sec_ang = sector_angle_at_bearing(brg, sector_angles, base_angle_deg)
                eff_ang = min(base_angle_deg, sec_ang) if combine_min else sec_ang
                if dist <= (n * dz) / math.tan(math.radians(eff_ang)):
                    full.append((n, di, dj))
    return full


def cone_offsets(
    slope_angle_deg: float, dx: float, dy: float, dz: float, max_levels: int, reduce_template: bool = True
) -> list[tuple[int, int, int]]:
    """Offsets (levels_up, di, dj) forming the precedence cone, optionally
    reduced to the irreducible generating set."""
    return _cone_offset_paths(slope_angle_deg, dx, dy, dz, max_levels, reduce_template)[0]


def _cone_offset_paths(
    slope_angle_deg: float, dx: float, dy: float, dz: float, max_levels: int, reduce_template: bool = True
) -> tuple[list[tuple[int, int, int]], dict[tuple[int, int, int], tuple[tuple[int, int, int], ...]]]:
    """Template offsets and a canonical reduced path for every reachable offset."""
    tan_slope = math.tan(math.radians(slope_angle_deg))
    full: list[tuple[int, int, int]] = []
    for n in range(1, max_levels + 1):
        radius = (n * dz) / tan_slope
        ri, rj = int(math.ceil(radius / dx)), int(math.ceil(radius / dy))
        for di in range(-ri, ri + 1):
            for dj in range(-rj, rj + 1):
                if math.hypot(di * dx, dj * dy) <= radius:
                    full.append((n, di, dj))

    if not reduce_template:
        return full, {offset: (offset,) for offset in full}

    cone = set(full)
    keep: list[tuple[int, int, int]] = []
    reachable: set[tuple[int, int, int]] = set()
    paths: dict[tuple[int, int, int], tuple[tuple[int, int, int], ...]] = {}
    for offset in sorted(full, key=lambda o: (o[0], abs(o[1]) + abs(o[2]))):
        if offset in reachable:
            continue
        keep.append(offset)
        additions = {offset: (offset,)}
        for prior in sorted(reachable):
            combined = (prior[0] + offset[0], prior[1] + offset[1], prior[2] + offset[2])
            if combined[0] <= max_levels and combined in cone:
                additions.setdefault(combined, paths[prior] + (offset,))
        for state, path in additions.items():
            if state[0] <= max_levels and state in cone:
                reachable.add(state)
                paths.setdefault(state, path)
    return keep, paths


def _lattice_index(values: pd.Series, step: pd.Series) -> np.ndarray:
    """Integer lattice index of each centre, measured from the lowest centre.

    Dividing the absolute coordinate by the block size (`round(x / dx)`) is not safe: centres that sit at
    half-block offsets from zero (x = 1010 with dx = 20) land exactly on .5, where round-half-to-even sends
    neighbours to the same integer or leaves gaps, and centres off the zero lattice (x = 650227.9, dx = 10)
    are shifted from their true position. Measuring from the lowest centre is exact for any origin. The
    offset added back keeps the index close to coordinate / size, so bench numbers stay familiar."""
    v = values.to_numpy(dtype=float)
    d = float(step.iloc[0])
    lo = float(v.min())
    return (np.floor((v - lo) / d + 0.5 + 1e-9) + np.floor(lo / d + 0.5)).astype(int)


def _domain_angles_for_rows(df: pd.DataFrame, slope_angle_deg: float, domain_angles: dict | None) -> np.ndarray:
    angles = np.full(len(df), float(slope_angle_deg), dtype=float)
    if domain_angles and "domain" in df.columns:
        domains = df["domain"].to_numpy()
        for domain, angle in domain_angles.items():
            angles[domains == domain] = float(angle)
    return angles


def _sparse_grid_finder(df: pd.DataFrame, origin: tuple[int, int, int], shape: tuple[int, int, int]):
    """Map grid-coordinate queries to rows without a dense model-sized lookup."""
    bench, gi, gj = (df[column].to_numpy(dtype=np.int64) for column in ("bench", "gi", "gj"))
    nb, ni, nj = shape
    flat = ((bench - origin[0]) * ni + (gi - origin[1])) * nj + (gj - origin[2])
    if np.unique(flat).size != len(df):
        raise ValueError("Block model has duplicate centres on the same precedence grid cell.")
    order = np.argsort(flat)
    sorted_flat = flat[order]

    def find_rows(rows, level, di, dj):
        rb, ri, rj = bench[rows] + level, gi[rows] + di, gj[rows] + dj
        valid = (rb >= origin[0]) & (rb < origin[0] + nb) & (ri >= origin[1]) & (ri < origin[1] + ni)
        valid &= (rj >= origin[2]) & (rj < origin[2] + nj)
        result = np.full(len(rows), -1, dtype=np.int64)
        if not valid.any():
            return result
        keys = ((rb[valid] - origin[0]) * ni + (ri[valid] - origin[1])) * nj + (rj[valid] - origin[2])
        positions = np.searchsorted(sorted_flat, keys)
        hit = positions < len(sorted_flat)
        hit[hit] &= sorted_flat[positions[hit]] == keys[hit]
        valid_positions = np.flatnonzero(valid)[hit]
        result[valid_positions] = order[positions[hit]]
        return result

    return find_rows


def reduced_template_safe_rows(
    df: pd.DataFrame,
    slope_angle_deg: float,
    max_levels: int | None = None,
    domain_angles: dict | None = None,
    *,
    lookup: np.ndarray | None = None,
    origin: tuple[int, int, int] | None = None,
    shape: tuple[int, int, int] | None = None,
    finder=None,
) -> np.ndarray:
    """Rows where every omitted full-cone edge has a real reduced path.

    For each omitted offset, one canonical path in the reduced lattice is
    checked against the actual model. Sources with a missing intermediate or
    a different effective domain angle use full offsets; safe sources retain
    the reduced template. Ignoring alternate paths is conservative.
    """
    if df.empty:
        return np.ones(0, dtype=bool)
    dx, dy, dz = (float(df[column].iloc[0]) for column in ("dx", "dy", "dz"))
    bench, gi, gj = (df[column].to_numpy(dtype=np.int64) for column in ("bench", "gi", "gj"))
    mins = (int(bench.min()), int(gi.min()), int(gj.min()))
    if origin is None:
        origin = mins
    if shape is None:
        shape = tuple(int(values.max() - values.min() + 1) for values in (bench, gi, gj))
    nb, ni, nj = shape
    flat = ((bench - origin[0]) * ni + (gi - origin[1])) * nj + (gj - origin[2])
    if np.unique(flat).size != len(df):
        raise ValueError("Block model has duplicate centres on the same precedence grid cell.")

    # build_precedence already owns the dense lookup. The memory preflight
    # instead uses a sorted sparse key index (~16 bytes per block).
    if finder is not None:
        find_rows = finder
    elif lookup is None:
        order = np.argsort(flat)
        sorted_flat = flat[order]

        def find_rows(rows, level, di, dj):
            rb, ri, rj = bench[rows] + level, gi[rows] + di, gj[rows] + dj
            valid = (rb >= origin[0]) & (rb < origin[0] + nb) & (ri >= origin[1]) & (ri < origin[1] + ni)
            valid &= (rj >= origin[2]) & (rj < origin[2] + nj)
            result = np.full(len(rows), -1, dtype=np.int64)
            if not valid.any():
                return result
            keys = ((rb[valid] - origin[0]) * ni + (ri[valid] - origin[1])) * nj + (rj[valid] - origin[2])
            positions = np.searchsorted(sorted_flat, keys)
            hit = positions < len(sorted_flat)
            hit[hit] &= sorted_flat[positions[hit]] == keys[hit]
            valid_positions = np.flatnonzero(valid)[hit]
            result[valid_positions] = order[positions[hit]]
            return result
    else:
        def find_rows(rows, level, di, dj):
            rb, ri, rj = bench[rows] + level, gi[rows] + di, gj[rows] + dj
            valid = (rb >= origin[0]) & (rb < origin[0] + nb) & (ri >= origin[1]) & (ri < origin[1] + ni)
            valid &= (rj >= origin[2]) & (rj < origin[2] + nj)
            result = np.full(len(rows), -1, dtype=np.int64)
            if valid.any():
                keys = ((rb[valid] - origin[0]) * ni + (ri[valid] - origin[1])) * nj + (rj[valid] - origin[2])
                result[np.flatnonzero(valid)] = lookup[keys]
            return result

    angles = _domain_angles_for_rows(df, slope_angle_deg, domain_angles)
    safe = np.ones(len(df), dtype=bool)
    for angle in np.unique(angles):
        rows = np.flatnonzero(angles == angle)
        levels = max_levels or auto_bench_levels(angle, min(dx, dy), dz)
        reduced, paths = _cone_offset_paths(angle, dx, dy, dz, levels, True)
        full = cone_offsets(angle, dx, dy, dz, levels, reduce_template=False)
        reduced_set = set(reduced)
        safe_for_angle = np.ones(len(rows), dtype=bool)
        for offset in full:
            if offset in reduced_set:
                continue
            target_rows = find_rows(rows, *offset)
            has_target = target_rows >= 0
            if not has_target.any():
                continue
            path = paths[offset]
            position = (0, 0, 0)
            for step in path[:-1]:
                position = tuple(position[i] + step[i] for i in range(3))
                middle = find_rows(rows[has_target], *position)
                valid_path = middle >= 0
                valid_path[valid_path] &= angles[middle[valid_path]] == angle
                candidate_indices = np.flatnonzero(has_target)
                safe_for_angle[candidate_indices[~valid_path]] = False
        safe[rows] = safe_for_angle
    return safe


def reduced_template_is_safe(
    df: pd.DataFrame, slope_angle_deg: float, domain_angles: dict | None = None
) -> bool:
    """Whether per-source reduced templates are safe (auto-sizing levels)."""
    return bool(reduced_template_safe_rows(df, slope_angle_deg, domain_angles=domain_angles).all())


def precedence_arc_upper_bound(
    df: pd.DataFrame,
    slope_angle_deg: float,
    max_levels: int | None = None,
    reduce_template: bool = True,
    domain_angles: dict | None = None,
    sector_angles: list[dict] | None = None,
) -> int:
    """Exact arc count before allocating the precedence graph.

    Uses the same per-source safety fallback as :func:`build_precedence` and
    counts only pairs whose target blocks exist. A sorted sparse index avoids
    allocating the dense graph lookup during memory preflight.
    """
    if df.empty:
        return 0
    dx, dy, dz = (float(df[column].iloc[0]) for column in ("dx", "dy", "dz"))
    groups: list[tuple[np.ndarray, float]] = []
    if domain_angles and "domain" in df.columns:
        domains = df["domain"].to_numpy()
        covered = np.zeros(len(df), dtype=bool)
        for domain, angle in domain_angles.items():
            rows = np.flatnonzero(domains == domain)
            covered |= domains == domain
            if len(rows):
                groups.append((rows, float(angle)))
        rest = np.flatnonzero(~covered)
        if len(rest):
            groups.append((rest, float(slope_angle_deg)))
    else:
        groups = [(np.arange(len(df)), float(slope_angle_deg))]
    bench, gi, gj = (df[column].to_numpy(dtype=np.int64) for column in ("bench", "gi", "gj"))
    origin = (int(bench.min()), int(gi.min()), int(gj.min()))
    shape = tuple(int(values.max() - values.min() + 1) for values in (bench, gi, gj))
    finder = _sparse_grid_finder(df, origin, shape)
    has_sectors = bool(sector_angles)
    has_domains = bool(domain_angles and "domain" in df.columns)
    safe_rows = (
        reduced_template_safe_rows(
            df, slope_angle_deg, max_levels, domain_angles,
            origin=origin, shape=shape, finder=finder,
        ) if (reduce_template and not has_sectors) else np.zeros(len(df), dtype=bool)
    )
    total = 0
    for rows, angle in groups:
        min_ang = min([angle, *(float(s["angle_deg"]) for s in sector_angles)]) if has_sectors else angle
        levels = max_levels or auto_bench_levels(min_ang, min(dx, dy), dz)
        if has_sectors:
            offsets = cone_offsets_sectored(angle, sector_angles, dx, dy, dz, levels, combine_min=has_domains)
            row_groups = ((rows, offsets),)
        elif reduce_template:
            row_groups = (
                (rows[safe_rows[rows]], cone_offsets(angle, dx, dy, dz, levels, True)),
                (rows[~safe_rows[rows]], cone_offsets(angle, dx, dy, dz, levels, False)),
            )
        else:
            row_groups = ((rows, cone_offsets(angle, dx, dy, dz, levels, False)),)
        for source_rows, offsets in row_groups:
            for offset in offsets:
                total += int(np.count_nonzero(finder(source_rows, *offset) >= 0))
    return int(total)


def add_grid_indices(df: pd.DataFrame) -> pd.DataFrame:
    """Integer grid indices (bench, gi, gj) from centroid coordinates."""
    out = df.copy()
    out["gi"] = _lattice_index(out["x"], out["dx"])
    out["gj"] = _lattice_index(out["y"], out["dy"])
    out["bench"] = _lattice_index(out["z"], out["dz"])
    return out


def build_precedence(
    df: pd.DataFrame,
    slope_angle_deg: float,
    max_levels: int | None = None,
    reduce_template: bool = True,
    domain_angles: dict | None = None,
    sector_angles: list[dict] | None = None,
) -> np.ndarray:
    """
    Returns an (n_arcs, 2) int array of (block, predecessor) index pairs,
    indexed against df's positional order.

    With `domain_angles` and a 'domain' column present, each domain gets
    its own cone angle — the block's own domain decides the angle applied
    to it, which is the usual convention for geotechnical domains.
    """
    dx, dy, dz = float(df["dx"].iloc[0]), float(df["dy"].iloc[0]), float(df["dz"].iloc[0])
    bench = df["bench"].to_numpy()
    gi, gj = df["gi"].to_numpy(), df["gj"].to_numpy()

    b0, i0, j0 = bench.min(), gi.min(), gj.min()
    nb, ni, nj = bench.max() - b0 + 1, gi.max() - i0 + 1, gj.max() - j0 + 1
    if nb * ni * nj > MAX_LOOKUP_CELLS:
        raise MemoryError(
            f"Block model bounding box is {nb}x{ni}x{nj} cells — too sparse for the dense grid lookup. "
            "Trim the model extent or switch to a sparse precedence build."
        )

    lookup = np.full(nb * ni * nj, -1, dtype=np.int64)
    bi, ii, jj = bench - b0, gi - i0, gj - j0
    flat = (bi * ni + ii) * nj + jj
    if np.unique(flat).size != len(df):
        raise ValueError("Block model has duplicate centres on the same precedence grid cell.")
    lookup[flat] = np.arange(len(df))

    if domain_angles and "domain" in df.columns:
        groups = [
            (np.flatnonzero(df["domain"].to_numpy() == dom), float(angle))
            for dom, angle in domain_angles.items()
        ]
        covered = np.concatenate([g[0] for g in groups]) if groups else np.array([], dtype=int)
        rest = np.setdiff1d(np.arange(len(df)), covered)
        if len(rest):
            groups.append((rest, slope_angle_deg))
    else:
        groups = [(np.arange(len(df)), slope_angle_deg)]

    has_sectors = bool(sector_angles)
    has_domains = bool(domain_angles and "domain" in df.columns)
    safe_rows = (
        reduced_template_safe_rows(
            df, slope_angle_deg, max_levels, domain_angles,
            lookup=lookup, origin=(int(b0), int(i0), int(j0)), shape=(int(nb), int(ni), int(nj)),
        ) if (reduce_template and not has_sectors) else np.zeros(len(df), dtype=bool)
    )

    arcs: list[np.ndarray] = []
    for rows, angle in groups:
        if len(rows) == 0:
            continue
        min_ang = min([angle, *(float(s["angle_deg"]) for s in sector_angles)]) if has_sectors else angle
        levels = max_levels or auto_bench_levels(min_ang, min(dx, dy), dz)
        row_groups = []
        if has_sectors:
            row_groups.append((rows, cone_offsets_sectored(angle, sector_angles, dx, dy, dz, levels, combine_min=has_domains)))
        elif reduce_template:
            reduced_rows = rows[safe_rows[rows]]
            full_rows = rows[~safe_rows[rows]]
            if len(reduced_rows):
                row_groups.append((reduced_rows, cone_offsets(angle, dx, dy, dz, levels, True)))
            if len(full_rows):
                row_groups.append((full_rows, cone_offsets(angle, dx, dy, dz, levels, False)))
        else:
            row_groups.append((rows, cone_offsets(angle, dx, dy, dz, levels, False)))
        for source_rows, offsets in row_groups:
            rb, ri_, rj_ = bi[source_rows], ii[source_rows], jj[source_rows]
            for level, di, dj in offsets:
                tb, ti, tj = rb + level, ri_ + di, rj_ + dj
                valid = (tb < nb) & (ti >= 0) & (ti < ni) & (tj >= 0) & (tj < nj)
                if not valid.any():
                    continue
                target = lookup[(tb[valid] * ni + ti[valid]) * nj + tj[valid]]
                hit = target >= 0
                if hit.any():
                    arcs.append(np.column_stack([source_rows[valid][hit], target[hit]]))

    if not arcs:
        return np.empty((0, 2), dtype=np.int64)
    return np.vstack(arcs)
