# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Topography delivered as DXF, in every form survey and CAD packages write it.

One analytic surface is written as a TIN of 3DFACEs, a polyface mesh, a MESH, 3D polylines, contour lines as
LWPOLYLINE and as old-style 2D POLYLINE (elevation in the header, vertices flat), a point cloud, loose LINEs, and a
TIN wrapped in a block reference. Each must read back to the same heights. The forms that used to fail are named:
a polyface mixes its vertices with face records stored at (0, 0, 0), which leaked a false point at the origin;
LINE and INSERT were not read at all; and a 2D contour string would have read at elevation zero.
"""
from __future__ import annotations

from types import SimpleNamespace

import ezdxf
import numpy as np
import pytest

from pitopt.config import SurfaceConfig
from pitopt.io.dxf import read_surface, read_surface_metadata, read_surface_points, write_surface
from pitopt.pipeline import load_elevation
from pitopt.ui.onboard import inspect_surface

X0, Y0 = 500_000.0, 9_150_000.0                  # real-world UTM, so a stray origin point would be far outside
XS = np.arange(0, 201, 10.0)
GX, GY = np.meshgrid(XS, XS, indexing="ij")


def height(x, y):
    return 100 + 0.05 * x - 0.03 * y + 5 * np.sin(x / 40)


GZ = height(GX, GY)


def corner(i, j):
    return (X0 + GX[i, j], Y0 + GY[i, j], GZ[i, j])


def tin(layout):
    for i in range(len(XS) - 1):
        for j in range(len(XS) - 1):
            a, b, c, d = corner(i, j), corner(i + 1, j), corner(i + 1, j + 1), corner(i, j + 1)
            layout.add_3dface([a, b, c, c])
            layout.add_3dface([a, c, d, d])


def contours(add):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fine = np.arange(0, 200.01, 1.0)
    fx, fy = np.meshgrid(fine, fine, indexing="ij")
    fz = height(fx, fy)
    cs = plt.contour(fx, fy, fz, levels=np.arange(np.floor(fz.min()), fz.max(), 1.0))
    for level, segments in zip(cs.levels, cs.allsegs):
        for seg in segments:
            if len(seg) > 1:
                add([(X0 + p[0], Y0 + p[1]) for p in seg], float(level))
    plt.close("all")


def build(kind, doc, msp):
    if kind == "tin":
        tin(msp)
    elif kind == "polyface":
        pf = msp.add_polyface()
        for i in range(len(XS) - 1):
            for j in range(len(XS) - 1):
                pf.append_face([corner(i, j), corner(i + 1, j), corner(i + 1, j + 1), corner(i, j + 1)])
        pf.optimize()
    elif kind == "mesh":
        n = len(XS)
        m = msp.add_mesh()
        with m.edit_data() as data:
            data.vertices = [corner(i, j) for i in range(n) for j in range(n)]
            data.faces = [(i * n + j, (i + 1) * n + j, (i + 1) * n + j + 1, i * n + j + 1) for i in range(n - 1) for j in range(n - 1)]
    elif kind == "polyline3d":
        for j in range(len(XS)):
            msp.add_polyline3d([corner(i, j) for i in range(len(XS))])
    elif kind == "contours_lwpolyline":
        contours(lambda pts, z: msp.add_lwpolyline(pts, dxfattribs={"elevation": z}))
    elif kind == "contours_polyline2d":
        contours(lambda pts, z: msp.add_polyline2d(pts, dxfattribs={"elevation": (0, 0, z)}))
    elif kind == "points":
        for i in range(len(XS)):
            for j in range(len(XS)):
                msp.add_point(corner(i, j))
    elif kind == "lines":
        for i in range(len(XS) - 1):
            for j in range(len(XS)):
                msp.add_line(corner(i, j), corner(i + 1, j))
    elif kind == "block_reference":
        tin(doc.blocks.new("TOPO"))
        msp.add_blockref("TOPO", (0, 0, 0))


# contours are 1 m apart, so linear interpolation between them can be off by up to about half a contour
FORMS = {"tin": 0.05, "polyface": 0.05, "mesh": 0.05, "polyline3d": 0.05, "contours_lwpolyline": 0.6,
         "contours_polyline2d": 0.6, "points": 0.05, "lines": 0.05, "block_reference": 0.05}


@pytest.mark.parametrize("kind", FORMS)
def test_each_dxf_form_reads_back_to_the_surface_it_was_written_from(tmp_path, kind):
    doc = ezdxf.new("R2010")
    build(kind, doc, doc.modelspace())
    path = tmp_path / f"{kind}.dxf"
    doc.saveas(path)

    points = read_surface_points(str(path))
    assert points[:, 0].min() >= X0 - 1e-6 and points[:, 1].min() >= Y0 - 1e-6       # no stray point at the origin
    assert points[:, 2].min() >= GZ.min() - 1e-6 and points[:, 2].max() <= GZ.max() + 1e-6

    rng = np.random.default_rng(7)
    qx, qy = rng.uniform(15, 185, 300), rng.uniform(15, 185, 300)
    error = np.abs(read_surface(str(path))(X0 + qx, Y0 + qy) - height(qx, qy))
    assert error.max() < FORMS[kind], f"{kind}: max error {error.max():.3f} m"


def test_a_dxf_with_nothing_that_carries_height_is_refused(tmp_path):
    doc = ezdxf.new("R2010")
    doc.modelspace().add_text("TOPO")
    path = tmp_path / "empty.dxf"
    doc.saveas(path)
    with pytest.raises(ValueError, match="No usable geometry"):
        read_surface_points(str(path))


def test_contours_that_lost_their_elevation_are_flagged_at_upload(tmp_path):
    doc = ezdxf.new("R2010")
    contours(lambda pts, z: doc.modelspace().add_lwpolyline(pts))           # elevation dropped: all at 0
    path = tmp_path / "flat.dxf"
    doc.saveas(path)
    info = inspect_surface(path)
    assert info["warnings"] and "elevasi" in info["warnings"][0]
    doc = ezdxf.new("R2010")
    tin(doc.modelspace())
    doc.saveas(tmp_path / "ok.dxf")
    assert inspect_surface(tmp_path / "ok.dxf")["warnings"] == []


def test_write_surface_preserves_crs_and_vertical_datum_header(tmp_path):
    path = tmp_path / "surface_with_crs.dxf"
    xs = X0 + XS[:5]
    ys = Y0 + XS[:5]
    gz = GZ[:5, :5]
    faces = write_surface(
        str(path),
        xs,
        ys,
        gz,
        layer="PIT_SURFACE",
        project="example_tin",
        crs="EPSG:32748",
        vertical_datum="EGM2008",
    )
    assert faces == 32
    meta = read_surface_metadata(str(path))
    assert meta == {"PROJECT": "example_tin", "CRS": "EPSG:32748", "VERTICAL_DATUM": "EGM2008"}
    pts = read_surface_points(str(path))
    assert pts.shape[1] == 3
    assert pts[:, 0].min() >= X0 - 1e-6 and pts[:, 1].min() >= Y0 - 1e-6


def test_load_elevation_accepts_comment_header_in_surface_csv(tmp_path):
    path = tmp_path / "surface.csv"
    path.write_text("# CRS=EPSG:32748\nX,Y,Z\n0,0,10\n1,0,11\n0,1,12\n1,1,13\n")
    elevation = load_elevation(SimpleNamespace(surface=SurfaceConfig(path=str(path), format="csv")))
    assert elevation(np.array([0.5]), np.array([0.5]))[0] == pytest.approx(11.5)


def write_triangles(path, faces):
    doc = ezdxf.new("R2010")
    for a, b, c in faces:
        doc.modelspace().add_3dface([a, b, c, c])
    doc.saveas(path)


@pytest.mark.parametrize("kind", ["3dface", "mesh", "polyface"])
def test_face_surface_uses_original_triangle_topology(tmp_path, kind):
    vertices = [(X0, Y0, 0), (X0 + 3, Y0, 0), (X0 + 3, Y0 + 1, 10), (X0, Y0 + 2, 0)]
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    if kind == "3dface":
        a, b, c, d = vertices
        msp.add_3dface([a, b, d, d])
        msp.add_3dface([b, c, d, d])
    elif kind == "mesh":
        mesh = msp.add_mesh()
        with mesh.edit_data() as data:
            data.vertices = vertices
            data.faces = [(0, 1, 3), (1, 2, 3)]
    else:
        polyface = msp.add_polyface()
        polyface.append_face([vertices[i] for i in (0, 1, 3)])
        polyface.append_face([vertices[i] for i in (1, 2, 3)])
        polyface.optimize()
    path = tmp_path / f"{kind}.dxf"
    doc.saveas(path)
    assert read_surface(str(path))(np.array([X0 + 1]), np.array([Y0 + 0.8]))[0] == pytest.approx(0.0)


def test_face_surface_uses_nearest_point_outside_mesh_hull(tmp_path):
    path = tmp_path / "triangle.dxf"
    write_triangles(path, [[(0, 0, 5), (1, 0, 6), (0, 1, 7)]])
    assert read_surface(str(path))(np.array([2.0]), np.array([0.0]))[0] == pytest.approx(6.0)


def test_face_surface_refuses_an_uncovered_hole_inside_mesh_hull(tmp_path):
    path = tmp_path / "hole.dxf"
    write_triangles(path, [
        [(0, 0, 1), (1, 0, 1), (0, 1, 1)],
        [(2, 1, 2), (2, 2, 2), (1, 2, 2)],
    ])
    with pytest.raises(ValueError, match="uncovered hole"):
        read_surface(str(path))(np.array([1.0]), np.array([1.0]))


@pytest.mark.parametrize("bad_face, message", [
    ([(0, 0, 0), (1, 0, 0), (1, 0, 0)], "three distinct vertices"),
    ([(0, 0, 0), (1, 0, np.nan), (0, 1, 0)], "non-finite vertex"),
])
def test_malformed_faces_are_rejected_with_a_clear_error(tmp_path, bad_face, message):
    path = tmp_path / "invalid.dxf"
    write_triangles(path, [bad_face])
    with pytest.raises(ValueError, match=message):
        read_surface(str(path))


def test_face_surface_rejects_conflicting_z_at_duplicate_xy(tmp_path):
    path = tmp_path / "conflicting.dxf"
    write_triangles(path, [
        [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
        [(1, 0, 0), (0, 1, 0.5), (1, 1, 0)],
    ])
    with pytest.raises(ValueError, match="Conflicting surface elevations"):
        read_surface(str(path))


def test_face_surface_rejects_overlapping_triangles(tmp_path):
    path = tmp_path / "overlap.dxf"
    write_triangles(path, [
        [(0, 0, 0), (2, 0, 0), (0, 2, 0)],
        [(0, 0, 0), (2, 0, 0), (1, 0.2, 0)],
    ])
    with pytest.raises(ValueError, match="overlapping surface triangulation"):
        read_surface(str(path))
