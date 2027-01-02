# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
The files a user hands on (Excel, PDF, DXF, CSV) must carry the same numbers as the run's
results.json, which is what the UI shows. Runs against every `outputs/*/*_results.json`.
"""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
from conftest import discover_runs, run_id  # noqa: E402

RESULTS = discover_runs()
skip_no_runs = pytest.mark.skipif(not RESULTS, reason="no runs in outputs/")


@pytest.fixture(params=RESULTS, ids=run_id)
def run(request):
    path = request.param
    r = json.loads(path.read_text())
    return r, path.parent, r["meta"]["name"]


def close(a, b, rel=1e-6, abs_=1e-6):
    return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))


def num(text: str) -> float:
    return float(re.sub(r"[^0-9.\-]", "", text))


@skip_no_runs
def test_pit_by_pit_csv_and_excel_equal_results(run):
    r, folder, name = run
    csv = pd.read_csv(folder / f"{name}_pit_by_pit.csv")
    sheet = pd.read_excel(folder / f"{name}_report.xlsx", sheet_name="Pit by Pit (RAF)")
    for table in (csv, sheet):
        assert len(table) == len(r["pit_by_pit"])
        for got, want in zip(table.itertuples(index=False), r["pit_by_pit"]):
            row = got._asdict()
            assert close(row["revenue_factor"], want["rf"])
            assert int(row["blocks"]) == want["blocks"]
            assert close(row["rock_tonnes"], want["rock_t"])
            assert close(row["value"], want["value"], rel=1e-9, abs_=1e-3)
            if "npv_average" in row and want["npv_avg"] is not None and not pd.isna(row["npv_average"]):
                assert close(row["npv_average"], want["npv_avg"], rel=1e-6, abs_=1.0)


@skip_no_runs
def test_excel_schedule_pushbacks_and_summary_equal_results(run):
    r, folder, name = run
    book = folder / f"{name}_report.xlsx"
    k = r["kpis"]
    summary = pd.read_excel(book, sheet_name="Summary").set_index("Item")["Value"].astype(str)
    assert f"RF {k['final_rf']:.2f}" in summary["Final pit"] and f"shell {k['final_shell']}" in summary["Final pit"]
    assert close(num(summary["Undiscounted value"]), k["value_undiscounted"], rel=1e-6, abs_=1.0)
    assert close(num(summary["Crest RL"]), k["crest_rl"], abs_=0.06) and close(num(summary["Toe RL"]), k["toe_rl"], abs_=0.06)

    for sheet, key in (("Schedule", "plan"), ("Schedule (best case)", "best"), ("Schedule (worst case)", "worst")):
        want = r["schedule"][key]
        if not want:
            continue
        got = pd.read_excel(book, sheet_name=sheet)
        assert len(got) == len(want)
        assert np.allclose(got["cash_flow"], [w["cash_flow"] for w in want], rtol=1e-9, atol=1e-3), sheet
        assert np.allclose(got["rock_tonnes"], [w["rock_tonnes"] for w in want], rtol=1e-9, atol=1e-3), sheet
    if r["pushbacks"]["rows"]:
        got = pd.read_excel(book, sheet_name="Pushbacks")
        assert np.allclose(got["value"], [p["value"] for p in r["pushbacks"]["rows"]], rtol=1e-9, atol=1e-3)
        assert list(got["blocks"]) == [p["blocks"] for p in r["pushbacks"]["rows"]]

    bench = pd.read_excel(book, sheet_name="Bench Summary")
    assert int(bench["blocks"].sum()) == r["pit_by_pit"][[x["shell"] for x in r["pit_by_pit"]].index(k["final_shell"])]["blocks"]
    assert close(bench["value"].sum(), k["value_undiscounted"], rel=1e-6, abs_=1.0)


@skip_no_runs
def test_pdf_reports_the_same_headline_numbers(run):
    import pypdfium2 as pdfium

    r, folder, name = run
    pdf = pdfium.PdfDocument(str(folder / f"{name}_report.pdf"))
    text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    k = r["kpis"]
    assert f"RF {k['final_rf']:.2f}" in text
    assert f"{k['value_undiscounted']:,.0f}" in text
    if r["schedule"]["plan"]:
        assert f"{k['npv_plan']:,.0f}" in text
        assert f"{k['npv_best']:,.0f}" in text and f"{k['npv_worst']:,.0f}" in text
    assert "()" not in text, "a label placeholder was left empty"
    assert "None" not in text and "nan" not in text.lower().replace("finance", "").replace("provenance", "")


def _faces(path):
    import ezdxf

    msp = ezdxf.readfile(str(path)).modelspace()
    pts = []
    for f in msp.query("3DFACE"):
        pts.extend(tuple(v) for v in (f.dxf.vtx0, f.dxf.vtx1, f.dxf.vtx2, f.dxf.vtx3))
    return np.array(pts), len(msp.query("3DFACE"))


@skip_no_runs
@pytest.mark.parametrize("stem,layer", [("pit_face_position", "face"), ("pit_shell", "bowl")])
def test_dxf_surfaces_are_the_stored_surfaces(run, stem, layer):
    """Every DXF vertex sits on a node of the surface grid the UI draws, at that node's elevation."""
    r, folder, name = run
    dxf = folder / f"{name}_{stem}.dxf"
    if not dxf.exists():
        pytest.skip(f"{stem} not written")
    npz = np.load(folder / f"{name}_surfaces.npz")
    xs, ys, z = npz["xs"], npz["ys"], npz[layer]
    pts, n = _faces(dxf)
    assert n > 0
    ix = np.abs(pts[:, 0][:, None] - xs[None, :]).argmin(axis=1)
    iy = np.abs(pts[:, 1][:, None] - ys[None, :]).argmin(axis=1)
    step = float(xs[1] - xs[0])
    assert np.all(np.abs(pts[:, 0] - xs[ix]) < 1e-3) and np.all(np.abs(pts[:, 1] - ys[iy]) < 1e-3), "vertices are off-grid"
    expected = z[ix, iy]
    ok = np.isfinite(expected)
    assert ok.mean() > 0.95
    assert np.abs(pts[ok, 2] - expected[ok]).max() < 0.02 + 1e-3 * step, f"max |dz| {np.abs(pts[ok, 2] - expected[ok]).max():.4f}"


@skip_no_runs
def test_surface_grid_is_registered_to_the_block_footprints(run):
    """Surface nodes are cell centres laid from the model's true lower-left block edge — not shifted by
    the model origin — and the grid covers the whole block footprint."""
    r, folder, name = run
    blocks = pd.read_csv(folder / f"{name}_blocks.csv", usecols=["x", "y", "dx", "dy"])
    npz = np.load(folder / f"{name}_surfaces.npz")
    for axis, col, step in (("xs", "x", blocks["dx"].iloc[0]), ("ys", "y", blocks["dy"].iloc[0])):
        nodes = npz[axis]
        cell = float(nodes[1] - nodes[0])
        assert abs(nodes[0] - (blocks[col].min() - step / 2 + cell / 2)) < 1e-6, f"{axis} does not start at the true block edge"
        assert nodes[-1] >= blocks[col].max() + step / 2 - cell - 1e-6, f"{axis} stops short of the model"


@skip_no_runs
def test_dxf_face_position_never_above_topography_and_reaches_the_toe(run):
    r, folder, name = run
    dxf = folder / f"{name}_pit_face_position.dxf"
    if not dxf.exists():
        pytest.skip("no face position")
    npz = np.load(folder / f"{name}_surfaces.npz")
    xs, ys, topo = npz["xs"], npz["ys"], npz["topo"]
    pts, _ = _faces(dxf)
    ix = np.abs(pts[:, 0][:, None] - xs[None, :]).argmin(axis=1)
    iy = np.abs(pts[:, 1][:, None] - ys[None, :]).argmin(axis=1)
    above = pts[:, 2] - topo[ix, iy]
    assert np.nanmax(above) < 0.05, "face position rises above the topography"
    assert pts[:, 2].min() <= r["kpis"]["toe_rl"] + 0.5, "the deepest face does not reach the reported toe RL"


@skip_no_runs
def test_stage_dxf_files_match_plan(run):
    r, folder, name = run
    npz = np.load(folder / f"{name}_surfaces.npz")
    out = r["params"]["output"]
    for kind, count in (("pushback", len(r["pushbacks"]["rows"])), ("period", len(r["schedule"]["plan"]))):
        files = sorted(folder.glob(f"{name}_{kind}_*_end.dxf"))
        wanted = out["write_dxf"] and out[f"dxf_surface_{kind}s"]      # the user can switch the stage DXFs off
        assert len(files) == (count if wanted else 0), kind
        layers = [k for k in npz.files if k.startswith(f"{kind}_")]     # the UI's own copy is always written
        assert len(layers) == count
    # end-of-period surfaces never rise: each is at or below the previous one everywhere
    layers = [npz[f"period_{i}"] for i in range(1, len(r["schedule"]["plan"]) + 1)]
    for a, b in zip(layers, layers[1:]):
        assert np.nanmax(b - a) < 1e-6, "an end-of-period surface is higher than the period before it"


def _assert_offline_3d_html(html: str) -> None:
    assert len(html) > 100_000, "local plotly.min.js bundle does not appear to be embedded"
    assert not re.search(r'<script[^>]+src\s*=\s*["\']https?://', html, re.IGNORECASE), "external script CDN found"
    assert '<script src="https://cdn.plot.ly' not in html
    assert "https://cdn.plot.ly/plotly" not in html


@skip_no_runs
def test_3d_viewer_html_is_offline_no_cdn(run):
    _r, folder, name = run
    viewer = folder / f"{name}_3d_viewer.html"
    if not viewer.exists():
        pytest.skip("3d_viewer.html not written")
    _assert_offline_3d_html(viewer.read_text(encoding="utf-8", errors="ignore"))


def test_write_3d_html_is_offline_no_cdn(tmp_path):
    from pitopt.io.viz import write_interactive_3d

    xs = np.linspace(500_000.0, 500_100.0, 11)
    ys = np.linspace(9_150_000.0, 9_150_100.0, 11)
    topo = np.full((11, 11), 100.0)
    pit = np.full((11, 11), 80.0)
    out = tmp_path / "demo_3d_viewer.html"
    write_interactive_3d(xs, ys, topo, pit, [], str(out), "Demo Pit", crs="EPSG:32748", vertical_datum="EGM2008")
    html = out.read_text(encoding="utf-8")
    _assert_offline_3d_html(html)
    assert 'name="crs" content="EPSG:32748"' in html
    assert 'name="vertical-datum" content="EGM2008"' in html


def test_workbook_parameters_sheet_preserves_crs_and_vertical_datum(tmp_path):
    from pitopt.config import ProjectConfig
    from pitopt.io.excel import write_workbook

    cfg = ProjectConfig.from_yaml(str(ROOT / "projects/example_tin/project.yaml"))
    cfg.block_model.crs = "EPSG:32748"
    cfg.block_model.vertical_datum = "EGM2008"
    out = tmp_path / "metadata.xlsx"
    write_workbook(
        str(out), cfg, pd.DataFrame(columns=["Item", "Value"]), pd.DataFrame(), pd.DataFrame(), None,
        None, pd.DataFrame(), {}, inputs=pd.DataFrame([
            {"Item": "Coordinate Reference System (CRS)", "Value": cfg.block_model.crs, "Unit": ""},
            {"Item": "Vertical datum", "Value": cfg.block_model.vertical_datum, "Unit": ""},
        ]),
    )
    parameters = pd.read_excel(out, sheet_name="Parameters").set_index("Parameter")
    inputs = pd.read_excel(out, sheet_name="Input").set_index("Item")
    assert parameters.loc["crs", "Value"] == "EPSG:32748"
    assert parameters.loc["vertical_datum", "Value"] == "EGM2008"
    assert inputs.loc["Coordinate Reference System (CRS)", "Value"] == "EPSG:32748"
    assert inputs.loc["Vertical datum", "Value"] == "EGM2008"


def test_write_report_pdf_includes_crs_provenance_and_design_reconciliation(tmp_path):
    import pypdfium2 as pdfium

    from pitopt.io.pdf import write_report

    pdf_path = tmp_path / "demo_report.pdf"
    pit_by_pit = pd.DataFrame(
        [{"shell": 1, "revenue_factor": 1.0, "blocks": 100, "rock_tonnes": 1000.0, "ore_tonnes": 400.0,
          "waste_tonnes": 600.0, "strip_ratio": 1.5, "value": 50000.0, "npv_best": 45000.0, "npv_worst": 40000.0}]
    )
    schedule = pd.DataFrame(
        [{"period": 1, "blocks": 100, "rock_tonnes": 1000.0, "ore_tonnes": 400.0, "waste_tonnes": 600.0,
          "strip_ratio": 1.5, "cash_flow": 50000.0, "discount_factor": 0.909, "discounted_cash_flow": 45450.0, "npv": 45450.0}]
    )
    write_report(
        str(pdf_path),
        "Demo Project",
        headline=[("Final pit", "shell 1, RF 1.00"), ("Undiscounted value", "50,000")],
        parameters=[("Slope", "45 deg"), ("Mining cost", "2.50/t")],
        pit_by_pit=pit_by_pit,
        schedule=schedule,
        sensitivity=None,
        warnings=[],
        assumptions=["Constant planning price across mine life."],
        plan_label="best case",
        crs="EPSG:32748",
        vertical_datum="EGM2008",
        provenance={
            "block_model.file": {"source": "input", "note": "GeoSuite CSV export"},
            "slope.overall_angle_deg": {"source": "terukur", "note": "Geotech sector A"},
            "economics.royalty_rate": {"source": "asumsi", "note": "Default 4% royalty"},
        },
        design_reconciliation=[("Rock tonnes change", "+2.5%"), ("Design value", "48,750")],
    )
    doc = pdfium.PdfDocument(str(pdf_path))
    text = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    assert "EPSG:32748" in text
    assert "EGM2008" in text
    assert "Practical Design Reconciliation" in text
    assert "48,750" in text
    assert "Parameter Provenance" in text
    assert "GeoSuite CSV export" in text
    assert "terukur" in text
    assert "asumsi" in text
    assert "()" not in text
    assert "None" not in text


def test_write_surface_dxf_embeds_crs_and_vertical_datum_metadata(tmp_path):
    import ezdxf

    from pitopt.io.dxf import read_surface_metadata, write_surface

    xs = np.array([500_000.0, 500_010.0, 500_020.0])
    ys = np.array([9_150_000.0, 9_150_010.0, 9_150_020.0])
    grid = np.full((3, 3), 120.0)
    dxf_path = tmp_path / "pit_shell.dxf"
    faces = write_surface(
        str(dxf_path),
        xs,
        ys,
        grid,
        layer="PIT_SHELL",
        project="demo_project",
        crs="EPSG:32748",
        vertical_datum="EGM2008",
    )
    assert faces == 8
    meta = read_surface_metadata(str(dxf_path))
    assert meta["PROJECT"] == "demo_project"
    assert meta["CRS"] == "EPSG:32748"
    assert meta["VERTICAL_DATUM"] == "EGM2008"
    doc = ezdxf.readfile(str(dxf_path))
    assert doc.units == ezdxf.units.M


def test_pipeline_pdf_carries_provenance_design_reconciliation_and_scipy_dinic_subtitle(tmp_path):
    import pypdfium2 as pdfium
    import yaml

    from pitopt.config import ProjectConfig
    from pitopt.pipeline import run as run_project

    bm = tmp_path / "m.csv"
    rows = [
        (x * 10.0, y * 10.0, -z * 5.0, 1.8 if z >= 1 else 0.1, 2.5, "OXIDE" if z == 0 else "FRESH", "TERUKUR")
        for x in range(5)
        for y in range(5)
        for z in range(3)
    ]
    pd.DataFrame(rows, columns=["X", "Y", "Z", "AU_GPT", "SG", "DOM", "CLS"]).to_csv(bm, index=False)
    cfg_path = tmp_path / "p.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "project": {"name": "pdf_sync"},
                "block_model": {"path": "m.csv", "x_col": "X", "y_col": "Y", "z_col": "Z", "density_col": "SG", "domain_col": "DOM", "class_col": "CLS", "dx": 10.0, "dy": 10.0, "dz": 5.0, "include_classes": ["TERUKUR"]},
                "economics": {
                    "currency": "IDR",
                    "capex": 50_000.0,
                    "grade_basis": "gpt",
                    "mining_cost_per_tonne": 2.0,
                    "processing_cost_per_tonne": 10.0,
                    "products": [{"name": "AU", "grade_col": "AU_GPT", "price": 2200.0, "price_unit": "oz", "plant_recovery": 0.90}],
                },
                "slope": {"overall_angle_deg": 45.0},
                "design": {"enabled": True, "bench_height": 5.0, "bench_face_angle_deg": 65.0, "cell": 2.5},
                "shells": {"revenue_factors": [0.7, 1.0]},
                "final_pit": {"criterion": "average", "tolerance": 0.01},
                "pushbacks": {"method": "shells", "duration_years": "auto", "min_width": 15.0},
                "schedule": {"enabled": True, "ore_capacity": 15_000.0, "basis": "tonnes", "discount_rate": 0.10},
                "provenance": {"slope.overall_angle_deg": {"source": "terukur", "note": "Uji Geoteknik AD1"}},
                "output": {"directory": "out", "write_dxf": False, "write_excel": False, "write_pdf": True, "write_plot": False, "write_3d": False},
            }
        ),
        encoding="utf-8",
    )
    res = run_project(ProjectConfig.from_yaml(str(cfg_path)), verbose=False)
    pdf = pdfium.PdfDocument(res.outputs["pdf_report"])
    text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    assert "SciPy Dinic maximum closure" in text
    assert "Parameter Provenance" in text
    assert "Uji Geoteknik AD1" in text
    assert "Practical Design Reconciliation" in text
    assert "Mineral Reserve Statement" in text


def test_lean_outputs_keep_assignments(tmp_path, monkeypatch):
    import yaml

    import pitopt.io.viz as viz_mod
    import pitopt.pipeline as pipeline_mod
    from pitopt.config import ProjectConfig

    bm = tmp_path / "m.csv"
    rows = []
    for k in range(3):
        z = -k * 5.0
        for i in range(7):
            for j in range(7):
                r = ((i - 3) ** 2 + (j - 3) ** 2) ** 0.5
                grade = 3.0 if (k >= 1 and r <= 1.2) else 1.1 if (k >= 1 and r <= 2.4) else 0.05
                rows.append((i * 10.0, j * 10.0, z, grade, 2.5))
    pd.DataFrame(rows, columns=["X", "Y", "Z", "AU_GPT", "SG"]).to_csv(bm, index=False)

    def _run_case(label: str, *, design_on: bool, sched_on: bool, full: bool):
        out_dir = tmp_path / f"{label}_{'full' if full else 'lean'}"
        cfg_path = tmp_path / f"{label}_{'full' if full else 'lean'}.yaml"
        cfg_path.write_text(
            yaml.safe_dump(
                {
                    "project": {"name": f"lean_{label}"},
                    "block_model": {
                        "path": str(bm),
                        "x_col": "X",
                        "y_col": "Y",
                        "z_col": "Z",
                        "density_col": "SG",
                        "dx": 10.0,
                        "dy": 10.0,
                        "dz": 5.0,
                    },
                    "economics": {
                        "currency": "USD",
                        "grade_basis": "gpt",
                        "mining_cost_per_tonne": 2.0,
                        "processing_cost_per_tonne": 10.0,
                        "products": [
                            {"name": "AU", "grade_col": "AU_GPT", "price": 2200.0, "price_unit": "oz", "plant_recovery": 0.90}
                        ],
                    },
                    "slope": {"overall_angle_deg": 45.0},
                    "design": {"enabled": design_on, "bench_height": 5.0, "bench_face_angle_deg": 65.0, "cell": 2.5},
                    "shells": {"revenue_factors": [0.5, 0.75, 1.0]},
                    "final_pit": {"criterion": "average", "tolerance": 0.01},
                    "pushbacks": {"method": "shells", "duration_years": "auto", "min_width": 10.0},
                    "schedule": {"enabled": sched_on, "ore_capacity": 5000.0, "basis": "tonnes", "discount_rate": 0.10},
                    "sensitivity": {"enabled": sched_on},
                    "output": {
                        "directory": str(out_dir),
                        "write_dxf": False,
                        "write_plot": False,
                        "write_excel": full,
                        "write_pdf": full,
                        "write_3d": full,
                        "write_results": True,
                    },
                }
            ),
            encoding="utf-8",
        )
        writes = 0
        orig_write = pipeline_mod.write_block_model

        def _spy_write(df, path):
            nonlocal writes
            writes += 1
            return orig_write(df, path)

        monkeypatch.setattr(pipeline_mod, "write_block_model", _spy_write)

        renders: list[str] = []
        if not full:
            for fn_name in (
                "render_pit_3d",
                "render_design_section",
                "render_plan",
                "render_pushback_section",
                "write_interactive_3d",
            ):
                orig_fn = getattr(viz_mod, fn_name)

                def _spy_render(*args, _name=fn_name, _orig=orig_fn, **kwargs):
                    renders.append(_name)
                    return _orig(*args, **kwargs)

                monkeypatch.setattr(viz_mod, fn_name, _spy_render)

        res = pipeline_mod.run(ProjectConfig.from_yaml(str(cfg_path)), verbose=False)
        csv_df = pd.read_csv(res.outputs["block_model_csv"])
        doc = json.loads(Path(res.outputs["results_json"]).read_text(encoding="utf-8"))
        return res, csv_df, doc, out_dir, writes, renders

    # Case 1: design ON, schedule ON
    full_res, full_csv, full_doc, _, full_writes, _ = _run_case("ds", design_on=True, sched_on=True, full=True)
    lean_res, lean_csv, lean_doc, lean_dir, writes, renders = _run_case("ds", design_on=True, sched_on=True, full=False)
    assert {"in_design", "design_fraction"} <= set(lean_csv.columns)
    cols = ["in_pit", "in_design", "design_fraction", "shell", "pushback", "period"]
    pd.testing.assert_frame_equal(lean_csv[cols], full_csv[cols])
    assert lean_doc["pushbacks"]["rows"] == full_doc["pushbacks"]["rows"] != []
    assert writes == 1 and full_writes == 1
    assert renders == []
    assert not any(p.suffix in {".png", ".html", ".xlsx", ".pdf"} for p in lean_dir.iterdir())
    for p in lean_res.outputs.values():
        assert Path(p).exists()
    for entry in lean_doc["outputs"]:
        assert (lean_dir / entry["name"]).exists()

    # Case 2: design OFF, schedule ON
    _, full_nod, full_nod_doc, _, _, _ = _run_case("nod", design_on=False, sched_on=True, full=True)
    _, lean_nod, lean_nod_doc, _, writes_nod, renders_nod = _run_case("nod", design_on=False, sched_on=True, full=False)
    assert "in_design" not in lean_nod.columns and "design_fraction" not in lean_nod.columns
    nod_cols = ["in_pit", "shell", "pushback", "period"]
    pd.testing.assert_frame_equal(lean_nod[nod_cols], full_nod[nod_cols])
    assert lean_nod_doc["pushbacks"]["rows"] == full_nod_doc["pushbacks"]["rows"] != []
    assert writes_nod == 1 and renders_nod == []

    # Case 3: design ON, schedule OFF
    _, full_nos, full_nos_doc, _, _, _ = _run_case("nos", design_on=True, sched_on=False, full=True)
    _, lean_nos, lean_nos_doc, _, writes_nos, renders_nos = _run_case("nos", design_on=True, sched_on=False, full=False)
    assert "period" not in lean_nos.columns
    assert {"in_design", "design_fraction"} <= set(lean_nos.columns)
    nos_cols = ["in_pit", "in_design", "design_fraction", "shell", "pushback"]
    pd.testing.assert_frame_equal(lean_nos[nos_cols], full_nos[nos_cols])
    assert lean_nos_doc["pushbacks"]["rows"] == full_nos_doc["pushbacks"]["rows"] != []
    assert writes_nos == 1 and renders_nos == []


def test_unknown_density_artifacts(tmp_path):
    """WP-55 (REP-04): Every exported artifact preserves material_unit, rock_m3/ore_m3/waste_m3/feed_m3,
    density_known, and project currency independently when opened standalone."""
    import json

    import openpyxl
    import pypdfium2 as pdfium

    from pitopt.mcp_server import PitOptCommands
    from tests.test_geosuite_handoff import ECONOMICS, geosuite_csv

    def _run_gs(
        tag: str,
        *,
        unit: str,
        element: str,
        density: str,
        cost_basis: str,
        currency: str,
        full: bool,
        scale: float = 1.0,
        design_enabled: bool = False,
    ):
        src = tmp_path / f"src_{tag}"
        src.mkdir()
        csv_path, _ = geosuite_csv(src, unit=unit, element=element, density=density, scale=scale)
        cmds = PitOptCommands()
        opts = {
            **ECONOMICS,
            "currency": currency,
            "mining_recovery": 0.9,
            "dilution": 0.15,
            "cost_basis": cost_basis,
        }
        cmds.create_project_from_geosuite_csv(str(csv_path), f"Proj_{tag}", **opts)
        cfg = cmds.session.config
        cfg.design.enabled = design_enabled
        cfg.output.write_excel = full
        cfg.output.write_pdf = full
        cfg.output.write_3d = full
        cfg.output.write_plot = full
        cfg.output.write_dxf = False
        reply = cmds.run_pit_optimization()
        report = cmds.get_pit_report()
        rsv_text = cmds.get_reserve_statement()
        return cfg, Path(cfg.output.directory), reply, report, rsv_text, cmds.session.result

    # 1. kg/m3 without density (IDR, full exports)
    cfg1, out1, reply1, report1, rsv_text1, _res1 = _run_gs(
        "kgm3_nodens", unit="kg/m³", element="sn_kgm3", density="", cost_basis="m3", currency="IDR", full=True
    )
    block = pd.read_csv(next(out1.glob("*_blocks.csv")))
    pit = pd.read_csv(next(out1.glob("*_pit_by_pit.csv")))
    doc = json.loads(next(out1.glob("*_results.json")).read_text())

    assert block["material_unit"].unique().tolist() == ["m3"]
    assert block["density_known"].unique().tolist() == [False]
    assert {"rock_m3", "ore_m3", "waste_m3", "feed_m3", "Cassiterite_tonnes", "rock_tonnes", "ore_tonnes"} <= set(block.columns)
    ore_b = block[block["destination"] == 1]
    assert ore_b["feed_m3"].sum() == pytest.approx(ore_b["volume"].sum() * 0.9 * 1.15)
    assert pit["material_unit"].unique().tolist() == ["m3"]
    assert {"rock_m3", "ore_m3", "waste_m3", "feed_m3", "density_known"} <= set(pit.columns)

    assert doc["meta"]["material_unit"] == "m3"
    assert doc["meta"]["density_known"] is False
    assert doc["meta"]["currency"] == "IDR"
    assert doc["kpis"]["material_unit"] == "m3"
    in_pit_b = block[block["in_pit"].astype(bool)]
    assert doc["kpis"]["rock_m3"] == pytest.approx(in_pit_b["rock_m3"].sum())
    assert doc["kpis"]["ore_m3"] == pytest.approx(in_pit_b["ore_m3"].sum())
    assert doc["kpis"]["waste_m3"] == pytest.approx(in_pit_b["waste_m3"].sum())
    assert doc["kpis"]["feed_m3"] == pytest.approx(in_pit_b["feed_m3"].sum())
    assert "unknown" in doc["input_contract"]["density_unit"].lower()
    assert not any(row.get("item") == "Tonase total" for row in doc["inputs"])

    # Excel check
    xlsx1 = next(out1.glob("*_report.xlsx"))
    wb = openpyxl.load_workbook(xlsx1, data_only=True)
    summary_text = " ".join(str(c) for row in wb["Summary"].iter_rows(values_only=True) for c in row if c is not None)
    assert "m3" in summary_text and "IDR" in summary_text and "Mt" not in summary_text
    assert "rock_m3" in [c for c in next(wb["Pit by Pit (RAF)"].iter_rows(values_only=True))]
    if "Bench Summary" in wb.sheetnames:
        bs_cols = list(next(wb["Bench Summary"].iter_rows(values_only=True)))
        assert {"ore_m3", "waste_m3", "feed_m3"} <= set(bs_cols)
    if "Schedule" in wb.sheetnames:
        ws_sched = wb["Schedule"]
        sched_cols = list(next(ws_sched.iter_rows(values_only=True)))
        assert {"rock_m3", "ore_m3", "waste_m3", "feed_m3"} <= set(sched_cols)
        if ws_sched._charts:
            series_titles = [
                str(getattr(s.tx, "v", "") or (s.tx.strRef.f if getattr(s.tx, "strRef", None) else ""))
                for s in ws_sched._charts[0].series
            ]
            joined_titles = " ".join(series_titles).lower()
            assert "waste_tonnes" not in joined_titles and "waste tonnes" not in joined_titles
            assert "ore m3" in joined_titles and "waste m3" in joined_titles
    if "Reserve Statement" in wb.sheetnames:
        rsv_df = pd.read_excel(xlsx1, sheet_name="Reserve Statement")
        waste_rows = rsv_df[rsv_df["Category"].astype(str).str.contains("Waste", case=False, na=False)]
        if not waste_rows.empty:
            assert (waste_rows["Feed Volume (m3)"] == 0.0).all()
    wb.close()

    # PDF check
    pdf = pdfium.PdfDocument(str(next(out1.glob("*_report.pdf"))))
    pdf_text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    pdf.close()
    assert "m3" in pdf_text and "IDR" in pdf_text
    assert "not a measurement" in pdf_text.lower()
    assert " Mt" not in pdf_text
    assert "Value Per Tonne Mined" not in pdf_text
    assert "Ore Tonnes" not in pdf_text and "Waste Tonnes" not in pdf_text
    if "Production schedule" in pdf_text:
        assert "Waste M3" in pdf_text

    # 3D HTML check (offline + self-describing unit/currency meta + no Mt in visible markup)
    html = next(out1.glob("*_3d_viewer.html")).read_text(encoding="utf-8")
    _assert_offline_3d_html(html)
    assert 'name="material-unit" content="m3"' in html
    assert 'name="currency" content="IDR"' in html
    html_no_js = re.sub(r"<script\b[^>]*>[\s\S]*?</script>", "", html, flags=re.IGNORECASE)
    assert not re.search(r"\bMt\b", html_no_js)

    # MCP check
    for txt in (reply1, report1):
        assert "IDR" in txt and "m3" in txt
    assert "In-Situ m3" in rsv_text1 and not re.search(r"(?<!Feed )Volume \(m3\)", rsv_text1) and "Tonnes" not in rsv_text1
    assert "Feed Volume (m3)" in rsv_text1

    # 2. g/m3 without density
    _cfg2, out2, _, _, _, _ = _run_gs(
        "gm3_nodens", unit="g/m³", element="sn_gm3", density="", cost_basis="m3", currency="USD", full=False, scale=1000.0
    )
    b2 = pd.read_csv(next(out2.glob("*_blocks.csv")))
    doc2 = json.loads(next(out2.glob("*_results.json")).read_text())
    assert b2["material_unit"].unique().tolist() == ["m3"]
    assert doc2["meta"]["material_unit"] == "m3" and doc2["meta"]["density_known"] is False

    # 3. kg/m3 WITH known density=1.8 (full=True, design enabled) -> no mass/volume mixing
    _cd, out_d, _, _, rsv_text_d, res_d = _run_gs(
        "kgm3_dens",
        unit="kg/m³",
        element="sn_kgm3",
        density="1.8",
        cost_basis="m3",
        currency="IDR",
        full=True,
        design_enabled=True,
    )
    bd = pd.read_csv(next(out_d.glob("*_blocks.csv")))
    dd = json.loads(next(out_d.glob("*_results.json")).read_text())
    assert bd["material_unit"].unique().tolist() == ["m3"]
    assert bd["density_known"].unique().tolist() == [True]
    assert bd["rock_tonnes"].sum() == pytest.approx(bd["volume"].sum() * 1.8)
    assert dd["meta"]["material_unit"] == "m3" and dd["meta"]["density_known"] is True
    assert "Feed Volume (m3)" in rsv_text_d

    xlsx_d = next(out_d.glob("*_report.xlsx"))
    wbd = openpyxl.load_workbook(xlsx_d, data_only=True)
    if "Schedule" in wbd.sheetnames and wbd["Schedule"]._charts:
        st_d = " ".join(
            str(getattr(s.tx, "v", "") or (s.tx.strRef.f if getattr(s.tx, "strRef", None) else ""))
            for s in wbd["Schedule"]._charts[0].series
        ).lower()
        assert "waste_tonnes" not in st_d and "waste tonnes" not in st_d
        assert "ore m3" in st_d and "waste m3" in st_d
    if "Reserve Statement" in wbd.sheetnames:
        rsv_d = pd.read_excel(xlsx_d, sheet_name="Reserve Statement")
        waste_d = rsv_d[rsv_d["Category"].astype(str).str.contains("Waste", case=False, na=False)]
        ore_d = rsv_d[rsv_d["ROM Tonnes (Diluted)"] > 0.0]
        if not waste_d.empty:
            assert (waste_d["Feed Volume (m3)"] == 0.0).all()
        assert not ore_d.empty
        assert np.allclose(ore_d["Feed Volume (m3)"], ore_d["Volume (m3)"] * 0.9 * 1.15)
    wbd.close()

    if res_d.design is not None:
        pdf_d = pdfium.PdfDocument(str(next(out_d.glob("*_report.pdf"))))
        pdf_text_d = "\n".join(pdf_d[i].get_textpage().get_text_range() for i in range(len(pdf_d)))
        pdf_d.close()
        des_rock_m3 = float((res_d.blocks["volume"] * res_d.blocks["design_fraction"]).sum())
        des_rock_t = float((res_d.blocks["rock_tonnes"] * res_d.blocks["design_fraction"]).sum())
        assert f"{des_rock_m3:,.0f} m3" in pdf_text_d
        if abs(des_rock_t - des_rock_m3) > 1.0:
            assert f"{des_rock_t:,.0f} m3" not in pdf_text_d

    # 3b. g/m3 WITH known density
    _cg, out_g, _, _, _, _ = _run_gs(
        "gm3_dens", unit="g/m³", element="sn_gm3", density="1.8", cost_basis="m3", currency="USD", full=False, scale=1000.0
    )
    bg = pd.read_csv(next(out_g.glob("*_blocks.csv")))
    dg = json.loads(next(out_g.glob("*_results.json")).read_text())
    assert bg["material_unit"].unique().tolist() == ["m3"]
    assert bg["density_known"].unique().tolist() == [True]
    assert bg["rock_tonnes"].sum() == pytest.approx(bg["volume"].sum() * 1.8)
    assert dg["meta"]["material_unit"] == "m3" and dg["meta"]["density_known"] is True

    # 4. % (mass_percent) WITH known density -> mass mode unchanged
    _cp, out_p, _, _, _, _ = _run_gs(
        "pct_dens", unit="%", element="ni_pct", density="1.5", cost_basis="t", currency="USD", full=False
    )
    bp = pd.read_csv(next(out_p.glob("*_blocks.csv")))
    dp = json.loads(next(out_p.glob("*_results.json")).read_text())
    assert "material_unit" not in bp.columns
    assert "material_unit" not in dp["meta"]
    assert dp["kpis"]["rock_t"] > 0

