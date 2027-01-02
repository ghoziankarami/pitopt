# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Cancelling a run and the promise behind it (PRD F-RUN-4): stop without
damaging the previous result.

A cancelled or failed run must leave the results folder exactly as it was,
and a finished one must replace it whole. The failure this guards against is
a folder that disagrees with itself: the block table of a new run beside the
results document of the old one, which is what a run stopped between two
writes leaves behind.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest
import yaml

from pitopt.core.cancel import Cancelled, CancelToken
from pitopt.ui.server import App
from pitopt.ui.staging import promote, staging_dir

ROOT = Path(__file__).resolve().parents[1]


def test_a_token_raises_only_once_cancelled():
    token = CancelToken()
    token.check()
    token.cancel()
    assert token.cancelled
    with pytest.raises(Cancelled):
        token.check()


def test_promotion_replaces_the_old_run_whole_and_puts_the_results_document_last(tmp_path):
    final, stage = tmp_path / "out", tmp_path / "stage"
    final.mkdir()
    stage.mkdir()
    (final / "pit_results.json").write_text("OLD")
    (final / "pit_blocks.csv").write_text("OLD")
    (final / "pit_only_in_old_run.dxf").write_text("OLD")
    (final / "someone_elses_file.txt").write_text("KEEP")
    (stage / "pit_blocks.csv").write_text("NEW")
    (stage / "pit_results.json").write_text(json.dumps({"params": {"output": {"directory": str(stage)}}}))

    promote(stage, final, "pit", "outputs/real")

    assert (final / "pit_blocks.csv").read_text() == "NEW"
    assert json.loads((final / "pit_results.json").read_text())["params"]["output"]["directory"] == "outputs/real"
    assert not (final / "pit_only_in_old_run.dxf").exists()          # a file of the old run the new one did not write
    assert (final / "someone_elses_file.txt").read_text() == "KEEP"   # anything not named after the run is not ours
    assert not stage.exists()


def test_staging_directories_sit_beside_the_result_and_are_hidden(tmp_path):
    stage = staging_dir(tmp_path / "outputs" / "base", "abc123")
    assert stage.parent == tmp_path / "outputs" and stage.name.startswith(".base.staging-")


@pytest.fixture()
def sandbox(tmp_path):
    """The bundled example in a temporary project root, with the slow outputs off, and a previous result."""
    project = tmp_path / "projects" / "example_tin"
    shutil.copytree(ROOT / "projects/example_tin", project, ignore=shutil.ignore_patterns("outputs"))
    raw = yaml.safe_load((project / "project.yaml").read_text())
    raw["output"] = {"directory": "outputs", "write_excel": False, "write_pdf": False, "write_3d": False,
                     "write_plot": False, "write_dxf": False}
    (project / "project.yaml").write_text(yaml.safe_dump(raw))
    out = project / "outputs"
    out.mkdir()
    name = raw["project"]["name"]
    (out / f"{name}_results.json").write_text("PREVIOUS RESULT")
    (out / f"{name}_blocks.csv").write_text("PREVIOUS BLOCKS")
    return App(tmp_path), out, name


def _wait(job, timeout=180):
    end = time.time() + timeout
    while job.finished is None and time.time() < end:          # finished is set last, after the log is written
        time.sleep(0.05)
    return job.status


def test_a_cancelled_run_leaves_the_previous_result_untouched(sandbox):
    app, out, name = sandbox
    job = app.start_run("example_tin", "project", {}, None)
    job.cancel.cancel()
    assert _wait(job) == "cancelled"
    assert (out / f"{name}_results.json").read_text() == "PREVIOUS RESULT"
    assert (out / f"{name}_blocks.csv").read_text() == "PREVIOUS BLOCKS"
    assert not [p for p in out.iterdir() if p.name.startswith(".")]     # no staging left behind
    assert "dibatalkan" in (out / f"{name}_run_cancelled.log").read_text()
    assert app.cancel_job(job.id).status == "cancelled"                 # cancelling again is harmless


def test_a_finished_run_replaces_the_result_whole_and_records_the_real_folder(sandbox):
    app, out, name = sandbox
    job = app.start_run("example_tin", "project", {}, None)
    assert _wait(job) == "done", job.error
    doc = json.loads((out / f"{name}_results.json").read_text())
    assert doc["meta"]["blocks"] > 0 and (out / f"{name}_blocks.csv").read_text().startswith("x,y,z")
    assert ".staging-" not in json.dumps(doc["params"]["output"])
    assert not [p for p in out.iterdir() if p.name.startswith(".")]


def test_a_failed_run_also_leaves_the_previous_result_untouched(sandbox):
    app, out, name = sandbox
    yml = out.parent / "project.yaml"
    raw = yaml.safe_load(yml.read_text())
    raw["block_model"]["path"] = "does_not_exist.csv"
    yml.write_text(yaml.safe_dump(raw))
    job = app.start_run("example_tin", "project", {}, None)
    assert _wait(job) == "error"
    assert (out / f"{name}_results.json").read_text() == "PREVIOUS RESULT"
    assert job.error and (out / f"{name}_run_error.log").exists()


def test_publish_rollback(tmp_path, monkeypatch):
    import os

    from pitopt import mcp_server
    from pitopt.io import pdf as pdf_mod

    def _setup_dirs(label: str):
        final, stage = tmp_path / label / "out", tmp_path / label / "stage"
        final.mkdir(parents=True)
        stage.mkdir(parents=True)
        (final / "pit_blocks.csv").write_text("OLD_CSV", encoding="utf-8")
        (final / "pit_pushback_plan.png").write_bytes(b"\x89PNG-OLD")
        (final / "pit_results.json").write_text(json.dumps({"gen": "OLD"}), encoding="utf-8")
        (final / "pit_report.pdf").write_bytes(b"%PDF-OLD")
        (final / "pit_stale_extra.dxf").write_bytes(b"DXF-OLD")
        (final / "notes.txt").write_text("USER_KEEP", encoding="utf-8")

        (stage / "pit_blocks.csv").write_text("NEW_CSV", encoding="utf-8")
        (stage / "pit_pushback_plan.png").write_bytes(b"\x89PNG-NEW")
        (stage / "pit_new_only.dxf").write_bytes(b"DXF-NEW")
        (stage / "pit_results.json").write_text(
            json.dumps({"gen": "NEW", "params": {"output": {"directory": str(final)}}}),
            encoding="utf-8",
        )
        before = {p.name: p.read_bytes() for p in final.iterdir()}
        return final, stage, before

    # 1a. One-shot OSError on 2nd os.replace
    final, stage, before = _setup_dirs("fail_second")
    real_replace = os.replace
    calls = 0

    def _fail_second(src, dst):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected failure on 2nd replace")
        return real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", _fail_second)
        with pytest.raises(OSError, match="2nd replace"):
            promote(stage, final, "pit", str(final))
    assert {p.name: p.read_bytes() for p in final.iterdir()} == before
    assert not [p for p in final.parent.iterdir() if ".backup-" in p.name]

    # 1b. One-shot OSError on final JSON os.replace
    final, stage, before = _setup_dirs("fail_json")

    def _fail_json(src, dst):
        if Path(dst).name == "pit_results.json" and Path(src).parent == stage:
            raise OSError("injected failure on json replace")
        return real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", _fail_json)
        with pytest.raises(OSError, match="json replace"):
            promote(stage, final, "pit", str(final))
    assert {p.name: p.read_bytes() for p in final.iterdir()} == before
    assert not [p for p in final.parent.iterdir() if ".backup-" in p.name]

    # 1c. One-shot OSError during 2nd stale file cleanup (exercises both created_new cleanup and deleted-stale restore)
    final, stage, before = _setup_dirs("fail_unlink")
    real_unlink = Path.unlink
    stale_unlinks = 0

    def _fail_stale_unlink(self, *args, **kwargs):
        nonlocal stale_unlinks
        if self.name in ("pit_report.pdf", "pit_stale_extra.dxf") and self.parent == final:
            stale_unlinks += 1
            if stale_unlinks == 2:
                raise OSError("injected failure on stale unlink")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", _fail_stale_unlink)
        with pytest.raises(OSError, match="stale unlink"):
            promote(stage, final, "pit", str(final))
    assert {p.name: p.read_bytes() for p in final.iterdir()} == before
    assert not [p for p in final.parent.iterdir() if ".backup-" in p.name]

    # 1d. Rollback-failure protection: backup dir MUST survive if restoring backup raises OSError
    final, stage, _ = _setup_dirs("fail_rollback")
    injected_forward = False

    def _fail_forward_and_restore(src, dst):
        nonlocal injected_forward
        if not injected_forward and Path(dst).name == "pit_results.json" and Path(src).parent == stage:
            injected_forward = True
            raise OSError("injected forward failure")
        if injected_forward and ".backup-" in str(src):
            raise OSError("injected rollback failure")
        return real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", _fail_forward_and_restore)
        with pytest.raises(OSError, match="forward failure"):
            promote(stage, final, "pit", str(final))
    backups = [p for p in final.parent.iterdir() if ".backup-" in p.name]
    assert len(backups) == 1, "backup directory must be preserved when rollback fails"

    # 2. PitOptCommands.run_pit_optimization atomic staging & rollback
    proj = tmp_path / "mcp_proj"
    shutil.copytree(ROOT / "projects/example_tin", proj, ignore=shutil.ignore_patterns("outputs"))
    yml = proj / "project.yaml"
    cfg_raw = yaml.safe_load(yml.read_text(encoding="utf-8"))
    final_dir = proj / "outputs"
    cfg_raw["output"] = {
        "directory": str(final_dir),
        "write_excel": True,
        "write_pdf": True,
        "write_3d": False,
        "write_plot": False,
        "write_dxf": False,
        "write_results": True,
    }
    cfg_raw["shells"]["revenue_factors"] = [0.8, 1.0]
    yml.write_text(yaml.safe_dump(cfg_raw), encoding="utf-8")

    commands = mcp_server.PitOptCommands()
    commands.load_project(str(yml))
    commands.run_pit_optimization()
    previous = commands.session.result
    cfg = commands.session.config
    original_directory = cfg.output.directory
    assert previous is not None
    assert (final_dir / f"{cfg.name}_report.pdf").exists()
    before_mcp = {p.name: p.read_bytes() for p in final_dir.iterdir()}

    # 2a. Exporter fails after CSV is written -> previous files & session state stay intact
    def _boom(*args, **kwargs):
        raise RuntimeError("injected pdf failure after csv")

    with monkeypatch.context() as mp:
        mp.setattr(pdf_mod, "write_report", _boom)
        with pytest.raises(RuntimeError, match="injected pdf failure"):
            commands.run_pit_optimization()
    assert {p.name: p.read_bytes() for p in final_dir.iterdir()} == before_mcp
    assert commands.session.result is previous
    assert cfg.output.directory == original_directory
    assert not [p for p in final_dir.parent.iterdir() if ".staging-" in p.name]

    # 2b. Subsequent run with PDF off removes stale PDF and returns fresh PNGs from final_dir
    cfg.output.write_pdf = False
    commands.run_pit_optimization()
    assert not (final_dir / f"{cfg.name}_report.pdf").exists()
    res_doc = json.loads((final_dir / f"{cfg.name}_results.json").read_text(encoding="utf-8"))
    assert all(not entry["name"].endswith("_report.pdf") for entry in res_doc["outputs"])
    images = commands.get_pit_images()
    assert len(images) == 2 and all(isinstance(p, Path) and p.parent == final_dir and p.exists() for p in images)
    assert not [p for p in final_dir.parent.iterdir() if ".staging-" in p.name]


def test_app_blocks_cache_invalidates_after_promote_and_lock_serializes(sandbox):
    import os
    import threading

    app, out, name = sandbox
    # Run once cleanly so real results + blocks CSV exist
    job1 = app.start_run("example_tin", "project", {}, None)
    assert _wait(job1) == "done", job1.error
    csv_path = out / f"{name}_blocks.csv"
    orig_st = csv_path.stat()
    df1 = app.block_table("example_tin", "project")
    assert len(df1) > 0

    # Replace via a second run and force identical mtime_ns to simulate coarse FS tick
    real_promote = promote

    def _same_mtime_promote(staging, final, nm, directory):
        real_promote(staging, final, nm, directory)
        os.utime(final / f"{nm}_blocks.csv", ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

    import pitopt.ui.server as srv_mod

    orig_fn = srv_mod.promote
    srv_mod.promote = _same_mtime_promote
    try:
        job2 = app.start_run("example_tin", "project", {}, None)
        assert _wait(job2) == "done", job2.error
    finally:
        srv_mod.promote = orig_fn

    with app.lock:
        assert app._blocks == {}, "App._blocks cache must be cleared after promote()"

    # Readers block while _promote_lock is held
    entered = threading.Event()
    finished = threading.Event()

    def _reader():
        entered.set()
        app.read_results("example_tin", "project")
        finished.set()

    with app._promote_lock:
        t = threading.Thread(target=_reader)
        t.start()
        assert entered.wait(timeout=2)
        time.sleep(0.05)
        assert not finished.is_set(), "reader must wait for _promote_lock"
    t.join(timeout=2)
    assert finished.is_set()
