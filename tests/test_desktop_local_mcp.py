# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Security and JSON-RPC 2.0 contract tests for PitOpt's loopback desktop MCPController."""
from __future__ import annotations

import base64
import http.client
import json
import threading

import pytest

from pitopt.ui.mcp_controller import MCPController


def _request(port: int, method: str = "POST", path: str = "/mcp", body: dict | str | None = None, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    raw = None
    hdrs = {}
    if body is not None:
        raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(raw))
    if headers:
        hdrs.update(headers)
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read().decode("utf-8", errors="replace")
    conn.close()
    return resp.status, dict(resp.getheaders()), (json.loads(data) if data else None)


def test_mcp_controller_off_by_default_and_loopback_only():
    ctl = MCPController()
    assert ctl.status() == {"enabled": False, "url": None, "port": None}
    with pytest.raises(ValueError, match="127.0.0.1"):
        ctl.enable(host="0.0.0.0")


def test_mcp_controller_security_guards_and_jsonrpc_bridge():
    ctl = MCPController(list_timeout=2.0, call_timeout=2.0, poll_timeout=0.5)
    info = ctl.enable()
    try:
        assert info["enabled"] is True
        port = info["port"]
        token = info["token"]
        assert len(token) >= 32
        auth = {"Authorization": f"Bearer {token}"}

        # 1. Missing / wrong token -> 401
        assert _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 401
        assert _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer wrong"})[0] == 401

        # 2. Browser Origin header or foreign Host or Sec-Fetch-Site -> 403, zero CORS headers
        st, hdrs, _ = _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={**auth, "Origin": "https://evil.example"})
        assert st == 403
        assert not any(k.lower().startswith("access-control-") for k in hdrs)
        assert _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={**auth, "Host": "evil.example"})[0] == 403
        assert _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={**auth, "Sec-Fetch-Site": "cross-site"})[0] == 403

        # 3. Non-POST -> 405
        assert _request(port, method="GET", headers=auth)[0] == 405

        # 4. initialize & ping
        st, _, init_res = _request(port, body={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, headers=auth)
        assert st == 200 and init_res["result"]["serverInfo"]["name"] == "pitopt-desktop-mcp"
        st, _, ping_res = _request(port, body={"jsonrpc": "2.0", "id": 2, "method": "ping"}, headers=auth)
        assert st == 200 and ping_res["result"] == {}

        # 5. Live page bridge simulation for tools/list and tools/call
        stop_evt = threading.Event()

        def fake_ui_page():
            while not stop_evt.is_set():
                polled = ctl.poll_bridge("ui-tab-1", timeout=0.2)
                job = polled.get("job")
                if not job:
                    continue
                if job["type"] == "list":
                    ctl.reply_bridge(job["id"], True, result=[
                        {"name": "project.summary", "kind": "read", "description": "Active pit summary", "params": {}},
                    ])
                elif job["type"] == "call":
                    out = {"ok": True, "command": job["name"], "data": {"npv": 123456}}
                    if job["arguments"].get("attachment"):
                        out["_mcp_attachment"] = {
                            "mime": "application/pdf",
                            "name": "test_report.pdf",
                            "data": base64.b64encode(b"%PDF-1.4\n").decode(),
                        }
                    ctl.reply_bridge(job["id"], True, result=out)

        worker = threading.Thread(target=fake_ui_page, daemon=True)
        worker.start()
        try:
            st, _, list_res = _request(port, body={"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, headers=auth)
            assert st == 200
            tools = list_res["result"]["tools"]
            assert len(tools) == 1 and tools[0]["name"] == "project_summary"

            st, _, call_res = _request(
                port,
                body={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "project_summary", "arguments": {}}},
                headers=auth,
            )
            assert st == 200
            assert call_res["result"]["isError"] is False
            assert call_res["result"]["structuredContent"]["data"]["npv"] == 123456
            _, _, attached = _request(
                port,
                body={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "project_summary", "arguments": {"attachment": True}}},
                headers=auth,
            )
            pdf = attached["result"]["content"][1]["resource"]
            assert pdf["mimeType"] == "application/pdf"
            assert base64.b64decode(pdf["blob"]) == b"%PDF-1.4\n"
            assert "_mcp_attachment" not in attached["result"]["structuredContent"]
        finally:
            stop_evt.set()
            worker.join(timeout=2.0)

        # 6. Token rotation invalidates old token immediately
        rot = ctl.rotate_token()
        assert rot["token"] != token
        assert _request(port, body={"jsonrpc": "2.0", "id": 5, "method": "ping"}, headers=auth)[0] == 401
        assert _request(port, body={"jsonrpc": "2.0", "id": 5, "method": "ping"}, headers={"Authorization": f"Bearer {rot['token']}"})[0] == 200
    finally:
        ctl.disable()
        assert ctl.status()["enabled"] is False


def test_ui_server_mcp_demo_403_and_browser_live_bridge(tmp_path):
    """Verify /api/mcp/* is 403 in demo mode and bridges real Playwright window.OrebitCommands in local mode."""
    import shutil

    from pitopt.ui.server import App, UIServer, make_handler

    root = tmp_path / "ws"
    shutil.copytree("projects/example_tin", root / "projects/example_tin")

    # 1. Public demo mode must return 403 on all /api/mcp/* endpoints
    demo_app = App(root, demo_mode=True)
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(demo_app))
    threading.Thread(target=demo_srv.serve_forever, daemon=True).start()
    try:
        dport = demo_srv.server_address[1]
        assert _request(dport, method="GET", path="/api/mcp/status")[0] == 403
        assert _request(dport, method="POST", path="/api/mcp/enable", body={}, headers={"X-PitOpt": "1"})[0] == 403
    finally:
        demo_srv.shutdown()
        demo_srv.server_close()

    # 2. Local mode + Playwright live tab bridge (window.OrebitCommands <-> MCP JSON-RPC)
    sync_api = pytest.importorskip("playwright.sync_api")
    local_app = App(root, demo_mode=False)
    local_srv = UIServer(("127.0.0.1", 0), make_handler(local_app))
    threading.Thread(target=local_srv.serve_forever, daemon=True).start()
    try:
        lport = local_srv.server_address[1]
        st, _, en = _request(lport, method="POST", path="/api/mcp/enable", body={}, headers={"Origin": f"http://127.0.0.1:{lport}", "X-PitOpt": "1"})
        assert st == 200 and en["enabled"] is True
        mcp_port = en["port"]
        auth = {"Authorization": f"Bearer {en['token']}"}

        with sync_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(args=["--disable-gpu", "--disable-dev-shm-usage"])
            except Exception as exc:  # noqa: BLE001
                pytest.skip(f"chromium unavailable: {exc}")
            try:
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{lport}/")
                page.wait_for_selector("nav.side")
                page.evaluate("window.PitOptMcp.start()")

                st_list, _, list_res = _request(mcp_port, body={"jsonrpc": "2.0", "id": 10, "method": "tools/list"}, headers=auth)
                assert st_list == 200
                names = {t["name"] for t in list_res["result"]["tools"]}
                assert {"project_summary", "reserve_statement", "qa_findings"} <= names

                st_call, _, call_res = _request(
                    mcp_port,
                    body={"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "project_summary", "arguments": {}}},
                    headers=auth,
                )
                assert st_call == 200
                assert call_res["result"]["isError"] is False
                assert call_res["result"]["structuredContent"]["data"]["project"] == "example_tin"
                args = {"title":"Lamonto","type":"bar","x":["siliciclastic","carbonate","unconsolidated"],"y":[15,3,3]}
                _, _, response = _request(mcp_port, headers=auth, body={
                    "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                    "params": {"name": "plot_custom", "arguments": args},
                })
                assert any(c.get("mimeType") == "image/png" and c["data"].startswith("iVBORw0KGgo")
                           for c in response["result"]["content"])
                for secondary in ([1, 2], [1]):
                    _, _, chart = _request(mcp_port, headers=auth, body={
                        "jsonrpc": "2.0", "id": 15, "method": "tools/call",
                        "params": {"name": "plot_custom", "arguments": {
                            "type": "bar", "title": "Ore", "x": ["A", "B"], "y": [5, 8], "y2": secondary,
                        }},
                    })
                    assert chart["result"]["isError"] == (len(secondary) != 2)
                # The selected shell backdrop must retain its CSS colour after SVG serialization.
                page.evaluate("""() => {
                  const main = document.querySelector("main");
                  main.style.setProperty("--test-band", "#eef7f3");
                  main.innerHTML = '<svg width="820" height="460"><rect width="820" height="460" style="fill:var(--test-band)"/></svg>';
                }""")
                _, _, reply = _request(mcp_port, headers=auth, body={
                    "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                    "params": {"name": "plot_capture", "arguments": {}},
                })
                png = next(c["data"] for c in reply["result"]["content"] if c["type"] == "image")
                assert page.evaluate("""async data => {
                  const img = new Image();
                  img.src = "data:image/png;base64," + data;
                  await img.decode();
                  const ctx = document.createElement("canvas").getContext("2d");
                  ctx.drawImage(img, 0, 0);
                  return [...ctx.getImageData(20, 20, 1, 1).data];
                }""", png) == [238, 247, 243, 255]
            finally:
                browser.close()
    finally:
        local_app.mcp.disable()
        local_srv.shutdown()
        local_srv.server_close()
