# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""A malformed or interrupted replacement must preserve the user's valid input."""
import http.client
import threading

import pytest

from pitopt.ui.server import App, UIServer, make_handler


@pytest.mark.parametrize('mode', ['malformed', 'interrupted', 'empty', 'nonfinite'])
def test_failed_upload_preserves_existing_source(tmp_path, mode):
    folder = tmp_path / 'projects' / 'audit' / 'data'
    folder.mkdir(parents=True)
    target = folder / 'blocks.csv'
    original = b'X,Y,Z,CU\n0,0,0,1\n'
    target.write_bytes(original)
    server = UIServer(('127.0.0.1', 0), make_handler(App(tmp_path)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    try:
        payload = {'malformed': b'"unclosed', 'interrupted': b'X,Y,Z,CU\n',
                   'empty': b'X,Y,Z,CU\n', 'nonfinite': b'X,Y,Z,CU\ninf,0,0,1\n'}[mode]
        conn.putrequest('POST', '/api/upload?project=audit&name=blocks.csv')
        conn.putheader('X-PitOpt', '1')
        conn.putheader('Content-Length', str(len(payload) + (100 if mode == 'interrupted' else 0)))
        conn.endheaders(payload)
        if mode == 'interrupted':
            import socket

            conn.sock.shutdown(socket.SHUT_WR)
        response = conn.getresponse()
        assert response.status == 400, response.read()
        response.read()
        assert target.read_bytes() == original
        assert list(folder.iterdir()) == [target]
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_upload_rejects_oversized_payload_413_and_symlink_and_demo_project(tmp_path):
    from pitopt.ui.server import MAX_UPLOAD

    folder = tmp_path / "projects" / "audit" / "data"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside.csv"
    outside.write_text("X,Y,Z,CU\n0,0,0,1\n")
    (folder / "link.csv").symlink_to(outside)

    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 1. Oversized Content-Length -> 413 without streaming body
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.putrequest("POST", "/api/upload?project=audit&name=big.csv")
        conn.putheader("X-PitOpt", "1")
        conn.putheader("Content-Length", str(MAX_UPLOAD + 1))
        conn.endheaders(b"")
        assert conn.getresponse().status == 413
        conn.close()

        # 2. Symlink target in data/ -> 403
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", "/api/upload?project=audit&name=link.csv", body=b"X,Y,Z,CU\n0,0,0,1\n", headers={"X-PitOpt": "1"})
        assert conn.getresponse().status == 403
        conn.close()

        # 3. Demo project example_tin protected from upload overwrite -> 403
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", "/api/upload?project=example_tin&name=tin.csv", body=b"X,Y,Z,CU\n0,0,0,1\n", headers={"X-PitOpt": "1"})
        assert conn.getresponse().status == 403
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_geosuite_endpoints_reject_paths_foreign_keys_and_demo(tmp_path):
    import json

    from tests.test_geosuite_handoff import ECONOMICS, _with_metadata_v1, geosuite_csv

    src = tmp_path / "src"
    src.mkdir()
    csv_path, _ = geosuite_csv(src)
    _with_metadata_v1(csv_path)
    payload = csv_path.read_bytes()

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)
    server = UIServer(("127.0.0.1", 0), make_handler(App(ws)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _post_json(path: str, body: dict):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers={"X-PitOpt": "1", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    try:
        # Reject free paths in upload_id / surface_upload_id
        st, _ = _post_json("/api/geosuite/preview", {"upload_id": "../secret.csv"})
        assert st == 400
        st, _ = _post_json("/api/geosuite/create", {"upload_id": "/tmp/evil.csv", "source_sha256": "0" * 64, "project_name": "Bad", "answers": {}})
        assert st == 400

        # Upload valid GeoSuite audit CSV
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", "/api/geosuite/upload?name=bm%20audit.csv", body=payload, headers={"X-PitOpt": "1"})
        resp = conn.getresponse()
        up = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200 and up["is_geosuite_audit"] is True
        uid = up["upload_id"]
        sha = up["preview"]["source_sha256"]

        # Reject forbidden / foreign answer keys
        for bad_key in ("csv_path", "projects_dir", "surface_path", "rogue_key"):
            st, _ = _post_json("/api/geosuite/create", {
                "upload_id": uid, "source_sha256": sha, "project_name": "Bad Keys",
                "answers": {**ECONOMICS, bad_key: "nope"},
            })
            assert st == 400, f"expected 400 for forbidden answer key {bad_key}"

        # Reject free paths in surface_upload_id with a valid upload_id
        st, _ = _post_json("/api/geosuite/create", {
            "upload_id": uid, "surface_upload_id": "../evil.dxf", "source_sha256": sha,
            "project_name": "Bad Surface", "grade_col": "OK", "answers": ECONOMICS,
        })
        assert st == 400

        # Reject non-finite periods (must return 400, not OverflowError 500)
        for bad_periods in ("inf", "-inf", "1e400"):
            st, _ = _post_json("/api/geosuite/create", {
                "upload_id": uid, "source_sha256": sha, "project_name": "Inf Periods",
                "grade_col": "OK", "answers": {**ECONOMICS, "periods": bad_periods},
            })
            assert st == 400, f"expected 400 for periods={bad_periods!r}, got {st}"

        # Reject non-string / newline project_name
        for bad_name in ("Line1\nLine2", "Line1\rLine2", ["bad"], 123):
            st, _ = _post_json("/api/geosuite/create", {
                "upload_id": uid, "source_sha256": sha, "project_name": bad_name,
                "grade_col": "OK", "answers": ECONOMICS,
            })
            assert st == 400, f"expected 400 for project_name={bad_name!r}, got {st}"

        # Reject non-string grade_col and string answer keys
        st, _ = _post_json("/api/geosuite/preview", {"upload_id": uid, "grade_col": ["OK"]})
        assert st == 400
        st, _ = _post_json("/api/geosuite/create", {
            "upload_id": uid, "source_sha256": sha, "project_name": "Bad Str",
            "grade_col": "OK", "answers": {**ECONOMICS, "currency": ["USD"]},
        })
        assert st == 400

        # Reject stale digest with 409
        st, err = _post_json("/api/geosuite/create", {
            "upload_id": uid, "source_sha256": "0" * 64, "project_name": "Stale Sha",
            "answers": ECONOMICS,
        })
        assert st == 409 and "model berubah" in err["error"].lower()

        # Create valid project (whitespace-only optional ore_capacity is treated as blank)
        st, created = _post_json("/api/geosuite/create", {
            "upload_id": uid, "source_sha256": sha, "project_name": "Timah API",
            "grade_col": "OK", "answers": {**ECONOMICS, "ore_capacity": "   "},
        })
        assert st == 200 and created["project"] == "timah_api"
        yml_path = ws / "projects" / "timah_api" / "project.yaml"
        assert yml_path.exists()
        import yaml
        cfg = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
        assert cfg["block_model"]["path"] == "data/bm_audit.csv"
        assert cfg["provenance"]["geosuite.source"]["file"] == "bm_audit.csv"
        assert (ws / "projects" / "timah_api" / "data" / "bm_audit.csv").exists()
        # Staging directory cleaned after create
        staging = ws / ".geosuite-staging"
        assert not staging.exists() or not list(staging.rglob("*.csv"))

        # Concurrent duplicate-name create: exactly one succeeds (200), one gets 409, no nested folder
        def _upload_once():
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            c.request("POST", "/api/geosuite/upload?name=bm%20audit.csv", body=payload, headers={"X-PitOpt": "1"})
            r = c.getresponse()
            d = json.loads(r.read().decode("utf-8"))
            c.close()
            return d["upload_id"], d["preview"]["source_sha256"]

        u1, s1 = _upload_once()
        u2, s2 = _upload_once()
        barrier = threading.Barrier(2)
        results: list[int] = []
        res_lock = threading.Lock()

        def _race(u: str, s: str):
            barrier.wait()
            code, _ = _post_json("/api/geosuite/create", {
                "upload_id": u, "source_sha256": s, "project_name": "Timah Race",
                "grade_col": "OK", "answers": ECONOMICS,
            })
            with res_lock:
                results.append(code)

        t1 = threading.Thread(target=_race, args=(u1, s1))
        t2 = threading.Thread(target=_race, args=(u2, s2))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert sorted(results) == [200, 409], f"unexpected concurrent create statuses: {results}"
        race_dir = ws / "projects" / "timah_race"
        assert (race_dir / "project.yaml").exists()
        assert not (race_dir / "timah_race").exists(), "concurrent create nested duplicate folder"
        # Clean up the losing upload (kept intentionally so the user can rename and retry).
        _post_json("/api/geosuite/cancel", {"upload_id": u1})
        _post_json("/api/geosuite/cancel", {"upload_id": u2})
        assert not staging.exists() or not list(staging.rglob("*.csv"))

        # Generic CSV upload does not leave staged file behind
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", "/api/geosuite/upload?name=generic.csv", body=b"X,Y,Z,AU\n0,0,0,1.0\n", headers={"X-PitOpt": "1"})
        resp = conn.getresponse()
        gen = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200 and gen["is_geosuite_audit"] is False and gen["upload_id"] is None
        assert not staging.exists() or not list(staging.rglob("*.csv"))

        # Disallowed file extension rejected with 400
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        conn.request("POST", "/api/geosuite/upload?name=evil.txt", body=b"nope", headers={"X-PitOpt": "1"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_geosuite_profile_endpoint_and_sibling_provenance(tmp_path):
    """WP-44 (GS-03): /api/geosuite/profile rejects paths/demo and records geosuite.profile without altering old project."""
    import json

    import yaml

    from tests.test_geosuite_handoff import ECONOMICS, _with_metadata_v1, geosuite_csv

    rev7_dir = tmp_path / "rev7"
    rev7_dir.mkdir()
    rev7_path, _ = geosuite_csv(rev7_dir, crs="EPSG:32748")
    _with_metadata_v1(rev7_path, project_name="Timah Profil", domain="KAK", revision="7", source_revision="5")

    rev8_dir = tmp_path / "rev8"
    rev8_dir.mkdir()
    rev8_path, _ = geosuite_csv(rev8_dir, crs="EPSG:32749")
    _with_metadata_v1(rev8_path, project_name="Timah Profil", domain="KAK", revision="8", source_revision="6")

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)
    srv = UIServer(("127.0.0.1", 0), make_handler(App(ws)))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    demo_ws = tmp_path / "demo_ws"
    (demo_ws / "projects").mkdir(parents=True)
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(App(demo_ws, demo_mode=True)))
    dt = threading.Thread(target=demo_srv.serve_forever, daemon=True)
    dt.start()

    def _post(port: int, path: str, body: dict):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers={"X-PitOpt": "1", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def _upload(port: int, data: bytes, name: str):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", f"/api/geosuite/upload?name={name}", body=data, headers={"X-PitOpt": "1"})
        resp = conn.getresponse()
        out = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200
        return out["upload_id"], out["preview"]["source_sha256"]

    try:
        # Demo blocks /api/geosuite/profile with 403
        st, _ = _post(demo_srv.server_port, "/api/geosuite/profile", {"upload_id": "a" * 32, "project": "x", "scenario": "project"})
        assert st == 403

        # Create baseline rev 7 project
        u7, s7 = _upload(srv.server_port, rev7_path.read_bytes(), "rev7.csv")
        st, c7 = _post(srv.server_port, "/api/geosuite/create", {
            "upload_id": u7, "source_sha256": s7, "project_name": "Timah Profil",
            "grade_col": "OK", "answers": ECONOMICS,
        })
        assert st == 200 and c7["project"] == "timah_profil"
        old_yaml = ws / "projects" / "timah_profil" / "project.yaml"
        old_bytes = old_yaml.read_bytes()

        # Upload rev 8 and compare against rev 7
        u8, s8 = _upload(srv.server_port, rev8_path.read_bytes(), "rev8.csv")
        st, _ = _post(srv.server_port, "/api/geosuite/profile", {"upload_id": u8, "project": "../escape", "scenario": "project"})
        assert st == 400
        st, _ = _post(srv.server_port, "/api/geosuite/profile", {"upload_id": u8, "project": ".hidden", "scenario": "project"})
        assert st == 400
        st, _ = _post(srv.server_port, "/api/geosuite/profile", {"upload_id": u8, "project": "timah_profil", "scenario": "a/b"})
        assert st == 400

        # Same CSV with conflicting unestimated_action must NOT report same_project=True
        u7b, _ = _upload(srv.server_port, rev7_path.read_bytes(), "rev7b.csv")
        st, diff_pol = _post(srv.server_port, "/api/geosuite/profile", {
            "upload_id": u7b, "project": "timah_profil", "scenario": "project",
            "grade_col": "OK", "unestimated_action": "drop",
        })
        assert st == 200 and diff_pol["same_project"] is False

        # solid=False CSV (unestimated_blocks > 0): omitting policy fails closed, matching passes
        unest_dir = tmp_path / "unest_api"
        unest_dir.mkdir()
        unest_path, _ = geosuite_csv(unest_dir, crs="EPSG:32748", solid=False)
        _with_metadata_v1(unest_path, project_name="Timah Unest", domain="KAK", revision="7", source_revision="5")
        uu1, su1 = _upload(srv.server_port, unest_path.read_bytes(), "unest1.csv")
        st, cu = _post(srv.server_port, "/api/geosuite/create", {
            "upload_id": uu1, "source_sha256": su1, "project_name": "Timah Unest",
            "grade_col": "OK", "answers": {**ECONOMICS, "unestimated_action": "zero_waste"},
        })
        assert st == 200 and cu["project"] == "timah_unest"
        uu2, _ = _upload(srv.server_port, unest_path.read_bytes(), "unest2.csv")
        st, no_pol = _post(srv.server_port, "/api/geosuite/profile", {
            "upload_id": uu2, "project": "timah_unest", "scenario": "project", "grade_col": "OK",
        })
        assert st == 200 and no_pol["same_project"] is False
        st, ok_pol = _post(srv.server_port, "/api/geosuite/profile", {
            "upload_id": uu2, "project": "timah_unest", "scenario": "project",
            "grade_col": "OK", "unestimated_action": "zero_waste",
        })
        assert st == 200 and ok_pol["same_project"] is True
        _post(srv.server_port, "/api/geosuite/cancel", {"upload_id": uu2})

        st, cmp = _post(srv.server_port, "/api/geosuite/profile", {
            "upload_id": u8, "project": "timah_profil", "scenario": "project", "grade_col": "OK",
        })
        assert st == 200 and cmp["same_project"] is False and cmp["mode"] == "new_revision"
        assert "economics.currency" in cmp["suggestions"]
        assert "slope.overall_angle_deg" in cmp["cleared"]
        assert "block_model.density" not in cmp["suggestions"]

        # Forbidden key in approved_profile_keys rejected
        st, _ = _post(srv.server_port, "/api/geosuite/create", {
            "upload_id": u8, "source_sha256": s8, "project_name": "Timah Bad Prof",
            "grade_col": "OK", "answers": ECONOMICS,
            "profile_id": {"project": "timah_profil", "scenario": "project"},
            "approved_profile_keys": ["density"],
        })
        assert st == 400

        # Sibling revision create writes geosuite.profile provenance and leaves rev 7 bytes untouched
        st, c8 = _post(srv.server_port, "/api/geosuite/create", {
            "upload_id": u8, "source_sha256": s8, "project_name": "Timah Profil r8",
            "grade_col": "OK", "answers": ECONOMICS,
            "profile_id": {"project": "timah_profil", "scenario": "project"},
            "approved_profile_keys": ["currency", "price"],
        })
        assert st == 200 and c8["project"] == "timah_profil_r8"
        assert old_yaml.read_bytes() == old_bytes
        new_cfg = yaml.safe_load((ws / "projects" / "timah_profil_r8" / "project.yaml").read_text(encoding="utf-8"))
        assert new_cfg["provenance"]["geosuite.profile"] == {
            "source": "input",
            "ref": "Approved from local scenario timah_profil/project",
            "keys": ["currency", "price"],
        }
    finally:
        srv.shutdown()
        srv.server_close()
        t.join()
        demo_srv.shutdown()
        demo_srv.server_close()
        dt.join()
