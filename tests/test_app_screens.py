# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Every screen of the app, in a real browser, on every commodity the suite runs: tin (per cent by mass), gold
(g/t, per ounce), rare earths (ppm, per kilogram, classes and domains) and mineral sands (volume per cent,
strips). Each screen must load without a script error, and the numbers the summary shows must be the numbers
the engine wrote — read back off the page and parsed, not assumed from the template.

Needs Playwright with Chromium; skipped where it is not installed.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
from pathlib import Path

import pytest
import yaml

sync_api = pytest.importorskip("playwright.sync_api")

from pitopt.ui.server import App, UIServer, make_handler  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / ".pytest_runs"
PROJECTS = ["example_tin", "gold_oz", "ree_ppm", "sands_vol"]
SCREENS = ["ringkasan", "pit-by-pit", "pit-final", "pushback", "rencana", "desain", "blok", "sensitivitas", "3d",
           "parameter", "data", "qa", "jalankan", "bandingkan", "ekspor", "unggah"]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    if not all((RUNS / p).exists() for p in PROJECTS):
        pytest.skip("generated runs missing")
    root = tmp_path_factory.mktemp("app")
    for name in PROJECTS:
        target = root / "projects" / name
        source = ROOT / "projects/example_tin" if name == "example_tin" else RUNS / "_src" / name
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("outputs", "out"))
        yml = target / "project.yaml"
        raw = yaml.safe_load(yml.read_text())
        raw.setdefault("output", {})["directory"] = "out"
        yml.write_text(yaml.safe_dump(raw))
        shutil.copytree(RUNS / name, target / "out")
    server = UIServer(("127.0.0.1", 0), make_handler(App(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", root
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--disable-gpu", "--disable-dev-shm-usage"])
        except Exception as exc:                                  # noqa: BLE001 — no browser installed here
            pytest.skip(f"chromium unavailable: {exc}")
        yield b
        b.close()


def open_project(browser, url: str, project: str):
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script(f"localStorage.setItem('pitopt-scenario-v2','{project}/project'); localStorage.setItem('pitopt-lang','id')")
    pg.goto(url)
    pg.wait_for_selector("nav.side")
    return pg


def number(text: str) -> float:
    """An Indonesian-formatted number off the page: '1.234,56' -> 1234.56, '−3,5' -> -3.5."""
    t = text.strip().replace("−", "-").replace(".", "").replace(",", ".")
    return float(re.search(r"-?\d+(?:\.\d+)?", t).group())


@pytest.mark.parametrize("project", PROJECTS)
def test_every_screen_loads_without_a_script_error(browser, site, project):
    url, _ = site
    pg = open_project(browser, url, project)
    try:
        for screen in SCREENS:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(500)
            assert pg.inner_text("main h1").strip(), f"{project}/{screen} has no title"
            assert "Gagal" not in pg.inner_text("main h1"), f"{project}/{screen}"
        assert not pg.problems, f"{project}: {pg.problems}"
    finally:
        pg.close()


@pytest.mark.parametrize("project", PROJECTS)
def test_the_summary_shows_exactly_what_the_engine_computed(browser, site, project):
    url, root = site
    doc = json.loads(next((root / "projects" / project / "out").glob("*_results.json")).read_text())
    k = doc["kpis"]
    pg = open_project(browser, url, project)
    try:
        pg.evaluate("location.hash = '#/ringkasan'")
        pg.wait_for_selector(".kpi")
        cards = pg.evaluate("""[...document.querySelectorAll('.kpi')].map(c => ({
            k: c.querySelector('.k').textContent.trim(),
            v: [...c.querySelector('.v').childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim()}))""")
        shown = {c["k"]: c["v"] for c in cards}
        expected = {"Nilai tak terdiskonto": k["value_undiscounted"] / 1e6, "NPV rencana": k["npv_plan"] / 1e6,
                    "NPV best case": k["npv_best"] / 1e6, "NPV worst case": k["npv_worst"] / 1e6,
                    "Rock": k["rock_t"] / 1e6, "Umpan (ore)": k["ore_t"] / 1e6, "Waste": k["waste_t"] / 1e6,
                    "Kedalaman maks": k["max_depth_m"]}
        for label, value in expected.items():
            assert label in shown, f"{project}: no '{label}' card"
            decimals = 0 if label == "Kedalaman maks" else 2
            assert number(shown[label]) == pytest.approx(round(value, decimals), abs=10 ** -decimals / 2 + 1e-9), \
                f"{project} {label}: page {shown[label]!r} vs engine {value}"
        for name, product in k["products"].items():
            if name in shown:
                assert number(shown[name]) == pytest.approx(round(product["tonnes"]), abs=0.5), f"{project} {name}"
        assert not pg.problems, pg.problems
    finally:
        pg.close()


@pytest.mark.parametrize("project", PROJECTS)
def test_the_pit_by_pit_table_lists_every_shell(browser, site, project):
    url, root = site
    doc = json.loads(next((root / "projects" / project / "out").glob("*_results.json")).read_text())
    pg = open_project(browser, url, project)
    try:
        pg.evaluate("location.hash = '#/pit-by-pit'")
        pg.wait_for_selector("table.t")
        pg.wait_for_timeout(400)
        text = pg.inner_text("main")
        for row in doc["pit_by_pit"]:
            assert f"{row['rf']:.2f}".replace(".", ",") in text, f"{project}: RF {row['rf']} missing"
        assert not pg.problems, pg.problems
    finally:
        pg.close()


def test_the_3d_studio_draws_layers_blocks_and_a_section(browser, site):
    url, root = site
    app = App(root)
    df = app.block_table("example_tin", "project")
    meta = app.block_meta("example_tin", "project")
    key = next(a["key"] for a in meta["attrs"] if a["type"] == "numeric")
    got = app.blocks3d("example_tin", "project", key)
    assert len(got["cell"]) == len(got["values"]) == len(got["in_pit"]) == len(df) == len(set(got["cell"]))
    assert 0 <= min(got["cell"]) and max(got["cell"]) < meta["nx"] * meta["ny"] * meta["nz"]
    with pytest.raises(ValueError):
        app.blocks3d("example_tin", "project", "no_such_attribute")

    pg = open_project(browser, url, "example_tin")
    try:
        pg.evaluate("location.hash = '#/3d'")
        pg.wait_for_selector("#s3-stage")
        if not pg.evaluate("import('/static/js/studio3d.js').then((m) => m.hasWebGL())"):
            pytest.skip("no WebGL in this browser")
        pg.wait_for_selector("#s3-msg", state="hidden")
        pg.check("#s3on-blk")
        pg.wait_for_function("document.querySelector('[data-layer=blk] .s3d-lmeta').textContent !== ''")
        assert number(pg.inner_text("[data-layer=blk] .s3d-lmeta")) == sum(
            p and v is not None for p, v in zip(got["in_pit"], got["values"]))
        pg.click("#s3gone-surf")
        assert not pg.query_selector("[data-layer=surf]")
        pg.click("#s3back-surf")
        assert pg.is_checked("#s3on-surf")
        pg.click("#s3b-section")
        pg.wait_for_selector(".s3d-stage.flat .s3d-rx")
        assert "Az 90°" in pg.inner_text("#s3-hud")
        assert not pg.problems, pg.problems
    finally:
        pg.close()


def test_quick_pit_estimation_one_screen_flow(browser, tmp_path):
    """1-screen Quick Pit Estimation: sample/CSV -> instant pre-validation & RAM -> run -> KPI & 3D preview."""
    src = ROOT / "projects" / "example_tin"
    if not src.exists():
        pytest.skip("example_tin project missing")
    shutil.copytree(src, tmp_path / "projects" / "example_tin", ignore=shutil.ignore_patterns("outputs", "out"))
    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    pg = open_project(browser, url, "example_tin")
    try:
        pg.click("nav.side a[data-go='unggah']")
        pg.wait_for_url("**/#/unggah")
        pg.wait_for_timeout(300)
        pg.wait_for_selector("main h1")
        assert "Estimasi Pit Cepat" in pg.inner_text("main h1")

        # 1. Load sample dataset -> instant pre-validation & RAM estimate
        pg.select_option("#q-sample", "example_tin")
        pg.click("button[data-act='qUseSample']")
        pg.wait_for_selector("button[data-act='qRun']:not([disabled])", timeout=15000)
        pre_text = pg.inner_text("main")
        assert "Estimasi RAM solver" in pre_text
        assert "Kisi reguler" in pre_text

        # 2. Adjust slope angle -> RAM estimate recalculates cleanly
        slope_input = pg.locator("input[data-path='slope_angle']")
        slope_input.fill("42")
        slope_input.dispatch_event("change")
        pg.wait_for_timeout(300)

        # 3. Run optimization on the same 1-screen view -> KPI summary & 3D preview
        pg.click("button[data-act='qRun']")
        pg.wait_for_selector("#quick-plot3d", timeout=90000)
        pg.wait_for_selector(".kpi", timeout=15000)
        assert "#/unggah" in pg.url or pg.evaluate("location.hash") == "#/unggah"

        kpi_text = pg.inner_text("main").lower()
        for label in ("NPV rencana", "Nilai tak terdiskonto", "Rock", "Umpan (ore)", "Waste", "Kedalaman maks"):
            assert label.lower() in kpi_text, f"Missing KPI card: {label}"

        # 4. Full Setup tab remains accessible
        pg.click("button[data-act='wMode'][data-v='full']")
        pg.wait_for_selector("main h1")
        assert "Proyek baru" in pg.inner_text("main h1")

        assert not pg.problems, pg.problems
    finally:
        pg.close()
        server.shutdown()


def test_all_23_screens_switch_id_en_cleanly_without_leaked_strings(browser, site):
    """Every one of the 23 views translates cleanly in EN, switches ID <-> EN live, and leaves zero missing keys."""
    url, _ = site
    all_23 = [
        "data", "qa", "parameter", "jalankan", "ringkasan", "pit-by-pit", "pit-final", "pushback",
        "rencana", "desain", "blok", "sensitivitas", "d-sumber", "d-sektor", "d-ramp", "d-generate",
        "d-validasi", "d-penampang", "d-ekspor", "3d", "bandingkan", "ekspor", "unggah",
    ]
    leaked_id = re.compile(
        r"\b(?:belum|dan|dari|untuk|dengan|hasil|sudah|tidak|bisa|satu|proyek|skenario|ringkasan|desain|"
        r"rencana|parameter|sektor|blok|dipakai|dipilih|muncul|permukaan|terbaca|sintetis|bawah|sebagai|pada|"
        r"setiap|kosong|lebar|tinggi|sudut|pilih|diisi|otomatis|secara|berdasarkan|tambang|laporan|perlu|ubah|hapus|"
        r"selisih|jarak|ukuran|jumlah|nilai|kadar|umpan|batuan|bijih|dinding|kemiringan|garis|penampang|irisan|"
        r"warna|putar|berhenti|tujuan|dalam|luar|tanpa|atau|yang|akan|jika|bila|hanya|lain|baru|lama|"
        r"jalankan|simpan|batal|kembali|lanjut|buka|lihat|unduh|paket|berkas|jenis|tabel|grafik|peta|skala|"
        r"masalah|peringatan|asumsi|dokumen|galian|tertinggal|dilusi|tercuram|terukur|terdiskonto|rata|"
        r"jalur|tepi|tingkat|seragam|praktis|dampak|ambang|penjumlahan|sisa|hitung|kelola|berjalan|selesai|"
        r"gagal|muat|unggah|contoh|sumber|langkah|tahap|wajib|opsional|catatan)\b",
        re.IGNORECASE,
    )
    leaked_en = re.compile(
        r"\b(?:summary|parameters|validation|reconciliation|sensitivity|compare|export|upload|block model|"
        r"run optimisation|generate design|cancel|manage|scenario|project|not run yet)\b",
        re.IGNORECASE,
    )

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('pitopt-scenario-v2','example_tin/project'); localStorage.setItem('pitopt-lang','en')")
    pg.goto(url)
    pg.wait_for_selector("nav.side")
    try:
        # Generate detailed design so d-generate, d-validasi, d-penampang, d-ekspor, d-ramp render full content.
        pg.evaluate("location.hash = '#/d-generate'")
        pg.wait_for_selector(".pagehead button[data-act='dGenerate']")
        pg.click(".pagehead button[data-act='dGenerate']")
        pg.wait_for_selector("#d3d canvas.s3d-canvas", timeout=60000)
        pg.wait_for_timeout(400)

        for screen in all_23:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(400)
            if screen == "d-generate":
                pg.click("main button[data-act='dTab'][data-k='val']")
                pg.wait_for_timeout(200)
            if screen == "d-ekspor":
                pg.click("button[data-act='dExport']")
                pg.wait_for_timeout(500)
            # Strip <pre> blocks (raw engine logs / JSON provenance) before checking UI copy.
            visible = pg.evaluate("""(() => {
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('pre').forEach(el => el.remove());
                return clone.innerText;
            })()""")
            assert not leaked_id.search(visible), f"Leaked Indonesian text on {screen}: {leaked_id.findall(visible)}"
            missing = pg.evaluate("""(() => {
                const titles = new Set((window.__pitopt.S.projects || []).map(p => p.title));
                return [...window.__pitopt.i18n.missing].filter(k => !titles.has(k.split(" · ")[0]));
            })()""")
            assert not missing, f"Missing i18n keys on {screen}: {missing}"
            pg.evaluate("window.__pitopt.i18n.missing.clear()")

        # Live ID <-> EN switching across representative views.
        for screen, en_title, id_title in (
            ("ringkasan", "Results summary", "Ringkasan hasil"),
            ("desain", "Design", "Desain"),
            ("d-validasi", "Validation & Reconciliation", "Validasi & Rekonsiliasi"),
            ("unggah", "Quick Pit Estimation", "Estimasi Pit Cepat"),
        ):
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            assert pg.inner_text("main h1").strip() == en_title
            pg.click("button[data-act='lang'][data-v='id']")
            pg.wait_for_timeout(250)
            assert pg.inner_text("main h1").strip() == id_title
            id_text = pg.evaluate("""(() => {
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('pre, select, .num, .tagc').forEach(el => el.remove());
                return clone.innerText;
            })()""")
            assert not leaked_en.search(id_text), f"Leaked English text on {screen} in ID mode: {leaked_en.findall(id_text)}"
            pg.click("button[data-act='lang'][data-v='en']")
            pg.wait_for_timeout(250)
            assert pg.inner_text("main h1").strip() == en_title

        # Multi-commodity EN check (gold_oz, ree_ppm, sands_vol)
        for project in ("gold_oz", "ree_ppm", "sands_vol"):
            pg.select_option("#proyek", project)
            pg.wait_for_timeout(400)
            for screen in ("ringkasan", "pit-by-pit", "pushback", "qa", "data"):
                pg.evaluate(f"location.hash = '#/{screen}'")
                pg.wait_for_selector("main h1")
                pg.wait_for_timeout(300)
                visible = pg.evaluate("""(() => {
                    const clone = document.body.cloneNode(true);
                    clone.querySelectorAll('pre').forEach(el => el.remove());
                    return clone.innerText;
                })()""")
                assert not leaked_id.search(visible), f"Leaked Indonesian text on {project}/{screen}: {leaked_id.findall(visible)}"
                missing = pg.evaluate("""(() => {
                    const titles = new Set((window.__pitopt.S.projects || []).map(p => p.title));
                    return [...window.__pitopt.i18n.missing].filter(k => !titles.has(k.split(" · ")[0]));
                })()""")
                assert not missing, f"Missing i18n keys on {project}/{screen}: {missing}"
                pg.evaluate("window.__pitopt.i18n.missing.clear()")

        assert not pg.problems, pg.problems
    finally:
        pg.close()


ALL_23_SCREENS = [
    "data", "qa", "parameter", "jalankan", "ringkasan", "pit-by-pit", "pit-final", "pushback",
    "rencana", "desain", "blok", "sensitivitas", "d-sumber", "d-sektor", "d-ramp", "d-generate",
    "d-validasi", "d-penampang", "d-ekspor", "3d", "bandingkan", "ekspor", "unggah",
]


@pytest.mark.parametrize("width,height", [(375, 812), (768, 1024), (1440, 900)])
def test_responsive_viewports_no_horizontal_overflow(browser, site, width, height):
    """Every screen renders without horizontal page/nav/header/table/canvas overflow at 375px, 768px, and 1440px."""
    url, _ = site
    pg = browser.new_page(viewport={"width": width, "height": height})
    pg.set_default_timeout(45000)
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('pitopt-scenario-v2','example_tin/project'); localStorage.setItem('pitopt-lang','en')")
    pg.goto(url)
    pg.wait_for_selector("nav.side")
    try:
        # Ensure detailed design exists so d-generate, d-validasi, d-penampang, d-ekspor, d-ramp render full tables/canvases.
        pg.evaluate("location.hash = '#/d-generate'")
        pg.wait_for_selector(".pagehead button[data-act='dGenerate']")
        pg.click(".pagehead button[data-act='dGenerate']")
        pg.wait_for_selector("#d3d canvas.s3d-canvas", timeout=60000)
        pg.wait_for_timeout(400)

        for screen in ALL_23_SCREENS:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(450)
            metrics = pg.evaluate("""() => {
                const doc = document.documentElement;
                const hdr = document.querySelector('header.top');
                const nav = document.querySelector('nav.side');
                const hRect = hdr ? hdr.getBoundingClientRect() : null;
                const nRect = nav ? nav.getBoundingClientRect() : null;
                const badTables = [...document.querySelectorAll('table.t')].filter(t => {
                    const p = t.parentElement;
                    const pStyle = p ? getComputedStyle(p) : null;
                    const scrollable = pStyle && (pStyle.overflowX === 'auto' || pStyle.overflowX === 'scroll' || pStyle.overflow === 'auto' || pStyle.overflow === 'scroll');
                    const r = (scrollable ? p : t).getBoundingClientRect();
                    return r.right > doc.clientWidth + 1;
                }).map(t => t.innerText.slice(0, 40));
                const badCanvases = [...document.querySelectorAll('canvas')].filter(c => {
                    const p = c.parentElement;
                    const pStyle = p ? getComputedStyle(p) : null;
                    const scrollable = pStyle && (pStyle.overflowX === 'auto' || pStyle.overflowX === 'scroll' || pStyle.overflow === 'auto' || pStyle.overflow === 'scroll');
                    const r = (scrollable ? p : c).getBoundingClientRect();
                    return r.width > 0 && r.right > doc.clientWidth + 1;
                }).map(c => c.id || c.className);
                return {
                    scrollWidth: doc.scrollWidth,
                    clientWidth: doc.clientWidth,
                    headerRight: hRect ? hRect.right : 0,
                    navRight: nRect ? nRect.right : 0,
                    navWidth: nRect ? nRect.width : 0,
                    badTables,
                    badCanvases,
                };
            }""")
            assert metrics["scrollWidth"] <= metrics["clientWidth"], (
                f"{width}x{height} {screen}: horizontal overflow scrollWidth={metrics['scrollWidth']} > clientWidth={metrics['clientWidth']}"
            )
            assert metrics["headerRight"] <= metrics["clientWidth"] + 1, (
                f"{width}x{height} {screen}: header overflows ({metrics['headerRight']} > {metrics['clientWidth']})"
            )
            assert metrics["navRight"] <= metrics["clientWidth"] + 1, (
                f"{width}x{height} {screen}: nav overflows ({metrics['navRight']} > {metrics['clientWidth']})"
            )
            assert not metrics["badTables"], f"{width}x{height} {screen}: unwrapped overflowing tables {metrics['badTables']}"
            assert not metrics["badCanvases"], f"{width}x{height} {screen}: overflowing canvases {metrics['badCanvases']}"

            if width == 1440 and screen == "d-sektor":
                cols = pg.evaluate("getComputedStyle(document.querySelector('.dd-cols3')).gridTemplateColumns.split(' ').length")
                assert cols == 3, f"Desktop 1440 d-sektor should keep 3-panel layout, got {cols} columns"
                assert metrics["navWidth"] < 70, f"Desktop 1440 d-sektor rail should stay < 70px, got {metrics['navWidth']}"

        assert not pg.problems, pg.problems
    finally:
        pg.close()


def test_wcag_accessibility_aria_focus_and_contrast(browser, site):
    """ARIA roles/labels, keyboard :focus-visible navigation, and WCAG 2.2 AA (>=4.5:1) contrast in light & dark themes."""
    url, _ = site
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(45000)
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('pitopt-scenario-v2','example_tin/project'); localStorage.setItem('pitopt-lang','en'); localStorage.removeItem('pitopt-theme')")
    pg.goto(url)
    pg.wait_for_selector("nav.side")
    try:
        # 1. Contrast checks in both light and dark themes on multiple screens
        for theme in ("light", "dark"):
            pg.evaluate(f"document.documentElement.dataset.theme = '{'dark' if theme == 'dark' else ''}'")
            pg.evaluate("location.hash = '#/pit-by-pit'")
            pg.wait_for_selector("table.t")
            pg.wait_for_timeout(300)

            contrast_failures = pg.evaluate("""() => {
                const parse = (c) => {
                    const m = c.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
                    return m ? [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])] : null;
                };
                const blend = (fg, bg) => {
                    const a = fg[3];
                    return [fg[0]*a + bg[0]*(1-a), fg[1]*a + bg[1]*(1-a), fg[2]*a + bg[2]*(1-a)];
                };
                const lum = ([r, g, b]) => {
                    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
                    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
                };
                const ratio = (c1, c2) => {
                    const l1 = lum(c1), l2 = lum(c2);
                    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                };
                const bgOf = (el) => {
                    let cur = el;
                    while (cur) {
                        const c = parse(getComputedStyle(cur).backgroundColor);
                        if (c && c[3] > 0.05) return c.slice(0, 3);
                        cur = cur.parentElement;
                    }
                    return parse(getComputedStyle(document.body).backgroundColor).slice(0, 3);
                };
                const selectors = [
                    'body', 'main h1', '.muted', '.faint', '.navh', '.nav .no',
                    '.nav.active', '.btn.primary', '.tabs button.on',
                    '.pill.ok', '.pill.warn', '.pill.bad', '.pill.mute',
                    'table.t tr.dim td', '.tagc.info', '.tagc.asumsi',
                ];
                const fails = [];
                for (const sel of selectors) {
                    for (const el of document.querySelectorAll(sel)) {
                        const st = getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || el.offsetParent === null) continue;
                        if (!el.innerText.trim()) continue;
                        const fg = parse(st.color);
                        const bg = bgOf(el);
                        if (!fg || !bg) continue;
                        const eff = fg[3] < 1 ? blend(fg, bg) : fg.slice(0, 3);
                        const r = ratio(eff, bg);
                        if (r < 4.5) fails.push({ sel, text: el.innerText.trim().slice(0, 25), ratio: Number(r.toFixed(2)), fg: st.color, bg });
                    }
                }
                return fails;
            }""")
            assert not contrast_failures, f"{theme} theme WCAG AA contrast failures (<4.5:1): {contrast_failures}"

        # 2. Check .ve.one & .badge contrast on 3d / d-sumber in dark mode as well
        pg.evaluate("document.documentElement.dataset.theme = 'dark'; location.hash = '#/3d'")
        pg.wait_for_selector("main h1")
        pg.click(".pagehead .tabs button[data-v='1']")
        pg.wait_for_timeout(250)
        ve_contrast = pg.evaluate("""() => {
            const el = document.querySelector('.ve.one');
            if (!el) return 99;
            const parse = (c) => c.match(/\\d+/g).slice(0, 3).map(Number);
            const lum = ([r, g, b]) => {
                const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
                return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
            };
            const st = getComputedStyle(el);
            const l1 = lum(parse(st.color)), l2 = lum(parse(st.backgroundColor));
            return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
        }""")
        assert ve_contrast >= 4.5, f".ve.one contrast in dark mode {ve_contrast:.2f} < 4.5"

        # 3. ARIA roles, labels, and keyboard focusability across interactive screens
        for screen in ("pushback", "blok", "sensitivitas", "unggah", "d-sektor", "d-generate"):
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(300)
            a11y = pg.evaluate("""() => {
                const nav = document.querySelector('nav.side');
                const navActive = document.querySelector('nav.side a.active[aria-current="page"]');
                const navNoHref = [...document.querySelectorAll('nav.side a[data-go]')].filter(a => !a.getAttribute('href'));
                const tabsMissingRole = [...document.querySelectorAll('.tabs:not(.lang)')].filter(t => t.getAttribute('role') !== 'tablist');
                const tabBtnsBad = [...document.querySelectorAll('.tabs:not(.lang) button')].filter(b => b.getAttribute('role') !== 'tab' || !['true', 'false'].includes(b.getAttribute('aria-selected')));
                const unnamedBtns = [...document.querySelectorAll('button')].filter(b => {
                    if (b.offsetParent === null) return false;
                    const name = (b.getAttribute('aria-label') || b.innerText || b.getAttribute('title') || '').trim();
                    return !name;
                });
                const unlabeledRange = [...document.querySelectorAll('input[type=range]')].filter(r => !r.getAttribute('aria-label'));
                return {
                    navLabel: Boolean(nav && nav.getAttribute('aria-label')),
                    hasCurrentPage: Boolean(navActive),
                    navNoHref: navNoHref.length,
                    tabsMissingRole: tabsMissingRole.length,
                    tabBtnsBad: tabBtnsBad.length,
                    unnamedBtns: unnamedBtns.length,
                    unlabeledRange: unlabeledRange.length,
                };
            }""")
            assert a11y["navLabel"], f"{screen}: nav.side missing aria-label"
            assert a11y["hasCurrentPage"], f"{screen}: active nav link missing aria-current='page'"
            assert a11y["navNoHref"] == 0, f"{screen}: nav links missing href for keyboard Tab focus"
            assert a11y["tabsMissingRole"] == 0, f"{screen}: .tabs missing role='tablist'"
            assert a11y["tabBtnsBad"] == 0, f"{screen}: tab buttons missing role='tab' / aria-selected"
            assert a11y["unnamedBtns"] == 0, f"{screen}: buttons without accessible name"
            assert a11y["unlabeledRange"] == 0, f"{screen}: range inputs missing aria-label"

        # 4. Keyboard :focus-visible outline and modal Escape handling
        pg.evaluate("location.hash = '#/ringkasan'")
        pg.wait_for_selector('nav.side a[data-go="ringkasan"][aria-current="page"]')
        pg.wait_for_selector("main h1")
        pg.focus("button[data-act='theme']")
        # Trigger keyboard Tab so :focus-visible matches
        pg.keyboard.press("Tab")
        focus_info = pg.evaluate("""() => {
            const el = document.activeElement;
            if (!el || el === document.body) return null;
            const st = getComputedStyle(el);
            return { tag: el.tagName, outlineStyle: st.outlineStyle, outlineWidth: parseFloat(st.outlineWidth) };
        }""")
        assert focus_info and focus_info["outlineStyle"] != "none" and focus_info["outlineWidth"] >= 2, (
            f"Keyboard focus lacks visible >=2px outline: {focus_info}"
        )

        pg.click("button[data-act='manage']")
        pg.wait_for_selector("#modal")
        assert pg.get_attribute("#modal", "role") == "dialog"
        assert pg.get_attribute("#modal", "aria-modal") == "true"
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
        assert pg.locator("#modal").count() == 0, "Escape key should close modal dialog"

        assert not pg.problems, pg.problems
    finally:
        pg.close()


@pytest.mark.parametrize("width,height", [(390, 844), (1440, 900)])
def test_landing_page_responsive_bilingual_contrast_and_demo_entry(browser, tmp_path, width, height):
    """Landing `/` has 0 horizontal overflow on 390px & 1440px in ID/EN, WCAG AA contrast, and /demo enters cleanly."""
    src = ROOT / "projects" / "example_tin"
    if not src.exists():
        pytest.skip("example_tin project missing")
    project = tmp_path / "projects" / "example_tin"
    shutil.copytree(src, project, ignore=shutil.ignore_patterns("outputs", "out"))
    raw = yaml.safe_load((project / "project.yaml").read_text())
    raw["output"] = {"directory": "out"}
    (project / "project.yaml").write_text(yaml.safe_dump(raw))
    if (RUNS / "example_tin").exists():
        shutil.copytree(RUNS / "example_tin", project / "out")

    server = UIServer(("127.0.0.1", 0), make_handler(App(tmp_path, demo_mode=True)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    pg = browser.new_page(viewport={"width": width, "height": height})
    pg.set_default_timeout(45000)
    problems = []
    forbidden = []
    bad_responses = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on(
        "console",
        lambda m: problems.append(f"console: {m.text}")
        if m.type == "error" and "Failed to load resource" not in m.text
        else None,
    )
    pg.on(
        "response",
        lambda r: (
            forbidden.append(f"{r.status} {r.url}") if r.status == 403 else None,
            bad_responses.append(f"{r.status} {r.url}")
            if r.status >= 400 and "/media/" not in r.url
            else None,
        ),
    )
    try:
        pg.goto(url + "/")
        pg.wait_for_selector("#demo-vs-lokal")
        pg.wait_for_selector("#tutorial")

        for lang, expected_h2, expected_tut in (
            ("id", "Demo web atau aplikasi desktop?", "Coba pada 53.271 blok data tambang publik"),
            ("en", "Web demo or desktop app?", "Try it on 53,271 public copper-gold blocks"),
        ):
            cur = pg.evaluate("document.documentElement.lang")
            if cur != lang:
                if width <= 1080:
                    pg.click("label.ob-burger")
                    pg.wait_for_timeout(100)
                pg.click("#lang-toggle")
                if width <= 1080:
                    pg.click("label.ob-burger")
                pg.wait_for_timeout(150)
            assert pg.inner_text("#demo-vs-lokal h2").strip() == expected_h2
            assert pg.inner_text("#tutorial h2").strip() == expected_tut
            metrics = pg.evaluate("""() => {
                const doc = document.documentElement;
                const nav = document.querySelector('header .ob-nav');
                const tbl = document.querySelector('#demo-vs-lokal table.cmp');
                return {
                    scrollWidth: doc.scrollWidth,
                    clientWidth: doc.clientWidth,
                    navRight: nav ? nav.getBoundingClientRect().right : 0,
                    tblRight: tbl ? tbl.getBoundingClientRect().right : 0,
                };
            }""")
            assert metrics["scrollWidth"] <= metrics["clientWidth"], f"{width}px {lang}: {metrics}"
            assert metrics["navRight"] <= metrics["clientWidth"] + 1, f"{width}px {lang}: nav overflow {metrics}"
            assert metrics["tblRight"] <= metrics["clientWidth"] + 1, f"{width}px {lang}: table overflow {metrics}"

        if width == 1440:
            for theme in ("light", "dark"):
                pg.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
                pg.wait_for_timeout(100)
                fails = pg.evaluate("""() => {
                    const parse = (c) => {
                        const m = c.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
                        return m ? [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])] : null;
                    };
                    const blend = (fg, bg) => {
                        const a = fg[3];
                        return [fg[0]*a + bg[0]*(1-a), fg[1]*a + bg[1]*(1-a), fg[2]*a + bg[2]*(1-a)];
                    };
                    const lum = ([r, g, b]) => {
                        const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
                        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
                    };
                    const ratio = (c1, c2) => {
                        const l1 = lum(c1), l2 = lum(c2);
                        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                    };
                    const bgOf = (el) => {
                        let cur = el;
                        while (cur) {
                            const c = parse(getComputedStyle(cur).backgroundColor);
                            if (c && c[3] > 0.05) return c.slice(0, 3);
                            cur = cur.parentElement;
                        }
                        return parse(getComputedStyle(document.body).backgroundColor).slice(0, 3);
                    };
                    const out = [];
                    for (const sel of ['.badge', '.cmp th', '.cmp td', '.cmp .st small', '.tut-stats b', '.tut-stats span', 'nav.links a', '.sub']) {
                        for (const el of document.querySelectorAll(sel)) {
                            const st = getComputedStyle(el);
                            if (st.display === 'none' || el.offsetParent === null || !el.innerText.trim()) continue;
                            const fg = parse(st.color);
                            const bg = bgOf(el);
                            if (!fg || !bg) continue;
                            const r = ratio(fg[3] < 1 ? blend(fg, bg) : fg.slice(0, 3), bg);
                            if (r < 4.5) out.push({ sel, text: el.innerText.trim().slice(0, 24), ratio: Number(r.toFixed(2)) });
                        }
                    }
                    return out;
                }""")
                assert not fails, f"Landing {theme} contrast failures: {fails}"

            pg.click('header a.ob-cta[href="/demo"]')
            pg.wait_for_selector("nav.side")
            pg.wait_for_timeout(400)
            assert not forbidden, f"Unexpected 403 entering /demo from landing: {forbidden}"

        assert not bad_responses, f"Unexpected HTTP >=400 responses: {bad_responses}"
        assert not problems, problems
    finally:
        pg.close()
        server.shutdown()
        server.server_close()


def test_geosuite_import_review(browser, tmp_path):
    """WP-43 (GS-02): Workspace & Quick Pit route GeoSuite audit CSVs to one review screen."""
    from pitopt.geosuite_handoff import create_project, preview_geosuite
    from tests.test_geosuite_handoff import ECONOMICS, _with_metadata_v1, geosuite_csv

    tin_dir = tmp_path / "src_tin"
    tin_dir.mkdir()
    tin_path, tin_metal = geosuite_csv(tin_dir)
    _with_metadata_v1(tin_path)

    ni_dir = tmp_path / "src_ni"
    ni_dir.mkdir()
    ni_path, _ = geosuite_csv(ni_dir, unit="%", element="ni_pct", density="1.5", scale=2)
    _with_metadata_v1(ni_path, project_name="Nikel Uji", domain="SAP", revision="3", source_revision="2")

    mcp_root = tmp_path / "mcp_ws"
    mcp_root.mkdir()
    mcp_tin_yaml, _ = create_project(str(tin_path), "Timah Uji", projects_dir=str(mcp_root), **ECONOMICS)
    mcp_ni_yaml, _ = create_project(str(ni_path), "Nikel Uji", projects_dir=str(mcp_root), **ECONOMICS)
    mcp_tin_cfg = yaml.safe_load(mcp_tin_yaml.read_text(encoding="utf-8"))
    mcp_ni_cfg = yaml.safe_load(mcp_ni_yaml.read_text(encoding="utf-8"))
    ni_preview = preview_geosuite(ni_path)

    def _norm_prov(prov: dict) -> dict:
        out = {}
        for k, v in prov.items():
            nv = dict(v)
            if "ref" in nv and isinstance(nv["ref"], str):
                nv["ref"] = nv["ref"].replace("bm audit.csv", "bm_audit.csv")
            if "file" in nv and isinstance(nv["file"], str):
                nv["file"] = nv["file"].replace("bm audit.csv", "bm_audit.csv")
            out[k] = nv
        return out

    def _fill_economics(page):
        for k, v in ECONOMICS.items():
            loc = page.locator(f'[data-gs="{k}"]')
            if loc.count():
                if loc.evaluate("el => el.tagName") == "SELECT":
                    loc.select_option(str(v))
                else:
                    loc.fill(str(v))

    gen_path = tmp_path / "generic_au.csv"
    gen_path.write_text("X,Y,Z,AU_GPT\n0,0,0,1.2\n10,0,0,0.8\n0,10,0,0.5\n", encoding="utf-8")

    local_root = tmp_path / "local_ws"
    (local_root / "projects").mkdir(parents=True)
    local_app = App(local_root, demo_mode=False)
    local_srv = UIServer(("127.0.0.1", 0), make_handler(local_app))
    threading.Thread(target=local_srv.serve_forever, daemon=True).start()
    local_url = f"http://127.0.0.1:{local_srv.server_address[1]}"

    demo_root = tmp_path / "demo_ws"
    (demo_root / "projects").mkdir(parents=True)
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(App(demo_root, demo_mode=True)))
    threading.Thread(target=demo_srv.serve_forever, daemon=True).start()

    import http.client

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" and "409" not in m.text and "400" not in m.text else None)

    try:
        # 1. Workspace -> Impor dari GeoSuite (tin, blank density)
        pg.goto(local_url + "/?lang=id#/workspace")
        pg.wait_for_selector("main h1")
        import_btn = pg.get_by_role("button", name="Impor dari GeoSuite")
        import_btn.focus()
        assert pg.evaluate("() => document.activeElement?.textContent?.trim()") == "Impor dari GeoSuite"
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(tin_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        assert pg.get_by_role("heading", name="Tinjau model GeoSuite").is_visible()
        assert pg.get_by_label("Kolom X").count() == 0
        project = local_root / "projects" / "timah_uji"
        assert not (project / "project.yaml").exists()
        body_text = pg.inner_text("main")
        assert "720" in body_text and "KAK" in body_text and "OK" in body_text
        assert pg.locator('[data-gs="density"]').count() == 0
        # Capacity unit tracks volumetric schedule basis even if cost_basis switches to 't'
        assert "m3/th" in pg.locator('label[for="gs-ore_capacity"]').inner_text()
        pg.locator('[data-gs="cost_basis"]').select_option("t")
        assert pg.locator('[data-gs="density"]').count() == 1
        assert "m3/th" in pg.locator('label[for="gs-ore_capacity"]').inner_text()
        pg.locator('[data-gs="density"]').fill("1.8")
        pg.locator('[data-gs="cost_basis"]').select_option("m3")
        assert pg.locator('[data-gs="density"]').count() == 0

        # Keyboard focus inside review form
        name_input = pg.locator("#gs-project_name")
        name_input.focus()
        assert pg.evaluate("() => document.activeElement?.id") == "gs-project_name"
        pg.keyboard.press("Tab")
        assert pg.evaluate("() => Boolean(document.activeElement?.getAttribute('data-gs'))")

        # Responsive overflow checks at 375, 768, 1440 px in ID
        for width in (375, 768, 1440):
            pg.set_viewport_size({"width": width, "height": 900})
            pg.wait_for_timeout(150)
            ov = pg.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            assert ov, f"Horizontal overflow at {width}px in GeoSuite review (ID)"
        pg.set_viewport_size({"width": 1440, "height": 900})

        # Cancel cleans staging & leaves no project
        pg.get_by_role("button", name="Batal").first.click()
        pg.wait_for_timeout(300)
        assert not (project / "project.yaml").exists()
        staging_dir = local_root / ".geosuite-staging"
        assert not staging_dir.exists() or not list(staging_dir.rglob("*.csv"))

        # Re-upload tin, leave one required answer blank -> error & nothing created
        pg.goto(local_url + "/?lang=id#/workspace")
        pg.wait_for_selector('[data-on="wsGeoSuiteFile"]', state="attached")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(tin_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        for k, v in ECONOMICS.items():
            if k == "price":
                continue
            loc = pg.locator(f'[data-gs="{k}"]')
            if loc.count():
                if loc.evaluate("el => el.tagName") == "SELECT":
                    loc.select_option(str(v))
                else:
                    loc.fill(str(v))
        pg.get_by_role("button", name="Buat proyek").click()
        pg.wait_for_timeout(400)
        assert not (project / "project.yaml").exists()
        assert "price" in pg.inner_text("main").lower()

        # Fill missing price -> creates project without running solver & matches MCP parity
        pg.locator('[data-gs="price"]').fill(str(ECONOMICS["price"]))
        pg.get_by_role("button", name="Buat proyek").click()
        pg.wait_for_url("**#/parameter**")
        assert (project / "project.yaml").exists()
        saved_yaml = (project / "project.yaml").read_bytes()
        cfg = yaml.safe_load(saved_yaml.decode("utf-8"))
        assert cfg["provenance"]["geosuite.source"]["revision"] == "7"
        assert cfg["provenance"]["geosuite.source"]["domain"] == "KAK"
        assert cfg["block_model"]["density_known"] is False
        assert not list(project.glob("outputs/*"))
        for key in ("block_model", "economics", "slope", "schedule"):
            assert cfg[key] == mcp_tin_cfg[key], f"tin {key} mismatch vs MCP"
        assert _norm_prov(cfg["provenance"]) == _norm_prov(mcp_tin_cfg["provenance"])

        # Duplicate name refused (409), existing YAML bytes preserved
        pg.goto(local_url + "/?lang=id#/workspace")
        pg.wait_for_selector('[data-on="wsGeoSuiteFile"]', state="attached")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(tin_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        _fill_economics(pg)
        pg.get_by_role("button", name="Buat proyek").click()
        pg.wait_for_timeout(400)
        assert (project / "project.yaml").read_bytes() == saved_yaml
        assert "sudah ada" in pg.inner_text("main").lower() or "already exists" in pg.inner_text("main").lower()

        # File changed after preview -> 409 "Model berubah, tinjau ulang"
        staged_files = list((local_root / ".geosuite-staging").rglob("*.csv"))
        assert len(staged_files) == 1
        before_mut = staged_files[0].read_bytes()
        staged_files[0].write_bytes(before_mut + b"# tampered\n")
        assert staged_files[0].read_bytes() != before_mut
        pg.locator('[data-gs="project_name"]').fill("Timah Berubah")
        pg.get_by_role("button", name="Buat proyek").click()
        pg.wait_for_timeout(400)
        assert "model berubah" in pg.inner_text("main").lower()
        assert not (local_root / "projects" / "timah_berubah").exists()

        # EN parity check + responsive overflow + missing i18n check
        pg.goto(local_url + "/?lang=en#/workspace")
        pg.wait_for_selector('[data-on="wsGeoSuiteFile"]', state="attached")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(ni_path))
        pg.get_by_role("heading", name="Review GeoSuite model").wait_for()
        assert pg.get_by_role("heading", name="Review GeoSuite model").is_visible()
        for width in (375, 768, 1440):
            pg.set_viewport_size({"width": width, "height": 900})
            pg.wait_for_timeout(150)
            ov = pg.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            assert ov, f"Horizontal overflow at {width}px in GeoSuite review (EN)"
        pg.set_viewport_size({"width": 1440, "height": 900})
        missing_i18n = sorted(pg.evaluate("() => [...(window.__pitopt?.i18n?.missing || [])]"))
        id_words = ("sumber", "jika", "kosongkan", "biaya", "tinjau", "pilih", "proyek", "berkas",
                    "kadar", "densitas", "blok", "lereng", "diskonto", "umur", "kapasitas",
                    "kebijakan", "menunggu", "tidak", "batal", "ganti", "buat")
        untranslated_ui = [m for m in missing_i18n if any(w in m.lower() for w in id_words)]
        assert not untranslated_ui, f"Untranslated Indonesian UI keys on GeoSuite review (EN): {untranslated_ui}"
        pg.get_by_role("button", name="Cancel").first.click()
        pg.wait_for_timeout(200)

        # Quick Pit (#/unggah) routes generic CSV to legacy wizard and nickel GeoSuite CSV to review + create
        pg.goto(local_url + "/?lang=id#/unggah")
        pg.wait_for_selector('input[data-on="wfile"][data-kind="block"]', state="attached")
        pg.set_input_files('input[data-on="wfile"][data-kind="block"]', str(ni_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        assert pg.get_by_label("Kolom X").count() == 0
        # Replace file -> generic CSV routes to legacy wizard
        pg.get_by_role("button", name="Ganti berkas").click()
        pg.wait_for_selector('input[data-on="wfile"][data-kind="block"]', state="attached")
        pg.set_input_files('input[data-on="wfile"][data-kind="block"]', str(gen_path))
        pg.wait_for_timeout(400)
        assert pg.get_by_role("heading", name="Tinjau model GeoSuite").count() == 0
        assert "generic_au.csv" in pg.inner_text("main")

        # Complete nickel creation via Quick Pit without running solver & check MCP parity
        pg.set_input_files('input[data-on="wfile"][data-kind="block"]', str(ni_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        ni_body = pg.inner_text("main")
        assert "SAP" in ni_body and "720" in ni_body
        _fill_economics(pg)
        pg.get_by_role("button", name="Buat proyek").click()
        pg.wait_for_url("**#/parameter**")
        ni_project = local_root / "projects" / "nikel_uji"
        assert (ni_project / "project.yaml").exists()
        assert not list(ni_project.glob("outputs/*"))
        ni_cfg = yaml.safe_load((ni_project / "project.yaml").read_text(encoding="utf-8"))
        for key in ("block_model", "economics", "slope", "schedule"):
            assert ni_cfg[key] == mcp_ni_cfg[key], f"nickel {key} mismatch vs MCP"
        assert _norm_prov(ni_cfg["provenance"]) == _norm_prov(mcp_ni_cfg["provenance"])
        assert ni_preview["blocks"] == 720

        # Ambiguous multi-estimator CSV (no # Grade column:) shows blank placeholder instead of silently selecting OK
        amb_path = tmp_path / "ambig_audit.csv"
        amb_lines = [ln for ln in tin_path.read_text(encoding="utf-8").splitlines() if not ln.startswith("# Grade column:")]
        amb_path.write_text("\n".join(amb_lines) + "\n", encoding="utf-8")
        pg.goto(local_url + "/?lang=id#/workspace")
        pg.wait_for_selector('[data-on="wsGeoSuiteFile"]', state="attached")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(amb_path))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        assert pg.locator("#gs-grade_col").input_value() == ""
        pg.locator("#gs-grade_col").select_option("IDW")
        pg.wait_for_timeout(200)
        assert pg.locator("#gs-grade_col").input_value() == "IDW"
        pg.get_by_role("button", name="Batal").first.click()
        pg.wait_for_timeout(200)

        # Demo server blocks GeoSuite POST endpoints with 403
        for ep in ("/api/geosuite/upload", "/api/geosuite/preview", "/api/geosuite/create", "/api/geosuite/cancel"):
            conn = http.client.HTTPConnection("127.0.0.1", demo_srv.server_address[1], timeout=10)
            conn.request("POST", ep, body=b"{}", headers={"X-PitOpt": "1", "Content-Type": "application/json"})
            assert conn.getresponse().status == 403, f"demo should return 403 for {ep}"
            conn.close()

        assert not problems, problems
        _ = tin_metal
    finally:
        pg.close()
        local_srv.shutdown()
        local_srv.server_close()
        demo_srv.shutdown()
        demo_srv.server_close()


def test_geosuite_project_profile_reuse(browser, tmp_path):
    """WP-44 (GS-03): local profile cards, 'Mulai kosong', 'Buka proyek yang sama', diff + approval -> sibling revision."""
    from pitopt.geosuite_handoff import create_project
    from tests.test_geosuite_handoff import ECONOMICS, _with_metadata_v1, geosuite_csv

    rev7_dir = tmp_path / "rev7"
    rev7_dir.mkdir()
    rev7_csv, _ = geosuite_csv(rev7_dir, crs="EPSG:32748")
    _with_metadata_v1(rev7_csv, project_name="Timah Uji", domain="KAK", revision="7", source_revision="5")

    rev8_dir = tmp_path / "rev8"
    rev8_dir.mkdir()
    rev8_csv, _ = geosuite_csv(rev8_dir, crs="EPSG:32749")
    _with_metadata_v1(rev8_csv, project_name="Timah Uji", domain="KAK", revision="8", source_revision="6")

    ni_dir = tmp_path / "ni_prof"
    ni_dir.mkdir()
    ni_csv, _ = geosuite_csv(ni_dir, unit="%", element="ni_pct", density="1.5", crs="EPSG:32748")
    _with_metadata_v1(ni_csv, project_name="Nikel Uji", domain="SAP", revision="3", source_revision="2")

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)
    old_yaml, _ = create_project(str(rev7_csv), "Timah Uji", projects_dir=str(ws / "projects"), **ECONOMICS)
    create_project(str(ni_csv), "Nikel Uji", projects_dir=str(ws / "projects"), **ECONOMICS)
    old_bytes = old_yaml.read_bytes()

    srv = UIServer(("127.0.0.1", 0), make_handler(App(ws, demo_mode=False)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)

    try:
        # 1. Workspace card shows commodity, domain, revision, CRS + records local last-opened
        pg.goto(url + "/?lang=id#/workspace")
        pg.wait_for_selector(".ws-card")
        ws_txt = pg.inner_text("main")
        for token in ("Cassiterite", "KAK", "Rev. 7", "EPSG:32748"):
            assert token in ws_txt, f"missing {token!r} on workspace card"
        pg.locator(".ws-card button[data-act='wsOpen']").first.click()
        pg.wait_for_url("**#/ringkasan**")
        pg.goto(url + "/?lang=id#/workspace")
        pg.wait_for_selector(".ws-card")
        assert "Terakhir dibuka:" in pg.inner_text("main")

        # 2. Same CSV -> default 'Mulai kosong' has blank price; picking rev7 offers 'Buka proyek yang sama'
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(rev7_csv))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        assert pg.locator("#gs-profile").input_value() == ""
        assert pg.locator('[data-gs="price"]').input_value() == ""
        pg.locator("#gs-profile").select_option("timah_uji::project")
        pg.get_by_role("button", name="Buka proyek yang sama").wait_for()
        assert pg.locator('[data-gs="price"]').input_value() == ""
        pg.get_by_role("button", name="Buka proyek yang sama").click()
        pg.wait_for_url("**#/ringkasan**")
        assert not (ws / ".geosuite-staging").exists() or not list((ws / ".geosuite-staging").rglob("*.csv"))

        # 3. Rev 8 CSV (CRS changed) -> diff shown, NOT applied until button click, saves sibling revision
        pg.goto(url + "/?lang=id#/workspace")
        pg.wait_for_selector('[data-on="wsGeoSuiteFile"]', state="attached")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(rev8_csv))
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        pg.locator("#gs-profile").select_option("timah_uji::project")
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").wait_for()
        body = pg.inner_text("main")
        assert "EPSG:32748" in body and "EPSG:32749" in body and "slope.overall_angle_deg" in body
        # Values MUST remain blank before explicit approval click!
        assert pg.locator('[data-gs="price"]').input_value() == ""
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").click()
        assert pg.locator('[data-gs="price"]').input_value() == str(ECONOMICS["price"])
        assert pg.locator('[data-gs="overall_slope_deg"]').input_value() == ""

        # Switching directly to incompatible Profile B (nickel) resets Profile A values immediately
        pg.locator("#gs-profile").select_option("nikel_uji::project")
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").wait_for()
        assert pg.locator('[data-gs="price"]').input_value() == ""
        # Changing grade_col resets #gs-profile to '' ("Mulai kosong") and clears applied profile state
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").click()
        pg.locator("#gs-grade_col").select_option("IDW")
        pg.wait_for_timeout(200)
        assert pg.locator("#gs-profile").input_value() == ""
        assert pg.locator('[data-gs="currency"]').input_value() == ""
        pg.locator("#gs-grade_col").select_option("OK")
        pg.wait_for_timeout(200)
        # Re-select rev7 profile and apply cleanly for sibling revision save
        pg.locator("#gs-profile").select_option("timah_uji::project")
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").wait_for()
        pg.get_by_role("button", name="Terapkan usulan yang disetujui").click()
        assert pg.locator('[data-gs="price"]').input_value() == str(ECONOMICS["price"])
        assert pg.locator('[data-gs="overall_slope_deg"]').input_value() == ""

        # Responsive overflow checks at 375/768/1440 px
        for width in (375, 768, 1440):
            pg.set_viewport_size({"width": width, "height": 900})
            pg.wait_for_timeout(120)
            assert pg.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"), f"overflow at {width}px"
        pg.set_viewport_size({"width": 1440, "height": 900})

        # Fill cleared slope, save as sibling revision -> old rev7 YAML byte-for-byte unchanged
        pg.locator('[data-gs="overall_slope_deg"]').fill("32")
        pg.get_by_role("button", name="Simpan sebagai revisi baru").click()
        pg.wait_for_url("**#/parameter**")
        assert old_yaml.read_bytes() == old_bytes
        rev8_yaml = ws / "projects" / "timah_uji_r8" / "project.yaml"
        assert rev8_yaml.exists()
        r8_cfg = yaml.safe_load(rev8_yaml.read_text(encoding="utf-8"))
        assert r8_cfg["provenance"]["geosuite.profile"]["ref"] == "Approved from local scenario timah_uji/project"
        assert r8_cfg["slope"]["overall_angle_deg"] == 32.0

        # EN check on workspace & profile card (zero untranslated ID words)
        pg.goto(url + "/?lang=en#/workspace")
        pg.wait_for_selector(".ws-card")
        assert "Last opened:" in pg.inner_text("main")
        pg.set_input_files('[data-on="wsGeoSuiteFile"]', str(rev8_csv))
        pg.get_by_role("heading", name="Review GeoSuite model").wait_for()
        pg.locator("#gs-profile").select_option("timah_uji::project")
        pg.get_by_role("button", name="Apply approved suggestions").wait_for()
        missing = sorted(pg.evaluate("() => [...(window.__pitopt?.i18n?.missing || [])]"))
        id_words = ("profil", "persetujuan", "usulan", "revisi", "disalin", "sebelumnya", "terakhir dibuka", "buka proyek")
        bad_i18n = [m for m in missing if any(w in m.lower() for w in id_words)]
        assert not bad_i18n, f"Untranslated WP-44 UI strings in EN: {bad_i18n}"
        assert not problems, problems
    finally:
        pg.close()
        srv.shutdown()
        srv.server_close()


def test_geosuite_desktop_handoff_auto_claim(browser, tmp_path):
    """WP-45 (GS-04): Local UI auto-claims staged handoff v1 once on boot/focus; demo returns 403."""
    import http.client

    from pitopt.ui import onboard
    from tests.test_geosuite_handoff import _with_metadata_v1, geosuite_csv

    src = tmp_path / "src"
    src.mkdir()
    csv_path, _ = geosuite_csv(src)
    _with_metadata_v1(csv_path)

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)
    onboard.stage_geosuite_handoff(ws, csv_path, max_bytes=10 * 1024 * 1024)

    demo_ws = tmp_path / "demo_ws"
    (demo_ws / "projects").mkdir(parents=True)

    local_srv = UIServer(("127.0.0.1", 0), make_handler(App(ws, demo_mode=False)))
    threading.Thread(target=local_srv.serve_forever, daemon=True).start()
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(App(demo_ws, demo_mode=True)))
    threading.Thread(target=demo_srv.serve_forever, daemon=True).start()

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    try:
        # Local UI claims the queued handoff once on load and lands on review screen
        pg.goto(f"http://127.0.0.1:{local_srv.server_address[1]}/?lang=id#/")
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        assert not (ws / "projects" / "timah_uji" / "project.yaml").exists()
        assert len(list((ws / ".geosuite-staging").rglob("*.csv"))) == 1
        # Stage a second handoff while first review is active; firing focus claims it and cleans prior staging dir
        second_csv = tmp_path / "src" / "second_audit.csv"
        second_csv.write_bytes(csv_path.read_bytes())
        onboard.stage_geosuite_handoff(ws, second_csv, max_bytes=10 * 1024 * 1024)
        pg.evaluate("() => window.dispatchEvent(new Event('focus'))")
        pg.wait_for_function("() => document.body.innerText.includes('second_audit.csv')")
        assert len(list((ws / ".geosuite-staging").rglob("*.csv"))) == 1
        pg.get_by_role("button", name="Batal").first.click()
        pg.wait_for_timeout(200)
        assert not list((ws / ".handoff" / "v1").glob("????????????????????????????????.*"))
        assert not list((ws / ".geosuite-staging").rglob("*.csv"))

        # Demo blocks /api/geosuite/handoff/claim with 403
        conn = http.client.HTTPConnection("127.0.0.1", demo_srv.server_address[1], timeout=10)
        conn.request("POST", "/api/geosuite/handoff/claim", body=b"{}", headers={"X-PitOpt": "1", "Content-Type": "application/json"})
        assert conn.getresponse().status == 403
        conn.close()
        assert not problems, problems
    finally:
        pg.close()
        local_srv.shutdown()
        local_srv.server_close()
        demo_srv.shutdown()
        demo_srv.server_close()


def test_design_basis_screens_id_en(browser, site):
    """WP-57 (GEO-08): #/ringkasan and #/desain clearly distinguish shell, fractional/raster (in_design>=0.5),
    and detailed ramp design in both ID and EN with zero untranslated WP-57 strings."""
    url, _ = site
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
    try:
        pg.add_init_script("localStorage.setItem('pitopt-scenario-v2','example_tin/project')")
        pg.goto(url + "/?lang=id#/ringkasan")
        pg.wait_for_selector("main .card")
        sum_id = pg.inner_text("main")
        assert "BASIS DESAIN RASTER" in sum_id
        assert "DESAIN BELUM DIREKONSILIASI" not in sum_id
        assert "NPV raster" in sum_id
        pg.goto(url + "/?lang=id#/desain")
        pg.wait_for_selector("main .card")
        des_id = pg.inner_text("main")
        for token in ("Rock (fraksi)", "Jadwal raster (in_design ≥ 0,5)", "Desain detail dengan ramp"):
            assert token in des_id, f"missing {token!r} on #/desain (ID)"

        pg.goto(url + "/?lang=en#/ringkasan")
        pg.wait_for_selector("main .card")
        sum_en = pg.inner_text("main")
        assert "RASTER DESIGN BASIS" in sum_en
        assert "DESIGN NOT RECONCILED" not in sum_en
        assert "raster NPV" in sum_en
        pg.goto(url + "/?lang=en#/desain")
        pg.wait_for_selector("main .card")
        des_en = pg.inner_text("main")
        for token in ("Rock (fractional)", "Raster schedule (in_design ≥ 0.5)", "Detailed ramp design"):
            assert token in des_en, f"missing {token!r} on #/desain (EN)"

        missing = sorted(pg.evaluate("() => [...(window.__pitopt?.i18n?.missing || [])]"))
        wp57_words = ("fraksi", "jadwal raster", "desain detail dengan ramp", "envelope domain", "biaya ramp")
        bad = [m for m in missing if any(w in m.lower() for w in wp57_words)]
        assert not bad, f"Untranslated WP-57 strings in EN: {bad}"
        assert not problems, problems
    finally:
        pg.close()


def test_project_units_survive_switch(browser, tmp_path):
    """WP-56 (UX-03): Currency, material unit, and period duration follow each project across all UI
    screens when switching live without reload in ID and EN, including legacy density_known=false results."""
    import json

    from pitopt.config import ProjectConfig
    from pitopt.geosuite_handoff import create_project
    from pitopt.pipeline import run as run_project
    from tests.test_geosuite_handoff import ECONOMICS, geosuite_csv

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)

    def _build(proj_id: str, *, unit: str, element: str, density: str, cost_basis: str, currency: str,
               period_years: float = 1.0, strip_wp55: bool = False):
        src = tmp_path / f"src_{proj_id}"
        src.mkdir()
        csv_path, _ = geosuite_csv(src, unit=unit, element=element, density=density)
        opts = {
            **ECONOMICS,
            "currency": currency,
            "cost_basis": cost_basis,
            "mining_recovery": 0.9,
            "dilution": 0.15,
        }
        yml_path, _ = create_project(csv_path, proj_id, ws / "projects", **opts)
        raw = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
        raw.setdefault("schedule", {})["period_years"] = period_years
        for k in ("write_dxf", "write_excel", "write_pdf", "write_3d", "write_plot"):
            raw.setdefault("output", {})[k] = False
        raw.setdefault("output", {})["write_results"] = True
        yml_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        cfg = ProjectConfig.from_yaml(str(yml_path))
        res = run_project(cfg, verbose=False, context={"project": proj_id, "scenario": "project"})
        res_json = Path(cfg.output.directory) / f"{cfg.name}_results.json"
        if strip_wp55:
            doc = json.loads(res_json.read_text(encoding="utf-8"))
            doc["meta"].pop("material_unit", None)
            doc["meta"].pop("density_known", None)
            for key in ("material_unit", "density_known", "rock_m3", "ore_m3", "waste_m3", "feed_m3", "strip_ratio_m3"):
                doc["kpis"].pop(key, None)
            for row in doc["pit_by_pit"]:
                for key in ("rock_m3", "ore_m3", "waste_m3", "feed_m3"):
                    row.pop(key, None)
            for row in doc["pushbacks"]["rows"]:
                for key in ("rock_m3", "ore_m3", "waste_m3", "feed_m3", "value_per_m3_mined"):
                    row.pop(key, None)
            for variant in ("plan", "best", "worst"):
                for row in doc["schedule"][variant]:
                    for key in ("rock_m3", "ore_m3", "waste_m3", "feed_m3"):
                        row.pop(key, None)
            res_json.write_text(json.dumps(doc), encoding="utf-8")
        return cfg, res, json.loads(res_json.read_text(encoding="utf-8"))

    _, _, doc_tin = _build("tin_idr", unit="kg/m³", element="sn_kgm3", density="", cost_basis="m3", currency="IDR")
    _, _, doc_ni = _build("nickel_usd", unit="%", element="ni_pct", density="1.5", cost_basis="t", currency="USD")
    _, _, doc_q = _build(
        "quarterly_idr", unit="kg/m³", element="sn_kgm3", density="1.8", cost_basis="m3", currency="IDR", period_years=0.25
    )
    _build("legacy_nodens", unit="kg/m³", element="sn_kgm3", density="", cost_basis="m3", currency="IDR", strip_wp55=True)
    _build("legacy_dens", unit="kg/m³", element="sn_kgm3", density="1.8", cost_basis="m3", currency="IDR", strip_wp55=True)
    assert doc_q["kpis"]["periods"] is not None
    q_periods = doc_q["kpis"]["periods"]
    q_years = q_periods * 0.25

    srv = UIServer(("127.0.0.1", 0), make_handler(App(ws)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(App(ws, demo_mode=True)))
    threading.Thread(target=demo_srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    demo_url = f"http://127.0.0.1:{demo_srv.server_address[1]}"

    def _kpi_text(pg, label_substr: str) -> str:
        return pg.evaluate(
            """(needle) => {
                const cards = [...document.querySelectorAll('.kpi')];
                const hit = cards.find((c) => (c.querySelector('.k')?.innerText || '').toLowerCase().includes(needle.toLowerCase()));
                return hit ? hit.innerText : '';
            }""",
            label_substr,
        )

    def _switch_project(pg, proj_id: str):
        pg.select_option("select[data-on='project']", proj_id)
        pg.wait_for_function(
            """(pid) => window.__pitopt?.S?.project === pid && window.__pitopt?.S?.results?.meta?.project === pid""",
            arg=proj_id,
        )
        pg.wait_for_timeout(150)

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    problems = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
    try:
        for lang in ("id", "en"):
            pg.goto(f"{url}/?lang={lang}#/ringkasan")
            pg.wait_for_selector("select[data-on='project']")
            # 1. tin_idr (kg/m3, unknown density, IDR)
            _switch_project(pg, "tin_idr")
            npv_card = _kpi_text(pg, "NPV rencana" if lang == "id" else "Plan NPV")
            rock_card = _kpi_text(pg, "Rock")
            waste_card = _kpi_text(pg, "Waste")
            prod_card = _kpi_text(pg, "Cassiterite")
            assert "IDR" in npv_card and "USD" not in npv_card, f"[{lang}] tin_idr npv_card={npv_card!r}"
            assert "Mt" not in rock_card and "m³" in rock_card.lower(), f"[{lang}] tin_idr rock_card={rock_card!r}"
            assert "t/t" not in waste_card and "Mt" not in waste_card, f"[{lang}] tin_idr waste_card={waste_card!r}"
            assert "IDR/" in prod_card and "t" in prod_card, f"[{lang}] tin_idr prod_card={prod_card!r}"
            chart_text = pg.locator("main svg").first.text_content() if pg.locator("main svg").count() else ""
            assert "Mm³" in chart_text and "IDR" in chart_text and "USD" not in chart_text, f"[{lang}] chart={chart_text!r}"
            title_txt = " ".join(pg.locator("main svg title").all_text_contents())
            assert "Mm³" in title_txt and "IDR" in title_txt, f"[{lang}] tin_idr tooltip={title_txt!r}"
            if lang == "en":
                assert "M IDR" in title_txt and "jt" not in title_txt and "rata²" not in title_txt, f"[en] tooltip leak={title_txt!r}"

            # Check sub-screens on tin_idr (incl. #/blok and #/desain)
            for route in ("pit-by-pit", "pushback", "sensitivitas", "parameter", "blok", "desain"):
                pg.evaluate(f"location.hash = '#/{route}'")
                pg.wait_for_selector("main .card")
                if route == "blok":
                    pg.wait_for_selector("#battr")
                txt = pg.inner_text("main")
                assert "USD" not in txt, f"[{lang}] stale USD on {route}: {txt[:300]!r}"
                if route == "parameter":
                    assert "Margin/t" in txt or "IDR/t" in txt, f"[{lang}] margin must stay /t on {route}: {txt[:300]!r}"
                    assert "IDR/m³" not in txt.split("Margin")[-1][:40], f"[{lang}] margin mislabeled /m³"
                elif route == "blok":
                    attr_txt = pg.inner_text("#battr")
                    assert "USD" not in attr_txt and "(t)" not in attr_txt, f"[{lang}] blok leaked units: {attr_txt!r}"
                elif route != "desain":
                    assert "Mt" not in txt, f"[{lang}] stale Mt on {route}: {txt[:300]!r}"

            # 2. Switch live to nickel_usd (%, density 1.5, USD)
            pg.evaluate("location.hash = '#/ringkasan'")
            pg.wait_for_selector(".kpi")
            _switch_project(pg, "nickel_usd")
            npv_ni = _kpi_text(pg, "NPV rencana" if lang == "id" else "Plan NPV")
            rock_ni = _kpi_text(pg, "Rock")
            assert "USD" in npv_ni and "IDR" not in npv_ni, f"[{lang}] nickel_usd npv_card={npv_ni!r}"
            assert "Mt" in rock_ni and "m³" not in rock_ni.lower(), f"[{lang}] nickel_usd rock_card={rock_ni!r}"
            ni_title = " ".join(pg.locator("main svg title").all_text_contents())
            if lang == "en":
                assert "Mt" in ni_title and "M USD" in ni_title and "jt" not in ni_title, f"[en] nickel_usd tooltip={ni_title!r}"
            else:
                assert "Mt" in ni_title and "jt USD" in ni_title, f"[id] nickel_usd tooltip={ni_title!r}"
            # Verify #/blok reloads metadata on live switch
            pg.evaluate("location.hash = '#/blok'")
            pg.wait_for_selector("#battr")
            pg.wait_for_function("() => document.querySelector('#battr')?.innerText.includes('USD')")
            pg.evaluate("location.hash = '#/ringkasan'")
            pg.wait_for_selector(".kpi")

            # 3. Switch live to quarterly_idr (period_years = 0.25)
            _switch_project(pg, "quarterly_idr")
            life_card = _kpi_text(pg, "Umur tambang" if lang == "id" else "Mine life")
            assert str(q_periods) in life_card, f"[{lang}] missing periods in life_card={life_card!r}"
            expected_yr_str = f"{q_years:.2f}".rstrip("0").rstrip(".")
            if lang == "id":
                expected_yr_str = expected_yr_str.replace(".", ",")
            assert expected_yr_str in life_card, f"[{lang}] missing calendar years {expected_yr_str!r} in life_card={life_card!r}"

            # 4. Switch live to legacy_nodens (WP-55 fields stripped)
            _switch_project(pg, "legacy_nodens")
            rock_leg = _kpi_text(pg, "Rock")
            waste_leg = _kpi_text(pg, "Waste")
            npv_leg = _kpi_text(pg, "NPV rencana" if lang == "id" else "Plan NPV")
            assert "IDR" in npv_leg and "USD" not in npv_leg, f"[{lang}] legacy npv={npv_leg!r}"
            assert "Mt" not in rock_leg and "m³" in rock_leg.lower(), f"[{lang}] legacy rock={rock_leg!r}"
            assert "t/t" not in waste_leg and "Mt" not in waste_leg, f"[{lang}] legacy waste={waste_leg!r}"

            # 5. Switch live to legacy_dens (volumetric with known density, WP-55 fields stripped -> unprovable ore/waste show '–')
            _switch_project(pg, "legacy_dens")
            ore_ld = _kpi_text(pg, "Umpan" if lang == "id" else "Ore")
            waste_ld = _kpi_text(pg, "Waste")
            assert "–" in ore_ld and "Mt" not in ore_ld, f"[{lang}] legacy_dens ore={ore_ld!r}"
            assert "–" in waste_ld and "Mt" not in waste_ld, f"[{lang}] legacy_dens waste={waste_ld!r}"

            # Bandingkan shows mixed scenarios cleanly
            pg.evaluate("location.hash = '#/bandingkan'")
            pg.wait_for_selector("main table.t")
            cmp_txt = pg.inner_text("main")
            assert "IDR" in cmp_txt and "USD" in cmp_txt, f"[{lang}] bandingkan missing mixed currency: {cmp_txt[:300]!r}"

            if lang == "en":
                missing = sorted(pg.evaluate("() => [...(window.__pitopt?.i18n?.missing || [])]"))
                # Filter only pre-existing English provenance notes emitted by geosuite_handoff
                non_prov = [
                    m for m in missing
                    if not m.startswith(("Not given by the user;", "· GeoSuite CSV", "· User, through the MCP"))
                ]
                assert not non_prov, f"Untranslated WP-56 EN keys: {non_prov}"

        # reportUnits({}) returns nulls rather than inventing defaults
        empty_units = pg.evaluate("async () => { const u = await import('/static/js/util.js'); return u.reportUnits({}); }")
        assert empty_units["currency"] is None and empty_units["materialUnit"] is None and empty_units["periodYears"] is None

        # Keyboard focus works on project selector
        pg.locator("select[data-on='project']").focus()
        assert pg.evaluate("() => document.activeElement?.matches(\"select[data-on='project']\")")

        # Responsive overflow check at 375/768/1440 px on tin_idr
        _switch_project(pg, "tin_idr")
        pg.evaluate("location.hash = '#/ringkasan'")
        for w in (375, 768, 1440):
            pg.set_viewport_size({"width": w, "height": 900})
            pg.wait_for_timeout(120)
            ov = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert ov <= 2, f"Horizontal overflow {ov}px at {w}px"

        # Demo mode stays read-only (hides non-demo projects, locks Manage, returns 403 on write POST)
        dpg = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            dpg.goto(f"{demo_url}/demo?lang=en")
            dpg.wait_for_selector("button[data-locked-act='manage'][disabled]")
            assert "demo" in (dpg.get_attribute("body", "class") or "")
            import http.client

            conn = http.client.HTTPConnection("127.0.0.1", demo_srv.server_address[1], timeout=10)
            conn.request("POST", "/api/run", body=b"{}", headers={"X-PitOpt": "1", "Content-Type": "application/json"})
            assert conn.getresponse().status == 403
            conn.close()
        finally:
            dpg.close()

        assert doc_tin["meta"]["currency"] == "IDR"
        assert doc_ni["meta"]["currency"] == "USD"
        assert not problems, problems
    finally:
        pg.close()
        srv.shutdown()
        srv.server_close()
        demo_srv.shutdown()
        demo_srv.server_close()


def test_resource_to_report(browser, tmp_path):
    """WP-58 (VAL-03): End-to-end proof from synthetic GeoSuite audit CSV (tin kg/m3 + nickel %) through
    both PitOpt UI (web upload + desktop handoff v1) and MCP against an independent stdlib CSV oracle."""
    import csv
    import hashlib
    import http.client
    import json
    import urllib.parse

    from pitopt.mcp_server import PitOptCommands
    from pitopt.ui import onboard

    def _write_audit_csv(
        folder: Path,
        filename: str,
        *,
        unit: str,
        element: str,
        density: str,
        est_rev: int,
        src_rev: int,
        project_name: str,
    ) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        rows = []
        raw_metal = 0.0
        for k in range(5):
            for i in range(12):
                for j in range(12):
                    radius = ((i - 5.5) ** 2 + (j - 5.5) ** 2) ** 0.5
                    inside = radius < 4 and k < 2
                    support = 0 if not inside else (625 if radius >= 3 else 1250)
                    grade = round(0.9 - 0.1 * radius, 4) if inside else -999
                    if inside:
                        if unit == "kg/m³":
                            raw_metal += grade * support / 1000.0
                        else:
                            raw_metal += grade * support * float(density) / 100.0
                    rows.append(
                        f"{700012.5 + 25 * i},{9800012.5 + 25 * j},{1 + 2 * k},25,25,2,"
                        f"{grade},{grade},{grade},0.1,17,8,Outside,{density},1,4,{support},"
                    )
        header = (
            f"# Generated by Orebit GeoSuite v3.6.0\n"
            f"# PitOpt handoff: 1\n"
            f"# Estimate revision: {est_rev}\n"
            f"# Source revision: {src_rev}\n"
            f"# Project name: {project_name}\n"
            f"# Grade column: OK\n"
            f"# Block scope: full\n"
            f"# Quantity totals: supported=1 Mm3; estimated=1 Mm3; selected=1 Mm3; selected metal={raw_metal:.6f} t\n"
            f"# Element: {element}\n"
            f"# Grade unit: {unit}\n"
            f"# CRS: EPSG:32748\n"
            f"# Block size: 25x25x2m\n"
            "X,Y,Z,X_INC,Y_INC,Z_INC,IDW,OK,NN,KRIGE_VAR,NEAR_DIST,N_NEIGHBORS,CLASS,DENSITY,PASS,N_HOLES,"
            "SUPPORT_VOLUME_M3,SUPPORT_DOMAINS\n"
        )
        p = folder / filename
        p.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
        return p

    def _independent_oracle(path: Path, *, grade_col: str, unit: str) -> tuple[int, float]:
        """Independent stdlib CSV oracle per NEON-2026-12-30.md 'Rekonsiliasi independen'."""
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            data_lines = [line for line in fh if not line.startswith("#")]
        reader = csv.DictReader(data_lines)
        parsed = list(reader)
        has_support = any((r.get("SUPPORT_VOLUME_M3") or "").strip() != "" for r in parsed)
        blocks = 0
        total_t = 0.0
        for r in parsed:
            blocks += 1
            v = float(r["X_INC"]) * float(r["Y_INC"]) * float(r["Z_INC"])
            if has_support:
                s_raw = (r.get("SUPPORT_VOLUME_M3") or "").strip()
                s = 0.0 if s_raw == "" else float(s_raw)
                if s > v and abs(s - v) <= 1e-6 * v:
                    s = v
            else:
                s = v
            g = float(r[grade_col])
            if g <= -999:
                continue
            if unit == "kg/m³":
                total_t += g * s / 1000.0
            elif unit == "%":
                rho = float(r["DENSITY"])
                total_t += g * s * rho / 100.0
            else:
                raise AssertionError(f"Unsupported unit in oracle: {unit}")
        return blocks, total_t

    def _sha256_file(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _http_json(port: int, method: str, path: str, body: dict | bytes | None = None, headers: dict | None = None):
        hdrs = {"X-PitOpt": "1", **(headers or {})}
        payload = None
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            payload = body
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw else {}
            except ValueError:
                data = {"raw": raw}
            return resp.status, data
        finally:
            conn.close()

    def _upload_csv(port: int, csv_path: Path) -> str:
        q = urllib.parse.urlencode({"name": csv_path.name})
        status, data = _http_json(
            port,
            "POST",
            f"/api/geosuite/upload?{q}",
            body=csv_path.read_bytes(),
            headers={"Content-Type": "text/csv"},
        )
        assert status == 200 and data.get("upload_id"), f"upload failed: {status} {data}"
        return data["upload_id"]

    ws = tmp_path / "ws"
    (ws / "projects").mkdir(parents=True)
    src = tmp_path / "src"

    tin_csv = _write_audit_csv(
        src, "tin_audit_rev7.csv", unit="kg/m³", element="sn_kgm3", density="", est_rev=7, src_rev=5, project_name="Timah Uji"
    )
    ni_csv = _write_audit_csv(
        src, "ni_audit_rev3.csv", unit="%", element="ni_pct", density="1.5", est_rev=3, src_rev=2, project_name="Nikel Uji"
    )

    tin_answers = {
        "price": 18000,
        "price_unit": "t",
        "currency": "IDR",
        "cost_basis": "m3",
        "mining_cost": 1.5,
        "processing_cost": 2.0,
        "rehabilitation_cost": 0.2,
        "selling_cost": 0,
        "royalty_rate": 0.03,
        "mining_recovery": 1.0,
        "dilution": 0.0,
        "plant_recovery": 0.9,
        "overall_slope_deg": 30,
        "periods": 3,
        "discount_rate": 0.1,
    }
    ni_answers = {
        **tin_answers,
        "currency": "USD",
        "cost_basis": "t",
        "density": 1.5,
    }

    srv = UIServer(("127.0.0.1", 0), make_handler(App(ws, demo_mode=False)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    demo_srv = UIServer(("127.0.0.1", 0), make_handler(App(ws, demo_mode=True)))
    threading.Thread(target=demo_srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    demo_port = demo_srv.server_address[1]
    url = f"http://127.0.0.1:{port}"

    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.set_default_timeout(30000)
    try:
        # 1. Independent CSV oracle + MCP parity for both commodities
        for tag, csv_path, unit, answers in (
            ("tin", tin_csv, "kg/m³", tin_answers),
            ("ni", ni_csv, "%", ni_answers),
        ):
            csv_blocks, expected_t = _independent_oracle(csv_path, grade_col="OK", unit=unit)
            cmds = PitOptCommands()
            mcp_preview = cmds.import_geosuite_resource_csv(str(csv_path), f"mcp_{tag}")
            assert f"{csv_blocks:,}" in mcp_preview
            cmds.create_project_from_geosuite_csv(str(csv_path), f"mcp_{tag}", **answers)
            mcp_blocks = len(cmds.session.config.block_model and cmds.run_pit_optimization() and cmds.session.result.blocks)
            assert mcp_blocks == csv_blocks

            # UI API flow on identical CSV
            uid = _upload_csv(port, csv_path)
            st_prev, prev = _http_json(port, "POST", "/api/geosuite/preview", {"upload_id": uid})
            assert st_prev == 200, prev
            ui_blocks = prev["blocks"]
            ui_t = prev["contained_t"]
            assert ui_blocks == mcp_blocks == csv_blocks
            assert ui_t == pytest.approx(expected_t, rel=1e-6)
            assert prev["grade_col"] == "OK"

            st_cr, cr = _http_json(
                port,
                "POST",
                "/api/geosuite/create",
                {
                    "upload_id": uid,
                    "source_sha256": prev["source_sha256"],
                    "project_name": f"ui_{tag}",
                    "grade_col": "OK",
                    "answers": answers,
                },
            )
            assert st_cr == 200, cr

        # 2. Browser single review screen + zero manual column mappings + desktop handoff v1 claim
        onboard.stage_geosuite_handoff(ws, tin_csv, max_bytes=10 * 1024 * 1024)
        pg.goto(f"{url}/?lang=id#/")
        pg.get_by_role("heading", name="Tinjau model GeoSuite").wait_for()
        review_count = pg.get_by_role("heading", name="Tinjau model GeoSuite").count()
        review_txt = pg.inner_text("main")
        manual_column_mappings = 1 if "Kolom X" in review_txt else 0
        assert review_count == 1 and manual_column_mappings == 0
        assert "EPSG:32748" in review_txt and "OK" in review_txt
        # Cancel handoff and verify existing ui_tin project digest is unchanged
        tin_yaml = ws / "projects" / "ui_tin" / "project.yaml"
        previous_digest = _sha256_file(tin_yaml)
        pg.get_by_role("button", name="Batal").first.click()
        pg.wait_for_timeout(200)
        digest_after_cancel = _sha256_file(tin_yaml)
        assert previous_digest == digest_after_cancel

        # 3. Retry same project name must NOT overwrite existing project (409)
        uid_retry = _upload_csv(port, tin_csv)
        st_rprev, rprev = _http_json(port, "POST", "/api/geosuite/preview", {"upload_id": uid_retry})
        assert st_rprev == 200
        st_dup, dup = _http_json(
            port,
            "POST",
            "/api/geosuite/create",
            {
                "upload_id": uid_retry,
                "source_sha256": rprev["source_sha256"],
                "project_name": "ui_tin",
                "grade_col": "OK",
                "answers": tin_answers,
            },
        )
        assert st_dup == 409, f"Expected 409 for duplicate project name, got {st_dup}: {dup}"
        assert _sha256_file(tin_yaml) == previous_digest

        # 4. Incompatible profile (ni_pct USD profile applied to tin kg/m3 IDR) clears/flags mismatches
        st_prof, prof = _http_json(
            port,
            "POST",
            "/api/geosuite/profile",
            {"upload_id": uid_retry, "project": "ui_ni", "scenario": "project", "grade_col": "OK"},
        )
        assert st_prof == 200, prof
        assert prof.get("cleared"), f"Expected incompatible profile cleared keys: {prof}"
        assert prof.get("same_project") is False

        # 4b. Solve ui_tin and verify solved report renders IDR & m³ in both ID and EN
        from pitopt.config import ProjectConfig
        from pitopt.pipeline import run as run_project

        tin_cfg = ProjectConfig.from_yaml(str(tin_yaml))
        tin_cfg.output.write_dxf = False
        tin_cfg.output.write_excel = False
        tin_cfg.output.write_pdf = False
        tin_cfg.output.write_3d = False
        tin_cfg.output.write_plot = False
        tin_cfg.output.write_results = True
        res_tin = run_project(tin_cfg, verbose=False, context={"project": "ui_tin", "scenario": "project"})
        assert Path(res_tin.outputs["results_json"]).is_file()
        for lang in ("id", "en"):
            pg.goto(f"{url}/?lang={lang}#/ringkasan")
            pg.wait_for_selector("select[data-on='project']")
            pg.evaluate("() => localStorage.setItem('pitopt-scenario-v2', 'ui_tin/project')")
            pg.reload()
            pg.wait_for_selector(".kpi")
            rep_txt = pg.inner_text("main")
            assert "IDR" in rep_txt and "USD" not in rep_txt, f"[{lang}] ui_tin report currency wrong: {rep_txt[:300]!r}"
            assert "m³" in rep_txt and "Mt" not in rep_txt, f"[{lang}] ui_tin report unit wrong: {rep_txt[:300]!r}"

        # 5. Second revision creates distinct project cleanly without overwriting revision 1
        tin_rev8 = _write_audit_csv(
            src, "tin_audit_rev8.csv", unit="kg/m³", element="sn_kgm3", density="", est_rev=8, src_rev=5, project_name="Timah Uji Rev8"
        )
        uid_rev8 = _upload_csv(port, tin_rev8)
        _, prev8 = _http_json(port, "POST", "/api/geosuite/preview", {"upload_id": uid_rev8})
        st_rev8, cr8 = _http_json(
            port,
            "POST",
            "/api/geosuite/create",
            {
                "upload_id": uid_rev8,
                "source_sha256": prev8["source_sha256"],
                "project_name": "ui_tin_rev8",
                "grade_col": "OK",
                "answers": tin_answers,
            },
        )
        assert st_rev8 == 200, cr8
        assert _sha256_file(tin_yaml) == previous_digest

        # 6. Negative test: modify SUPPORT_VOLUME_M3 on 1 block AFTER preview -> 409 "Model berubah, tinjau ulang"
        mut_csv = src / "tin_mutated.csv"
        mut_csv.write_text(tin_csv.read_text(encoding="utf-8").replace(",1250,", ",625,", 1), encoding="utf-8")
        uid_mut = _upload_csv(port, mut_csv)
        st_mprev, mprev = _http_json(port, "POST", "/api/geosuite/preview", {"upload_id": uid_mut})
        assert st_mprev == 200
        # Overwrite the staged upload copy directly (simulating source drift between preview and create)
        staged_matches = list((ws / ".geosuite-staging").rglob("tin_mutated.csv")) + list(ws.rglob(f"{uid_mut}*"))
        assert staged_matches, f"Could not locate uploaded CSV for {uid_mut}"
        for sm in staged_matches:
            if sm.is_file() and sm.suffix == ".csv":
                sm.write_text(sm.read_text(encoding="utf-8").replace(",1250,", ",500,", 1), encoding="utf-8")
        st_stale, stale_body = _http_json(
            port,
            "POST",
            "/api/geosuite/create",
            {
                "upload_id": uid_mut,
                "source_sha256": mprev["source_sha256"],
                "project_name": "ui_tin_stale",
                "grade_col": "OK",
                "answers": tin_answers,
            },
        )
        assert st_stale == 409 and "Model berubah, tinjau ulang" in json.dumps(stale_body), (
            f"Expected 409 stale rejection, got {st_stale}: {stale_body}"
        )
        assert not (ws / "projects" / "ui_tin_stale" / "project.yaml").exists()

        # 7. Demo portal stays read-only (403 on write/import endpoints)
        for ep in ("/api/geosuite/preview", "/api/geosuite/create", "/api/geosuite/handoff/claim"):
            st_demo, _ = _http_json(demo_port, "POST", ep, {})
            assert st_demo == 403, f"Demo should reject {ep} with 403, got {st_demo}"
    finally:
        pg.close()
        srv.shutdown()
        srv.server_close()
        demo_srv.shutdown()
        demo_srv.server_close()



