# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""WP-23 (DMO-02): Demo-mode UI gating, honest sidebar loading, study-case warnings, and EN parity."""
from __future__ import annotations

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
DICT = json.loads((STATIC / "i18n/en.json").read_text())

LEAKED_ID = re.compile(
    r"\b(?:belum|dan|dari|untuk|dengan|hasil|sudah|tidak|bisa|satu|proyek|skenario|ringkasan|desain|"
    r"rencana|parameter|sektor|blok|dipakai|dipilih|muncul|permukaan|terbaca|sintetis|bawah|sebagai|pada|"
    r"setiap|kosong|lebar|tinggi|sudut|pilih|diisi|otomatis|secara|berdasarkan|tambang|laporan|perlu|ubah|hapus|"
    r"jalankan|simpan|paket|berkas|peringatan|asumsi|muat|unggah|kelola|hanya|lokal|sesi)\b",
    re.IGNORECASE,
)


def test_demo_gating_i18n_and_helper_contracts():
    util_js = (STATIC / "js/util.js").read_text()
    app_js = (STATIC / "js/app.js").read_text()
    common_js = (STATIC / "js/views/common.js").read_text()
    params_js = (STATIC / "js/views/params.js").read_text()
    misc_js = (STATIC / "js/views/misc.js").read_text()
    pitbypit_js = (STATIC / "js/views/pitbypit.js").read_text()
    design_ui_js = (STATIC / "js/design/ui.js").read_text()
    design_ekspor_js = (STATIC / "js/views/design_ekspor.js").read_text()

    assert "export function localOnly" in util_js and "export const isDemo" in util_js
    assert 't("Pakai data Anda →")' in app_js
    assert "if (S.loading)" in app_js
    assert "demo-warnings" in common_js
    assert "if (isDemo()) return;" in params_js
    assert "localOnly" in misc_js and "localOnly" in pitbypit_js
    assert "localOnly" in design_ui_js and "localOnly" in design_ekspor_js

    required_keys = [
        "Pakai data Anda →",
        "Demo vs Lokal",
        "Hanya di sesi ini — tidak disimpan",
        "Simpan sebagai skenario…",
        "Peringatan studi kasus ({#}) — normal untuk dataset sintetis",
        "ilustrasi studi kasus",
        "Penjelasan tiap peringatan →",
        "Lihat rincian {#} peringatan studi kasus",
        "Hasil di demo sudah dihitung sebelumnya",
        "LOKAL SAJA",
        "Mode demo bersifat baca-saja untuk parameter optimasi.",
        "Unduhan satuan aktif di demo; pembuatan arsip ZIP hanya tersedia di instalasi lokal.",
    ]
    missing = [k for k in required_keys if k not in DICT]
    assert not missing, f"Missing demo gating keys in en.json: {missing}"


def _build_site(tmp_path_factory, *, demo_mode: bool):
    src = ROOT / ".pytest_runs/example_tin"
    if not src.exists():
        pytest.skip("generated example_tin run missing")
    root = tmp_path_factory.mktemp("demo_gating_demo" if demo_mode else "demo_gating_local")
    project = root / "projects" / "example_tin"
    shutil.copytree(ROOT / "projects/example_tin", project, ignore=shutil.ignore_patterns("outputs", "out"))
    raw = yaml.safe_load((project / "project.yaml").read_text())
    raw["output"] = {"directory": "out"}
    (project / "project.yaml").write_text(yaml.safe_dump(raw))
    shutil.copytree(src, project / "out")

    server = UIServer(("127.0.0.1", 0), make_handler(App(root, demo_mode=demo_mode)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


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


@pytest.fixture(scope="module")
def demo_server(tmp_path_factory):
    server, url = _build_site(tmp_path_factory, demo_mode=True)
    yield url
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def local_server(tmp_path_factory):
    server, url = _build_site(tmp_path_factory, demo_mode=False)
    yield url
    server.shutdown()
    server.server_close()


def test_demo_mode_locks_local_only_controls_with_zero_403_and_clean_en(browser, demo_server):
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    forbidden = []
    problems = []
    pg.on("response", lambda r: forbidden.append(f"{r.status} {r.url}") if r.status == 403 else None)
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script("localStorage.removeItem('pitopt-lang'); localStorage.setItem('pitopt-scenario-v2','example_tin/project')")
    try:
        pg.goto(demo_server + "/demo")
        pg.wait_for_selector("nav.side")
        pg.wait_for_selector(".kpi")

        # 1. Header: Manage locked with 🔒; right CTA localized in EN via t(...)
        manage = pg.locator("header button[data-locked-act='manage']")
        assert manage.count() == 1 and manage.is_disabled()
        assert "🔒" in manage.inner_text()
        assert pg.locator("header button[data-act='manage']").count() == 0
        own_btn = pg.locator("header button[data-go='unggah']")
        assert own_btn.inner_text().strip() == "Use your own data →"

        # 2. Summary: study-case warning banner collapsed & explained in EN
        warn_box = pg.locator(".demo-warnings")
        assert warn_box.count() == 1
        assert "Study-case warnings" in warn_box.inner_text()
        assert "not an application error" in warn_box.inner_text()
        details = warn_box.locator("details.demo-warn-details")
        assert details.get_attribute("open") is None
        details.locator("summary").click()
        assert details.get_attribute("open") is not None

        # 3. 03 Parameter: inputs disabled, action buttons locked with 🔒, zero /api/derive 403
        pg.evaluate("location.hash = '#/parameter'")
        pg.wait_for_selector("main h1:has-text('Parameters')")
        pg.wait_for_timeout(300)
        assert pg.locator("main input:not([disabled]), main select:not([disabled])").count() == 0
        for act in ("pDup", "pSave", "pRun"):
            assert pg.locator(f"main button[data-act='{act}']").count() == 0
            btn = pg.locator(f"main button[data-locked-act='{act}']")
            assert btn.count() == 1 and btn.is_disabled()
            assert "🔒" in btn.inner_text()
            assert btn.get_attribute("title")

        # 4. 04 Jalankan: Run locked with 🔒, local-only notice shown, Log run modal works
        pg.evaluate("location.hash = '#/jalankan'")
        pg.wait_for_selector("main h1:has-text('Run')")
        pg.wait_for_timeout(300)
        assert pg.locator("main button[data-act='runCurrent']").count() == 0
        run_locked = pg.locator("main button[data-locked-act='runCurrent']")
        assert run_locked.count() == 1 and run_locked.is_disabled()
        assert "🔒" in run_locked.inner_text()
        assert "Demo results are precomputed" in pg.inner_text("main")
        pg.click("main .demo-run-notice button[data-act='showLog']")
        pg.wait_for_selector("#modal")
        pg.click("#modal button[data-act='closeModal']")

        # 5. 05 Pit by Pit & Pit Final: in-memory preview works, rerun RF locked with 🔒
        for route in ("pit-by-pit", "pit-final"):
            pg.evaluate(f"location.hash = '#/{route}'")
            pg.wait_for_selector("table.t button[data-act='pickFinal']")
            pg.locator("table.t button[data-act='pickFinal']").first.click()
            pg.wait_for_selector("main button[data-locked-act='rerunFinal']")
            rerun_locked = pg.locator("main button[data-locked-act='rerunFinal']")
            assert rerun_locked.is_disabled() and "🔒" in rerun_locked.inner_text()
            assert pg.locator("main button[data-act='rerunFinal']").count() == 0
            pg.click("main button[data-act='cancelPick']")

        # 6. 06 Desain Detail: session-only badge, Save As locked, Generate works in-memory, dExport locked
        pg.evaluate("location.hash = '#/d-ramp'")
        pg.wait_for_selector("input[data-path='ramp.width_m']")
        assert "Session only — not saved" in pg.inner_text("main")
        pg.fill("input[data-path='ramp.width_m']", "22")
        pg.keyboard.press("Tab")
        pg.wait_for_selector("main button[data-locked-act='dSaveAs']", timeout=10000)
        save_as_locked = pg.locator("main button[data-locked-act='dSaveAs']")
        assert save_as_locked.is_disabled() and "🔒" in save_as_locked.inner_text()
        assert pg.locator("main button[data-act='dSaveAs']").count() == 0

        pg.evaluate("location.hash = '#/d-generate'")
        pg.wait_for_selector(".pagehead button[data-act='dGenerate']")
        assert "Session only — not saved" in pg.inner_text("main")
        pg.click(".pagehead button[data-act='dGenerate']")
        pg.wait_for_selector("#d3d.js-plotly-plot canvas", timeout=60000)

        pg.evaluate("location.hash = '#/d-ekspor'")
        pg.wait_for_selector("main button[data-locked-act='dExport']")
        d_export_locked = pg.locator("main button[data-locked-act='dExport']")
        assert d_export_locked.is_disabled() and "🔒" in d_export_locked.inner_text()
        assert pg.locator("main button[data-act='dExport']").count() == 0

        # 7. 09 Ekspor: ZIP buttons locked with 🔒, individual download links stay active
        pg.evaluate("location.hash = '#/ekspor'")
        pg.wait_for_selector("main button[data-locked-act='package']")
        for act in ("packageSel", "package"):
            btn = pg.locator(f"main button[data-locked-act='{act}']")
            assert btn.count() == 1 and btn.is_disabled() and "🔒" in btn.inner_text()
            assert pg.locator(f"main button[data-act='{act}']").count() == 0
        assert pg.locator("main a[data-act='download']").count() >= 1

        # 8. Check zero Indonesian leaks & zero missing i18n keys on inspected screens in EN
        for route in ("ringkasan", "parameter", "jalankan", "pit-by-pit", "d-ekspor", "ekspor", "unggah"):
            pg.evaluate(f"location.hash = '#/{route}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(250)
            visible = pg.evaluate("""(() => {
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('pre').forEach(el => el.remove());
                return clone.innerText;
            })()""")
            assert not LEAKED_ID.search(visible), f"Leaked ID on demo/{route}: {LEAKED_ID.findall(visible)}"
            missing = pg.evaluate("[...window.__pitopt.i18n.missing]")
            assert not missing, f"Missing i18n keys on demo/{route}: {missing}"
            pg.evaluate("window.__pitopt.i18n.missing.clear()")

        # 9. Switch to ID: study-case banner and header CTA translate cleanly
        pg.click("button[data-act='lang'][data-v='id']")
        pg.wait_for_timeout(250)
        assert pg.locator("header button[data-go='unggah']").inner_text().strip() == "Pakai data Anda →"
        pg.evaluate("location.hash = '#/ringkasan'")
        pg.wait_for_selector(".demo-warnings")
        assert "Peringatan studi kasus" in pg.locator(".demo-warnings").inner_text()

        assert not forbidden, f"Unexpected 403 responses in demo mode: {forbidden}"
        assert not problems, problems
    finally:
        pg.close()


def test_sidebar_shows_loading_indicator_instead_of_not_yet_while_fetching(browser, demo_server):
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    pg.add_init_script("""
        localStorage.removeItem('pitopt-lang');
        localStorage.setItem('pitopt-scenario-v2', 'example_tin/project');
        window.__releaseResults = null;
        const origFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
            const url = typeof input === 'string' ? input : input.url;
            if (url.includes('/api/results')) {
                return new Promise((resolve) => {
                    window.__releaseResults = () => resolve(origFetch(input, init));
                });
            }
            return origFetch(input, init);
        };
    """)
    try:
        pg.goto(demo_server + "/demo", wait_until="domcontentloaded")
        pg.wait_for_function("() => typeof window.__releaseResults === 'function'", timeout=15000)
        pg.wait_for_selector("nav.side")
        side_text = pg.inner_text("nav.side")
        assert "…" in side_text
        assert "not yet" not in side_text.lower()
        assert "belum" not in side_text.lower()
        pg.evaluate("window.__releaseResults()")
        pg.wait_for_selector(".kpi", timeout=15000)
        assert "OK" in pg.inner_text("nav.side")
    finally:
        pg.close()


def test_local_mode_keeps_all_controls_enabled_and_shows_zero_lock_badges(browser, local_server):
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('pitopt-lang','en'); localStorage.setItem('pitopt-scenario-v2','example_tin/project')")
    try:
        pg.goto(local_server)
        pg.wait_for_selector("nav.side")
        pg.wait_for_selector(".kpi")

        assert pg.locator("[data-demo-locked], .demo-locked").count() == 0
        assert "🔒" not in pg.inner_text("body")
        assert pg.locator(".demo-warnings").count() == 0
        assert pg.locator("header button[data-act='manage']").is_enabled()
        assert pg.locator("header button[data-act='package']").is_enabled()

        pg.evaluate("location.hash = '#/parameter'")
        pg.wait_for_selector("main button[data-act='pRun']")
        assert pg.locator("main button[data-act='pDup']").is_enabled()
        assert pg.locator("main button[data-act='pRun']").is_enabled()
        assert pg.locator("[data-demo-locked]").count() == 0

        pg.evaluate("location.hash = '#/jalankan'")
        pg.wait_for_selector("main button[data-act='runCurrent']")
        assert pg.locator("main button[data-act='runCurrent']").is_enabled()

        pg.evaluate("location.hash = '#/ekspor'")
        pg.wait_for_selector("main button[data-act='package']")
        assert pg.locator("main button[data-act='package']").is_enabled()
        assert "🔒" not in pg.inner_text("body")
        assert not problems, problems
    finally:
        pg.close()


def test_head_requests_return_200_with_empty_body(demo_server):
    import urllib.request

    for path in ("/", "/api/meta"):
        req = urllib.request.Request(demo_server + path, method="HEAD")
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200
            assert int(resp.headers.get("Content-Length", "0")) > 0
            assert resp.read() == b""

