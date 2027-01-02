# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Independent geometric checks on a solved pit.

None of these reuse the solver's own precedence arcs or its cone template,
so a fault in the template cannot hide behind itself:

  walls      every pair of mined columns on the block-stepped pit surface,
             against the design angle
  cone       every in-pit block against its true slope cone
  schedule   every scheduled block against the blocks in its cone
  design     the benched face position: no local face steeper than the
             bench face angle, no wall over several benches steeper than
             the overall angle

Each returns plain numbers; a result of 0 violations is the pass condition.
The pipeline runs all of them on every run and stores the result, so a pit
that fails is visible in the summary rather than discovered later.
"""
from __future__ import annotations

import math
from typing import Callable

import numpy as np
import pandas as pd

from ..config import ProjectConfig
from .pitsurface import pit_surface_grid
from .precedence import sector_angle_at_bearing


def _angle_groups(cfg: ProjectConfig, blocks: pd.DataFrame) -> list[tuple[np.ndarray, float]]:
    """(row mask, slope angle) per geotechnical domain — the block's own
    domain decides the angle applied to it, the same convention the solver
    uses. Blocks in no listed domain take the overall angle."""
    overall = float(cfg.slope.overall_angle_deg)
    angles = cfg.slope.domain_angles or {}
    if not angles or "domain" not in blocks.columns:
        return [(np.ones(len(blocks), dtype=bool), overall)]
    dom = blocks["domain"].to_numpy()
    groups, covered = [], np.zeros(len(blocks), dtype=bool)
    for name, angle in angles.items():
        mask = dom == name
        groups.append((mask, float(angle)))
        covered |= mask
    if (~covered).any():
        groups.append((~covered, overall))
    return groups


def wall_check(cfg: ProjectConfig, blocks: pd.DataFrame, elevation: Callable | None, radius_m: float = 120.0) -> dict:
    in_pit = blocks["in_pit"].to_numpy()
    _xs, _ys, surface = pit_surface_grid(blocks, in_pit, elevation)
    dx = float(blocks["dx"].iloc[0])
    dy = float(blocks["dy"].iloc[0])
    dz = float(blocks["dz"].iloc[0])
    slack = max(dx, dy)
    # a surface wall may be as steep as the steepest domain/sector allows; the cone check is the per-domain/sector test
    max_angle = max(a for _m, a in _angle_groups(cfg, blocks))
    if cfg.slope.sector_angles:
        max_angle = max([max_angle, *(float(s["angle_deg"]) for s in cfg.slope.sector_angles)])
    tan = math.tan(math.radians(max_angle))

    mined = np.zeros(surface.shape, dtype=bool)
    pit = blocks[in_pit]
    mined[pit["gi"].to_numpy() - blocks["gi"].min(), pit["gj"].to_numpy() - blocks["gj"].min()] = True

    cells_i = int(radius_m // dx)
    cells_j = int(radius_m // dy)
    worst, count, pairs = 0.0, 0, 0
    steepest = []
    for di in range(-cells_i, cells_i + 1):
        if abs(di) >= surface.shape[0]:
            continue
        for dj in range(-cells_j, cells_j + 1):
            if abs(dj) >= surface.shape[1]:
                continue
            d = math.hypot(di * dx, dj * dy)
            if d == 0 or d > radius_m:
                continue
            a = surface[max(0, -di): surface.shape[0] - max(0, di), max(0, -dj): surface.shape[1] - max(0, dj)]
            b = surface[max(0, di): surface.shape[0] - max(0, -di) or None, max(0, dj): surface.shape[1] - max(0, -dj) or None]
            m = mined[max(0, -di): mined.shape[0] - max(0, di), max(0, -dj): mined.shape[1] - max(0, dj)]
            rise = b - a
            valid = m & np.isfinite(rise)
            allowed = d * tan + dz + slack * tan
            excess = np.where(valid, rise - allowed, -np.inf)
            pairs += int(valid.sum())
            bad = excess > 0
            count += int(bad.sum())
            if bad.any():
                worst = max(worst, float(excess[bad].max()))
            if d >= 30 and valid.any():
                steepest.append(float(np.degrees(np.arctan(np.nanmax(np.where(valid, rise, np.nan)) / d))))
    return {
        "pairs_checked": pairs,
        "violations": count,
        "worst_excess_m": worst,
        "steepest_wall_deg_over_30m": max(steepest) if steepest else float("nan"),
    }


def _grid(blocks: pd.DataFrame, values: np.ndarray, fill: int) -> tuple[np.ndarray, tuple]:
    b0, i0, j0 = blocks["bench"].min(), blocks["gi"].min(), blocks["gj"].min()
    shape = (blocks["bench"].max() - b0 + 1, blocks["gi"].max() - i0 + 1, blocks["gj"].max() - j0 + 1)
    grid = np.full(shape, fill, dtype=np.int32)
    grid[blocks["bench"].to_numpy() - b0, blocks["gi"].to_numpy() - i0, blocks["gj"].to_numpy() - j0] = values
    return grid, shape


def _cone_pairs(
    shape: tuple,
    dx: float,
    dy: float,
    dz: float,
    tan: float,
    levels: int,
    slack_m: float,
    sector_angles: list[dict] | None = None,
    base_angle_deg: float | None = None,
    combine_min: bool = False,
):
    """(level, di, dj) for every cell inside the true cone, shrunk by
    `slack_m` so one block of grid discretisation is not flagged."""
    if not sector_angles:
        for level in range(1, min(levels, shape[0]) + 1):
            r = level * dz / tan - slack_m
            if r < 0:
                continue
            ri, rj = int(r // dx), int(r // dy)
            for di in range(-ri, ri + 1):
                for dj in range(-rj, rj + 1):
                    if math.hypot(di * dx, dj * dy) <= r:
                        yield level, di, dj
        return

    default_ang = float(base_angle_deg or math.degrees(math.atan(tan)))
    min_ang = min([default_ang, *(float(s["angle_deg"]) for s in sector_angles)])
    tan_min = math.tan(math.radians(min_ang))
    for level in range(1, min(levels, shape[0]) + 1):
        max_r = level * dz / tan_min - slack_m
        if max_r < 0:
            continue
        ri, rj = int(max_r // dx), int(max_r // dy)
        for di in range(-ri, ri + 1):
            for dj in range(-rj, rj + 1):
                dist = math.hypot(di * dx, dj * dy)
                if dist == 0.0:
                    eff_ang = min_ang
                else:
                    brg = math.degrees(math.atan2(di * dx, dj * dy)) % 360.0
                    sec_ang = sector_angle_at_bearing(brg, sector_angles, default_ang)
                    eff_ang = min(default_ang, sec_ang) if combine_min else sec_ang
                if dist <= level * dz / math.tan(math.radians(eff_ang)) - slack_m:
                    yield level, di, dj


def _shifted(grid: np.ndarray, k, i, j, level, di, dj):
    nb, ni, nj = grid.shape
    kk, ii, jj = k + level, i + di, j + dj
    ok = (kk < nb) & (ii >= 0) & (ii < ni) & (jj >= 0) & (jj < nj)
    return ok, grid[kk[ok], ii[ok], jj[ok]]


def cone_check(cfg: ProjectConfig, blocks: pd.DataFrame, levels: int = 40) -> dict:
    """Every block in the pit must have every block of its true cone in the
    pit too. Uses each block's own domain angle directly, not the solver's template."""
    dx, dy, dz = float(blocks["dx"].iloc[0]), float(blocks["dy"].iloc[0]), float(blocks["dz"].iloc[0])
    slack = max(dx, dy)
    state, shape = _grid(blocks, blocks["in_pit"].to_numpy().astype(int), -1)
    grid_row = _grid(blocks, np.arange(len(blocks)), -1)[0]
    k, i, j = np.nonzero(state == 1)
    row = grid_row[k, i, j]
    bad = np.zeros(len(k), dtype=bool)
    has_dom = bool(cfg.slope.domain_angles and "domain" in blocks.columns)
    for mask, angle in _angle_groups(cfg, blocks):
        sel = np.flatnonzero(mask[row])
        if not len(sel):
            continue
        ks, is_, js = k[sel], i[sel], j[sel]
        tan = math.tan(math.radians(angle))
        for level, di, dj in _cone_pairs(
            shape, dx, dy, dz, tan, levels, slack_m=slack,
            sector_angles=cfg.slope.sector_angles or None, base_angle_deg=angle, combine_min=has_dom,
        ):
            ok, above = _shifted(state, ks, is_, js, level, di, dj)
            hit = np.zeros(len(ks), dtype=bool)
            hit[np.flatnonzero(ok)[above == 0]] = True
            bad[sel] |= hit
    return {"in_pit_blocks_with_unmined_block_inside_cone": int(bad.sum())}


def schedule_check(cfg: ProjectConfig, blocks: pd.DataFrame, levels: int = 40) -> dict:
    """No block may be mined in an earlier period than a block in its cone."""
    dx, dy, dz = float(blocks["dx"].iloc[0]), float(blocks["dy"].iloc[0]), float(blocks["dz"].iloc[0])
    slack = max(dx, dy)
    period, shape = _grid(blocks, blocks["period"].to_numpy().astype(int), 0)
    grid_row = _grid(blocks, np.arange(len(blocks)), -1)[0]
    k, i, j = np.nonzero(period > 0)
    p = period[k, i, j]
    row = grid_row[k, i, j]
    bad = np.zeros(len(k), dtype=bool)
    has_dom = bool(cfg.slope.domain_angles and "domain" in blocks.columns)
    for mask, angle in _angle_groups(cfg, blocks):
        sel = np.flatnonzero(mask[row])
        if not len(sel):
            continue
        tan = math.tan(math.radians(angle))
        for level, di, dj in _cone_pairs(
            shape, dx, dy, dz, tan, levels, slack_m=slack,
            sector_angles=cfg.slope.sector_angles or None, base_angle_deg=angle, combine_min=has_dom,
        ):
            ok, above = _shifted(period, k[sel], i[sel], j[sel], level, di, dj)
            _, above_row = _shifted(grid_row, k[sel], i[sel], j[sel], level, di, dj)
            hit = np.zeros(len(sel), dtype=bool)
            violated = (above_row >= 0) & ((above == 0) | (above > p[sel][ok]))
            hit[np.flatnonzero(ok)[violated]] = True
            bad[sel] |= hit
    return {"blocks_mined_before_a_block_in_their_cone": int(bad.sum()), "periods": int(p.max())}


def design_check(
    face: np.ndarray,
    cell: float,
    face_angle_deg: float,
    overall_angle_deg: float,
    bench_run: float,
    floor: np.ndarray | None = None,
    topo: np.ndarray | None = None,
) -> dict:
    """Steepest local face and steepest wall over three benches on the
    designed face position.

    ``steepest_over_3_benches_deg`` checks every raster cell pair at the
    3-bench grid span (preserved for backward compatibility).
    ``steepest_wall_over_3_benches_deg`` restricts the 3-bench check to pairs
    where both cells lie on the sloped pit wall (outside ``floor`` and below
    ``topo`` when provided) and matches the 3-bench horizontal span on both
    axial and diagonal directions, separating true wall slope from stepped
    floor raster transitions.
    """

    def steepest(offsets: tuple[tuple[int, int], ...], mask: np.ndarray | None = None) -> float:
        worst = 0.0
        for di, dj in offsets:
            a = face[max(0, -di): face.shape[0] - max(0, di), max(0, -dj): face.shape[1] - max(0, dj)]
            b = face[max(0, di): face.shape[0] - max(0, -di) or None, max(0, dj): face.shape[1] - max(0, -dj) or None]
            rise = np.abs(b - a)
            if mask is not None:
                ma = mask[max(0, -di): face.shape[0] - max(0, di), max(0, -dj): face.shape[1] - max(0, dj)]
                mb = mask[max(0, di): face.shape[0] - max(0, -di) or None, max(0, dj): face.shape[1] - max(0, -dj) or None]
                rise = np.where(ma & mb, rise, np.nan)
            run = math.hypot(di, dj) * cell
            if np.isfinite(rise).any():
                worst = max(worst, float(np.degrees(np.arctan(np.nanmax(rise) / run))))
        return worst

    span = int(math.ceil(3 * bench_run / cell))
    ax = max(1, int(round(3 * bench_run / cell)))
    diag = max(1, int(round(3 * bench_run / (cell * math.sqrt(2)))))

    on_floor = (
        np.isfinite(floor) & (face <= floor + 1e-6)
        if floor is not None and floor.shape == face.shape
        else np.zeros(face.shape, dtype=bool)
    )
    on_topo = (
        np.isfinite(topo) & (face >= topo - 1e-6)
        if topo is not None and topo.shape == face.shape
        else np.zeros(face.shape, dtype=bool)
    )
    wall_mask = np.isfinite(face) & ~on_floor & ~on_topo

    return {
        "design_face_angle_deg": face_angle_deg,
        "steepest_local_face_deg": steepest(((1, 0), (0, 1), (1, 1), (1, -1))),
        "design_overall_angle_deg": round(overall_angle_deg, 2),
        "steepest_over_3_benches_deg": steepest(((span, 0), (0, span), (span, span), (span, -span))),
        "steepest_wall_over_3_benches_deg": steepest(((ax, 0), (0, ax), (diag, diag), (diag, -diag)), mask=wall_mask),
        "three_bench_span_m": span * cell,
    }


def run_all(
    cfg: ProjectConfig,
    blocks: pd.DataFrame,
    elevation: Callable | None,
    face: np.ndarray | None = None,
    cell: float | None = None,
    geometry=None,
) -> dict:
    """Every check, as one dictionary. The three numbers shown in the header
    of the UI are walls / cone / schedule violations."""
    out: dict = {}
    out["walls"] = wall_check(cfg, blocks, elevation)
    out["cone"] = cone_check(cfg, blocks)
    if "period" in blocks.columns and (blocks["period"] > 0).any():
        out["schedule"] = schedule_check(cfg, blocks)
    if face is not None and cell and geometry is not None:
        from .design import _floor_raster, design_grid

        grid = design_grid(blocks, elevation, cell)
        floor = _floor_raster(blocks, blocks["in_pit"].to_numpy().astype(bool), grid)
        out["design"] = design_check(
            face,
            cell,
            geometry.face_angle_deg,
            geometry.overall_angle_deg,
            geometry.bench_run,
            floor=floor,
            topo=grid.topo,
        )
    out["violations"] = (
        out["walls"]["violations"],
        out["cone"]["in_pit_blocks_with_unmined_block_inside_cone"],
        out.get("schedule", {}).get("blocks_mined_before_a_block_in_their_cone", 0),
    )
    return out
