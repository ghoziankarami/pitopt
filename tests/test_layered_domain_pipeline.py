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
