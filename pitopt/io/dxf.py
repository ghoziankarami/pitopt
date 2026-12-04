# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
DXF surface I/O — the interchange format survey and mine design actually
use, so topography comes in as DXF and the pit shell goes back out as DXF.

Face-based surfaces keep their supplied triangle topology. A surface without
faces (contours, breaklines, or points) uses point-cloud interpolation as a
fallback. Both paths handle geometry in model space or wrapped in a block
reference, as survey often delivers it.

Writing produces 3DFACE triangles, which every mine-planning and CAD
package reads without negotiation.
"""
from __future__ import annotations

from typing import Callable

import ezdxf
import numpy as np
from matplotlib.tri import LinearTriInterpolator, Triangulation
from scipy.interpolate import griddata
from scipy.spatial import Delaunay, cKDTree

SURFACE_TYPES = ("3DFACE", "MESH", "POLYLINE", "LWPOLYLINE", "POINT", "LINE", "SPLINE")


def _entities(layout, depth: int = 0):
    """Every entity in a layout, with block references (INSERT) expanded in place and their transform applied —
    survey topography is often delivered inside a block. Nested blocks are followed a few levels deep."""
    for entity in layout:
        if entity.dxftype() == "INSERT" and depth < 8:
            yield from _entities(entity.virtual_entities(), depth + 1)
        else:
            yield entity


def _points_of(entity) -> list[tuple[float, float, float]]:
    kind = entity.dxftype()
    if kind == "3DFACE":
        return [tuple(getattr(entity.dxf, a))[:3] for a in ("vtx0", "vtx1", "vtx2", "vtx3")]
    if kind == "MESH":
        return [(v[0], v[1], v[2]) for v in entity.vertices]
    if kind == "POLYLINE":
        if entity.is_2d_polyline:
            # a 2D polyline carries one elevation for the whole string (a contour): the vertices are flat at 0
            z = entity.dxf.elevation.z if entity.dxf.hasattr("elevation") else 0.0
            return [(v.dxf.location.x, v.dxf.location.y, z) for v in entity.vertices]
        # a polyface mesh mixes real vertices with face records (index lists stored at 0,0,0); keep the vertices
        return [tuple(v.dxf.location) for v in entity.vertices if not v.is_face_record]
    if kind == "LWPOLYLINE":
        return [(p[0], p[1], entity.dxf.elevation) for p in entity.get_points()]
    if kind == "POINT":
        return [tuple(entity.dxf.location)]
    if kind == "LINE":
        return [tuple(entity.dxf.start), tuple(entity.dxf.end)]
    if kind == "SPLINE":
        return [tuple(p) for p in entity.flattening(0.5)]
    return []


def read_surface_points(path: str) -> np.ndarray:
    """Collect every XYZ point from a DXF, whatever entities carry it: a triangulated mesh (3DFACE, polyface,
    MESH), contour or breakline strings (POLYLINE, LWPOLYLINE, LINE, SPLINE), or a point cloud (POINT), in model
    space or inside block references. Returns an (n, 3) array."""
    doc = ezdxf.readfile(path)
    points: list[tuple[float, float, float]] = []
    for entity in _entities(doc.modelspace()):
        if entity.dxftype() in SURFACE_TYPES:
            points.extend(_points_of(entity))

    if not points:
        raise ValueError(
            f"No usable geometry found in {path}. Expected {', '.join(SURFACE_TYPES)} entities carrying elevations "
            "(in model space or inside a block)."
        )

    unique = np.unique(np.asarray(points, dtype=float), axis=0)
    return unique[np.isfinite(unique).all(axis=1)]


def elevation_from_points(points: np.ndarray) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    """Linear interpolation of a surface, nearest-neighbour outside the
    convex hull so blocks near the model edge still get an answer."""
    xy, z = points[:, :2], points[:, 2]

    def elevation(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        z_linear = griddata(xy, z, (x, y), method="linear")
        missing = np.isnan(z_linear)
        if missing.any():
            z_linear = z_linear.copy()
            z_linear[missing] = griddata(xy, z, (x[missing], y[missing]), method="nearest")
        return z_linear

    return elevation


def read_surface(path: str) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    doc = ezdxf.readfile(path)
    vertices: list[tuple[float, float, float]] = []
    faces: list[list[tuple[float, float, float]]] = []

    def add_face(points, source: str) -> None:
        polygon = [tuple(map(float, tuple(point)[:3])) for point in points]
        if not np.isfinite(polygon).all():
            raise ValueError(f"Invalid surface face in {path} ({source}): non-finite vertex coordinate.")
        polygon = [point for i, point in enumerate(polygon) if i == 0 or point != polygon[i - 1]]
        if len(polygon) > 1 and polygon[0] == polygon[-1]:
            polygon.pop()
        if len(polygon) < 3:
            raise ValueError(f"Invalid surface face in {path} ({source}): fewer than three distinct vertices.")
        if len(polygon) > 4:
            raise ValueError(f"Unsupported surface face in {path} ({source}): only triangles and planar quads are supported.")
        if len(polygon) == 4:
            xyz = np.asarray(polygon)
            normal = np.cross(xyz[1] - xyz[0], xyz[2] - xyz[0])
            scale = max(float(np.linalg.norm(xyz[1:] - xyz[0], axis=1).max()), 1.0)
            if np.linalg.norm(normal) <= 1e-12 * scale * scale or abs(np.dot(xyz[3] - xyz[0], normal)) > 1e-8 * scale * np.linalg.norm(normal):
                raise ValueError(f"Ambiguous non-planar surface quad in {path} ({source}).")
            xy = xyz[:, :2]
            edges = np.roll(xy, -1, axis=0) - xy
            following = np.roll(edges, -1, axis=0)
            turns = edges[:, 0] * following[:, 1] - edges[:, 1] * following[:, 0]
            if not (np.all(turns > 0) or np.all(turns < 0)):
                raise ValueError(f"Invalid non-convex surface quad in {path} ({source}).")
        faces.append(polygon)

    for entity in _entities(doc.modelspace()):
        kind = entity.dxftype()
        if kind == "3DFACE":
            add_face([getattr(entity.dxf, f"vtx{i}") for i in range(4)], "3DFACE")
        elif kind == "MESH":
            mesh_vertices = entity.vertices
            for face in entity.faces:
                indexes = [int(i) for i in face]
                if any(i < 0 or i >= len(mesh_vertices) for i in indexes):
                    raise ValueError(f"Invalid MESH face in {path}: vertex index out of range.")
                add_face([mesh_vertices[i] for i in indexes], "MESH")
        elif kind == "POLYLINE" and entity.is_poly_face_mesh:
            _, polyface_faces = entity.indexed_faces()
            for face in polyface_faces:
                add_face(face.points(), "POLYFACE")

    if not faces:
        return elevation_from_points(read_surface_points(path))

    point_indices: dict[tuple[float, float, float], int] = {}
    triangles: list[tuple[int, int, int]] = []
    for face in faces:
        indices = []
        for point in face:
            if point not in point_indices:
                point_indices[point] = len(vertices)
                vertices.append(point)
            indices.append(point_indices[point])
        triangles.extend((indices[0], indices[i], indices[i + 1]) for i in range(1, len(indices) - 1))

    points = np.asarray(vertices, dtype=float)
    elevations_by_xy: dict[tuple[float, float], float] = {}
    for x, y, z in points:
        old_z = elevations_by_xy.setdefault((x, y), z)
        if not np.isclose(old_z, z, rtol=0.0, atol=1e-9):
            raise ValueError(f"Conflicting surface elevations at XY=({x:g}, {y:g}) in {path}.")
    triangles_array = np.asarray(triangles, dtype=np.int32)
    xy = points[:, :2]
    area2 = np.abs(
        (xy[triangles_array[:, 1], 0] - xy[triangles_array[:, 0], 0])
        * (xy[triangles_array[:, 2], 1] - xy[triangles_array[:, 0], 1])
        - (xy[triangles_array[:, 2], 0] - xy[triangles_array[:, 0], 0])
        * (xy[triangles_array[:, 1], 1] - xy[triangles_array[:, 0], 1])
    )
    if not np.all(area2 > 0):
        raise ValueError(f"Degenerate surface face in {path}: vertices do not span a non-zero XY area.")
    try:
        triangulation = Triangulation(xy[:, 0], xy[:, 1], triangles_array)
        triangulation.get_trifinder()
        convex_hull = Delaunay(xy)
    except (RuntimeError, ValueError) as exc:
        raise ValueError(f"Invalid or overlapping surface triangulation in {path}.") from exc
    interpolate = LinearTriInterpolator(triangulation, points[:, 2])
    nearest = cKDTree(xy)

    def elevation(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        x, y = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
        values = np.asarray(np.ma.filled(interpolate(x, y), np.nan), dtype=float)
        missing = ~np.isfinite(values)
        if missing.any():
            missing_points = np.column_stack((x[missing], y[missing]))
            inside_hull = convex_hull.find_simplex(missing_points) >= 0
            if inside_hull.any():
                bad = missing_points[np.flatnonzero(inside_hull)[0]]
                raise ValueError(f"Topography faces leave an uncovered hole near XY=({bad[0]:g}, {bad[1]:g}) in {path}.")
            _, indexes = nearest.query(missing_points)
            values[missing] = points[indexes, 2]
        return values

    return elevation


def read_surface_metadata(path: str) -> dict[str, str]:
    """Read custom header metadata (such as PROJECT, CRS, VERTICAL_DATUM) from a DXF file."""
    doc = ezdxf.readfile(path)
    return {str(tag): str(value) for tag, value in doc.header.custom_vars}


def write_surface(
    path: str,
    xs: np.ndarray,
    ys: np.ndarray,
    grid_z: np.ndarray,
    layer: str = "PIT_SURFACE",
    *,
    project: str | None = None,
    crs: str | None = None,
    vertical_datum: str | None = None,
    metadata: dict[str, str] | None = None,
) -> int:
    """
    Write a gridded surface as 3DFACE triangles (two per grid cell).

    xs, ys: 1-D node coordinates. grid_z: (len(xs), len(ys)) elevations,
    NaN for nodes with no surface. Returns the number of faces written.
    """
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.M
    header_vars: list[tuple[str, str]] = []
    if project:
        header_vars.append(("PROJECT", str(project)))
    if crs:
        header_vars.append(("CRS", str(crs)))
    if vertical_datum:
        header_vars.append(("VERTICAL_DATUM", str(vertical_datum)))
    if metadata:
        for key, value in metadata.items():
            if value is not None:
                header_vars.append((str(key), str(value)))
    for tag, value in header_vars:
        doc.header.custom_vars.append(tag, value)

    doc.layers.add(layer)
    msp = doc.modelspace()
    faces = 0

    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            corners = [
                (xs[i], ys[j], grid_z[i, j]),
                (xs[i + 1], ys[j], grid_z[i + 1, j]),
                (xs[i + 1], ys[j + 1], grid_z[i + 1, j + 1]),
                (xs[i], ys[j + 1], grid_z[i, j + 1]),
            ]
            if any(not np.isfinite(c[2]) for c in corners):
                continue
            msp.add_3dface([corners[0], corners[1], corners[2], corners[2]], dxfattribs={"layer": layer})
            msp.add_3dface([corners[0], corners[2], corners[3], corners[3]], dxfattribs={"layer": layer})
            faces += 2

    doc.saveas(path)
    return faces
