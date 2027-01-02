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


def test_geosuite_desktop_open(tmp_path, monkeypatch):
    """WP-45 (GS-04): Desktop protocol v1 handles --geosuite-import on cold start, active app, replay, expiry, and invalid files."""
    import http.client
    import os
    import time

    from tests.test_geosuite_handoff import _with_metadata_v1, geosuite_csv

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    import sys

    saved_stdout, saved_stderr = sys.stdout, sys.stderr

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    original_csv, _ = geosuite_csv(src_dir)
    _with_metadata_v1(original_csv)
    original = original_csv.read_bytes()

    root = fake_home / "PitOpt"
    projects = root / "projects"
    projects.mkdir(parents=True)
    projects_before = sorted(projects.glob("*/project.yaml"))
    opened_reviews = 0
    solver_calls = 0

    def _spy_run(*args, **kwargs):
        nonlocal solver_calls
        solver_calls += 1
        raise AssertionError("solver must never be invoked during desktop handoff")

    import pitopt.pipeline as pitopt_pipeline

    monkeypatch.setattr(App, "start_run", _spy_run)
    monkeypatch.setattr(pitopt_pipeline, "run", _spy_run)

    def _post_json(port: int, path: str, body: dict):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers={"X-PitOpt": "1", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    # 1. Cold start: stages handoff BEFORE launching UI, writes capability.json, claims once
    launched: dict = {}
    monkeypatch.setattr(pitopt_app, "seed_projects", lambda bundle, r: [])
    monkeypatch.setattr(pitopt_app, "pitopt_running", lambda port: False)
    monkeypatch.setattr(pitopt_app, "_open_native_url", lambda url: 0)
    monkeypatch.setattr(pitopt_app, "free_port", lambda: 18765)
    import pitopt.cli as pitopt_cli

    monkeypatch.setattr(pitopt_cli, "main", lambda argv: launched.setdefault("argv", list(argv)) and 0)
    monkeypatch.setenv("PITOPT_PORT", "18765")
    app = App(root, demo_mode=False)
    srv = UIServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert pitopt_app.run(["--geosuite-import", str(original_csv), "--no-browser"]) == 0
        assert (root / ".handoff" / "v1" / "capability.json").is_file()
        cap = json.loads((root / ".handoff" / "v1" / "capability.json").read_text(encoding="utf-8"))
        assert cap["protocol"] == 1
        assert "--geosuite-import" not in str(launched["argv"])

        st, claimed = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {})
        assert st == 200 and claimed["claimed"] is True and claimed["is_geosuite_audit"] is True
        opened_reviews += int(claimed["claimed"] is True)
        token = claimed["token"]
        hdir = root / ".handoff" / "v1"
        assert not (hdir / f"{token}.json").exists(), "single-use token JSON must be deleted on claim"
        # Replay / double-click must NOT open a second review
        st2, replay = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": token})
        assert st2 == 200
        opened_reviews += int(replay.get("claimed") is True)
        assert replay["claimed"] is False
        st3, empty = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {})
        assert st3 == 200 and empty["claimed"] is False
        # Cancel cleans only managed staging copy
        st_c, _ = _post_json(srv.server_address[1], "/api/geosuite/cancel", {"upload_id": claimed["upload_id"]})
        assert st_c == 200

        # Concurrent two-thread claim on the exact same token -> exactly one wins
        from pitopt.ui import onboard as ui_onboard

        race_meta = ui_onboard.stage_geosuite_handoff(root, original_csv, max_bytes=10 * 1024 * 1024)
        race_tok = race_meta["token"]
        barrier = threading.Barrier(2)
        race_results: list[dict] = []
        race_lock = threading.Lock()

        def _claim_race():
            barrier.wait()
            _st, _res = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": race_tok})
            with race_lock:
                race_results.append(_res)

        t1 = threading.Thread(target=_claim_race)
        t2 = threading.Thread(target=_claim_race)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        winners = [r for r in race_results if r.get("claimed") is True]
        assert len(winners) == 1, f"expected exactly 1 winner, got {race_results}"
        _post_json(srv.server_address[1], "/api/geosuite/cancel", {"upload_id": winners[0]["upload_id"]})

        # 2. Already running: handles arg BEFORE already-running branch, never spawns second server or puts path in URL
        opened_urls: list[str] = []
        monkeypatch.setattr(pitopt_app, "pitopt_running", lambda port: port == srv.server_address[1])
        monkeypatch.setattr(pitopt_app, "_open_native_url", lambda url: opened_urls.append(url) or 0)
        monkeypatch.setenv("PITOPT_PORT", str(srv.server_address[1]))
        assert pitopt_app.run(["--geosuite-import", str(original_csv)]) == 0
        assert opened_urls and str(original_csv) not in opened_urls[0] and "bm audit" not in opened_urls[0]
        st_a, claimed_active = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {})
        assert st_a == 200 and claimed_active["claimed"] is True
        _post_json(srv.server_address[1], "/api/geosuite/cancel", {"upload_id": claimed_active["upload_id"]})

        # 3. Port busy by non-PitOpt socket: finds free port without crashing
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            busy_port = busy.getsockname()[1]
            monkeypatch.setattr(pitopt_app, "pitopt_running", lambda port: False)
            monkeypatch.setenv("PITOPT_PORT", str(busy_port))
            launched.clear()
            assert pitopt_app.run(["--no-browser"]) == 0
            assert int(launched["argv"][launched["argv"].index("--port") + 1]) != busy_port

        # 4. Invalid inputs: symlink, missing, non-CSV, 0-byte, directory, traversal token, oversize
        link_csv = tmp_path / "link.csv"
        os.symlink(original_csv, link_csv)
        non_csv = tmp_path / "notes.txt"
        non_csv.write_text("hello", encoding="utf-8")
        empty_csv = tmp_path / "empty.csv"
        empty_csv.write_bytes(b"")
        for bad in (link_csv, tmp_path / "missing.csv", non_csv, empty_csv, src_dir):
            assert pitopt_app.run(["--geosuite-import", str(bad), "--no-browser"]) != 0
        # Duplicate --geosuite-import rejected
        assert pitopt_app.run(["--geosuite-import", str(original_csv), "--geosuite-import", str(original_csv), "--no-browser"]) != 0
        # Oversize CSV rejected via MAX_UPLOAD
        import pitopt.ui.server as ui_server

        with monkeypatch.context() as mp:
            mp.setattr(ui_server, "MAX_UPLOAD", 16)
            assert pitopt_app.run(["--geosuite-import", str(original_csv), "--no-browser"]) != 0
        st_bad_tok, _ = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": "../evil"})
        assert st_bad_tok == 400

        # Non-audit CSV rejected on claim and paired transfer CSV cleaned up
        generic_csv = tmp_path / "generic.csv"
        generic_csv.write_text("X,Y,Z,AU\n0,0,0,1.0\n", encoding="utf-8")
        gmeta = ui_onboard.stage_geosuite_handoff(root, generic_csv, max_bytes=10 * 1024 * 1024)
        st_gen, _ = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": gmeta["token"]})
        assert st_gen == 400
        assert not (hdir / gmeta["file"]).exists() and not (hdir / f"{gmeta['token']}.json").exists()

        # 5. Expired token (> 30 min) and stale orphan CSV/.claiming are cleaned up
        exp_tok = "a" * 32
        (hdir / f"{exp_tok}.csv").write_bytes(original)
        (hdir / f"{exp_tok}.json").write_text(json.dumps({
            "protocol": 1, "token": exp_tok, "file": f"{exp_tok}.csv",
            "original_name": "expired.csv", "created_at": time.time() - 1900,
        }), encoding="utf-8")
        orphan_tok = "b" * 32
        (hdir / f"{orphan_tok}.csv").write_bytes(original)
        old_ts = time.time() - 1900
        os.utime(hdir / f"{orphan_tok}.csv", (old_ts, old_ts))
        st_exp, exp_res = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": exp_tok})
        assert st_exp == 200 and exp_res["claimed"] is False
        assert not (hdir / f"{exp_tok}.csv").exists() and not (hdir / f"{exp_tok}.json").exists()
        assert not (hdir / f"{orphan_tok}.csv").exists()

        # 5b. inside_handoff expired file rejected cleanly
        pre_staged = hdir / "pre_expired.csv"
        pre_staged.write_bytes(original)
        os.utime(pre_staged, (old_ts, old_ts))
        with pytest.raises(ValueError, match="kedaluwarsa"):
            ui_onboard.stage_geosuite_handoff(root, pre_staged, max_bytes=10 * 1024 * 1024)
        pre_staged.unlink(missing_ok=True)

        # 5c. Symlinked .handoff directory and symlink parent pointing into .handoff/v1 rejected
        sym_root = tmp_path / "sym_root"
        sym_root.mkdir()
        os.symlink(hdir, sym_root / ".handoff")
        with pytest.raises(PermissionError, match="symlink"):
            ui_onboard.handoff_dir(sym_root)
        sym_into = tmp_path / "sym_into"
        os.symlink(hdir, sym_into)
        pre_ok = hdir / "pre_ok.csv"
        pre_ok.write_bytes(original)
        with pytest.raises(ValueError, match="symlink"):
            ui_onboard.stage_geosuite_handoff(root, sym_into / "pre_ok.csv", max_bytes=10 * 1024 * 1024)
        pre_ok.unlink(missing_ok=True)

        # 5d. External CSV in OS temp dir (unresolved macOS /var/folders/... symlink prefix) succeeds
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            os_tmp_csv = Path(td) / "os_tmp_audit.csv"
            os_tmp_csv.write_bytes(original)
            tmeta = ui_onboard.stage_geosuite_handoff(root, os_tmp_csv, max_bytes=10 * 1024 * 1024)
            st_t, tclaim = _post_json(srv.server_address[1], "/api/geosuite/handoff/claim", {"token": tmeta["token"]})
            assert st_t == 200 and tclaim["claimed"] is True
            _post_json(srv.server_address[1], "/api/geosuite/cancel", {"upload_id": tclaim["upload_id"]})

        # 6. No-arg launch & macOS -psn_* flag still succeed and keep capability.json
        assert pitopt_app.run(["--no-browser", "-psn_0_12345"]) == 0

        # Ensure App(tmp_root) alone does NOT create .handoff/ inside repo or arbitrary root
        clean_root = tmp_path / "clean_root"
        clean_root.mkdir()
        App(clean_root, demo_mode=False)
        assert not (clean_root / ".handoff").exists()
    finally:
        srv.shutdown()
        srv.server_close()
        sys.stdout, sys.stderr = saved_stdout, saved_stderr

    assert opened_reviews == 1 and solver_calls == 0
    assert sorted(projects.glob("*/project.yaml")) == projects_before
    assert original_csv.read_bytes() == original
