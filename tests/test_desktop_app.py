# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Desktop app entry (scripts/pitopt_app.py) and the default project the UI opens on."""
import importlib.util
import json
import shutil
import socket
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from pitopt.ui.server import App, UIServer, make_handler

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pitopt_app", ROOT / "scripts/pitopt_app.py")
pitopt_app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pitopt_app)


def _bundle(tmp_path: Path, seed_id: str, content: str) -> Path:
    bundle = tmp_path / f"bundle-{seed_id}-{len(list(tmp_path.iterdir()))}"
    (bundle / "projects/openpit_gold").mkdir(parents=True)
    (bundle / "projects/openpit_gold/project.yaml").write_text(content)
    (bundle / "seed_id.txt").write_text(seed_id + "\n")
    return bundle


def test_first_run_seeds_and_same_seed_keeps_user_edits(tmp_path):
    root = tmp_path / "PitOpt"
    pitopt_app.seed_projects(_bundle(tmp_path, "a1", "v1"), root)
    target = root / "projects/openpit_gold"
    assert (target / "project.yaml").read_text() == "v1"
    assert (target / ".pitopt-seed").read_text().strip() == "a1"
    (target / "my_scenario.yaml").write_text("mine")
    assert pitopt_app.seed_projects(_bundle(tmp_path, "a1", "v1-again"), root) == []
    assert (target / "my_scenario.yaml").read_text() == "mine"
    assert (target / "project.yaml").read_text() == "v1"


def test_new_seed_refreshes_and_backs_up_never_deletes(tmp_path):
    root = tmp_path / "PitOpt"
    pitopt_app.seed_projects(_bundle(tmp_path, "a1", "v1"), root)
    (root / "projects/openpit_gold/my_scenario.yaml").write_text("mine")
    notes = pitopt_app.seed_projects(_bundle(tmp_path, "b2", "v2"), root)
    assert (root / "projects/openpit_gold/project.yaml").read_text() == "v2"
    backup = root / "backups/openpit_gold-a1"
    assert (backup / "my_scenario.yaml").read_text() == "mine" and notes
    pitopt_app.seed_projects(_bundle(tmp_path, "c3", "v3"), root)   # a second upgrade keeps both backups
    assert (root / "backups/openpit_gold-b2/project.yaml").read_text() == "v2"
    assert backup.is_dir()
    assert sorted(p.name for p in (root / "projects").iterdir()) == ["openpit_gold"]   # backups are not projects


def test_unmarked_existing_copy_is_backed_up_not_overwritten(tmp_path):
    root = tmp_path / "PitOpt"
    (root / "projects/openpit_gold").mkdir(parents=True)
    (root / "projects/openpit_gold/project.yaml").write_text("old app, no marker")
    pitopt_app.seed_projects(_bundle(tmp_path, "a1", "v1"), root)
    assert (root / "backups/openpit_gold-unknown/project.yaml").read_text() == "old app, no marker"


def test_running_pitopt_is_recognised_and_a_bare_socket_is_not(tmp_path):
    (tmp_path / "projects").mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert pitopt_app.pitopt_running(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert not pitopt_app.pitopt_running(s.getsockname()[1])


def test_busy_port_is_detected_and_a_free_one_found():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        assert not pitopt_app.port_free(busy)
    free = pitopt_app.free_port()
    assert pitopt_app.port_free(free)


def _meta(tmp_path, monkeypatch, demo, env, dirs):
    for d in dirs:
        (tmp_path / "projects" / d).mkdir(parents=True, exist_ok=True)
    if env:
        monkeypatch.setenv("PITOPT_DEFAULT_PROJECT", env)
    else:
        monkeypatch.delenv("PITOPT_DEFAULT_PROJECT", raising=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(tmp_path, demo_mode=demo)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return json.load(urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/meta"))["default_project"]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("demo,env,dirs,expected", [
    (True, None, ["openpit_gold", "porphyry_synthetic"], "openpit_gold"),
    (True, None, ["porphyry_synthetic", "example_tin"], "porphyry_synthetic"),   # gold absent -> porphyry
    (True, None, ["example_tin"], None),
    (True, "porphyry_synthetic", ["openpit_gold", "porphyry_synthetic"], "porphyry_synthetic"),
    (False, None, ["openpit_gold"], None),                                       # local UI: no forced default
    (False, "openpit_gold", ["openpit_gold"], "openpit_gold"),                   # desktop app sets it
])
def test_default_project(tmp_path, monkeypatch, demo, env, dirs, expected):
    assert _meta(tmp_path, monkeypatch, demo, env, dirs) == expected


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--disable-gpu"])
        except Exception as exc:  # noqa: BLE001 — no browser installed here
            pytest.skip(f"chromium unavailable: {exc}")
        yield browser
        browser.close()


@pytest.mark.browser
@pytest.mark.parametrize("saved,expected", [(None, "b_tin"), ("a_tin/project", "a_tin"), ("gone/project", "b_tin")])
def test_local_ui_keeps_saved_selection_and_uses_default_only_on_first_run(tmp_path, monkeypatch, chromium, saved, expected):
    for name in ("a_tin", "b_tin"):
        shutil.copytree(ROOT / "projects/example_tin", tmp_path / "projects" / name, ignore=shutil.ignore_patterns("outputs"))
    monkeypatch.setenv("PITOPT_DEFAULT_PROJECT", "b_tin")
    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path)))  # 128 backlog: the page loads ~45 modules at once
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = chromium.new_page()
    try:
        if saved:
            page.add_init_script(f"localStorage.setItem('pitopt-scenario-v2', {json.dumps(saved)})")
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
        page.wait_for_function("document.querySelector('#proyek') && document.querySelector('#proyek').value")
        assert page.locator("#proyek").input_value() == expected
    finally:
        page.close()
        server.shutdown()
        server.server_close()


@pytest.mark.browser
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_header_does_not_overflow_with_long_dataset_and_scenario_names(tmp_path, monkeypatch, chromium, width):
    import yaml
    dest = tmp_path / "projects" / "example_tin"          # a finished run makes the header show its run-info block
    shutil.copytree(ROOT / "projects/example_tin", dest, ignore=shutil.ignore_patterns("outputs"))
    runs = ROOT / ".pytest_runs/example_tin"
    if not runs.is_dir():
        pytest.skip("no generated example run")
    raw = yaml.safe_load((dest / "project.yaml").read_text())
    raw["project"]["title"] = "Open-Pit Gold \u2014 Gunung Kencana (Au-Ag)"      # the long real names of openpit_gold
    raw["output"] = {"directory": "outputs"}
    (dest / "project.yaml").write_text(yaml.safe_dump(raw))
    shutil.copytree(runs, dest / "outputs")
    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path, demo_mode=True)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = chromium.new_page(viewport={"width": width, "height": 900})
    try:
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/demo")
        page.wait_for_selector("header.top", timeout=30000)
        page.wait_for_timeout(1500)
        sw, cw = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert sw <= cw + 1, f"{width}px: page {sw}px wide in a {cw}px viewport"
    finally:
        page.close()
        server.shutdown()
        server.server_close()
