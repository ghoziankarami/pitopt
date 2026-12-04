from conftest import _is_run_result


def test_run_discovery_accepts_current_schema_without_ui_job_id():
    assert _is_run_result({
        "meta": {"schema_version": 1, "name": "example_tin", "run_at": "2026-11-25"},
        "kpis": {}, "pit_by_pit": [], "input_contract": {},
    })


def test_run_discovery_rejects_unrelated_or_incomplete_json():
    assert not _is_run_result({"meta": {"name": "unrelated"}, "kpis": {}, "pit_by_pit": []})
    assert not _is_run_result({"meta": {"schema_version": 1, "name": "incomplete"}, "kpis": {}})
