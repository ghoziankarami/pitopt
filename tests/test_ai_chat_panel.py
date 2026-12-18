# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""WP-31 / AI-01: Contract & Playwright browser tests for optional AI Chat panel and single-host CSP."""
from __future__ import annotations

import http.server
import json
import re
import shutil
import threading
from pathlib import Path

import pytest
import yaml

from pitopt.ui.server import App, UIServer, make_handler

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "pitopt/ui/static"
RUNS = ROOT / ".pytest_runs"
DICT = json.loads((STATIC / "i18n/en.json").read_text(encoding="utf-8"))


# ── Non-browser security & i18n contract tests ──


def test_chat_panel_has_zero_html_injection_sinks_and_no_external_cdns():
    chat_js = (STATIC / "js/chat-panel.js").read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in chat_js, f"Forbidden DOM injection sink {sink!r} in chat-panel.js"
    for cdn in ("cdn.", "unpkg.com", "jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
        assert cdn not in chat_js, f"Unexpected external CDN reference {cdn!r} in chat-panel.js"


def test_index_html_links_csp_boot_and_chat_css_without_inline_scripts_or_cdns():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    csp_boot = (STATIC / "js/csp-boot.js").read_text(encoding="utf-8")
    assert '<script src="/static/js/csp-boot.js"></script>' in html
    assert '<link rel="stylesheet" href="/static/css/chat.css">' in html
    assert '<noscript><meta http-equiv="Content-Security-Policy" content="' in html
    # Zero inline <script> blocks in index.html
    inline_scripts = re.findall(r"<script\b([^>]*)>([\s\S]*?)</script>", html, re.IGNORECASE)
    for attrs, body in inline_scripts:
        assert 'src="' in attrs, f"Inline <script> not allowed in index.html: {body!r}"
        assert not body.strip(), f"Script tag with src must have empty body: {body!r}"
    # csp-boot.js must load before module scripts
    assert html.index("/static/js/csp-boot.js") < html.index("/static/js/app.js")
    for cdn in ("cdn.", "unpkg.com", "jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
        assert cdn not in html, f"Unexpected external CDN {cdn!r} in index.html"
    assert "connect-src 'self'" in csp_boot
    assert "__PITOPT_CSP_CHAT_ORIGIN__" in csp_boot


def test_all_ai_chat_i18n_keys_exist_in_en_json():
    chat_js = (STATIC / "js/chat-panel.js").read_text(encoding="utf-8")
    app_js = (STATIC / "js/app.js").read_text(encoding="utf-8")
    # Extract literal tr("...") keys from chat-panel.js
    keys = set(re.findall(r'\btr\(\s*"([^"]+)"', chat_js))
    # Add PROMPT_CHIPS entries & INVALID_URL_ID & app.js header title
    chips_m = re.search(r"const PROMPT_CHIPS = \[(.*?)\];", chat_js, re.S)
    assert chips_m
    keys.update(re.findall(r'"([^"]+)"', chips_m.group(1)))
    inv_m = re.search(r'const INVALID_URL_ID = "([^"]+)";', chat_js)
    assert inv_m
    keys.add(inv_m.group(1))
    assert "Chat AI opsional" in app_js
    keys.add("Chat AI opsional")

    missing = sorted(k for k in keys if k not in DICT)
    assert not missing, f"Missing AI Chat i18n keys in en.json: {missing}"
    padded = sorted(k for k in keys if k != k.strip())
    assert not padded, f"AI Chat i18n keys must not have leading/trailing whitespace: {padded}"


def test_commands_js_declares_all_read_and_navigation_tools():
    commands_js = (STATIC / "js/commands.js").read_text(encoding="utf-8")
    for cmd in (
        "project.summary",
        "qa.findings",
        "shells.table",
        "schedule.summary",
        "design.status",
        "params.summary",
        "navigate.view",
    ):
        assert f'"{cmd}"' in commands_js, f"Missing command {cmd!r} in commands.js"
    for slug in (
        "ringkasan", "pit-by-pit", "pit-final", "pushback", "rencana", "desain", "blok", "sensitivitas", "3d",
        "parameter", "data", "qa", "jalankan", "bandingkan", "ekspor", "unggah",
        "d-sumber", "d-sektor", "d-ramp", "d-generate", "d-validasi", "d-penampang", "d-ekspor",
    ):
        assert f'"{slug}"' in commands_js, f"Missing view slug {slug!r} in commands.js"


# ── Mock OpenAI-compatible HTTP server & Playwright helpers ──


class MockHostState:
    def __init__(self, name: str):
        self.name = name
        self.requests: list[dict] = []
        self.scripted: list = []
        self.redirect_target: str | None = None
        self.lock = threading.Lock()

    def reset(self, scripted=None):
        with self.lock:
            self.requests.clear()
            self.scripted = list(scripted or [])


def make_mock_handler(state: MockHostState):
    class MockOpenAIHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _cors_headers(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors_headers()
            self.end_headers()

        def do_GET(self):
            with state.lock:
                state.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers), "body": None})
            if self.path.startswith("/redirect-to-other") and state.redirect_target:
                self.send_response(302)
                self._cors_headers()
                self.send_header("Location", state.redirect_target)
                self.end_headers()
                return
            self.send_response(200)
            self._cors_headers()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"_raw": raw.decode("utf-8", "replace")}
            with state.lock:
                state.requests.append({
                    "method": "POST",
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": parsed,
                })
                if self.path.startswith("/redirect-to-other") and state.redirect_target:
                    self.send_response(302)
                    self._cors_headers()
                    self.send_header("Location", state.redirect_target)
                    self.end_headers()
                    return
                if state.scripted:
                    reply = state.scripted.pop(0)
                else:
                    reply = {"choices": [{"message": {"role": "assistant", "content": "Default mock reply."}}]}
            status = 200
            if callable(reply):
                reply = reply(parsed)
            if isinstance(reply, tuple) and len(reply) == 2:
                status, reply = reply
            body = reply.encode("utf-8") if isinstance(reply, str) else json.dumps(reply).encode("utf-8")
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return MockOpenAIHandler


def baseline_csp_from_index() -> str:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<noscript><meta http-equiv="Content-Security-Policy" content="([^"]+)"></noscript>', html)
    assert m, "index.html missing <noscript> baseline CSP"
    return m.group(1)


def parse_directives(csp: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for chunk in csp.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        tokens = chunk.split()
        out[tokens[0]] = tokens[1:]
    return out


@pytest.fixture(scope="module")
def app_site(tmp_path_factory):
    src = RUNS / "example_tin"
    if not src.exists():
        pytest.skip("generated example_tin run missing")
    root = tmp_path_factory.mktemp("pitopt_ai_chat")
    proj = root / "projects" / "example_tin"
    shutil.copytree(ROOT / "projects/example_tin", proj, ignore=shutil.ignore_patterns("outputs", "out"))
    raw = yaml.safe_load((proj / "project.yaml").read_text(encoding="utf-8"))
    raw["output"] = {"directory": "out"}
    (proj / "project.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    shutil.copytree(src, proj / "out")

    server = UIServer(("127.0.0.1", 0), make_handler(App(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def mock_ai_servers():
    allowed_state = MockHostState("allowed")
    other_state = MockHostState("other")
    allowed_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_mock_handler(allowed_state))
    other_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_mock_handler(other_state))
    allowed_origin = f"http://127.0.0.1:{allowed_srv.server_port}"
    other_origin = f"http://127.0.0.1:{other_srv.server_port}"
    allowed_state.redirect_target = f"{other_origin}/exfil"
    for srv in (allowed_srv, other_srv):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {
        "allowed_origin": allowed_origin,
        "other_origin": other_origin,
        "allowed_state": allowed_state,
        "other_state": other_state,
    }
    for srv in (allowed_srv, other_srv):
        srv.shutdown()
        srv.server_close()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--disable-gpu", "--disable-dev-shm-usage"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium unavailable: {exc}")
        yield b
        b.close()


def wait_boot(page):
    page.wait_for_selector("nav.side", timeout=30000)
    page.wait_for_function(
        '() => window.__pitoptAppReady === true && typeof window.PitOptCommands === "object" && typeof window.PitOptChat === "object"',
        timeout=30000,
    )


@pytest.mark.browser
def test_ai_chat_e2e_security_csp_commands_and_ui(browser, app_site, mock_ai_servers):
    allowed_origin = mock_ai_servers["allowed_origin"]
    other_origin = mock_ai_servers["other_origin"]
    allowed_state: MockHostState = mock_ai_servers["allowed_state"]
    other_state: MockHostState = mock_ai_servers["other_state"]
    allowed_state.reset()
    other_state.reset()

    baseline_csp = baseline_csp_from_index()
    errors: list[str] = []

    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        # ── 1. Off by default, 0 outbound requests, baseline CSP, open/close/Escape & modal deferral ──
        page = ctx.new_page()
        page.set_default_timeout(45000)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on(
            "console",
            lambda m: errors.append(f"console: {m.text}")
            if m.type == "error"
            and "Content Security Policy" not in m.text
            and not (m.location or {}).get("url", "").startswith((allowed_origin, other_origin))
            and "net::ERR_FAILED" not in m.text
            else None,
        )
        page.add_init_script("localStorage.setItem('pitopt-lang','en'); localStorage.setItem('pitopt-scenario-v2','example_tin/project');")
        page.goto(app_site, wait_until="load")
        wait_boot(page)
        page.wait_for_selector(".kpi")

        csp_now = page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]')?.content || ''")
        assert csp_now == baseline_csp
        assert page.evaluate("window.__PITOPT_CSP_CHAT_ORIGIN__ === null")
        assert page.evaluate("window.PitOptChat.isActive() === false && window.PitOptChat.isOpen() === false")
        assert page.locator("#pitoptChatPanel").count() == 0 or page.locator("#pitoptChatPanel").is_hidden()
        assert len(allowed_state.requests) == 0 and len(other_state.requests) == 0

        # Open via header button, close via close button, focus returns to #pitoptAiHeaderBtn
        page.locator("#pitoptAiHeaderBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="visible")
        assert page.evaluate("window.PitOptChat.isOpen() === true")
        page.locator("#pitoptChatCloseBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="hidden")
        assert page.evaluate("document.activeElement?.id === 'pitoptAiHeaderBtn'")

        # Open again, open #modal -> Escape closes #modal ONLY, leaving chat panel open; second Escape closes chat
        page.locator("#pitoptAiHeaderBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="visible")
        page.evaluate("window.__pitopt.A.manage()")
        page.locator("#modal").wait_for(state="visible")
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
        assert page.locator("#modal").count() == 0, "Escape should close #modal"
        assert page.locator("#pitoptChatPanel").is_visible(), "Escape must NOT close chat panel while #modal was open"
        page.keyboard.press("Escape")
        page.locator("#pitoptChatPanel").wait_for(state="hidden")
        assert page.evaluate("document.activeElement?.id === 'pitoptAiHeaderBtn'")

        # ── 2. Presets, custom mode, PitOpt prompt chips, and strict URL validation ──
        page.locator("#pitoptAiHeaderBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="visible")
        preset_ids = page.evaluate('Array.from(document.querySelectorAll("[data-chat-preset]")).map(e => e.dataset.chatPreset)')
        assert preset_ids == ["ollama", "lmstudio", "openai", "openrouter", "custom"]

        expected_presets = {
            "ollama": ("http://127.0.0.1:11434/v1/chat/completions", "qwen2.5:7b"),
            "lmstudio": ("http://127.0.0.1:1234/v1/chat/completions", "local-model"),
            "openai": ("https://api.openai.com/v1/chat/completions", "gpt-4o-mini"),
            "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "openrouter/free"),
        }
        for pid, (ep, mdl) in expected_presets.items():
            page.locator(f'[data-chat-preset="{pid}"]').click()
            assert page.locator("#pitoptChatEndpoint").input_value() == ep
            assert page.locator("#pitoptChatModel").input_value() == mdl
            assert page.locator("#pitoptChatSendBtn").is_disabled()
            assert not page.locator("#pitoptChatConsent").is_checked()

        page.locator('[data-chat-preset="custom"]').click()
        assert page.locator("#pitoptChatCustomHint").is_visible()

        chips_en = page.evaluate('Array.from(document.querySelectorAll(".pitopt-chat-chips [data-chat-chip]")).map(e => e.textContent.trim())')
        assert len(chips_en) == 4 and all(len(c) > 10 for c in chips_en)
        page.locator('.pitopt-chat-chips [data-chat-chip]').first.click()
        assert page.locator("#pitoptChatInput").input_value() == chips_en[0]
        assert page.evaluate('document.activeElement?.id === "pitoptChatInput"')
        page.locator("#pitoptChatInput").fill("")

        for bad_url in (
            "http://example.com/v1/chat/completions",
            "https://u:p@api.example.com/v1",  # pragma: allowlist secret
            "https://*.example.com/v1",
            "https://api.example.com; script-src *",
        ):
            page.locator("#pitoptChatEndpoint").fill(bad_url)
            assert page.locator("#pitoptChatConfigErr").is_visible(), f"Should reject {bad_url}"
            assert page.locator("#pitoptChatAllowHostBtn").is_hidden(), f"Should hide Allow button for {bad_url}"

        # ── 3. CSP bootstrapper rejects poisoned origins in localStorage ──
        bad_origins = [
            "*",
            "https://*",
            "http://evil.example",
            "https://user:pass@api.example.com",  # pragma: allowlist secret
            "https://api.example.com; script-src *",
            "https://a.example https://b.example",
            "http://127.0.0.1.evil.com:1234",
            "https://api.example.com/path",
        ]
        for bad in bad_origins:
            page.evaluate(
                """(val) => {
                  localStorage.setItem('pitopt.aiChat.enabled.v1', '1');
                  localStorage.setItem('pitopt.aiChat.cspOrigin.v1', val);
                }""",
                bad,
            )
            page.reload(wait_until="load")
            wait_boot(page)
            assert page.evaluate("window.__PITOPT_CSP_CHAT_ORIGIN__") is None
            assert page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]')?.content") == baseline_csp
        page.evaluate("localStorage.removeItem('pitopt.aiChat.enabled.v1'); localStorage.removeItem('pitopt.aiChat.cspOrigin.v1');")
        page.reload(wait_until="load")
        wait_boot(page)

        # ── 4. Memory-only API key, single-host CSP activation, native CSP block & 302 redirect protection ──
        page.locator("#pitoptAiHeaderBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="visible")
        allowed_endpoint = f"{allowed_origin}/v1/chat/completions"
        page.locator("#pitoptChatEndpoint").fill(allowed_endpoint)
        page.locator("#pitoptChatModel").fill("mock-gpt")
        page.locator("#pitoptChatApiKey").fill("secret-mem-key-123")
        assert not page.locator("#pitoptChatRememberKey").is_checked()
        storage_dump = page.evaluate("() => JSON.stringify([localStorage, sessionStorage])")
        assert "secret-mem-key-123" not in storage_dump
        assert len(allowed_state.requests) == 0

        with page.expect_navigation(wait_until="load", timeout=45000):
            page.locator("#pitoptChatAllowHostBtn").click()
        wait_boot(page)
        page.locator("#pitoptChatPanel").wait_for(state="visible")

        assert page.evaluate("window.__PITOPT_CSP_CHAT_ORIGIN__") == allowed_origin
        assert page.locator("#pitoptChatStatusBadge").inner_text().strip() == "Active"
        assert "is-active" in (page.locator("#pitoptAiHeaderBtn").get_attribute("class") or "")

        csp_active = page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]')?.content || ''")
        base_dirs = parse_directives(baseline_csp)
        active_dirs = parse_directives(csp_active)
        assert active_dirs["connect-src"] == base_dirs["connect-src"] + [allowed_origin]
        assert all(active_dirs[k] == base_dirs[k] for k in base_dirs if k != "connect-src")
        assert set(active_dirs) == set(base_dirs)

        # Memory-only key wiped across reload; Remember Key persists & untick/Disable wipes
        assert "secret-mem-key-123" not in page.evaluate("() => JSON.stringify([localStorage, sessionStorage])")
        assert page.locator("#pitoptChatApiKey").input_value() == ""
        assert page.locator("#pitoptChatSendBtn").is_disabled()
        assert len(allowed_state.requests) == 0

        page.locator("#pitoptChatApiKey").fill("remembered-key-xyz")
        page.locator("#pitoptChatRememberKey").check()
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.apiKey.v1')") == "remembered-key-xyz"
        page.reload(wait_until="load")
        wait_boot(page)
        page.locator("#pitoptAiHeaderBtn").click()
        page.locator("#pitoptChatPanel").wait_for(state="visible")
        assert page.locator("#pitoptChatApiKey").input_value() == "remembered-key-xyz"
        page.locator("#pitoptChatRememberKey").uncheck()
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.apiKey.v1')") is None

        # Native CSP blocks other_origin
        csp_block = page.evaluate(
            """async (url) => {
              let violation = null;
              const onV = (e) => { violation = { directive: e.violatedDirective || e.effectiveDirective, blockedURI: e.blockedURI }; };
              document.addEventListener('securitypolicyviolation', onV, { once: true });
              let threw = false;
              try { await fetch(url); } catch (e) { threw = true; }
              await new Promise(r => setTimeout(r, 80));
              document.removeEventListener('securitypolicyviolation', onV);
              return { threw, violation };
            }""",
            f"{other_origin}/exfil",
        )
        assert csp_block["threw"] and csp_block["violation"] is not None
        assert "connect-src" in csp_block["violation"]["directive"]
        assert len(other_state.requests) == 0

        # Pre-send disclosure & consent gate
        disc_txt = page.locator("#pitoptChatDisclosure").inner_text()
        assert allowed_origin in disc_txt and "PitOptCommands" in disc_txt
        assert page.locator("#pitoptChatSendBtn").is_disabled()

        # 302 redirect protection
        page.locator("#pitoptChatEndpoint").fill(f"{allowed_origin}/redirect-to-other")
        page.locator("#pitoptChatConsent").check()
        page.locator("#pitoptChatInput").fill("Test 302 redirect block")
        page.locator("#pitoptChatSendBtn").click()
        redirect_msg = page.locator('#pitoptChatMessages [data-chat-role="model"]').last
        redirect_msg.wait_for(state="visible")
        assert len(other_state.requests) == 0
        redirect_txt = redirect_msg.inner_text()
        assert "Request failed:" in redirect_txt and "Permintaan gagal:" not in redirect_txt
        assert page.evaluate("[...window.__pitopt.i18n.missing]") == []

        page.once("dialog", lambda dialog: dialog.accept())
        # ── 5. Scripted tool-calling roundtrip, XSS defense, raw gate, /v1 normalization, 400/422 fallback ──
        allowed_state.reset([
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "tc1", "type": "function", "function": {"name": "project.summary", "arguments": "{}"}},
                            {"id": "tc2", "type": "function", "function": {"name": "design.status", "arguments": "{}"}},
                            {"id": "tc3", "type": "function", "function": {"name": "project.summary", "arguments": '{"raw":true}'}},
                            {"id": "tc4", "type": "function", "function": {"name": "project.summary", "arguments": '{"includeRaw":true}'}},
                            {"id": "pdf", "type": "function", "function": {"name": "report_sharePdf", "arguments": "{}"}},
                            {"id": "tc5", "type": "function", "function": {"name": "export.pdf", "arguments": "{}"}},
                        ],
                    }
                }]
            },
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": 'Checked PitOpt summary. <img src=x onerror="window.__xss=1">',
                    }
                }]
            },
        ])
        page.locator("#pitoptChatEndpoint").fill(allowed_endpoint)
        page.locator("#pitoptChatApiKey").fill("session-auth-key")
        assert not page.locator("#pitoptChatIncludeRaw").is_checked()
        page.locator("#pitoptChatInput").fill("Inspect pit summary and design status")
        page.locator("#pitoptChatSendBtn").click()
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll('#pitoptChatMessages [data-chat-role="model"]'))
                     .some(el => el.textContent.includes('Checked PitOpt summary'))"""
        )

        assert len(allowed_state.requests) == 2
        req0 = allowed_state.requests[0]
        assert req0["headers"].get("authorization") == "Bearer session-auth-key"
        assert "session-auth-key" not in page.evaluate("() => JSON.stringify([localStorage, sessionStorage])")
        tool_names_sent = [fn["function"]["name"] for fn in req0["body"].get("tools", [])]
        expected_cmds = page.evaluate("window.PitOptCommands.list().map(c => c.name.replace(/\\./g, '_'))")
        assert tool_names_sent == expected_cmds
        assert all("." not in n for n in tool_names_sent), "Wire tool names must not contain dots"
        assert page.evaluate("window.OrebitCommands === window.PitOptCommands")

        req1_msgs = allowed_state.requests[1]["body"]["messages"]
        tool_replies = {m["name"] + ":" + m["tool_call_id"]: json.loads(m["content"]) for m in req1_msgs if m.get("role") == "tool"}
        pdf_link = page.locator('#pitoptChatMessages a[download="example_tin_report.pdf"]').last
        assert pdf_link.get_attribute("href").startswith("data:application/pdf;base64,JVBERi0")
        assert "_mcp_attachment" not in json.dumps(req1_msgs)
        assert "JVBERi0" not in json.dumps(req1_msgs)
        assert "JVBERi0" not in page.locator("#pitoptChatMessages").text_content()
        assert tool_replies["project.summary:tc1"]["ok"] is True
        assert tool_replies["project.summary:tc1"]["data"]["project"] == "example_tin"
        assert tool_replies["project.summary:tc1"]["data"]["kpis"]["final_rf"] is not None
        assert tool_replies["design.status:tc2"]["ok"] is True
        assert tool_replies["design.status:tc2"]["data"]["available"] is False
        assert tool_replies["project.summary:tc3"]["ok"] is False
        assert tool_replies["project.summary:tc4"]["ok"] is False
        assert tool_replies["export.pdf:tc5"]["ok"] is False

        assert page.evaluate("window.__xss === undefined")
        assert '<img src=x onerror="window.__xss=1">' in page.locator('#pitoptChatMessages [data-chat-role="model"]').last.inner_text()

        tool_badge = page.locator('#pitoptChatMessages [data-chat-role="tool-result"] .pitopt-chat-role-badge').first
        model_badge = page.locator('#pitoptChatMessages [data-chat-role="model"] .pitopt-chat-role-badge').last
        assert tool_badge.text_content().strip() == "Verified PitOpt data"
        assert model_badge.text_content().strip() == "Model output"

        # Allow raw rows checkbox: permits tool call with raw:true and auto-resets immediately after send
        allowed_state.reset([
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "raw1", "type": "function", "function": {"name": "project.summary", "arguments": '{"raw":true}'}},
                        ],
                    }
                }]
            },
            {"choices": [{"message": {"role": "assistant", "content": "Raw opt-in turn completed."}}]},
        ])
        page.locator("#pitoptChatIncludeRaw").check()
        page.locator("#pitoptChatInput").fill("Inspect with raw opt-in")
        page.locator("#pitoptChatSendBtn").click()
        assert not page.locator("#pitoptChatIncludeRaw").is_checked(), "#pitoptChatIncludeRaw must auto-reset after send"
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll('#pitoptChatMessages [data-chat-role="model"]'))
                     .some(el => el.textContent.includes('Raw opt-in turn completed'))"""
        )
        raw_reply = json.loads([m for m in allowed_state.requests[1]["body"]["messages"] if m.get("role") == "tool"][0]["content"])
        assert raw_reply["ok"] is True

        # /v1 base URL normalization
        allowed_state.reset([{"choices": [{"message": {"role": "assistant", "content": "Normalized /v1 reply."}}]}])
        page.locator("#pitoptChatEndpoint").fill(f"{allowed_origin}/proxy/v1")
        assert page.locator("#pitoptChatAllowHostBtn").is_hidden() and not page.locator("#pitoptChatSendBtn").is_disabled()
        page.locator("#pitoptChatInput").fill("Test /v1 normalization")
        page.locator("#pitoptChatSendBtn").click()
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll('#pitoptChatMessages [data-chat-role="model"]'))
                     .some(el => el.textContent.includes('Normalized /v1 reply'))"""
        )
        assert allowed_state.requests[0]["path"] == "/proxy/v1/chat/completions"

        # HTTP 400 and 422 fallback without tools
        for err_status in (400, 422):
            def fallback_handler(body, st=err_status):
                if "tools" in body:
                    return (st, {"error": {"message": f"HTTP {st} tools unsupported"}})
                return {"choices": [{"message": {"role": "assistant", "content": f"Fallback {st} succeeded."}}]}

            allowed_state.reset([fallback_handler, fallback_handler])
            page.locator("#pitoptChatEndpoint").fill(allowed_endpoint)
            page.locator("#pitoptChatInput").fill(f"Test {err_status} fallback")
            page.locator("#pitoptChatSendBtn").click()
            page.wait_for_function(
                f"""() => Array.from(document.querySelectorAll('#pitoptChatMessages [data-chat-role="model"]'))
                         .some(el => el.textContent.includes('Fallback {err_status} succeeded'))"""
            )
            assert len(allowed_state.requests) == 2
            assert "tools" in allowed_state.requests[0]["body"]
            assert "tools" not in allowed_state.requests[1]["body"]

        # ── 6. PitOptCommands contract checks in live browser (all 7 tools + strict validation) ──
        cmd_results = page.evaluate(
            """async () => {
              const run = window.PitOptCommands.run;
              return {
                qa: await run('qa.findings', {}),
                shells: await run('shells.table', { limit: 5 }),
                sched: await run('schedule.summary', { limit: 5 }),
                params: await run('params.summary', {}),
                badNav: await run('navigate.view', { view: 'nonexistent' }),
                goodNav: await run('navigate.view', { view: 'qa' }),
                badType: await run('project.summary', 'not-an-object'),
                badRaw: await run('project.summary', { raw: true }),
              };
            }"""
        )
        assert cmd_results["qa"]["ok"] is True and isinstance(cmd_results["qa"]["data"]["checks"], list)
        assert cmd_results["shells"]["ok"] is True and len(cmd_results["shells"]["data"]["rows"]) <= 5
        assert cmd_results["sched"]["ok"] is True and len(cmd_results["sched"]["data"]["period_plan"]) <= 5
        assert cmd_results["params"]["ok"] is True
        assert cmd_results["params"]["data"]["params"]["block_model"]["path"] == "[omitted]"
        assert cmd_results["badNav"]["ok"] is False
        assert cmd_results["goodNav"]["ok"] is True and cmd_results["goodNav"]["data"] == {"ok": True, "view": "qa"}
        assert page.evaluate("location.hash") == "#/qa"
        assert cmd_results["badType"]["ok"] is False
        assert cmd_results["badRaw"]["ok"] is False

        # ── 6b. WP-36 GeoSuite parity: Free OpenRouter PKCE card, plot.custom PNG card, active UI commands, PRD §4.2 guard, Clear & Markdown ──
        assert page.locator("#pitoptChatFreeCard").is_visible()
        assert page.locator("#pitoptChatFreeConnectBtn").is_visible()
        assert page.locator("#pitoptChatAttachBtn").is_visible()

        plot_res = page.evaluate(
            """async () => {
              const r1 = await window.PitOptCommands.run('plot.custom', {
                title: 'Shell Ore vs NPV',
                type: 'bar',
                x: ['RF 0.6', 'RF 0.8', 'RF 1.0'],
                y: [1.2, 2.4, 3.1],
                y2: [12, 18, 17.5],
                xLabel: 'RF',
                yLabel: 'Ore (Mt)',
                y2Label: 'NPV (M USD)',
              });
              const r2 = await window.PitOptCommands.run('reserve.approve', {});
              const r3 = await window.PitOptCommands.run('params.setDraft', {
                updates: { 'slope.overall_angle_deg': 42 },
                navigate: false,
              });
              const r4 = await window.PitOptCommands.run('workflow.autoReserve', {});
              return { r1, r2, r3, r4 };
            }"""
        )
        assert plot_res["r1"]["ok"] is True and plot_res["r1"]["data"]["renderedInChat"] is True
        assert plot_res["r2"]["ok"] is False and "PRD §4.2" in plot_res["r2"]["reason"]
        assert plot_res["r3"]["ok"] is True and "slope.overall_angle_deg" in plot_res["r3"]["data"]["draft_keys"]
        assert plot_res["r4"]["ok"] is True and plot_res["r4"]["data"]["renderedInChat"] is True

        # Trigger plot_custom via tool-calling and verify inline PNG card + Download PNG button appear in chat
        allowed_state.reset([
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "plt1",
                                "type": "function",
                                "function": {
                                    "name": "plot_custom",
                                    "arguments": json.dumps({
                                        "title": "PitOpt Inline Chart",
                                        "type": "line",
                                        "x": ["Y1", "Y2", "Y3"],
                                        "y": [10, 20, 15],
                                    }),
                                },
                            }
                        ],
                    }
                }]
            },
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "**Chart ready**\n\n| Period | Ore |\n|---|---|\n| Y1 | 10 |",
                    }
                }]
            },
        ])
        page.locator("#pitoptChatInput").fill("Draw a quick chart")
        page.locator("#pitoptChatSendBtn").click()
        page.locator(".pitopt-chat-plot-card img.pitopt-chat-plot-img").last.wait_for(state="visible", timeout=30000)
        assert page.locator(".pitopt-chat-plot-foot a[download]").last.is_visible()
        assert page.locator(".pitopt-chat-md table.pitopt-chat-tbl").last.is_visible()

        # Generate detailed design so design.status fetches/returns active design session data
        page.evaluate("location.hash = '#/d-generate'")
        page.wait_for_selector(".pagehead button[data-act='dGenerate']", timeout=30000)
        page.evaluate("window.__pitopt.A.dGenerate()")
        page.wait_for_selector(".pagehead button[data-act='dGenerate']:has-text('Regenerate design')", timeout=45000)
        page.wait_for_selector("#d3d.js-plotly-plot canvas", timeout=45000)
        design_res = page.evaluate("() => window.PitOptCommands.run('design.status', {})")
        assert design_res["ok"] is True
        assert design_res["data"]["available"] is True
        assert isinstance(design_res["data"]["findings"], list)
        assert isinstance(design_res["data"]["sectors"], list) and len(design_res["data"]["sectors"]) >= 1
        assert design_res["data"]["reconciliation"] is not None

        # ── 7. Live ID <-> EN switch (zero missing keys), dark mode, and Disable + reload ──
        assert page.evaluate("[...window.__pitopt.i18n.missing]") == []
        page.evaluate("document.querySelector(\"header button[data-act='lang'][data-v='id']\").click()")
        page.wait_for_timeout(200)
        assert page.locator("#pitoptChatTitle").inner_text().strip() == "Chat AI"
        assert page.locator("#pitoptChatStatusBadge").inner_text().strip() == "Aktif"
        assert tool_badge.text_content().strip() == "Data terverifikasi PitOpt"
        assert model_badge.text_content().strip() == "Keluaran model"

        page.evaluate("document.querySelector(\"header button[data-act='lang'][data-v='en']\").click()")
        page.wait_for_timeout(200)
        assert page.locator("#pitoptChatTitle").inner_text().strip() == "AI Chat"
        assert page.locator("#pitoptChatStatusBadge").inner_text().strip() == "Active"
        assert tool_badge.text_content().strip() == "Verified PitOpt data"
        assert model_badge.text_content().strip() == "Model output"
        assert page.evaluate("[...window.__pitopt.i18n.missing]") == []

        # Dark mode toggle
        page.evaluate("document.querySelector(\"header button[data-act='theme']\").click()")
        assert page.evaluate("document.documentElement.dataset.theme") == "dark"
        assert page.locator("#pitoptChatPanel").is_visible()

        # Disable clears keys and restores off state after reload
        page.locator("#pitoptChatRememberKey").check()
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.apiKey.v1')") == "session-auth-key"
        page.locator("#pitoptChatDisableBtn").click()
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.enabled.v1')") is None
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.cspOrigin.v1')") is None
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.apiKey.v1')") is None
        assert page.evaluate("localStorage.getItem('pitopt.aiChat.rememberKey.v1')") is None
        assert page.locator("#pitoptChatReloadBtn").is_visible()
        with page.expect_navigation(wait_until="load", timeout=45000):
            page.locator("#pitoptChatReloadBtn").click()
        wait_boot(page)
        assert page.evaluate("window.__PITOPT_CSP_CHAT_ORIGIN__") is None
        assert page.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]')?.content") == baseline_csp
        assert page.evaluate("window.PitOptChat.isActive() === false")
        page.close()

        # ── 8. Mobile 375x812 viewport zero horizontal overflow ──
        mobile = ctx.new_page()
        mobile.set_viewport_size({"width": 375, "height": 812})
        mobile.set_default_timeout(45000)
        mobile.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
        mobile.on("console", lambda m: errors.append(f"mobile console: {m.text}") if m.type == "error" else None)
        mobile.goto(app_site, wait_until="load")
        wait_boot(mobile)
        mobile.locator("#pitoptAiHeaderBtn").click()
        mobile.locator("#pitoptChatPanel").wait_for(state="visible")
        metrics = mobile.evaluate(
            """() => {
              const r = document.getElementById('pitoptChatPanel').getBoundingClientRect();
              return {
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                panelLeft: r.left,
                panelRight: r.right,
                panelWidth: r.width,
              };
            }"""
        )
        assert metrics["scrollWidth"] <= metrics["innerWidth"], f"Mobile horizontal overflow: {metrics}"
        assert metrics["panelLeft"] >= 0 and metrics["panelRight"] <= metrics["innerWidth"] + 1, f"Panel overflow: {metrics}"
        mobile.close()
    finally:
        ctx.close()

    assert not errors, f"Unexpected browser errors: {errors}"


def test_local_ai_proxy_blocks_ssrf_and_demo_mode(tmp_path):
    """Loopback AI bridge rejects non-loopback URLs (SSRF) and is disabled with 403 in demo mode."""
    import urllib.error
    import urllib.request

    root = tmp_path / "demo_root"
    (root / "projects").mkdir(parents=True)

    # 1. Local mode: rejects external host in /api/ai/local/chat and /api/ai/local/models
    srv_local = UIServer(("127.0.0.1", 0), make_handler(App(root, demo_mode=False)))
    threading.Thread(target=srv_local.serve_forever, daemon=True).start()
    base_local = f"http://127.0.0.1:{srv_local.server_address[1]}"
    try:
        req = urllib.request.Request(
            base_local + "/api/ai/local/chat",
            data=json.dumps({"endpoint": "https://evil.example/v1/chat/completions", "payload": {}}).encode(),
            headers={"Content-Type": "application/json", "Origin": base_local, "X-PitOpt": "1"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 400
    finally:
        srv_local.shutdown()
        srv_local.server_close()

    # 2. Demo mode: returns 403 on both /api/ai/local/models and /api/ai/local/chat
    srv_demo = UIServer(("127.0.0.1", 0), make_handler(App(root, demo_mode=True)))
    threading.Thread(target=srv_demo.serve_forever, daemon=True).start()
    base_demo = f"http://127.0.0.1:{srv_demo.server_address[1]}"
    try:
        for path, method in (("/api/ai/local/models", "GET"), ("/api/ai/local/chat", "POST")):
            req = urllib.request.Request(
                base_demo + path,
                data=b'{"endpoint":"http://127.0.0.1:11434/v1/chat/completions","payload":{}}' if method == "POST" else None,
                headers={"Content-Type": "application/json", "Origin": base_demo, "X-PitOpt": "1"},
                method=method,
            )
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=5)
            assert exc.value.code == 403
    finally:
        srv_demo.shutdown()
        srv_demo.server_close()
