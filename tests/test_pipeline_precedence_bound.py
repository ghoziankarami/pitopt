import pandas as pd
import pytest

from pitopt import pipeline
from pitopt.config import ProjectConfig
from pitopt.core import limits
from pitopt.core.limits import ModelTooLarge
from pitopt.core.precedence import add_grid_indices, precedence_arc_upper_bound
from pitopt.io.blockmodel import load_block_model


def test_memory_guard_uses_safe_full_bound_for_sparse_domain_grid(tmp_path, monkeypatch):
    cfg = ProjectConfig.from_yaml("projects/example_tin/project.yaml")
    model = tmp_path / "sparse.csv"
    pd.DataFrame([
        {"XC": 5.0, "YC": 5.0, "ZC": 0.0, "SN_PCT": 0.5, "DOMAIN": "OXIDE"},
        {"XC": 5.0, "YC": 5.0, "ZC": -10.0, "SN_PCT": 0.5, "DOMAIN": "FRESH"},
        {"XC": 25.0, "YC": 5.0, "ZC": -10.0, "SN_PCT": 0.2, "DOMAIN": "FRESH"},
    ]).to_csv(model, index=False)
    cfg.block_model.path = str(model)
    cfg.block_model.domain_col = "DOMAIN"
    cfg.surface.path = None
    cfg.slope.overall_angle_deg = 48.0
    cfg.slope.domain_angles = {"OXIDE": 35.0}
    cfg.slope.max_bench_levels = 3

    loaded = add_grid_indices(load_block_model(cfg.block_model, cfg.economics))
    expected = precedence_arc_upper_bound(
        loaded, cfg.slope.overall_angle_deg, cfg.slope.max_bench_levels,
        reduce_template=True, domain_angles=cfg.slope.domain_angles,
    )
    assert expected > 0
    with pytest.raises(ModelTooLarge, match="precedence arcs"):
        limits.check_solver_memory(len(loaded), expected, available=1)

    captured = {}
    def refuse_before_graph(n_blocks, arcs_upper_bound, **kwargs):
        captured["arcs"] = arcs_upper_bound
        return limits.check_solver_memory(n_blocks, arcs_upper_bound, available=1, method=kwargs["method"])

    monkeypatch.setattr(pipeline, "check_solver_memory", refuse_before_graph)
    monkeypatch.setattr(pipeline, "build_precedence", lambda *a, **k: pytest.fail("graph allocated before memory guard"))
    with pytest.raises(ModelTooLarge, match="precedence arcs"):
        pipeline.run(cfg, verbose=False)
    assert captured["arcs"] == expected
