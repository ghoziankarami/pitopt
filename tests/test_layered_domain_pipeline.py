"""Pipeline wiring for elevation-stratified design must preserve pre-topography geology."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from pitopt.config import ProjectConfig
from pitopt.pipeline import run

ROOT = Path(__file__).resolve().parent.parent


def test_pipeline_passes_unclipped_domain_model_and_labels_conservative_readiness(tmp_path, monkeypatch):
    import pitopt.pipeline as pipeline

    cfg = ProjectConfig.from_yaml(str(ROOT / "projects/example_tin/project.yaml"))
    source = pd.read_csv(cfg.block_model.path)
    source["ROCK_DOMAIN"] = source["ZC"].map(lambda z: "weak" if z > -15 else "strong")
    block_path = tmp_path / "layered.csv"
    source.to_csv(block_path, index=False)
    cfg.block_model.path = str(block_path)
    cfg.block_model.domain_col = "ROCK_DOMAIN"
    # A known flat surface below the top block centroids exercises the actual preclip path.
    surface_path = tmp_path / "surface.csv"
    surface = source[["XC", "YC"]].drop_duplicates().rename(columns={"XC": "X", "YC": "Y"})
    surface["Z"] = -2.0
    surface.to_csv(surface_path, index=False)
    cfg.surface.path = str(surface_path)
    cfg.surface.format = "csv"
    cfg.slope.domain_angles = {"weak": 30.0, "strong": 45.0}
    cfg.output.directory = str(tmp_path / "out")

    original = pipeline.pit_shell
    seen = []

    def capture(*args, **kwargs):
        seen.append((len(args[0]), kwargs.get("stratified_domains"), len(kwargs["domain_model"])))
        return original(*args, **kwargs)

    monkeypatch.setattr(pipeline, "pit_shell", capture)
    run(cfg, verbose=False, context={"project": "layered", "scenario": "test"})

    assert seen
    assert all(stratified and raw_count == len(source) for _, stratified, raw_count in seen)
    assert any(clipped_count < raw_count for clipped_count, _, raw_count in seen)
    doc = json.loads(next((tmp_path / "out").glob("*_results.json")).read_text())
    assert doc["readiness"]["domain_angles_applied_to_uniform_benches"] is True
    assert doc["readiness"]["domain_angle_design_method"] == "conservative_elevation_envelope"
    assert doc["design"]["reconciliation"]["domain_geometry_method"] == "conservative_elevation_envelope"
    assert "not a local three-dimensional geotechnical model" in doc["design"]["reconciliation"]["domain_geometry_scope"]


def test_design_basis_warning(tmp_path):
    """WP-57 (GEO-08): Shell, raster bench (fraction vs in_design>=0.5), and detailed ramp BLOKIR
    are reported consistently across JSON, MCP, PDF, and warnings without stale 'not rescheduled' claims."""
    from types import SimpleNamespace

    import pypdfium2 as pdfium

    from pitopt.core.design_detail.validate import Finding, Validation
    from pitopt.io.pdf import write_report
    from pitopt.io.results import write_results
    from pitopt.mcp_server import PitOptCommands
    from pitopt.pipeline import _design_reconciliation_pairs, collect_warnings, headline_pairs, parameter_pairs, run_notes

    # (a) Layered domain + design.enabled + schedule.enabled (no design_detail)
    cfg = ProjectConfig.from_yaml(str(ROOT / "projects/example_tin/project.yaml"))
    source = pd.read_csv(cfg.block_model.path)
    source["ROCK_DOMAIN"] = source["ZC"].map(lambda z: "weak" if z > -15 else "strong")
    bm_path = tmp_path / "layered.csv"
    source.to_csv(bm_path, index=False)
    cfg.block_model.path = str(bm_path)
    cfg.block_model.domain_col = "ROCK_DOMAIN"
    cfg.slope.domain_angles = {"weak": 30.0, "strong": 45.0}
    cfg.output.directory = str(tmp_path / "out_a")
    cfg.output.write_excel = False
    cfg.output.write_pdf = True
    cfg.output.write_3d = False
    result = run(cfg, verbose=False, context={"project": "basis", "scenario": "scheduled"})

    assert "schedule_reconciliation" in result.design
    warnings = collect_warnings(cfg, result)
    assert "not rescheduled" not in " ".join(warnings)
    assert "in_design >= 0.5" in " ".join(warnings)
    assert "conservative elevation envelope" in " ".join(warnings)
    assert "does not enforce" not in " ".join(warnings)
    notes = run_notes(cfg, result)
    assert notes["design_economics_reconciled"] is True

    doc = json.loads(next((tmp_path / "out_a").glob("*_results.json")).read_text())
    tags = {w["tag"] for w in doc["warnings"]}
    assert "DESAIN BELUM DIREKONSILIASI" not in tags
    assert "BASIS DESAIN RASTER" in tags
    assert "ENVELOPE DOMAIN KONSERVATIF" in tags
    assert "SUDUT DOMAIN" not in tags
    assert doc["readiness"]["design_economics_reconciled"] is True
    assert doc["readiness"]["operational_design_certified"] is False

    # MCP header check
    cmds = PitOptCommands()
    header = "\n".join(cmds._format_pit_header(cfg, result))
    assert "not rescheduled" not in header
    assert "in_design >= 0.5" in header

    # PDF text check
    pdf_path = next((tmp_path / "out_a").glob("*_report.pdf"))
    pdf = pdfium.PdfDocument(str(pdf_path))
    pdf_text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    pdf.close()
    assert "not rescheduled" not in pdf_text
    assert "in_design >= 0.5" in pdf_text

    # (b) design.enabled + schedule.enabled=False -> unscheduled warning MUST remain
    cfg_unsched = ProjectConfig.from_yaml(str(ROOT / "projects/example_tin/project.yaml"))
    cfg_unsched.schedule.enabled = False
    cfg_unsched.sensitivity.enabled = False
    cfg_unsched.output.directory = str(tmp_path / "out_b")
    cfg_unsched.output.write_excel = False
    cfg_unsched.output.write_pdf = False
    cfg_unsched.output.write_3d = False
    res_unsched = run(cfg_unsched, verbose=False, context={"project": "basis", "scenario": "unsched"})
    assert "schedule_reconciliation" not in res_unsched.design
    assert "not rescheduled" in " ".join(collect_warnings(cfg_unsched, res_unsched))
    doc_b = json.loads(next((tmp_path / "out_b").glob("*_results.json")).read_text())
    assert "DESAIN BELUM DIREKONSILIASI" in {w["tag"] for w in doc_b["warnings"]}
    assert doc_b["readiness"]["design_economics_reconciled"] is False

    # (c) design.enabled=False -> no design-basis warning and readiness is None
    cfg_off = ProjectConfig.from_yaml(str(ROOT / "projects/example_tin/project.yaml"))
    cfg_off.design.enabled = False
    cfg_off.output.directory = str(tmp_path / "out_c")
    cfg_off.output.write_excel = False
    cfg_off.output.write_pdf = False
    cfg_off.output.write_3d = False
    res_off = run(cfg_off, verbose=False, context={"project": "basis", "scenario": "off"})
    assert res_off.design is None
    doc_c = json.loads(next((tmp_path / "out_c").glob("*_results.json")).read_text())
    assert doc_c["readiness"]["design_economics_reconciled"] is None
    assert not ({"DESAIN BELUM DIREKONSILIASI", "BASIS DESAIN RASTER"} & {w["tag"] for w in doc_c["warnings"]})

    # (d) design_detail with BLOKIR -> explicit blocking warning in JSON, MCP, PDF, operational_design_certified=False
    orig_detail = result.design_detail
    try:
        result.design_detail = SimpleNamespace(
            validation=Validation(findings=[Finding("ramp", "all", "BLOKIR", "ramp discontinuous", 0.0, 1.0)]),
            stack=SimpleNamespace(benches=[]),
        )
        block_warnings = collect_warnings(cfg, result)
        assert any("BLOCKED" in w and "ramp" in w for w in block_warnings)
        block_header = "\n".join(cmds._format_pit_header(cfg, result))
        assert "BLOKIR" in block_header or "BLOCKED" in block_header
        assert "ramp" in block_header
        block_pdf = tmp_path / "blocked.pdf"
        write_report(
            str(block_pdf), cfg.name,
            headline=headline_pairs(cfg, result),
            parameters=parameter_pairs(cfg),
            pit_by_pit=result.report,
            schedule=result.schedule,
            sensitivity=None,
            warnings=block_warnings,
            assumptions=[],
            design_reconciliation=_design_reconciliation_pairs(cfg, result),
        )
        pdf2 = pdfium.PdfDocument(str(block_pdf))
        pdf2_text = "\n".join(pdf2[i].get_textpage().get_text_range() for i in range(len(pdf2)))
        pdf2.close()
        assert "BLOCKED" in pdf2_text and "ramp" in pdf2_text
    finally:
        result.design_detail = orig_detail
    assert doc["readiness"]["operational_design_certified"] is False
    assert write_results is not None
