# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Pit design geometry: from the optimiser's floor to a benched pit.

The optimiser returns a block-stepped shell. A pit is built to
geotechnical geometry instead — bench height, bench face angle and berm
width — whose overall effect is the overall slope angle:

    overall = atan( H / (H / tan(face) + berm) )

Two surfaces come out of that geometry, and they answer different
questions:

  pit shell       the excavation itself: the floor, with benched walls
                  rising from it. Where the walls would climb above
                  ground they are simply not cut off, so the shape is the
                  full bowl regardless of topography. This is the pit as a
                  design object.

  face position   the same bowl clipped by topography — the ground surface
                  that actually exists once the pit (or a period, or a
                  pushback) has been mined. This is what survey measures
                  and what goes into a mine plan.

Both are computed on a fine grid by a benched-cone dilation of the floor,
evaluated exactly with one distance transform per floor level:

    shell(x) = min over mined floor points p of  floor(p) + g(|x - p|)

where g is the benched wall profile — rising one bench height over the
face run, flat across the berm, repeated. Every point on a wall therefore
sits exactly on the design profile from the nearest part of the floor, so
the walls are benched and never steeper than the design slope.

Designing the walls moves material relative to the optimiser shell (the
block steps are replaced by a continuous benched wall), so the design is
reconciled against the shell: tonnes, value and the difference between
them. A design within a few percent of its shell is the usual target.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd
from scipy import ndimage
from scipy.interpolate import RegularGridInterpolator


@dataclass
class BenchGeometry:
    bench_height: float
    face_angle_deg: float
    berm_width: float

    @property
    def face_run(self) -> float:
        return self.bench_height / math.tan(math.radians(self.face_angle_deg))

    @property
    def bench_run(self) -> float:
        return self.face_run + self.berm_width

    @property
    def overall_angle_deg(self) -> float:
        return math.degrees(math.atan2(self.bench_height, self.bench_run))

    def rise(self, distance: np.ndarray) -> np.ndarray:
        """Height of the benched wall at horizontal distance from its toe."""
        n = np.floor(distance / self.bench_run)
        remainder = distance - n * self.bench_run
        tan_face = math.tan(math.radians(self.face_angle_deg))
        return n * self.bench_height + np.minimum(self.bench_height, remainder * tan_face)


def bench_geometry(overall_angle_deg: float, bench_height: float, face_angle_deg: float, berm_width: float | None) -> BenchGeometry:
    """Bench geometry from its parts. With no berm given, the berm is the
    width that makes the benches honour the overall slope angle."""
    if berm_width is None:
        run = bench_height / math.tan(math.radians(overall_angle_deg))
        face = bench_height / math.tan(math.radians(face_angle_deg))
        if run < face:
            raise ValueError(
                f"bench face angle {face_angle_deg} deg is flatter than the overall slope {overall_angle_deg} deg"
            )
        berm_width = run - face
    return BenchGeometry(bench_height, face_angle_deg, berm_width)


def domain_geometries(
    overall_angle_deg: float,
    bench_height: float,
    face_angle_deg: float,
    berm_width: float | None,
    domain_angles: dict | None = None,
) -> dict[object, BenchGeometry]:
    """Per-domain BenchGeometry table from slope.domain_angles."""
    if not domain_angles:
        return {}
    result = {}
    for dom, angle in domain_angles.items():
        geom = bench_geometry(float(angle), bench_height, face_angle_deg, berm_width)
        if geom.overall_angle_deg > float(angle) + 1e-9:
            raise ValueError(
                f"berm width {geom.berm_width:g} m makes domain {dom!r} wall {geom.overall_angle_deg:.3f} deg, "
                f"steeper than its configured {float(angle):g} deg limit"
            )
        result[dom] = geom
    return result


@dataclass
class DesignGrid:
    xs: np.ndarray
    ys: np.ndarray
    topo: np.ndarray
    cell_i: np.ndarray    # block grid column (gi) of every fine node, -1 outside
    cell_j: np.ndarray
    centre_topo: dict[tuple[int, int], float] | None = None


def design_grid(blocks: pd.DataFrame, elevation: Callable | None, cell: float) -> DesignGrid:
    dx, dy, dz = (float(blocks[c].iloc[0]) for c in ("dx", "dy", "dz"))
    x0, y0 = float(blocks["x"].min()), float(blocks["y"].min())
    gi0, gj0 = int(blocks["gi"].min()), int(blocks["gj"].min())
    xs = np.arange(x0 - dx / 2 + cell / 2, float(blocks["x"].max()) + dx / 2, cell)
    ys = np.arange(y0 - dy / 2 + cell / 2, float(blocks["y"].max()) + dy / 2, cell)

    ci = (np.round((xs - x0) / dx).astype(int) + gi0)
    cj = (np.round((ys - y0) / dy).astype(int) + gj0)

    centre_topo: dict[tuple[int, int], float] | None = None
    if elevation is not None:
        mx, my = np.meshgrid(xs, ys, indexing="ij")
        topo = np.asarray(elevation(mx.ravel(), my.ravel()), dtype=float).reshape(mx.shape)
        ui, uj = np.unique(ci), np.unique(cj)
        cmx, cmy = np.meshgrid(x0 + (ui - gi0) * dx, y0 + (uj - gj0) * dy, indexing="ij")
        c_vals = np.asarray(elevation(cmx.ravel(), cmy.ravel()), dtype=float).reshape(cmx.shape)
        centre_topo = {
            (int(gi), int(gj)): float(c_vals[a, b])
            for a, gi in enumerate(ui)
            for b, gj in enumerate(uj)
        }
    else:
        tops = blocks.groupby(["gi", "gj"])["z"].max() + dz / 2.0
        lookup = np.full((blocks["gi"].max() - gi0 + 1, blocks["gj"].max() - gj0 + 1), np.nan)
        lookup[tops.index.get_level_values(0) - gi0, tops.index.get_level_values(1) - gj0] = tops.to_numpy()
        topo = lookup[np.clip(ci - gi0, 0, lookup.shape[0] - 1)][:, np.clip(cj - gj0, 0, lookup.shape[1] - 1)]
    return DesignGrid(xs, ys, topo, ci, cj, centre_topo)


def _floor_raster(blocks: pd.DataFrame, mined: np.ndarray, grid: DesignGrid) -> np.ndarray:
    """Floor elevation of the mined columns, painted onto the fine grid."""
    dz = float(blocks["dz"].iloc[0])
    gi0, gj0 = int(blocks["gi"].min()), int(blocks["gj"].min())
    floors = blocks[mined].groupby(["gi", "gj"])["z"].min() - dz / 2.0
    lookup = np.full((blocks["gi"].max() - gi0 + 1, blocks["gj"].max() - gj0 + 1), np.inf)
    lookup[floors.index.get_level_values(0) - gi0, floors.index.get_level_values(1) - gj0] = floors.to_numpy()
    ii = np.clip(grid.cell_i - gi0, 0, lookup.shape[0] - 1)
    jj = np.clip(grid.cell_j - gj0, 0, lookup.shape[1] - 1)
    raster = lookup[ii][:, jj]
    outside_i = (grid.cell_i < gi0) | (grid.cell_i - gi0 >= lookup.shape[0])
    outside_j = (grid.cell_j < gj0) | (grid.cell_j - gj0 >= lookup.shape[1])
    raster[outside_i, :] = np.inf
    raster[:, outside_j] = np.inf
    return raster


def _floor_domain_raster(
    blocks: pd.DataFrame, mined: np.ndarray, grid: DesignGrid, dom_to_idx: dict[object, int],
) -> np.ndarray:
    """Integer domain index (-1 for unmapped/outside) of the lowest mined block in each column."""
    gi0, gj0 = int(blocks["gi"].min()), int(blocks["gj"].min())
    mined_df = blocks[mined]
    floor_idx = mined_df.groupby(["gi", "gj"])["z"].idxmin()
    floor_blocks = mined_df.loc[floor_idx]
    ni = int(blocks["gi"].max()) - gi0 + 1
    nj = int(blocks["gj"].max()) - gj0 + 1
    lookup = np.full((ni, nj), -1, dtype=int)
    mapped = np.array([dom_to_idx.get(d, -1) for d in floor_blocks["domain"]], dtype=int)
    lookup[floor_blocks["gi"].to_numpy(dtype=int) - gi0, floor_blocks["gj"].to_numpy(dtype=int) - gj0] = mapped
    ii = np.clip(grid.cell_i - gi0, 0, ni - 1)
    jj = np.clip(grid.cell_j - gj0, 0, nj - 1)
    raster = lookup[ii][:, jj]
    outside_i = (grid.cell_i < gi0) | (grid.cell_i - gi0 >= ni)
    outside_j = (grid.cell_j < gj0) | (grid.cell_j - gj0 >= nj)
    raster[outside_i, :] = -1
    raster[:, outside_j] = -1
    return raster


def _stratified_domain_profile(
    blocks: pd.DataFrame,
    domain_model: pd.DataFrame,
    grid: DesignGrid,
    domain_geometries: dict[object, BenchGeometry],
    default_geometry: BenchGeometry,
) -> tuple[np.ndarray, np.ndarray, list[BenchGeometry], float]:
    """Index a conservative model-wide elevation envelope once.

    Block domains are active only over their vertical cell interval, clipped at
    the local topography. Coverage is checked continuously in every XY column.
    The returned intervals are atomic z bands whose geometry is the flattest
    configured domain present in any covered column in that band. Domain names
    absent from the explicit table use the caller's explicit overall geometry.
    """
    if not np.isfinite(grid.topo).all():
        raise ValueError("stratified domain design requires finite topography across the design grid")
    dx, dy, dz = (float(blocks[c].iloc[0]) for c in ("dx", "dy", "dz"))
    model_dx, model_dy, model_dz = (float(domain_model[c].iloc[0]) for c in ("dx", "dy", "dz"))
    if not np.allclose((dx, dy, dz), (model_dx, model_dy, model_dz), rtol=0.0, atol=1e-8):
        raise ValueError("domain model block dimensions do not match the designed block model")

    grid_top: dict[tuple[int, int], float] = {}
    i_values, j_values = np.unique(grid.cell_i), np.unique(grid.cell_j)
    for gi in i_values:
        xi = grid.cell_i == gi
        for gj in j_values:
            yj = grid.cell_j == gj
            samples = grid.topo[np.ix_(xi, yj)]
            if samples.size:
                grid_top[(int(gi), int(gj))] = float(np.max(samples))
    if not grid_top:
        raise ValueError("stratified domain design has no mapped XY columns")

    # Re-index the full source model against the clipped design grid by block centres.
    # Clipping air must not shift or remove geological cells used by the wall model.
    gi0, gj0 = int(blocks["gi"].min()), int(blocks["gj"].min())
    x0 = float(blocks.loc[blocks["gi"] == gi0, "x"].min())
    y0 = float(blocks.loc[blocks["gj"] == gj0, "y"].min())
    grid_cols = list(grid_top)
    if grid.centre_topo is not None and all(col in grid.centre_topo for col in grid_cols):
        grid_centre_top = {col: grid.centre_topo[col] for col in grid_cols}
    else:
        topo_interp = RegularGridInterpolator((grid.xs, grid.ys), grid.topo, bounds_error=False, fill_value=None)
        centres = np.array([[x0 + (gi - gi0) * dx, y0 + (gj - gj0) * dy] for gi, gj in grid_cols], dtype=float)
        grid_centre_top = {col: float(val) for col, val in zip(grid_cols, topo_interp(centres))}
    model = domain_model.copy()
    mi = np.rint((model["x"].to_numpy(dtype=float) - x0) / dx).astype(int) + gi0
    mj = np.rint((model["y"].to_numpy(dtype=float) - y0) / dy).astype(int) + gj0
    if (np.any(np.abs(model["x"].to_numpy(dtype=float) - (x0 + (mi - gi0) * dx)) > 1e-5)
            or np.any(np.abs(model["y"].to_numpy(dtype=float) - (y0 + (mj - gj0) * dy)) > 1e-5)):
        raise ValueError("domain model block centres are not aligned with the designed block grid")
    model["_gi"], model["_gj"] = mi, mj
    model = model.loc[
        pd.MultiIndex.from_arrays([model["_gi"], model["_gj"]]).isin(grid_top)
    ]
    if model.empty:
        raise ValueError("domain model has no columns inside the designed grid")

    model_bottom = float((model["z"] - dz / 2.0).min())
    events: list[tuple[float, object, int]] = []
    groups = model.groupby(["_gi", "_gj"], sort=False)
    present = set(groups.groups)
    absent = [col for col, top in grid_top.items() if top > model_bottom and col not in present]
    if absent:
        raise ValueError(f"domain model has no data for required XY columns {absent[:3]}")

    for col, rows in groups:
        topo_rl = grid_top[(int(col[0]), int(col[1]))]
        if topo_rl <= model_bottom:
            continue
        rows = rows.sort_values("z")
        lo = rows["z"].to_numpy(dtype=float) - dz / 2.0
        hi = np.minimum(rows["z"].to_numpy(dtype=float) + dz / 2.0, topo_rl)
        domains = rows["domain"].to_numpy()
        cursor = model_bottom
        last_dom: object = None
        for bottom, top, dom in zip(lo, hi, domains):
            if top <= cursor + 1e-9:
                continue
            if bottom > cursor + 1e-6:
                raise ValueError(f"domain model has a vertical coverage gap in column {col} at RL {cursor:g}")
            if pd.isna(dom):
                raise ValueError(f"stratified domain model contains a missing domain in column {col}")
            effective_bottom = max(bottom, model_bottom)
            events.append((effective_bottom, dom, 1))
            events.append((top, dom, -1))
            cursor = max(cursor, top)
            last_dom = dom
            if cursor >= topo_rl - 1e-6:
                break
        centre_topo = grid_centre_top[(int(col[0]), int(col[1]))]
        required_rl = min(topo_rl, centre_topo)
        if last_dom is None or cursor < required_rl - 1e-6:
            raise ValueError(f"domain model does not reach topography in column {col}: RL {cursor:g} < {required_rl:g}")
        if cursor < topo_rl - 1e-6:
            # A column clipped at its centroid can sit slightly below an uphill subcell corner;
            # carry the surface block's domain up to the column's highest subcell sample.
            events.append((cursor, last_dom, 1))
            events.append((topo_rl, last_dom, -1))

    events.sort(key=lambda event: event[0])
    active: Counter = Counter()
    starts: list[float] = []
    ends: list[float] = []
    profile: list[BenchGeometry] = []
    max_topo = max(grid_top.values())
    positions = sorted({event[0] for event in events})
    by_rl: dict[float, list[tuple[object, int]]] = {}
    for rl, dom, delta in events:
        by_rl.setdefault(rl, []).append((dom, delta))
    for k, rl in enumerate(positions[:-1]):
        for dom, delta in by_rl[rl]:
            active[dom] += delta
            if active[dom] <= 0:
                del active[dom]
        next_rl = positions[k + 1]
        if next_rl <= rl or not active:
            continue
        geom = min((domain_geometries.get(d, default_geometry) for d in active), key=lambda g: g.overall_angle_deg)
        if profile and profile[-1] == geom and abs(ends[-1] - rl) < 1e-9:
            ends[-1] = next_rl
        else:
            starts.append(rl)
            ends.append(next_rl)
            profile.append(geom)
    return np.asarray(starts), np.asarray(ends), profile, max_topo


def pit_shell(
    blocks: pd.DataFrame,
    mined: np.ndarray,
    grid: DesignGrid,
    geometry: BenchGeometry,
    domain_geometries: dict[object, BenchGeometry] | None = None,
    *,
    stratified_domains: bool = False,
    domain_model: pd.DataFrame | None = None,
) -> np.ndarray:
    """The benched bowl. Walls rise from the edge of the optimised floor —
    the toe sits on the shell's floor boundary, the usual design
    convention — so the design always contains the floor of the shell,
    and the wall material the block steps left behind is reported in the
    reconciliation. `stratified_domains=True` uses one conservative,
    model-wide flattest-domain envelope per elevation band; it is not a
    local 3D geotechnical wall model. Pass the full pre-topography-clipped
    block model as `domain_model` when `blocks` was clipped. Domains omitted
    from `domain_geometries` use the explicit `geometry` overall-slope
    geometry. Geological coverage gaps below topography raise `ValueError`.
    Above topography the profile continues with `geometry`. Growing walls from column centres instead would leave
    a cliff at every cell edge where two floors meet. Infinite where no
    mined column is within reach."""
    floor = _floor_raster(blocks, mined, grid)
    if not np.isfinite(floor).any():
        return floor
    source = floor
    cell = float(grid.xs[1] - grid.xs[0]) if len(grid.xs) > 1 else 1.0

    # The bench profile only rises with distance, so among all floor
    # columns at one elevation L the lowest wall at x comes from the
    # nearest of them: L + g(distance to the nearest). One Euclidean
    # distance transform per floor level gives that exactly, instead of
    # dilating by every offset in the cone.
    shell = floor.copy()
    if stratified_domains:
        if not domain_geometries:
            raise ValueError("stratified domain design requires block domains and configured domain geometries")
        source_blocks = blocks if domain_model is None else domain_model
        if "domain" not in source_blocks.columns:
            raise ValueError("stratified domain model must contain a domain column")
        height = geometry.bench_height
        profile_starts, profile_ends, profile, z_top = _stratified_domain_profile(
            blocks, source_blocks, grid, domain_geometries, geometry
        )
        max_dist = math.hypot(float(grid.xs[-1] - grid.xs[0]), float(grid.ys[-1] - grid.ys[0]))
        for level in np.unique(source[np.isfinite(source)]):
            at_level = source == level
            distance = ndimage.distance_transform_edt(~at_level, sampling=cell)
            rises = np.zeros_like(distance, dtype=float)
            start = 0.0
            bench = 0
            while start <= max_dist:
                z0 = level + bench * height
                z1 = z0 + height
                if z0 >= z_top:
                    # Above ground there is no geological domain to consult. Continue the
                    # design object with its explicitly configured non-domain geometry.
                    geom = geometry
                elif profile_starts.size:
                    first = int(np.searchsorted(profile_ends, z0, side="right"))
                    last = int(np.searchsorted(profile_starts, min(z1, z_top), side="left"))
                    if first >= last:
                        raise ValueError(f"no domain data covers wall interval RL {z0:g} to {min(z1, z_top):g}")
                    geom = min(profile[first:last], key=lambda g: g.overall_angle_deg)
                else:
                    raise ValueError("stratified domain model has no covered elevation intervals")
                face_end = start + geom.face_run
                face_distance = np.clip(distance - start, 0.0, geom.face_run)
                rises += np.minimum(height, face_distance * math.tan(math.radians(geom.face_angle_deg)))
                rises = np.where(distance >= face_end, height * (bench + 1), rises)
                start = face_end + geom.berm_width
                bench += 1
            np.minimum(shell, level + rises, out=shell)
        return shell

    if domain_geometries and "domain" in blocks.columns:
        dom_keys = list(domain_geometries.keys())
        dom_to_idx = {k: idx for idx, k in enumerate(dom_keys)}
        floor_dom = _floor_domain_raster(blocks, mined, grid, dom_to_idx)
        for level in np.unique(source[np.isfinite(source)]):
            at_level = source == level
            for d_idx in np.unique(floor_dom[at_level]):
                geom = geometry if d_idx < 0 else domain_geometries[dom_keys[int(d_idx)]]
                distance = ndimage.distance_transform_edt(~(at_level & (floor_dom == d_idx)), sampling=cell)
                np.minimum(shell, level + geom.rise(distance), out=shell)
        return shell

    for level in np.unique(source[np.isfinite(source)]):
        distance = ndimage.distance_transform_edt(source != level, sampling=cell)
        np.minimum(shell, level + geometry.rise(distance), out=shell)
    return shell


def face_position(shell: np.ndarray, grid: DesignGrid) -> np.ndarray:
    """The bowl clipped by topography: the ground after mining."""
    return np.fmin(grid.topo, shell)


def shell_for_display(shell: np.ndarray, grid: DesignGrid, geometry: BenchGeometry) -> np.ndarray:
    """The bowl up to one bench above the highest ground, NaN beyond — the
    walls stop where there is nothing left to cut."""
    ceiling = float(np.nanmax(grid.topo)) + geometry.bench_height
    return np.where(shell <= ceiling, shell, np.nan)


def design_fraction(blocks: pd.DataFrame, face: np.ndarray, grid: DesignGrid) -> np.ndarray:
    """Share of each block's volume that the design mines: the part of the block between the designed face
    position and the topography, sampled over the block footprint on the design grid.

    The share is of the block's full extent, capped by the topography, so it reproduces the integral of
    (topography - face) over the design grid; the earlier tempting "share of the material below the topography"
    overcounted a block that sits half above ground by a factor of two (+16% instead of +5% on the tin example).

    Testing only the block centre against the surface (the earlier rule) is a one-point sample of a surface
    that steps by whole benches; on a small pit it moved the design volume by 13% either way against the
    integral of the very surface written to DXF. Sampling the footprint reproduces that integral."""
    cell = float(grid.xs[1] - grid.xs[0]) if len(grid.xs) > 1 else 1.0
    dx, dy, dz = (float(blocks[c].iloc[0]) for c in ("dx", "dy", "dz"))
    nx, ny = max(1, int(round(dx / cell))), max(1, int(round(dy / cell)))
    x, y, z = blocks["x"].to_numpy(), blocks["y"].to_numpy(), blocks["z"].to_numpy()
    top, bottom = z + dz / 2, z - dz / 2
    total = np.zeros(len(blocks))
    for a in (np.arange(nx) + 0.5) / nx - 0.5:
        for b in (np.arange(ny) + 0.5) / ny - 0.5:
            ix = np.clip(np.round((x + a * dx - grid.xs[0]) / cell).astype(int), 0, len(grid.xs) - 1)
            iy = np.clip(np.round((y + b * dy - grid.ys[0]) / cell).astype(int), 0, len(grid.ys) - 1)
            upper = np.minimum(top, grid.topo[ix, iy])          # nothing is mined above the topography
            lower = np.maximum(bottom, face[ix, iy])
            total += np.clip((upper - lower) / dz, 0.0, 1.0)
    return np.nan_to_num(total / (nx * ny))


def reconcile(blocks: pd.DataFrame, optimised: np.ndarray, face: np.ndarray, grid: DesignGrid) -> tuple[np.ndarray, dict]:
    """What the design mines against the optimiser shell. Returns (fraction of each block mined, summary);
    design totals are the block totals weighted by that fraction, shell totals count whole blocks."""
    fraction = design_fraction(blocks, face, grid)

    def totals(weight: np.ndarray) -> dict:
        ore = (blocks["destination"] == 1).to_numpy()
        return {
            "blocks": int(round(float(weight.sum()))),
            "rock_tonnes": float((blocks["rock_tonnes"].to_numpy() * weight).sum()),
            "ore_tonnes": float((blocks["ore_tonnes"].to_numpy() * weight * ore).sum()),
            "value": float((blocks["value"].to_numpy() * weight).sum()),
        }

    shell_totals, design_totals = totals(optimised.astype(float)), totals(fraction)
    summary = {"shell": shell_totals, "design": design_totals}
    for key in ("rock_tonnes", "ore_tonnes", "value"):
        base = shell_totals[key]
        summary[f"{key}_change"] = (design_totals[key] - base) / base if base else float("nan")
    return fraction, summary
