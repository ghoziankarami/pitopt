# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
The haul road, laid on the bench stack.

The road climbs from the floor to the crest at one fixed grade, so every
bench of height H takes exactly H / grade metres of road measured along the
plan. That is the constraint the whole construction is built on, and it is
built in rather than hoped for: each climb is solved for the plan distance
it needs, and the grade is then measured back from the finished polyline
so a fault in the construction shows up as a wrong number, not a hidden one.

Where the road runs. Between two benches sits a flat: the inner edge is the
crest of the lower bench, the outer edge the toe of the upper. The road
takes that flat, its centreline half a width outside the lower crest. Going
up one bench it drifts outward from the ring of one flat to the ring of the
next while it advances round the pit, in polar terms about the floor's
centre. Each bench's climb is therefore a short spiral, and the spiral is
what a bench polyline is split by and replaced with (PRD F-DES-6).

Limits stated plainly, because a design tool that hides them is not
defensible: the pit's rings are read as a radius at each azimuth from the
floor's centre, so a ring that a ray leaves and re-enters (a strongly
concave pit) is followed along its outermost edge and is warned about; a ring
that splits into parts, or a bench too steep to climb at the grade in the
plan distance available, breaks the road there and the design says which
bench.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry

from .config import RampConfig
from .offset import offset
from .stack import BenchStack

AZIMUTHS = np.arange(0.0, 360.0, 0.5)         # the bearings every ring is read at
STEPS = 48                                    # plan points per bench climb
_BISECT = 80


@dataclass(frozen=True)
class RampSizing:
    """The road's width and grade, and how the width was decided."""

    width_m: float
    required_width_m: float | None       # what the fleet needs, when a truck was given
    grade_pct: float
    source: str                          # "truck" | "manual"
    grade_min_pct: float
    grade_max_pct: float

    @property
    def width_ok(self) -> bool:
        return self.required_width_m is None or self.width_m >= self.required_width_m - 1e-9

    @property
    def grade_ok(self) -> bool:
        return self.grade_min_pct <= self.grade_pct <= self.grade_max_pct


def size_ramp(config: RampConfig) -> RampSizing:
    """Width from the truck calculator, or as stated."""
    required = None
    if config.truck_width_m is not None:
        required = config.truck_width_m * (1.5 * config.lanes + 0.5) + config.safety_berm_m + config.drain_m
    if config.width_m is not None:
        width, source = config.width_m, "manual"
    else:
        width, source = required, "truck"
    return RampSizing(width, required, config.grade_pct, source, config.grade_min_pct, config.grade_max_pct)


@dataclass
class RingTable:
    """A ring's outermost radius at every azimuth about a centre."""

    radius: np.ndarray
    parts: int
    holes: int
    branched: int                        # azimuths where the ray crosses the outer edge more than once

    def at(self, azimuth) -> np.ndarray:
        return np.interp(np.asarray(azimuth, dtype=float) % 360.0, AZIMUTHS, self.radius, period=360.0)

    @property
    def defined(self) -> bool:
        return self.parts == 1 and bool(np.isfinite(self.radius).all())


def ring_table(geometry: BaseGeometry, centre: tuple[float, float]) -> RingTable:
    """Read a ring as radius against bearing (compass: north 0, east 90)."""
    undefined = RingTable(np.full(len(AZIMUTHS), np.nan), 0, 0, 0)
    if geometry.is_empty:
        return undefined
    polygons = list(geometry.geoms) if hasattr(geometry, "geoms") else [geometry]
    outer = shapely.union_all([p.exterior for p in polygons])
    minx, miny, maxx, maxy = geometry.bounds
    reach = 2.0 * math.hypot(maxx - minx, maxy - miny) + 10.0
    rad = np.radians(AZIMUTHS)
    ends = np.column_stack([centre[0] + reach * np.sin(rad), centre[1] + reach * np.cos(rad)])
    rays = shapely.linestrings(np.stack([np.tile(centre, (len(ends), 1)), ends], axis=1))
    hits = shapely.intersection(rays, outer)

    radius = np.full(len(AZIMUTHS), np.nan)
    branched = 0
    for i, hit in enumerate(hits):
        if hit.is_empty:
            continue
        xy = shapely.get_coordinates(hit)
        distance = np.hypot(xy[:, 0] - centre[0], xy[:, 1] - centre[1])
        radius[i] = distance.max()
        branched += int(len(np.unique(np.round(distance, 6))) > 1)
    return RingTable(radius, len(polygons), sum(len(p.interiors) for p in polygons), branched)


@dataclass
class RampBreak:
    bench: int                           # bench, counted from the top, the road could not climb
    reason: str


@dataclass
class Ramp:
    """The finished road: a 3D centreline, a strip per bench, and what went wrong if anything."""

    pattern: str
    sizing: RampSizing
    direction: str
    entry_azimuth_deg: float
    entry_defaulted: bool
    centre: tuple[float, float]
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    azimuth: np.ndarray                  # unwrapped bearing: keeps counting past 360 as the road goes round
    bench_of_point: np.ndarray           # bench (from the top) each point climbs; the floor point is the lowest
    strips: dict[int, BaseGeometry]
    reversals: list[int] = field(default_factory=list)
    broken: RampBreak | None = None
    warnings: list[str] = field(default_factory=list)
    secondary_lobes: list[dict] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return self.broken is None

    @property
    def horizontal_length_m(self) -> float:
        return float(np.hypot(np.diff(self.x), np.diff(self.y)).sum()) if len(self.x) > 1 else 0.0

    @property
    def turns(self) -> float:
        return float(abs(self.azimuth[-1] - self.azimuth[0]) / 360.0) if len(self.azimuth) > 1 else 0.0

    def grade_by_bench(self) -> dict[int, float]:
        """Grade in per cent, measured from the polyline: rise over plan length, bench by bench."""
        grades = {}
        for bench in sorted(set(self.bench_of_point.tolist())):
            members = np.flatnonzero(self.bench_of_point == bench)
            # a climb starts on the node the previous climb ended on, which that climb owns
            idx = np.arange(max(members[0] - 1, 0), members[-1] + 1)
            run = float(np.hypot(np.diff(self.x[idx]), np.diff(self.y[idx])).sum())
            rise = float(self.z[idx[-1]] - self.z[idx[0]])
            if run > 0:
                grades[int(bench)] = 100.0 * rise / run
        return grades


def _polygons(geometry: BaseGeometry) -> list[Polygon]:
    return [] if geometry.is_empty else (list(geometry.geoms) if hasattr(geometry, "geoms") else [geometry])


def _interior_centre(poly: BaseGeometry) -> tuple[float, float]:
    pt = poly.centroid if poly.contains(poly.centroid) else poly.representative_point()
    return (float(pt.x), float(pt.y))


def _bearing(centre: tuple[float, float], xy: tuple[float, float]) -> float:
    return math.degrees(math.atan2(xy[0] - centre[0], xy[1] - centre[1])) % 360.0


def wall_tables(stack: BenchStack, multi_part: str = "strict") -> tuple[tuple[float, float], RingTable, RingTable]:
    """The floor's centre, and the crest ring and the floor ring read about it."""
    floor = stack.benches[-1].toe
    top = stack.benches[0].crest
    if multi_part == "primary_lobe":
        floor_polys = _polygons(floor)
        if len(floor_polys) > 1:
            floor = max(floor_polys, key=lambda p: p.area)
        centre = _interior_centre(floor)
        top_polys = _polygons(top)
        if len(top_polys) > 1:
            pt = shapely.Point(centre)
            top = min(top_polys, key=lambda p: (0.0 if p.contains(pt) else p.distance(pt), -p.area))
        return centre, ring_table(top, centre), ring_table(floor, centre)
    centre_point = floor.centroid if floor.contains(floor.centroid) else floor.representative_point()
    centre = (float(centre_point.x), float(centre_point.y))
    return centre, ring_table(top, centre), ring_table(floor, centre)


def _interfaces(stack: BenchStack) -> list[tuple[float, BaseGeometry]]:
    """The flat between each pair of benches, top to bottom: its elevation and its inner ring.
    Index 0 is the crest and index n the floor."""
    b = stack.benches
    flats = [(b[0].crest_rl, b[0].crest)]
    flats += [(b[j].crest_rl, b[j].crest) for j in range(1, len(b))]
    flats.append((b[-1].toe_rl, b[-1].toe))
    return flats


def _plan(centre, phi0, sign, delta, r_from: RingTable, r_to: RingTable):
    t = np.linspace(0.0, 1.0, STEPS + 1)
    phi = phi0 + sign * delta * t
    r = (1.0 - t) * r_from.at(phi) + t * r_to.at(phi)
    xy = np.column_stack([centre[0] + r * np.sin(np.radians(phi)), centre[1] + r * np.cos(np.radians(phi))])
    return phi, xy, float(np.hypot(*np.diff(xy, axis=0).T).sum())


def _plan_shifted(
    p_start: tuple[float, float],
    c_lo: tuple[float, float],
    phi0_lo: float,
    r_lo: RingTable,
    c_hi: tuple[float, float],
    phi0_hi: float,
    r_hi: RingTable,
    sign: float,
    delta: float,
):
    """Smoothly bridge a climb between rings whose local centres shifted across benches, starting at `p_start`
    with zero spatial jump and landing on `r_hi` around `c_hi`."""
    t = np.linspace(0.0, 1.0, STEPS + 1)
    phi_lo = phi0_lo + sign * delta * t
    phi_hi = phi0_hi + sign * delta * t
    rl = r_lo.at(phi_lo)
    rh = r_hi.at(phi_hi)
    p_lo = np.column_stack([c_lo[0] + rl * np.sin(np.radians(phi_lo)), c_lo[1] + rl * np.cos(np.radians(phi_lo))])
    p_hi = np.column_stack([c_hi[0] + rh * np.sin(np.radians(phi_hi)), c_hi[1] + rh * np.cos(np.radians(phi_hi))])
    p_lo[0] = p_start
    xy = (1.0 - t)[:, None] * p_lo + t[:, None] * p_hi
    return phi_hi, xy, float(np.hypot(*np.diff(xy, axis=0).T).sum())


def _bisect_climb(length_for, target: float) -> float | None:
    if length_for(0.0) > target:
        return None
    hi = 1.0
    while length_for(hi) < target:
        hi *= 2.0
        if hi > 720.0:
            return None
    lo = 0.0
    for _ in range(_BISECT):
        mid = 0.5 * (lo + hi)
        if length_for(mid) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_climb(centre, phi0, sign, r_from, r_to, target):
    """The azimuth the road must travel so that this climb is `target` metres long in plan.
    None when the ring shift alone is already longer than the road allowed at the grade."""
    return _bisect_climb(lambda d: _plan(centre, phi0, sign, d, r_from, r_to)[2], target)


def _solve_climb_shifted(p_start, c_lo, phi0_lo, r_lo, c_hi, phi0_hi, r_hi, sign, target):
    """Solve the climb azimuth sweep when the active ring centre shifts between benches."""
    return _bisect_climb(
        lambda d: _plan_shifted(p_start, c_lo, phi0_lo, r_lo, c_hi, phi0_hi, r_hi, sign, d)[2],
        target,
    )


def default_entry_azimuth(top: RingTable, floor: RingTable) -> float:
    """The bearing at which the wall is widest, so the road has the most room."""
    width = top.radius - floor.radius
    if not np.isfinite(width).any():
        return 0.0
    return float(AZIMUTHS[int(np.nanargmax(width))])


def _unwrapped_azimuth(xy: np.ndarray, centre: tuple[float, float], start_az: float | None) -> np.ndarray:
    raw_b = np.degrees(np.arctan2(xy[:, 0] - centre[0], xy[:, 1] - centre[1])) % 360.0
    db = ((np.diff(raw_b) + 180.0) % 360.0) - 180.0
    az0 = float(raw_b[0]) if start_az is None else float(start_az)
    return np.concatenate([[az0], az0 + np.cumsum(db)])


def _build_ramp_primary_lobe(
    stack: BenchStack,
    sizing: RampSizing,
    config: RampConfig,
    centre: tuple[float, float],
    top: RingTable,
    floor: RingTable,
    flats: list[tuple[float, BaseGeometry]],
) -> Ramp:
    n = len(stack.benches)
    half = sizing.width_m / 2.0
    buffered = [offset(ring, half, grow=True) for _, ring in flats]
    secondary_lobes: list[dict] = []

    defaulted = config.entry_azimuth_deg is None
    entry = default_entry_azimuth(top, floor) if defaulted else float(config.entry_azimuth_deg)
    sign = 1.0 if config.direction == "clockwise" else -1.0
    per_leg = max(1, math.ceil(n / (config.switchbacks + 1))) if config.pattern == "switchback" else n
    grade = sizing.grade_pct / 100.0

    floor_polys = _polygons(buffered[n])
    if not floor_polys:
        c_lo = centre
        r_lo = RingTable(np.full(len(AZIMUTHS), np.nan), 0, 0, 0)
        p_start = centre
    else:
        if len(floor_polys) > 1:
            lower_poly = max(floor_polys, key=lambda p: p.area)
            other = [p for p in floor_polys if p is not lower_poly]
            secondary_lobes.append({
                "bench": n,
                "rl": float(flats[n][0]),
                "unserved_parts": len(other),
                "unserved_area_m2": float(sum(p.area for p in other)),
            })
            c_lo = _interior_centre(lower_poly)
        else:
            lower_poly = floor_polys[0]
            c_lo = centre if lower_poly.contains(shapely.Point(centre)) else _interior_centre(lower_poly)
        r_lo = ring_table(lower_poly, c_lo)
        r0 = float(r_lo.at(entry))
        p_start = (
            c_lo[0] + r0 * math.sin(math.radians(entry)),
            c_lo[1] + r0 * math.cos(math.radians(entry)),
        ) if math.isfinite(r0) else c_lo

    phi_lo = entry
    used_tables = [r_lo]
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    az: list[float] = []
    bench_of: list[int] = []
    strips: dict[int, BaseGeometry] = {}
    reversals: list[int] = []
    broken = None

    for step, bench in enumerate(range(n, 0, -1)):
        if bench < n and step % per_leg == 0:
            sign, _ = -sign, reversals.append(bench)

        upper_polys = _polygons(buffered[bench - 1])
        if not upper_polys:
            c_hi = c_lo
            r_hi = RingTable(np.full(len(AZIMUTHS), np.nan), 0, 0, 0)
        else:
            if len(upper_polys) > 1:
                ref_xy = (xs[-1], ys[-1]) if xs else p_start
                ref_pt = shapely.Point(ref_xy)
                upper_poly = min(upper_polys, key=lambda p: (0.0 if p.contains(ref_pt) else p.distance(ref_pt), -p.area))
                other = [p for p in upper_polys if p is not upper_poly]
                secondary_lobes.append({
                    "bench": bench,
                    "rl": float(flats[bench - 1][0]),
                    "unserved_parts": len(other),
                    "unserved_area_m2": float(sum(p.area for p in other)),
                })
                c_hi = _interior_centre(upper_poly)
            else:
                upper_poly = upper_polys[0]
                if not secondary_lobes and upper_poly.contains(shapely.Point(centre)):
                    c_hi = centre
                else:
                    c_hi = _interior_centre(upper_poly)
            r_hi = ring_table(upper_poly, c_hi)
        used_tables.append(r_hi)

        if not (r_lo.defined and r_hi.defined):
            broken = RampBreak(bench, _why(r_lo, r_hi))
            break

        z_from, z_to = flats[bench][0], flats[bench - 1][0]
        target = (z_to - z_from) / grade
        same_centre = math.hypot(c_hi[0] - c_lo[0], c_hi[1] - c_lo[1]) < 1e-6
        if same_centre:
            delta = _solve_climb(c_lo, phi_lo, sign, r_lo, r_hi, target)
            if delta is None:
                drift = float(np.nanmax(np.abs(r_hi.radius - r_lo.radius)))
                broken = RampBreak(
                    bench,
                    f"the road shifts outward by up to {drift:.1f} m over one bench, more than the "
                    f"{target:.1f} m of road the {sizing.grade_pct:g}% grade allows",
                )
                break
            phis, xy, length = _plan(c_lo, phi_lo, sign, delta, r_lo, r_hi)
            if xs:
                xy[0] = p_start
        else:
            phi0_hi = _bearing(c_hi, p_start)
            delta = _solve_climb_shifted(p_start, c_lo, phi_lo, r_lo, c_hi, phi0_hi, r_hi, sign, target)
            if delta is None:
                min_step = _plan_shifted(p_start, c_lo, phi_lo, r_lo, c_hi, phi0_hi, r_hi, sign, 0.0)[2]
                broken = RampBreak(
                    bench,
                    f"the road shifts outward by up to {min_step:.1f} m over one bench, more than the "
                    f"{target:.1f} m of road the {sizing.grade_pct:g}% grade allows",
                )
                break
            phis, xy, length = _plan_shifted(p_start, c_lo, phi_lo, r_lo, c_hi, phi0_hi, r_hi, sign, delta)

        start = 0 if not xs else 1
        cumulative = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
        xs += xy[start:, 0].tolist()
        ys += xy[start:, 1].tolist()
        zs += (z_from + (z_to - z_from) * cumulative[start:] / length).tolist()
        if same_centre and math.hypot(c_lo[0] - centre[0], c_lo[1] - centre[1]) < 1e-6:
            step_az = phis
        else:
            step_az = _unwrapped_azimuth(xy, centre, az[-1] if az else None)
        az += step_az[start:].tolist()
        bench_of += [bench] * (len(xy) - start)
        strips[bench] = LineString(xy).buffer(half, cap_style="flat")

        p_start = (float(xy[-1, 0]), float(xy[-1, 1]))
        c_lo, r_lo = c_hi, r_hi
        phi_lo = float(phis[-1])

    warnings = list(_ring_warnings(used_tables, top, floor))
    if secondary_lobes:
        benches_str = ", ".join(str(b) for b in sorted({e["bench"] for e in secondary_lobes}))
        max_area = max(e["unserved_area_m2"] for e in secondary_lobes)
        warnings.append(
            f"primary_lobe mode: disconnected secondary lobe(s) on bench(es) {benches_str} have no haul road "
            f"access (up to {max_area:,.0f} m2 unserved)"
        )
    if config.pattern == "switchback":
        warnings.append(
            f"hairpin platforms of {config.hairpin_radius_m:g} m radius are assumed to fit at the {len(reversals)} "
            "reversal(s); their geometry is not drawn or checked"
        )
    return Ramp(
        config.pattern, sizing, config.direction, entry, defaulted, centre,
        np.asarray(xs), np.asarray(ys), np.asarray(zs), np.asarray(az), np.asarray(bench_of),
        strips, reversals, broken, warnings, secondary_lobes,
    )


def build_ramp(stack: BenchStack, sizing: RampSizing, config: RampConfig,
               tables: tuple[tuple[float, float], RingTable, RingTable] | None = None) -> Ramp:
    """Lay the road from the floor to the crest. `tables` is `wall_tables(stack)` when the caller
    already has it."""
    n = len(stack.benches)
    multi_part = getattr(config, "multi_part", "strict")
    centre, top, floor = tables or wall_tables(stack, multi_part=multi_part)
    flats = _interfaces(stack)
    if multi_part == "primary_lobe":
        return _build_ramp_primary_lobe(stack, sizing, config, centre, top, floor, flats)
    half = sizing.width_m / 2.0
    tables = [ring_table(offset(ring, half, grow=True), centre) for _, ring in flats]
    warnings = list(_ring_warnings(tables, top, floor))

    defaulted = config.entry_azimuth_deg is None
    phi = default_entry_azimuth(top, floor) if defaulted else float(config.entry_azimuth_deg)
    entry = phi
    sign = 1.0 if config.direction == "clockwise" else -1.0
    per_leg = max(1, math.ceil(n / (config.switchbacks + 1))) if config.pattern == "switchback" else n

    xs, ys, zs, az, bench_of = [], [], [], [], []
    strips: dict[int, BaseGeometry] = {}
    reversals: list[int] = []
    broken = None
    grade = sizing.grade_pct / 100.0

    for step, bench in enumerate(range(n, 0, -1)):            # climb bench n first, the one on the floor
        lower, upper = tables[bench], tables[bench - 1]
        if bench < n and step % per_leg == 0:
            sign, _ = -sign, reversals.append(bench)
        if not (lower.defined and upper.defined):
            broken = RampBreak(bench, _why(lower, upper))
            break
        z_from, z_to = flats[bench][0], flats[bench - 1][0]
        target = (z_to - z_from) / grade
        delta = _solve_climb(centre, phi, sign, lower, upper, target)
        if delta is None:
            drift = float(np.nanmax(np.abs(upper.radius - lower.radius)))
            broken = RampBreak(bench, f"the road shifts outward by up to {drift:.1f} m over one bench, more than the "
                                      f"{target:.1f} m of road the {sizing.grade_pct:g}% grade allows")
            break
        phis, xy, length = _plan(centre, phi, sign, delta, lower, upper)
        start = 0 if not xs else 1                                 # the node the last climb ended on is not repeated
        cumulative = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
        xs += xy[start:, 0].tolist()
        ys += xy[start:, 1].tolist()
        zs += (z_from + (z_to - z_from) * cumulative[start:] / length).tolist()
        az += phis[start:].tolist()
        bench_of += [bench] * (len(xy) - start)
        strips[bench] = LineString(xy).buffer(half, cap_style="flat")
        phi = float(phis[-1])

    if config.pattern == "switchback":
        warnings.append(
            f"hairpin platforms of {config.hairpin_radius_m:g} m radius are assumed to fit at the {len(reversals)} "
            "reversal(s); their geometry is not drawn or checked"
        )
    return Ramp(config.pattern, sizing, config.direction, entry, defaulted, centre, np.asarray(xs), np.asarray(ys),
                np.asarray(zs), np.asarray(az), np.asarray(bench_of), strips, reversals, broken, warnings)


def _why(lower: RingTable, upper: RingTable) -> str:
    for table, where in ((lower, "below"), (upper, "above")):
        if table.parts > 1:
            return f"the wall {where} splits into {table.parts} separate parts, so there is no single ring to run the road along"
        if not np.isfinite(table.radius).all():
            return f"the wall {where} is missing or does not surround the floor's centre at every bearing"
    return "the wall could not be read"


def _ring_warnings(tables: list[RingTable], top: RingTable, floor: RingTable):
    if any(t.holes for t in tables) or floor.holes:
        yield "an island inside the pit is ignored: the road follows the outer wall only"
    if any(t.branched for t in tables) or top.branched or floor.branched:
        yield ("part of the wall is concave enough that a ray from the floor's centre leaves and re-enters it; "
               "the road follows the outermost edge there, so check the road against the plan")


def footprint(ramp: Ramp) -> Polygon:
    """All road strips together, for drawing and for checking against the wall."""
    return shapely.union_all(list(ramp.strips.values())) if ramp.strips else Polygon()
