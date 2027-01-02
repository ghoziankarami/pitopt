# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Bring-your-own-data path: inspection, project creation, and refusal of invented inputs."""
import numpy as np
import pandas as pd
import pytest

from pitopt.config import ProjectConfig
from pitopt.ui import onboard


def _model(path, size=(10.0, 10.0, 5.0), n=6):
    xs, ys, zs = np.meshgrid(np.arange(n) * size[0] + 100, np.arange(n) * size[1] + 200, np.arange(n) * size[2] + 50, indexing="ij")
    pd.DataFrame({"EAST": xs.ravel(), "NORTH": ys.ravel(), "RL": zs.ravel(), "SN_PCT": 0.5, "ZONE": "A", "CLS": "Measured"}).to_csv(path, index=False)


def test_inspect_finds_columns_and_block_size(tmp_path):
    _model(tmp_path / "m.csv")
    info = onboard.inspect_file(tmp_path / "m.csv")
    assert info["guess"]["x"] == "EAST" and info["guess"]["z"] == "RL" and info["guess"]["domain"] == "ZONE"
    assert info["spacing"] == {"x": 10.0, "y": 10.0, "z": 5.0} and info["regular"]
    assert info["rows"] == 216


def test_irregular_grid_is_flagged(tmp_path):
    _model(tmp_path / "m.csv")
    df = pd.read_csv(tmp_path / "m.csv")
    df.loc[0, "EAST"] += 3.7
    df.loc[1, "EAST"] += 1.3
    df.to_csv(tmp_path / "m.csv", index=False)
    assert any("reblock" in w.lower() for w in onboard.inspect_file(tmp_path / "m.csv")["warnings"])


def _spec(**over):
    spec = {"title": "Uji", "block_model": {"file": "m.csv", "x_col": "EAST", "y_col": "NORTH", "z_col": "RL", "dx": 10, "dy": 10, "dz": 5, "density": 2.0},
            "economics": {"grade_basis": "mass_percent", "mining_cost_per_tonne": 2, "products": [{"name": "SN", "grade_col": "SN_PCT", "price": 100}]},
            "slope_angle": 45, "capacity": 1e6, "touched": ["slope_angle"]}
    spec.update(over)
    return spec


def test_created_project_loads_and_marks_untouched_as_assumption(tmp_path):
    slug, cfg = onboard.build_project(_spec())
    (tmp_path / "data").mkdir()
    _model(tmp_path / "data" / "m.csv")
    target = onboard.write_project(tmp_path, slug, cfg)
    loaded = ProjectConfig.from_yaml(str(target))
    assert loaded.schedule.enabled and loaded.economics.products[0].price == 100
    assert loaded.provenance["slope.overall_angle_deg"]["source"] == "input"
    assert loaded.provenance["schedule.discount_rate"]["source"] == "asumsi"


@pytest.mark.parametrize("patch,text", [
    ({"capacity": None}, "kapasitas"),
    ({"economics": {"products": []}}, "produk"),
    ({"block_model": {"file": "m.csv", "x_col": "EAST", "y_col": "NORTH", "z_col": "RL", "dx": 10, "dy": 10, "dz": 5}}, "Densitas"),
])
def test_missing_inputs_are_refused_not_defaulted(patch, text):
    with pytest.raises(ValueError, match=f"(?i){text}"):
        onboard.build_project(_spec(**patch))


def test_unsafe_file_names_are_rejected():
    with pytest.raises(ValueError):
        onboard.safe_name("payload.exe")
    assert onboard.safe_name("../../etc/blocks.csv") == "blocks.csv"


# ---- column mapping: guessed, never required to match; every guess can be overridden ----

def _write(tmp_path, columns: dict, name="m.csv"):
    pd.DataFrame(columns).to_csv(tmp_path / name, index=False)
    return tmp_path / name


@pytest.mark.parametrize("names,expect", [
    (("Easting", "Northing", "Elevation"), ("Easting", "Northing", "Elevation")),
    (("x", "y", "z"), ("x", "y", "z")),
    (("XC", "YC", "ZC"), ("XC", "YC", "ZC")),
    (("EAST_M", "NORTH_M", "RL_M"), (None, None, None)),        # unrecognised: the user maps by hand
])
def test_coordinate_guess_or_manual(tmp_path, names, expect):
    grid = np.meshgrid(np.arange(4) * 10.0, np.arange(4) * 10.0, np.arange(3) * 5.0, indexing="ij")
    path = _write(tmp_path, {names[0]: grid[0].ravel(), names[1]: grid[1].ravel(), names[2]: grid[2].ravel(), "CU": 1.0})
    info = onboard.inspect_file(path)
    assert (info["guess"]["x"], info["guess"]["y"], info["guess"]["z"]) == expect
    assert any("manual" in w.lower() for w in info["warnings"]) == (expect[0] is None)
    assert set(info["numeric"]) >= {names[0], "CU"}                    # every column stays selectable


def test_size_columns_and_class_are_recognised(tmp_path):
    grid = np.meshgrid(np.arange(3) * 10.0, np.arange(3) * 10.0, np.arange(2) * 5.0, indexing="ij")
    path = _write(tmp_path, {"X": grid[0].ravel(), "Y": grid[1].ravel(), "Z": grid[2].ravel(), "XINC": 10.0, "YINC": 10.0, "ZINC": 5.0,
                             "SG": 2.5, "LITHO": "a", "CATEGORY": "Measured", "AU_GPT": 1.2})
    g = onboard.inspect_file(path)["guess"]
    assert (g["dx"], g["dy"], g["dz"], g["density"], g["domain"], g["class"]) == ("XINC", "YINC", "ZINC", "SG", "LITHO", "CATEGORY")


def test_build_project_with_size_columns_needs_no_typed_size(tmp_path):
    spec = _spec()
    spec["block_model"] = {"file": "m.csv", "x_col": "X", "y_col": "Y", "z_col": "Z", "dx_col": "XINC", "dy_col": "YINC", "dz_col": "ZINC", "density_col": "SG"}
    slug, cfg = onboard.build_project(spec)
    assert cfg["block_model"]["dx_col"] == "XINC" and "dx" not in cfg["block_model"] and "density" not in cfg["block_model"]


def test_only_csv_and_dxf_are_accepted():
    for good in ("blocks.csv", "topo.DXF"):
        assert onboard.safe_name(good)
    for bad in ("model.dat", "model.txt", "x.xlsx", "x.zip"):
        with pytest.raises(ValueError):
            onboard.safe_name(bad)


def test_surface_dxf_is_inspected_and_empty_dxf_is_refused(tmp_path):
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    for x in range(0, 30, 10):
        for y in range(0, 30, 10):
            msp.add_3dface([(x, y, 5), (x + 10, y, 5), (x + 10, y + 10, 6), (x, y + 10, 6)])
    doc.saveas(tmp_path / "t.dxf")
    info = onboard.inspect_file(tmp_path / "t.dxf")
    assert info["kind"] == "surface" and info["extent"]["z"] == [5.0, 6.0]
    empty = ezdxf.new()
    empty.saveas(tmp_path / "e.dxf")
    with pytest.raises(ValueError):
        onboard.inspect_file(tmp_path / "e.dxf")


# ---- reblock from the UI path ----

def _subcelled(path):
    """Parents 20x20x10; every second parent is split into 2x2x2 sub-cells with its own grade."""
    rows = []
    for i in range(4):
        for j in range(4):
            for k in range(3):
                cx, cy, cz = 1000 + i * 20 + 10, 5000 + j * 20 + 10, 200 - k * 10 - 5
                if (i + j) % 2:
                    for a in (-5, 5):
                        for b in (-5, 5):
                            for c in (-2.5, 2.5):
                                rows.append((cx + a, cy + b, cz + c, 10, 10, 5, 2.0 + 0.1 * (a > 0), 1.0 + (b > 0) + (c > 0), "ORE1" if a > 0 else "ORE2"))
                else:
                    rows.append((cx, cy, cz, 20, 20, 10, 2.4, 0.5, "ORE1"))
    pd.DataFrame(rows, columns=["X", "Y", "Z", "SX", "SY", "SZ", "SG", "CU", "CLASS"]).to_csv(path, index=False)
    return sum(r[3] * r[4] * r[5] for r in rows)


def test_reblock_conserves_volume_and_weights_grades_by_mass(tmp_path):
    volume = _subcelled(tmp_path / "sub.csv")
    info = onboard.inspect_file(tmp_path / "sub.csv")
    assert not info["regular"]                                                   # the wizard offers reblock
    out = onboard.reblock_file(tmp_path, {
        "file": "sub.csv", "x": "X", "y": "Y", "z": "Z", "size_x": "SX", "size_y": "SY", "size_z": "SZ",
        "grades": ["CU"], "categories": ["CLASS"], "density": "SG", "target": [20, 20, 10], "strip_digits": ["CLASS"]})
    assert abs(out["volume_difference"]) < 1e-6 and abs(out["output_volume"] - volume) < 1e-6
    assert out["blocks"] == 48 and out["grade_weighting"] == "mass"
    assert out["inspect"]["regular"] and out["inspect"]["spacing"] == {"x": 20.0, "y": 20.0, "z": 10.0}
    table = pd.read_csv(tmp_path / out["file"])
    assert (table["FILL"] <= 1.0001).all() and set(table["CLASS"]) == {"ORE"}     # ORE1/ORE2 merged by the digit rule
    # mass-weighted grade of one split parent, recomputed by hand
    sub = pd.read_csv(tmp_path / "sub.csv")
    cell = sub[(sub.X.between(1020, 1040)) & (sub.Y.between(5000, 5020)) & (sub.Z.between(190, 200))]
    w = cell.SX * cell.SY * cell.SZ * cell.SG
    want = (w * cell.CU).sum() / w.sum()
    got = table[(table.X == 1030) & (table.Y == 5010) & (table.Z == 195)]["CU"].iloc[0]
    assert abs(got - want) < 1e-9


def test_reblock_refuses_unaligned_or_incomplete_input(tmp_path):
    _subcelled(tmp_path / "sub.csv")
    base = {"file": "sub.csv", "x": "X", "y": "Y", "z": "Z", "grades": ["CU"], "target": [20, 20, 10]}
    with pytest.raises(ValueError, match="parent"):
        onboard.reblock_file(tmp_path, base)                                     # no size columns and no parent size
    with pytest.raises(ValueError):
        onboard.reblock_file(tmp_path, {**base, "size_x": "SX", "size_y": "SY", "size_z": "SZ", "target": [0, 20, 10]})
    with pytest.raises(ValueError, match="tidak ada"):
        onboard.reblock_file(tmp_path, {**base, "x": "NOPE", "parent": [20, 20, 10]})


def test_reblocked_model_feeds_project_creation_with_volume_column(tmp_path):
    slug, cfg = onboard.build_project({**_spec(), "block_model": {
        "file": "m_reblocked_blocks.csv", "x_col": "X", "y_col": "Y", "z_col": "Z", "dx": 20, "dy": 20, "dz": 10, "density_col": "SG", "volume_col": "volume"}})
    assert cfg["block_model"]["volume_col"] == "volume"


def test_project_without_topography_is_created(tmp_path):
    """Topography is optional; the UI sends surface: null."""
    slug, cfg = onboard.build_project(_spec(surface=None))
    assert "surface" not in cfg
    (tmp_path / "data").mkdir()
    _model(tmp_path / "data" / "m.csv")
    assert ProjectConfig.from_yaml(str(onboard.write_project(tmp_path, slug, cfg))).surface.path is None


# Headers as the common packages export them. Micromine is the one that bit: its block-size fields are the
# coordinate names with a leading underscore, and normalising the underscore away took "_EAST" for the easting.
EXPORTS = {
    "micromine": (["EAST", "NORTH", "RL", "_EAST", "_NORTH", "_RL", "AU", "DENSITY", "ZONE"],
                  ("EAST", "NORTH", "RL", "_EAST", "_NORTH", "_RL", "DENSITY", "ZONE")),
    "micromine_sizes_first": (["_EAST", "_NORTH", "_RL", "EAST", "NORTH", "RL", "AU"],
                              ("EAST", "NORTH", "RL", "_EAST", "_NORTH", "_RL", None, None)),
    "datamine": (["XC", "YC", "ZC", "XINC", "YINC", "ZINC", "AU", "DENSITY", "ROCKTYPE"],
                 ("XC", "YC", "ZC", "XINC", "YINC", "ZINC", "DENSITY", "ROCKTYPE")),
    "surpac": (["x_centre", "y_centre", "z_centre", "dim_x", "dim_y", "dim_z", "au", "sg"],
               ("x_centre", "y_centre", "z_centre", "dim_x", "dim_y", "dim_z", "sg", None)),
    "vulcan": (["centroid_x", "centroid_y", "centroid_z", "dim_x", "dim_y", "dim_z", "au", "density"],
               ("centroid_x", "centroid_y", "centroid_z", "dim_x", "dim_y", "dim_z", "density", None)),
    "leapfrog": (["X", "Y", "Z", "size_x", "size_y", "size_z", "Au_ppm", "Density", "Domain"],
                 ("X", "Y", "Z", "size_x", "size_y", "size_z", "Density", "Domain")),
    "deswik": (["XC", "YC", "ZC", "XSIZE", "YSIZE", "ZSIZE", "AU", "DENSITY"],
               ("XC", "YC", "ZC", "XSIZE", "YSIZE", "ZSIZE", "DENSITY", None)),
    "generic": (["Easting", "Northing", "Elevation", "Au_gpt", "Bulk_Density", "Lithology"],
                ("Easting", "Northing", "Elevation", None, None, None, "Bulk_Density", "Lithology")),
}


@pytest.mark.parametrize("package", EXPORTS)
def test_columns_are_guessed_from_real_export_headers(package):
    from pitopt.ui.onboard import _GUESS, _match

    columns, expected = EXPORTS[package]
    got = tuple(_match(columns, _GUESS[k]) for k in ("x", "y", "z", "dx", "dy", "dz", "density", "domain"))
    assert got == expected


def test_a_guess_is_only_a_suggestion_and_any_column_name_runs(tmp_path):
    """Names no package uses are not guessed — and a project mapping them explicitly still loads."""
    from pitopt.io.blockmodel import load_block_model

    pd.DataFrame({"koordinat_timur": [5.0, 15.0], "koordinat_utara": [5.0, 5.0], "elevasi_pusat": [2.5, 2.5],
                  "kadar_emas": [1.2, 0.3]}).to_csv(tmp_path / "m.csv", index=False)
    info = onboard.inspect_file(tmp_path / "m.csv")
    assert info["guess"]["x"] is None and info["warnings"]                   # asks the user instead of guessing wrong
    (tmp_path / "p.yaml").write_text(
        "project: {name: t}\nblock_model: {path: m.csv, x_col: koordinat_timur, y_col: koordinat_utara, z_col: elevasi_pusat,"
        " dx: 10, dy: 10, dz: 5, density: 2.6}\neconomics: {grade_basis: gpt, products: [{name: AU, grade_col: kadar_emas,"
        " price: 2300, price_unit: oz}]}\n")
    cfg = ProjectConfig.from_yaml(str(tmp_path / "p.yaml"))
    blocks = load_block_model(cfg.block_model, cfg.economics)
    assert list(blocks["x"]) == [5.0, 15.0] and list(blocks["kadar_emas"]) == [1.2, 0.3]


def test_inspect_geosuite_csv_with_comments_and_sentinel_warning(tmp_path):
    p = tmp_path / "geosuite.csv"
    p.write_text(
        "# GeoSuite Resource Export\n"
        "# Generated: 2026-10-13\n"
        "EAST,NORTH,RL,AU_GPT\n"
        "100,200,50,1.2\n"
        "110,200,50,-999\n"
    )
    info = onboard.inspect_file(p)
    assert info["rows"] == 2
    assert info["guess"]["x"] == "EAST"
    assert any("-999" in w for w in info["warnings"])


def test_inspect_geosuite_csv_extracts_crs_and_vertical_datum_from_comments(tmp_path):
    p = tmp_path / "geosuite_meta.csv"
    p.write_text(
        "# GeoSuite Resource Model Export v1.2\n"
        "# CRS: EPSG:32748 | Vertical Datum: EGM2008\n"
        "X,Y,Z,AU_GPT\n"
        "100,200,50,1.2\n"
        "110,200,50,0.8\n"
    )
    info = onboard.inspect_file(p)
    assert info["crs"] == "EPSG:32748"
    assert info["vertical_datum"] == "EGM2008"


def test_build_project_persists_total_capacity_and_ramp_truck_width():
    spec = _spec(total_capacity=2_500_000, ramp_truck_width=8.0)
    spec["block_model"]["crs"] = "EPSG:32751"
    spec["block_model"]["vertical_datum"] = "MSL"
    spec["block_model"]["volume_col"] = "VOL"
    spec["block_model"]["unestimated_action"] = "zero_waste"
    _slug, cfg = onboard.build_project(spec)
    assert cfg["block_model"]["crs"] == "EPSG:32751"
    assert cfg["block_model"]["vertical_datum"] == "MSL"
    assert cfg["block_model"]["volume_col"] == "VOL"
    assert cfg["block_model"]["unestimated_action"] == "zero_waste"
    assert cfg["schedule"]["total_capacity"] == 2_500_000.0
    assert cfg["design"]["detail"]["ramp"]["truck_width_m"] == 8.0


def test_orebit_datasets_manifest_and_sha256_verification(tmp_path):
    from pitopt.io.datasets import OREBIT_DATASETS, list_orebit_datasets, sha256_file

    assert "openpit_gold" in OREBIT_DATASETS
    assert "openpit_nickel" in OREBIT_DATASETS
    items = list_orebit_datasets(tmp_path)
    assert {item["id"] for item in items} >= {"openpit_gold", "openpit_nickel"}
    f = tmp_path / "sample.csv"
    f.write_text("a,b\n1,2\n")
    assert len(sha256_file(f)) == 64
    assert sha256_file(f) != "0" * 64


def test_inspect_csv_handles_all_nan_inf_and_mixed_text_columns_json_safely(tmp_path):
    import json

    p_nan = tmp_path / "all_nan_aux.csv"
    p_nan.write_text(
        "# Orebit GeoSuite Resource Export\n"
        "x,y,z,dx,dy,dz,density,au_gpt,empty_aux\n"
        "10,10,10,10,10,5,2.7,1.5,\n"
        "20,10,10,10,10,5,2.7,2.1,\n"
    )
    info_nan = onboard.inspect_file(p_nan)
    json.dumps(info_nan, allow_nan=False)
    assert "au_gpt" in info_nan["stats"]
    assert "empty_aux" not in info_nan["stats"]

    p_inf = tmp_path / "inf_grade.csv"
    p_inf.write_text(
        "x,y,z,dx,dy,dz,density,au_gpt\n"
        "10,10,10,10,10,5,2.7,1.5\n"
        "20,10,10,10,10,5,2.7,inf\n"
    )
    info_inf = onboard.inspect_file(p_inf)
    json.dumps(info_inf, allow_nan=False)
    assert info_inf["stats"]["au_gpt"] == [1.5, 1.5]
    assert any("Inf" in w for w in info_inf["warnings"])

    p_bdl = tmp_path / "mixed_bdl.csv"
    p_bdl.write_text(
        "x,y,z,dx,dy,dz,density,au_gpt,notes_num\n"
        + "".join(f"{i * 10},10,10,10,10,5,2.7,{1.0 + i * 0.1},{i}\n" for i in range(1, 10))
        + "100,10,10,10,10,5,2.7,2.5,<0.01\n"
    )
    info_bdl = onboard.inspect_file(p_bdl)
    json.dumps(info_bdl, allow_nan=False)
    assert info_bdl["stats"]["notes_num"] == [1.0, 9.0]
    assert any("non-numerik" in w for w in info_bdl["warnings"])


def test_project_profile_diff(tmp_path):
    """WP-44 (GS-03): profile suggestions respect strict allowlist, compatibility, and never alter old files."""
    from pitopt.config import ProjectConfig
    from pitopt.geosuite_handoff import create_project, preview_geosuite
    from pitopt.ui.onboard import compare_project_profile, profile_suggestions
    from tests.test_geosuite_handoff import ECONOMICS, _with_metadata_v1, geosuite_csv

    # Tin revision 7 (EPSG:32748, domain KAK)
    rev7_dir = tmp_path / "rev7"
    rev7_dir.mkdir()
    rev7_csv, _ = geosuite_csv(rev7_dir, unit="kg/m³", element="sn_kgm3", crs="EPSG:32748")
    _with_metadata_v1(rev7_csv, project_name="Timah Uji", domain="KAK", revision="7", source_revision="5")

    projects_dir = tmp_path / "projects"
    projects_dir.mkdir()
    old_yaml, _ = create_project(str(rev7_csv), "Timah Uji", projects_dir=str(projects_dir), **ECONOMICS)
    out_dir = old_yaml.parent / "outputs"
    out_dir.mkdir(exist_ok=True)
    old_report = out_dir / "timah_uji_results.json"
    old_report.write_text('{"ok": true}\n', encoding="utf-8")
    original = old_yaml.read_bytes()
    original_report = old_report.read_bytes()
    old_cfg = ProjectConfig.from_yaml(str(old_yaml))

    # Same CSV (solid=True -> unestimated_blocks=0) -> same_project=True, conflicting policy -> False
    same_prev = preview_geosuite(rev7_csv)
    assert same_prev["unestimated_blocks"] == 0
    same_cmp = compare_project_profile(old_cfg, same_prev, project_id="timah_uji", scenario_id="project", scenario_label="Dasar")
    assert same_cmp["same_project"] is True
    assert same_cmp["mode"] == "open_existing"

    diff_pol_cmp = compare_project_profile(
        old_cfg, {**same_prev, "unestimated_action": "drop"}, project_id="timah_uji", scenario_id="project", scenario_label="Dasar"
    )
    assert diff_pol_cmp["same_project"] is False

    # Model with unestimated_blocks > 0 (solid=False): unspecified policy fails closed, matching passes
    unest_dir = tmp_path / "unest"
    unest_dir.mkdir()
    unest_csv, _ = geosuite_csv(unest_dir, unit="kg/m³", element="sn_kgm3", crs="EPSG:32748", solid=False)
    _with_metadata_v1(unest_csv, project_name="Timah Unest", domain="KAK", revision="7", source_revision="5")
    unest_yaml, _ = create_project(
        str(unest_csv), "Timah Unest", projects_dir=str(projects_dir), unestimated_action="zero_waste", **ECONOMICS
    )
    unest_cfg = ProjectConfig.from_yaml(str(unest_yaml))
    unest_prev = preview_geosuite(unest_csv)
    assert unest_prev["unestimated_blocks"] > 0
    assert compare_project_profile(unest_cfg, unest_prev, project_id="timah_unest", scenario_id="project")["same_project"] is False
    drop_cmp = compare_project_profile(unest_cfg, {**unest_prev, "unestimated_action": "drop"}, project_id="timah_unest", scenario_id="project")
    assert drop_cmp["same_project"] is False
    assert any(ch["field"] == "unestimated_action" for ch in drop_cmp["changes"])
    assert compare_project_profile(unest_cfg, {**unest_prev, "unestimated_action": "zero_waste"}, project_id="timah_unest", scenario_id="project")["same_project"] is True

    same_prev_match = {**same_prev, "unestimated_action": old_cfg.block_model.unestimated_action}

    # Mixed volume + tonne cost basis clears cost fields instead of suggesting 0.0
    import copy

    mixed_cfg = copy.deepcopy(old_cfg)
    mixed_cfg.economics.mining_cost_per_volume = 1.5
    mixed_cfg.economics.processing_cost_per_tonne = 2.0
    mixed_cmp = compare_project_profile(mixed_cfg, same_prev_match, project_id="timah_uji", scenario_id="project")
    for k in ("economics.cost_basis", "economics.mining_cost", "economics.processing_cost", "economics.rehabilitation_cost"):
        assert k not in mixed_cmp["suggestions"]
        assert k in mixed_cmp["cleared"]

    # One-sided None CRS clears slope
    no_crs_cmp = compare_project_profile(old_cfg, {**same_prev_match, "crs": None}, project_id="timah_uji", scenario_id="project")
    assert "slope.overall_angle_deg" in no_crs_cmp["cleared"]

    # Tin revision 8 with CRS changed (EPSG:32749)
    rev8_dir = tmp_path / "rev8"
    rev8_dir.mkdir()
    rev8_csv, _ = geosuite_csv(rev8_dir, unit="kg/m³", element="sn_kgm3", crs="EPSG:32749")
    _with_metadata_v1(rev8_csv, project_name="Timah Uji", domain="KAK", revision="8", source_revision="6")
    rev8_prev = preview_geosuite(rev8_csv)
    suggestions = profile_suggestions(old_cfg, rev8_prev)
    assert "economics.currency" in suggestions
    assert not {"block_model.density", "block_model.density_col", "block_model.path", "surface.path"} & suggestions.keys()

    rev8_cmp = compare_project_profile(old_cfg, rev8_prev, project_id="timah_uji", scenario_id="project", scenario_label="Dasar")
    assert rev8_cmp["same_project"] is False
    assert rev8_cmp["mode"] == "new_revision"
    assert "slope.overall_angle_deg" not in rev8_cmp["suggestions"]
    assert "slope.overall_angle_deg" in rev8_cmp["cleared"]
    changed_fields = {c["field"] for c in rev8_cmp["changes"]}
    assert {"revision", "crs"} <= changed_fields

    # Nickel project compared against tin profile -> clears commodity/unit/domain/CRS-incompatible fields
    ni_dir = tmp_path / "ni"
    ni_dir.mkdir()
    ni_csv, _ = geosuite_csv(ni_dir, unit="%", element="ni_pct", density="1.5", crs="EPSG:32748")
    _with_metadata_v1(ni_csv, project_name="Nikel Uji", domain="SAP", revision="3", source_revision="2")
    ni_prev = preview_geosuite(ni_csv)
    ni_sugg = profile_suggestions(old_cfg, ni_prev)
    assert "economics.currency" in ni_sugg
    assert "schedule.discount_rate" in ni_sugg
    assert "schedule.periods" in ni_sugg
    for dropped in (
        "economics.price",
        "economics.price_unit",
        "economics.mining_cost",
        "economics.processing_cost",
        "economics.plant_recovery",
        "slope.overall_angle_deg",
        "block_model.density",
        "block_model.density_col",
        "block_model.path",
        "surface.path",
    ):
        assert dropped not in ni_sugg

    # Old project files untouched
    assert old_yaml.read_bytes() == original
    assert old_report.read_bytes() == original_report





