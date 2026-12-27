# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
WP-137 (UI-05) regression tests for PitOpt UI accessibility, language consistency,
button vertical alignment, and mobile (390x844) chart label legibility.

Covers all 24 UI screens in EN and ID modes across 1440x900 and 390x844 viewports.
"""
from __future__ import annotations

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

ALL_24_SCREENS = [
    "workspace",
    "unggah",
    "data",
    "qa",
    "parameter",
    "jalankan",
    "ringkasan",
    "pit-by-pit",
    "pit-final",
    "pushback",
    "rencana",
    "desain",
    "blok",
    "sensitivitas",
    "d-sumber",
    "d-sektor",
    "d-ramp",
    "d-generate",
    "d-validasi",
    "d-penampang",
    "d-ekspor",
    "3d",
    "bandingkan",
    "ekspor",
]

CHART_SCREENS = [
    "ringkasan",
    "pit-by-pit",
    "pit-final",
    "pushback",
    "rencana",
    "desain",
]

LEAKED_ID = re.compile(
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


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    src_run = RUNS / "example_tin"
    if not src_run.exists():
        pytest.skip("generated example_tin run missing")
    root = tmp_path_factory.mktemp("ui_a11y_i18n")
    for name in ("example_tin", "gold_oz"):
        run_dir = RUNS / name
        if not run_dir.exists():
            continue
        target = root / "projects" / name
        source = ROOT / "projects/example_tin" if name == "example_tin" else RUNS / "_src" / name
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("outputs", "out"))
        yml = target / "project.yaml"
        raw = yaml.safe_load(yml.read_text())
        raw.setdefault("output", {})["directory"] = "out"
        yml.write_text(yaml.safe_dump(raw))
        shutil.copytree(run_dir, target / "out")

    server = UIServer(("127.0.0.1", 0), make_handler(App(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--disable-gpu", "--disable-dev-shm-usage"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium unavailable: {exc}")
        yield b
        b.close()


def _open_page(browser, url: str, *, width: int, height: int, lang: str):
    pg = browser.new_page(viewport={"width": width, "height": height})
    pg.set_default_timeout(45000)
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"pageerror: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}") if m.type == "error" else None)
    pg.add_init_script(
        f"localStorage.setItem('pitopt-scenario-v2','example_tin/project');"
        f"localStorage.setItem('pitopt-lang','{lang}');"
        f"localStorage.removeItem('pitopt-theme');"
    )
    pg.goto(url)
    pg.wait_for_selector("nav.side")
    return pg


def _ensure_detailed_design(pg):
    pg.evaluate("location.hash = '#/d-generate'")
    pg.wait_for_selector(".pagehead button[data-act='dGenerate']")
    btn_text = pg.inner_text(".pagehead button[data-act='dGenerate']")
    if "Generate ulang" not in btn_text and "Regenerate" not in btn_text:
        pg.click(".pagehead button[data-act='dGenerate']")
        pg.wait_for_selector("#d3d canvas.s3d-canvas", timeout=60000)
        pg.wait_for_timeout(400)


def _audit_form_controls(pg) -> dict:
    return pg.evaluate(
        """() => {
        const unlabeled = [];
        const dupIds = [];
        const seenIds = new Set();
        const controls = [...document.querySelectorAll('input, select, textarea')];
        for (const el of controls) {
            if (el.id) {
                if (seenIds.has(el.id)) dupIds.push(el.id);
                seenIds.add(el.id);
            }
            if (el.type === 'hidden' || el.hidden) continue;
            const style = getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') continue;
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 && rect.height === 0) continue;

            let name = '';
            const ariaLabel = (el.getAttribute('aria-label') || '').trim();
            if (ariaLabel) name = ariaLabel;

            if (!name && el.getAttribute('aria-labelledby')) {
                const parts = el.getAttribute('aria-labelledby').trim().split(/\\s+/)
                    .map(id => document.getElementById(id)?.textContent?.trim() || '')
                    .filter(Boolean);
                name = parts.join(' ');
            }

            if (!name && el.labels && el.labels.length > 0) {
                name = [...el.labels].map(l => l.textContent.trim()).filter(Boolean).join(' ');
            }

            if (!name) {
                unlabeled.push({
                    tag: el.tagName.toLowerCase(),
                    type: el.getAttribute('type') || '',
                    id: el.id || '',
                    name: el.getAttribute('name') || '',
                    path: el.dataset?.path || el.dataset?.key || '',
                    html: el.outerHTML.slice(0, 140),
                });
            }
        }
        return { unlabeled, dupIds, totalVisible: controls.length };
    }"""
    )


@pytest.mark.parametrize("lang", ["en", "id"])
def test_all_24_screens_form_controls_have_accessible_names(browser, site, lang):
    """Every visible input, select, and textarea across all 24 screens must have an accessible name and unique id."""
    pg = _open_page(browser, site, width=1440, height=900, lang=lang)
    try:
        _ensure_detailed_design(pg)
        failures = {}
        dup_failures = {}

        for screen in ALL_24_SCREENS:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(350)
            res = _audit_form_controls(pg)
            if res["unlabeled"]:
                failures[screen] = res["unlabeled"]
            if res["dupIds"]:
                dup_failures[screen] = res["dupIds"]

            # On Quick / Upload screen, also inspect the Full Setup tab and loaded sample form fields.
            if screen == "unggah":
                pg.click("button[data-act='wMode'][data-v='full']")
                pg.wait_for_timeout(250)
                res_full = _audit_form_controls(pg)
                if res_full["unlabeled"]:
                    failures["unggah(full)"] = res_full["unlabeled"]
                if res_full["dupIds"]:
                    dup_failures["unggah(full)"] = res_full["dupIds"]
                pg.click("button[data-act='wMode'][data-v='quick']")
                pg.wait_for_timeout(200)

        # Also audit the Project Management modal form controls.
        pg.click("header button[data-act='manage']")
        pg.wait_for_selector("#modal")
        pg.wait_for_timeout(200)
        res_modal = _audit_form_controls(pg)
        if res_modal["unlabeled"]:
            failures["modal(manage)"] = res_modal["unlabeled"]
        if res_modal["dupIds"]:
            dup_failures["modal(manage)"] = res_modal["dupIds"]
        pg.click("#modal button[data-act='closeModal']")
        pg.wait_for_timeout(150)

        assert not dup_failures, f"[{lang}] Duplicate form control IDs: {dup_failures}"
        assert not failures, (
            f"[{lang}] Unlabeled form controls across screens: "
            + ", ".join(f"{k}: {len(v)} (e.g. {v[0]['html']})" for k, v in failures.items())
        )
        assert not pg.problems, pg.problems
    finally:
        pg.close()


def test_all_24_screens_english_mode_has_no_indonesian_leaks(browser, site):
    """All 24 screens (including Workspace) must render cleanly in EN without Indonesian words or missing i18n keys."""
    pg = _open_page(browser, site, width=1440, height=900, lang="en")
    try:
        _ensure_detailed_design(pg)
        leaks = {}
        missing_by_screen = {}

        for screen in ALL_24_SCREENS:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(350)
            visible = pg.evaluate(
                """() => {
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('pre').forEach(el => el.remove());
                return clone.innerText;
            }"""
            )
            found = sorted(set(LEAKED_ID.findall(visible)))
            if found:
                leaks[screen] = found

            missing = pg.evaluate(
                """() => {
                const titles = new Set((window.__pitopt.S.projects || []).map(p => p.title));
                return [...window.__pitopt.i18n.missing].filter(k => !titles.has(k.split(" · ")[0]));
            }"""
            )
            if missing:
                missing_by_screen[screen] = missing
            pg.evaluate("window.__pitopt.i18n.missing.clear()")

        assert not leaks, f"Indonesian words leaked in EN mode: {leaks}"
        assert not missing_by_screen, f"Missing EN i18n keys: {missing_by_screen}"
        assert not pg.problems, pg.problems
    finally:
        pg.close()


@pytest.mark.parametrize("lang,expected_label", [("en", "+ New Project (CSV/DXF)"), ("id", "+ Proyek Baru (CSV/DXF)")])
@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_new_project_button_text_is_vertically_centered(browser, site, lang, expected_label, width, height):
    """Anchor buttons such as '+ New Project (CSV/DXF)' must vertically center their label inside the button box."""
    pg = _open_page(browser, site, width=width, height=height, lang=lang)
    try:
        pg.evaluate("location.hash = '#/workspace'")
        pg.wait_for_selector("main h1")
        pg.wait_for_timeout(300)

        metrics = pg.evaluate(
            """(expected) => {
            const btns = [...document.querySelectorAll('main a.btn')];
            return btns.map(btn => {
                const br = btn.getBoundingClientRect();
                const range = document.createRange();
                range.selectNodeContents(btn);
                const tr = range.getBoundingClientRect();
                const btnMid = (br.top + br.bottom) / 2;
                const txtMid = (tr.top + tr.bottom) / 2;
                return {
                    text: btn.innerText.trim(),
                    matchesExpected: btn.innerText.trim() === expected,
                    btnHeight: br.height,
                    txtTopOffset: tr.top - br.top,
                    txtBottomOffset: br.bottom - tr.bottom,
                    midDelta: Math.abs(txtMid - btnMid),
                    clipped: tr.top < br.top - 1 || tr.bottom > br.bottom + 1,
                };
            });
        }""",
            expected_label,
        )
        assert any(m["matchesExpected"] for m in metrics), (
            f"Expected button {expected_label!r} not found on workspace; got {[m['text'] for m in metrics]}"
        )
        bad = [m for m in metrics if m["midDelta"] > 2.5 or m["clipped"]]
        assert not bad, f"[{lang} {width}x{height}] Misaligned/clipped a.btn labels: {bad}"
        assert not pg.problems, pg.problems
    finally:
        pg.close()


def _audit_svg_charts(pg) -> dict:
    return pg.evaluate(
        """() => {
        const doc = document.documentElement;
        const overflow = doc.scrollWidth > doc.clientWidth;
        const tooSmall = [];
        const clipped = [];
        const overlaps = [];
        let svgCount = 0;

        for (const svg of document.querySelectorAll('main svg[role="img"]')) {
            const sr = svg.getBoundingClientRect();
            if (sr.width === 0 || sr.height === 0) continue;
            svgCount++;
            const boxes = [];
            for (const txt of svg.querySelectorAll('text')) {
                const content = (txt.textContent || '').trim();
                if (!content) continue;
                const cs = getComputedStyle(txt);
                if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                const fs = parseFloat(cs.fontSize) || 0;
                const ctm = txt.getScreenCTM();
                const sx = ctm ? Math.hypot(ctm.a, ctm.b) : 1;
                const sy = ctm ? Math.hypot(ctm.c, ctm.d) : 1;
                const effPx = fs * Math.min(sx, sy);
                if (effPx < 9.95) {
                    tooSmall.push({ text: content, effPx: Number(effPx.toFixed(2)), fontSize: fs });
                }
                const r = txt.getBoundingClientRect();
                if (r.left < sr.left - 3 || r.right > sr.right + 3 || r.top < sr.top - 3 || r.bottom > sr.bottom + 3) {
                    clipped.push({ text: content, left: r.left - sr.left, right: sr.right - r.right, top: r.top - sr.top, bottom: sr.bottom - r.bottom });
                }
                boxes.push({ text: content, r });
            }
            for (let i = 0; i < boxes.length; i++) {
                for (let j = i + 1; j < boxes.length; j++) {
                    const a = boxes[i].r, b = boxes[j].r;
                    const ix = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
                    const iy = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
                    if (ix > 2 && iy > 2) {
                        const area = ix * iy;
                        const minArea = Math.min(a.width * a.height, b.width * b.height) || 1;
                        if (area / minArea > 0.15) {
                            overlaps.push({ a: boxes[i].text, b: boxes[j].text, ratio: Number((area / minArea).toFixed(2)) });
                        }
                    }
                }
            }
        }
        return { overflow, svgCount, scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth, tooSmall, clipped, overlaps };
    }"""
    )


@pytest.mark.parametrize("lang", ["en", "id"])
def test_mobile_390px_chart_labels_are_legible_and_unclipped(browser, site, lang):
    """At 390x844, SVG chart labels must render at >= 10px, stay within SVG bounds, not overlap, and not overflow the page."""
    pg = _open_page(browser, site, width=390, height=844, lang=lang)
    try:
        small_labels = {}
        clipped_labels = {}
        overlapping_labels = {}
        page_overflows = {}

        def record(key: str, report: dict, min_svgs: int = 1):
            assert report["svgCount"] >= min_svgs, f"[{lang}] {key} rendered {report['svgCount']} SVG chart(s), expected >= {min_svgs}"
            if report["overflow"]:
                page_overflows[key] = f"{report['scrollWidth']} > {report['clientWidth']}"
            if report["tooSmall"]:
                small_labels[key] = report["tooSmall"][:5]
            if report["clipped"]:
                clipped_labels[key] = report["clipped"][:5]
            if report["overlaps"]:
                overlapping_labels[key] = report["overlaps"][:5]

        for screen in CHART_SCREENS:
            pg.evaluate(f"location.hash = '#/{screen}'")
            pg.wait_for_selector("main h1")
            pg.wait_for_timeout(400)
            record(screen, _audit_svg_charts(pg), min_svgs=1)

        # Trigger charts.js:section() on the 3D & Section screen (#sec1 and #secv) at 390x844.
        pg.evaluate("location.hash = '#/3d'")
        pg.wait_for_selector("#secplan")
        pg.wait_for_timeout(400)
        box = pg.locator("#secplan").bounding_box()
        assert box and box["width"] > 20 and box["height"] > 20, "3d #secplan canvas not visible"
        pg.locator("#secplan").click(position={"x": box["width"] * 0.2, "y": box["height"] * 0.5})
        pg.wait_for_timeout(200)
        pg.locator("#secplan").click(position={"x": box["width"] * 0.8, "y": box["height"] * 0.5})
        pg.wait_for_selector('#sec1 svg[role="img"]', timeout=15000)
        pg.wait_for_selector('#secv svg[role="img"]', timeout=15000)
        pg.wait_for_timeout(300)
        record("3d(section)", _audit_svg_charts(pg), min_svgs=2)

        # Also check gold_oz sensitivity & summary SVG charts at 390px when available.
        if pg.locator("#proyek option[value='gold_oz']").count():
            pg.select_option("#proyek", "gold_oz")
            pg.wait_for_timeout(400)
            for screen in ("ringkasan", "sensitivitas"):
                pg.evaluate(f"location.hash = '#/{screen}'")
                pg.wait_for_selector("main h1")
                pg.wait_for_timeout(400)
                record(f"gold_oz/{screen}", _audit_svg_charts(pg), min_svgs=1)

        assert not page_overflows, f"[{lang}] Horizontal page overflow at 390px: {page_overflows}"
        assert not small_labels, f"[{lang}] SVG chart labels < 10px at 390px: {small_labels}"
        assert not clipped_labels, f"[{lang}] SVG chart labels clipped outside SVG at 390px: {clipped_labels}"
        assert not overlapping_labels, f"[{lang}] Overlapping SVG chart labels at 390px: {overlapping_labels}"
        assert not pg.problems, pg.problems
    finally:
        pg.close()
