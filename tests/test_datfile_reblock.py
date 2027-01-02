# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
The self-describing .DAT reader, and a sub-celled model regularised through it.

The same sub-celled model is written twice — as CSV and as a fixed-width .DAT with a "<n> VARIABLES" header of
the kind Micromine exports — and reblocked both ways. The two results must be identical, volume must be
conserved exactly, and the mass-weighted grade of each mining block must be the one worked out by hand.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pitopt.core.reblock import ReblockSpec, reblock
from pitopt.io.datfile import clean_names, read_dat, read_header

FIELDS = [("EAST", "N", 12, 3), ("NORTH", "N", 13, 3), ("RL", "N", 10, 3), ("_EAST", "N", 8, 3), ("_NORTH", "N", 8, 3),
          ("_RL", "N", 8, 3), ("% ZIRCON", "N", 10, 4), ("DENSITY", "N", 8, 3), ("DOMAIN", "C", 10, 0), ("CLASS*", "C", 14, 0)]


def sub_celled() -> pd.DataFrame:
    """A 2 x 2 x 2 grid of 10 x 10 x 2 m parents; the first parent is split into eight 5 x 5 x 1 m sub-cells with
    their own grades and densities, as an estimate refined at a contact would be."""
    rows = []
    for i in range(2):
        for j in range(2):
            for k in range(2):
                cx, cy, cz = 5.0 + 10 * i, 5.0 + 10 * j, 1.0 + 2 * k
                if (i, j, k) == (0, 0, 0):
                    for a in (-2.5, 2.5):
                        for b in (-2.5, 2.5):
                            for c in (-0.5, 0.5):
                                g = 2.0 + a + b + c           # 2.0 +/- up to 5.5 across the sub-cells
                                rows.append((cx + a, cy + b, cz + c, 5.0, 5.0, 1.0, round(max(g, 0.1), 4),
                                             2.0 + 0.1 * (c > 0), "SAND", "TERUKUR"))
                else:
                    rows.append((cx, cy, cz, 10.0, 10.0, 2.0, 1.0 + i + j + k, 1.8, "SAND" if k == 0 else "CLAY",
                                 "TERTUNJUK1" if j == 0 else "TERTUNJUK2"))
    return pd.DataFrame(rows, columns=["EAST", "NORTH", "RL", "_EAST", "_NORTH", "_RL", "ZIRCON", "DENSITY", "DOMAIN", "CLASS"])


def write_dat(frame: pd.DataFrame, path) -> None:
    lines = ["", f"{len(FIELDS)}  VARIABLES"]
    for name, kind, width, dec in FIELDS:
        lines.append(f"{name:<10}{kind} {width:>3} {dec:>2}")
    for row in frame.itertuples(index=False):
        cells = []
        for value, (_name, kind, width, dec) in zip(row, FIELDS):
            cells.append(f"{value:>{width}.{dec}f}" if kind == "N" else f"{value:>{width}}")
        lines.append("".join(cells))
    path.write_text("\n".join(lines) + "\n")


def spec(source) -> ReblockSpec:
    return ReblockSpec(source=str(source), x="EAST", y="NORTH", z="RL", size_x="_EAST", size_y="_NORTH", size_z="_RL",
                       grades=["ZIRCON"], categories=["DOMAIN", "CLASS"], density="DENSITY", target=(10.0, 10.0, 4.0),
                       normalise={"CLASS": r"\d+$"})


def test_header_is_read_and_names_are_cleaned(tmp_path):
    path = tmp_path / "model.dat"
    write_dat(sub_celled(), path)
    fields, skip = read_header(str(path))
    assert [f.name for f in fields][:3] == ["EAST", "NORTH", "RL"] and skip == 2 + len(FIELDS)
    assert [f.kind for f in fields][-2:] == ["C", "C"] and fields[0].width == 12 and fields[6].decimals == 4
    assert clean_names([f.name for f in fields]) == ["EAST", "NORTH", "RL", "_EAST", "_NORTH", "_RL", "ZIRCON", "DENSITY",
                                                     "DOMAIN", "CLASS"]
    assert clean_names(["Shape Leng", "A", "A"]) == ["Shape_Leng", "A", "A_2"]


def test_data_reads_back_exactly_as_written(tmp_path):
    frame = sub_celled()
    path = tmp_path / "model.dat"
    write_dat(frame, path)
    back = read_dat(str(path))
    assert len(back) == len(frame)
    assert np.allclose(back[["EAST", "NORTH", "RL", "ZIRCON", "DENSITY"]].to_numpy(),
                       frame[["EAST", "NORTH", "RL", "ZIRCON", "DENSITY"]].to_numpy(), atol=1e-3)
    assert list(back["CLASS"].str.strip()) == list(frame["CLASS"])


def test_a_file_without_the_header_is_refused_readably(tmp_path):
    path = tmp_path / "plain.dat"
    path.write_text("EAST NORTH RL\n1 2 3\n")
    with pytest.raises(ValueError, match="VARIABLES"):
        read_header(str(path))


def test_reblocking_the_dat_and_the_csv_gives_the_same_model_and_conserves_volume(tmp_path):
    frame = sub_celled()
    csv, dat = tmp_path / "model.csv", tmp_path / "model.dat"
    frame.to_csv(csv, index=False)
    write_dat(frame, dat)
    a, sa = reblock(spec(csv))
    b, sb = reblock(spec(dat))

    source_volume = float((frame["_EAST"] * frame["_NORTH"] * frame["_RL"]).sum())
    assert sa["source_volume"] == pytest.approx(source_volume) and sb["source_volume"] == pytest.approx(source_volume)
    assert a["volume"].sum() == pytest.approx(source_volume) and b["volume"].sum() == pytest.approx(source_volume)

    key = ["EAST", "NORTH", "RL"]
    a, b = a.sort_values(key).reset_index(drop=True), b.sort_values(key).reset_index(drop=True)
    assert len(a) == len(b) == 4                                        # two 2 m parents per 4 m bench: 2 x 2 x 1
    assert np.allclose(a[key + ["ZIRCON", "volume"]].to_numpy(), b[key + ["ZIRCON", "volume"]].to_numpy(), atol=1e-3)
    assert list(a["CLASS"]) == list(b["CLASS"])


def test_the_mixed_block_takes_the_mass_weighted_grade_worked_by_hand(tmp_path):
    """Target cell (0,0): the split parent (eight 25 m3 sub-cells) under a whole 200 m3 parent (grade 2.0, 1.8 t/m3).
    grade = sum(g * V * rho) / sum(V * rho), computed here from the sub-cells directly."""
    frame = sub_celled()
    path = tmp_path / "model.csv"
    frame.to_csv(path, index=False)
    out, _ = reblock(spec(path))
    cell = frame[(frame["EAST"] < 10) & (frame["NORTH"] < 10)]
    mass = cell["_EAST"] * cell["_NORTH"] * cell["_RL"] * cell["DENSITY"]
    expected = float((cell["ZIRCON"] * mass).sum() / mass.sum())
    got = out[(out["EAST"] < 10) & (out["NORTH"] < 10)]
    assert len(got) == 1 and float(got["ZIRCON"].iloc[0]) == pytest.approx(expected, rel=1e-9)
    assert float(got["volume"].iloc[0]) == pytest.approx(400.0)           # 8 x 25 + 200
    classes = out.sort_values(["NORTH", "EAST"])["CLASS"].tolist()
    assert "TERTUNJUK" in classes                                       # the numbered labels counted as one class


def test_reblock_supports_geosuite_comment_headers_and_extracts_crs_metadata(tmp_path):
    frame = sub_celled()
    path = tmp_path / "geosuite_subcelled.csv"
    header_comments = (
        "# GeoSuite Resource Model Export v1.2\n"
        "# CRS: EPSG:32748 | Vertical Datum: EGM2008\n"
    )
    path.write_text(header_comments + frame.to_csv(index=False))
    out, summary = reblock(spec(path))
    assert len(out) == 4
    assert summary["output_volume"] == pytest.approx(summary["source_volume"])
    assert summary["crs"] == "EPSG:32748"
    assert summary["vertical_datum"] == "EGM2008"


def test_reblock_sentinel_999_reject_zero_waste_and_drop(tmp_path):
    frame = sub_celled()
    # Mark four of the eight sub-cells in parent (0,0,0) as unestimated (-999)
    frame.loc[:3, "ZIRCON"] = -999.0
    path = tmp_path / "sentinel_subcelled.csv"
    frame.to_csv(path, index=False)

    # Default 'reject' must fail closed instead of averaging -999 * mass
    with pytest.raises(ValueError, match="-999"):
        reblock(spec(path))

    # 'zero_waste' keeps full volume/mass and treats -999 sub-cells as 0-grade rock
    s_zero = spec(path)
    s_zero.unestimated_action = "zero_waste"
    out_zero, sum_zero = reblock(s_zero)
    cell = frame[(frame["EAST"] < 10) & (frame["NORTH"] < 10)].copy()
    cell.loc[cell["ZIRCON"] <= -999, "ZIRCON"] = 0.0
    mass = cell["_EAST"] * cell["_NORTH"] * cell["_RL"] * cell["DENSITY"]
    expected_zero_grade = float((cell["ZIRCON"] * mass).sum() / mass.sum())
    got_zero = out_zero[(out_zero["EAST"] < 10) & (out_zero["NORTH"] < 10)]
    assert float(got_zero["volume"].iloc[0]) == pytest.approx(400.0)
    assert float(got_zero["ZIRCON"].iloc[0]) == pytest.approx(expected_zero_grade, rel=1e-9)
    assert sum_zero["unestimated_zeroed"] == 4

    # 'drop' removes -999 sub-cells (4 x 25 m3 = 100 m3 removed -> 300 m3 left in cell (0,0))
    s_drop = spec(path)
    s_drop.unestimated_action = "drop"
    out_drop, sum_drop = reblock(s_drop)
    kept = frame[(frame["EAST"] < 10) & (frame["NORTH"] < 10) & (frame["ZIRCON"] > -999)]
    kept_mass = kept["_EAST"] * kept["_NORTH"] * kept["_RL"] * kept["DENSITY"]
    expected_drop_grade = float((kept["ZIRCON"] * kept_mass).sum() / kept_mass.sum())
    got_drop = out_drop[(out_drop["EAST"] < 10) & (out_drop["NORTH"] < 10)]
    assert float(got_drop["volume"].iloc[0]) == pytest.approx(300.0)
    assert float(got_drop["ZIRCON"].iloc[0]) == pytest.approx(expected_drop_grade, rel=1e-9)
    assert sum_drop["unestimated_dropped"] == 4


def test_reblock_mixed_basis(tmp_path):
    """WP-52 (INT-02): Per-column volume vs mass weighting conserves products across CSV & .DAT,
    and zero_waste zeroes ALL products on any sentinel (-999) sub-cell (matching direct blockmodel.py import)."""
    from pitopt import cli
    from pitopt.mcp_server import PitOptCommands
    from pitopt.ui.onboard import reblock_file

    # 1. Mixed basis: two 1 m3 cells with rho=[1,3], Sn=[1,3] kg/m3 (volume), Cu=[0,1] % (mass) -> 2x1x1
    frame = pd.DataFrame({
        "EAST": [0.5, 1.5],
        "NORTH": [0.5, 0.5],
        "RL": [0.5, 0.5],
        "_EAST": [1.0, 1.0],
        "_NORTH": [1.0, 1.0],
        "_RL": [1.0, 1.0],
        "Sn": [1.0, 3.0],
        "Cu": [0.0, 1.0],
        "RHO": [1.0, 3.0],
    })
    csv_path = tmp_path / "mixed.csv"
    frame.to_csv(csv_path, index=False)

    # Matching fixed-width .DAT
    dat_fields = [
        ("EAST", "N", 8, 3), ("NORTH", "N", 8, 3), ("RL", "N", 8, 3),
        ("_EAST", "N", 8, 3), ("_NORTH", "N", 8, 3), ("_RL", "N", 8, 3),
        ("Sn", "N", 8, 3), ("Cu", "N", 8, 3), ("RHO", "N", 8, 3),
    ]
    dat_path = tmp_path / "mixed.dat"
    lines = ["", f"{len(dat_fields)}  VARIABLES"]
    for name, kind, width, dec in dat_fields:
        lines.append(f"{name:<10}{kind} {width:>3} {dec:>2}")
    for r in frame.itertuples(index=False):
        lines.append("".join(f"{val:>{w}.{d}f}" for val, (_, _, w, d) in zip(r, dat_fields)))
    dat_path.write_text("\n".join(lines) + "\n")

    for src in (csv_path, dat_path):
        rspec = ReblockSpec(
            source=str(src), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        )
        out, summary = reblock(rspec)
        assert len(out) == 1
        row = out.iloc[0]
        assert row.Sn == pytest.approx(2.0, rel=1e-6)
        assert row.Cu == pytest.approx(0.75, rel=1e-6)
        assert row.RHO == pytest.approx(2.0, rel=1e-6)
        assert row.volume * row.Sn == pytest.approx(4.0, rel=1e-6)
        assert row.volume * row.RHO * row.Cu / 100.0 == pytest.approx(0.03, rel=1e-6)
        assert summary["grade_weighting"] == "mixed"
        assert summary["grade_weighting_by_column"] == {"Sn": "volume", "Cu": "mass"}

    # 2. Multi-product sentinel (-999): reject, drop, zero_waste (zeroes ALL products on sentinel sub-cell)
    sent = frame.copy()
    sent.loc[1, "Sn"] = -999.0
    sent_csv = tmp_path / "sent_mixed.csv"
    sent.to_csv(sent_csv, index=False)

    with pytest.raises(ValueError, match="-999"):
        reblock(ReblockSpec(
            source=str(sent_csv), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
            unestimated_action="reject",
        ))

    out_drop, sum_drop = reblock(ReblockSpec(
        source=str(sent_csv), x="EAST", y="NORTH", z="RL",
        size_x="_EAST", size_y="_NORTH", size_z="_RL",
        grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
        grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        unestimated_action="drop",
    ))
    assert float(out_drop.iloc[0].volume) == pytest.approx(1.0)
    assert float(out_drop.iloc[0].Sn) == pytest.approx(1.0)
    assert float(out_drop.iloc[0].Cu) == pytest.approx(0.0)
    assert sum_drop["unestimated_dropped"] == 1

    out_zero, sum_zero = reblock(ReblockSpec(
        source=str(sent_csv), x="EAST", y="NORTH", z="RL",
        size_x="_EAST", size_y="_NORTH", size_z="_RL",
        grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
        grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        unestimated_action="zero_waste",
    ))
    zero_waste = out_zero.iloc[0]
    assert zero_waste.volume == pytest.approx(2.0)
    assert zero_waste.Sn == pytest.approx(0.5)
    assert zero_waste.Cu == 0.0
    assert sum_zero["unestimated_zeroed"] == 1

    # 2b. zero_waste with non-zero Cu on valid cell + sentinel on second cell zeroes ALL products on sentinel row
    sent_nz = frame.copy()
    sent_nz.loc[0, "Cu"] = 2.0
    sent_nz.loc[1, "Sn"] = -999.0
    sent_nz_csv = tmp_path / "sent_nz.csv"
    sent_nz.to_csv(sent_nz_csv, index=False)
    out_nz, _ = reblock(ReblockSpec(
        source=str(sent_nz_csv), x="EAST", y="NORTH", z="RL",
        size_x="_EAST", size_y="_NORTH", size_z="_RL",
        grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
        grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        unestimated_action="zero_waste",
    ))
    assert float(out_nz.iloc[0].RHO) == pytest.approx(2.0)
    assert float(out_nz.iloc[0].Sn) == pytest.approx(0.5)
    assert float(out_nz.iloc[0].Cu) == pytest.approx(0.5)  # 2.0 * (1*1) / (1*1 + 1*3)

    # 3. Validation errors: structural overlap, unknown column, invalid basis, mass basis without density, non-positive density
    with pytest.raises(ValueError, match="overlap structural"):
        reblock(ReblockSpec(
            source=str(sent_nz_csv), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn", "Cu", "RHO"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
            unestimated_action="zero_waste",
        ))
    with pytest.raises(ValueError, match="Unknown grade column"):
        reblock(ReblockSpec(
            source=str(csv_path), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Cu": "mass_percent"},
        ))
    with pytest.raises(ValueError, match="grade_basis"):
        reblock(ReblockSpec(
            source=str(csv_path), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Sn": "bad_unit"},
        ))
    with pytest.raises(ValueError, match="density"):
        reblock(ReblockSpec(
            source=str(csv_path), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Cu"], density=None, target=(2.0, 1.0, 1.0),
            grade_bases={"Cu": "mass_percent"},
        ))
    bad_rho = frame.copy()
    bad_rho.loc[0, "RHO"] = 0.0
    bad_rho_csv = tmp_path / "bad_rho.csv"
    bad_rho.to_csv(bad_rho_csv, index=False)
    with pytest.raises(ValueError, match="density|positive|RHO"):
        reblock(ReblockSpec(
            source=str(bad_rho_csv), x="EAST", y="NORTH", z="RL",
            size_x="_EAST", size_y="_NORTH", size_z="_RL",
            grades=["Sn", "Cu"], density="RHO", target=(2.0, 1.0, 1.0),
            grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        ))

    # 4. CLI, MCP, and UI onboard wiring
    import json

    cli_out = tmp_path / "cli_out"
    cli_out.mkdir()
    rc = cli.main([
        "reblock", str(csv_path), "--out", str(cli_out), "--name", "m",
        "--size", "2", "1", "1", "--x", "EAST", "--y", "NORTH", "--z", "RL",
        "--size-cols", "_EAST", "_NORTH", "_RL",
        "--grades", "Sn", "Cu", "--density", "RHO",
        "--grade-basis", "Sn=kgm3", "--grade-basis", "Cu=mass_percent",
        "--no-topo",
    ])
    assert rc == 0
    cli_rec = json.loads((cli_out / "m_reblock.json").read_text())
    assert cli_rec["grade_weighting_by_column"] == {"Sn": "volume", "Cu": "mass"}
    cli_blocks = pd.read_csv(cli_out / "m_blocks.csv")
    assert cli_blocks.iloc[0]["Sn"] == pytest.approx(2.0)
    assert cli_blocks.iloc[0]["Cu"] == pytest.approx(0.75)

    mcp_out = tmp_path / "mcp_out"
    mcp_out.mkdir()
    reply = PitOptCommands().reblock_model(
        source=str(sent_csv), target_dx=2.0, target_dy=1.0, target_dz=1.0,
        x="EAST", y="NORTH", z="RL", size_cols=["_EAST", "_NORTH", "_RL"],
        grades=["Sn", "Cu"], density="RHO",
        grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
        unestimated_action="zero_waste",
        out_dir=str(mcp_out), name="m",
    )
    assert "Sn: volume" in reply and "Cu: mass" in reply
    mcp_blocks = pd.read_csv(mcp_out / "m_blocks.csv")
    assert mcp_blocks.iloc[0]["Cu"] == 0.0 and mcp_blocks.iloc[0]["Sn"] == pytest.approx(0.5)

    ui_dir = tmp_path / "ui_dir"
    ui_dir.mkdir()
    (ui_dir / "mixed.csv").write_text(csv_path.read_text())
    res = reblock_file(ui_dir, {
        "file": "mixed.csv", "x": "EAST", "y": "NORTH", "z": "RL",
        "size_x": "_EAST", "size_y": "_NORTH", "size_z": "_RL",
        "grades": ["Sn", "Cu"], "density": "RHO", "target": [2, 1, 1],
        "grade_bases": {"Sn": "kgm3", "Cu": "mass_percent"},
    })
    assert res["grade_weighting"] == "mixed"
    assert res["grade_weighting_by_column"] == {"Sn": "volume", "Cu": "mass"}

    # Falsy non-dict grade_bases rejected cleanly
    with pytest.raises(ValueError, match="grade_bases"):
        reblock_file(ui_dir, {
            "file": "mixed.csv", "x": "EAST", "y": "NORTH", "z": "RL",
            "size_x": "_EAST", "size_y": "_NORTH", "size_z": "_RL",
            "grades": ["Sn"], "density": "RHO", "target": [2, 1, 1],
            "grade_bases": [],
        })

    # Module-level MCP tool forwarding
    from pitopt import mcp_server

    saved_cmds = mcp_server.commands
    mcp_server.commands = PitOptCommands()
    try:
        mod_out = tmp_path / "mcp_mod_out"
        mod_out.mkdir()
        mod_reply = mcp_server.reblock_model(
            source=str(sent_csv), target_dx=2.0, target_dy=1.0, target_dz=1.0,
            x="EAST", y="NORTH", z="RL", size_cols=["_EAST", "_NORTH", "_RL"],
            grades=["Sn", "Cu"], density="RHO",
            grade_bases={"Sn": "kgm3", "Cu": "mass_percent"},
            unestimated_action="zero_waste",
            out_dir=str(mod_out), name="m",
        )
        assert "Sn: volume" in mod_reply and "Cu: mass" in mod_reply
    finally:
        mcp_server.commands = saved_cmds


