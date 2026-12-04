import json

import pandas as pd


def test_pipeline_passes_coordinate_metadata_to_exports(tmp_path):
    from pitopt.config import ProjectConfig
    from pitopt.io.dxf import read_surface_metadata
    from pitopt.pipeline import run

    cfg = ProjectConfig.from_yaml("projects/example_tin/project.yaml")
    cfg.name = "metadata_contract_fixture"
    cfg.block_model.crs = "TEST:LOCAL_GRID"
    cfg.block_model.vertical_datum = "TEST:LOCAL_RL"
    cfg.output.directory = str(tmp_path)
    cfg.output.write_plot = False
    cfg.output.write_design_detail = False
    cfg.output.verify = False
    run(cfg, verbose=False)

    results = json.loads((tmp_path / "metadata_contract_fixture_results.json").read_text())
    assert results["input_contract"]["crs"] == "TEST:LOCAL_GRID"
    assert results["input_contract"]["vertical_datum"] == "TEST:LOCAL_RL"

    dxf = tmp_path / "metadata_contract_fixture_pit_face_position.dxf"
    assert read_surface_metadata(str(dxf))["CRS"] == "TEST:LOCAL_GRID"
    assert read_surface_metadata(str(dxf))["VERTICAL_DATUM"] == "TEST:LOCAL_RL"

    workbook = tmp_path / "metadata_contract_fixture_report.xlsx"
    parameters = pd.read_excel(workbook, sheet_name="Parameters").set_index("Parameter")
    inputs = pd.read_excel(workbook, sheet_name="Input").set_index("Item")
    assert parameters.loc["crs", "Value"] == "TEST:LOCAL_GRID"
    assert parameters.loc["vertical_datum", "Value"] == "TEST:LOCAL_RL"
    assert inputs.loc["Coordinate Reference System (CRS)", "Value"] == "TEST:LOCAL_GRID"
    assert inputs.loc["Vertical datum", "Value"] == "TEST:LOCAL_RL"

    from pypdfium2 import PdfDocument

    pdf = PdfDocument(str(tmp_path / "metadata_contract_fixture_report.pdf"))
    pdf_text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    assert "TEST:LOCAL_GRID" in pdf_text and "TEST:LOCAL_RL" in pdf_text

    html = (tmp_path / "metadata_contract_fixture_3d_viewer.html").read_text()
    assert 'name="crs" content="TEST:LOCAL_GRID"' in html
    assert 'name="vertical-datum" content="TEST:LOCAL_RL"' in html
    assert "CRS: TEST:LOCAL_GRID" in html and "Vertical datum: TEST:LOCAL_RL" in html
