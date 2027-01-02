// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
import { S, subscribe, loadProjects, select, notify, setTheme, scenarioMeta } from "./store.js";
import { esc, fmt, fmtInt, api, qs, toast, tr, $, isDemo, localOnly } from "./util.js";
import { A } from "./actions.js";
import { lang, setLang, loadDictionary, tx, t, locale, seen, missing } from "./i18n.js";
import "./commands.js";
import "./chat-panel.js";
import "./tutorial-guide.js";
import "./manage.js";
import { modal, closeModal } from "./modal.js";
import * as workspace from "./views/workspace.js";
import * as summary from "./views/summary.js";
import * as pitbypit from "./views/pitbypit.js";
import * as plan from "./views/plan.js";
import * as view3d from "./views/view3d.js";
import * as params from "./views/params.js";
import { pollJob } from "./run.js";
import * as upload from "./views/upload.js";
import * as blocks from "./views/blocks.js";
import * as misc from "./views/misc.js";
import * as dSumber from "./views/design_sumber.js";
import * as dSektor from "./views/design_sektor.js";
import * as dRamp from "./views/design_ramp.js";
import * as dGenerate from "./views/design_generate.js";
import * as dValidasi from "./views/design_validasi.js";
import * as dPenampang from "./views/design_penampang.js";
import * as dEkspor from "./views/design_ekspor.js";
import { D } from "./design/core.js";

const VIEWS = {
  workspace, ringkasan: summary, "pit-by-pit": pitbypit, "pit-final": pitbypit, pushback: plan, rencana: plan, desain: plan,
  "d-sumber": dSumber, "d-sektor": dSektor, "d-ramp": dRamp, "d-generate": dGenerate, "d-validasi": dValidasi,
  "d-penampang": dPenampang, "d-ekspor": dEkspor,
  quick: upload, unggah: upload, blok: blocks, sensitivitas: misc, "3d": view3d, parameter: params, data: misc, qa: misc, jalankan: misc, bandingkan: misc, ekspor: misc,
};
const $app = document.getElementById("app");
let mounted = null;

A.closeModal = closeModal;
A.go = (el) => { location.hash = `#/${el.dataset.go}`; };
function renderDemoBanner() {
  const banner = $("#demo-banner");
  if (!banner || !document.body.classList.contains("demo")) return;
  banner.innerHTML = `<span>${t("PitOpt Web Workspace (Dataset Studi Kasus) — Gunakan aplikasi desktop lokal untuk memproses block model & DXF Anda sendiri.")}</span><a href="/">${t("Beranda PitOpt →")}</a><a href="#/unggah">${t("Jalankan dengan data Anda →")}</a><a href="${esc(S.demoRepoUrl)}/blob/main/docs/FEATURE-MATRIX.md">${t("Demo vs Lokal")}</a><a href="${esc(S.demoRepoUrl)}" target="_blank" rel="noopener noreferrer">★ ${t("Star di GitHub")}</a>`;
}
A.lang = (el) => { setLang(el.dataset.v); renderDemoBanner(); closeModal(); notify(); window.PitOptChat?.refreshI18n(); window.PitOptTutorial?.refreshI18n(); };
A.theme = () => setTheme(S.theme === "dark" ? "light" : "dark");
A.aiChat = (el) => window.PitOptChat?.toggle(el);
A.tutorial = () => (window.PitOptTutorial?.isOpen() ? window.PitOptTutorial.stop() : window.PitOptTutorial?.start(0));
A.showLog = async () => {
  const { log } = await api(`/api/runlog?${qs({ project: S.project, scenario: S.scenario })}`);
  modal("Log run", `<pre class="log">${esc(log.join("\n") || t("Belum ada log untuk skenario ini."))}</pre>`);
};
A.package = () => { if (isDemo()) return; location.href = `/api/package?${qs({ project: S.project, scenario: S.scenario })}`; };
A.download = (el) => { location.href = `/api/download?${qs({ project: S.project, scenario: S.scenario, file: el.dataset.file })}`; };

function route() {
  const name = (location.hash.replace(/^#\/?/, "") || "ringkasan").split("?")[0];
  S.view = VIEWS[name] ? name : "ringkasan";
  render();
}

const NAV = [
  ["unggah", "00", "Estimasi Cepat"], ["data", "01", "Data"], ["qa", "02", "QA Data"], ["parameter", "03", "Parameter"], ["jalankan", "04", "Jalankan"],
];

function pillFor(id, r) {
  if (S.loading) return id === "unggah" ? "" : `<span class="pill mute" title="Memuat…">…</span>`;
  if (!r) return `<span class="pill mute">belum</span>`;
  if (id === "data") return `<span class="pill ok">OK</span>`;
  if (id === "qa") {
    const n = r.qa.checks.filter((c) => c.status === "peringatan" || c.status === "blokir").length;
    return n ? `<span class="pill warn">${n} ⚠</span>` : `<span class="pill ok">OK</span>`;
  }
  if (id === "parameter") return r.assumptions.length ? `<span class="pill warn">${r.assumptions.length} asumsi</span>` : "";
  if (id === "jalankan") return S.job && S.job.status === "running" ? `<span class="pill run">berjalan</span>` : `<span class="num xs muted">${r.meta.duration_s ? fmt(r.meta.duration_s, 0) + " s" : ""}</span>`;
  return "";
}

// Detailed design (06): the steps, in order, with what each shows in the sidebar.
const DESIGN = [["d-sumber", "Sumber shell"], ["d-sektor", "Crest & Sektor"], ["d-ramp", "Ramp"], ["d-generate", "Generate & Tinjau"], ["d-validasi", "Validasi"], ["d-penampang", "Penampang 1:1"], ["d-ekspor", "Ekspor"]];
const RAIL = new Set(["d-sektor", "d-ramp", "d-generate"]);        // the working screens give their room to the drawing
function designPill(id) {
  const st = D.state;
  if (!st?.has_results) return "";
  const checks = D.result?.document?.provenance?.validation || st.session?.status || {};
  const n = D.result ? D.result.document.findings.filter((f) => f.status !== "OK").length : 0;
  if (id === "d-sumber") return `<span class="pill ok">OK</span>`;
  if (id === "d-sektor") return `<span class="pill mute">${(st.sectors || []).length} sektor</span>`;
  if (id === "d-ramp") return st.ramp ? `<span class="pill mute">${esc(st.params.detail.ramp.pattern === "spiral" ? "spiral" : "switchback")}</span>` : `<span class="pill warn">isi</span>`;
  if (id === "d-generate") return D.job?.status === "running" ? `<span class="pill run">berjalan</span>` : D.result ? `<span class="num xs muted">${D.result.benches.length} bench</span>` : `<span class="pill mute">belum</span>`;
  if (id === "d-validasi") return D.result ? (n ? `<span class="pill warn">${n} ⚠</span>` : `<span class="pill ok">OK</span>`) : "";
  void checks;
  return "";
}

function shell() {
  const { project } = scenarioMeta();
  const r = S.results, meta = r?.meta;
  const v = r?.verification;
  const clean = v && v.walls === 0 && v.cone === 0 && v.schedule === 0;
  const when = meta?.run_at ? new Date(meta.run_at).toLocaleString(locale(), { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const sub = (id, label) => `<a href="#/${id}" data-go="${id}" class="${S.view === id ? "active" : ""}" ${S.view === id ? 'aria-current="page"' : ""}>${label}</a>`;
  const nav = (id, no, label, extra = "") => `<a href="#/${id}" class="nav ${S.view === id ? "active" : ""}" data-go="${id}" ${S.view === id ? 'aria-current="page"' : ""}><span class="no num">${no}</span><span class="grow">${label}</span>${extra}</a>`;
  const inDesign = S.view.startsWith("d-");
  const inResult = ["ringkasan", "pit-by-pit", "pit-final", "pushback", "rencana", "desain", "blok", "sensitivitas"].includes(S.view);
  const compareCount = project ? project.scenarios.filter((s) => s.has_results).length : 0;
  const userProjs = S.projects.filter((p) => p.kind === "user");
  const sampleProjs = S.projects.filter((p) => p.kind !== "user");
  const projOpt = (p) => `<option value="${esc(p.id)}" ${p.id === S.project ? "selected" : ""}>${esc(p.title)}</option>`;
  const projOptions = (!S.demoMode && userProjs.length && sampleProjs.length)
    ? `<optgroup label="Proyek Saya">${userProjs.map(projOpt).join("")}</optgroup><optgroup label="Dataset Sampel">${sampleProjs.map(projOpt).join("")}</optgroup>`
    : S.projects.map(projOpt).join("");
  return `
<header class="top">
  <div class="brand"><a class="brand-link" href="/"><img src="/static/img/pitopt.svg" width="24" height="24" alt="">PitOpt</a><span class="tag num">v${esc(S.appVersion)}</span></div>
  <div class="vsep"></div>
  <div class="field"><label for="proyek">Proyek</label><select id="proyek" data-on="project">${projOptions}</select></div>
  <div class="field"><label for="skenario">Skenario</label><select id="skenario" data-on="scenario">${(project?.scenarios || []).map((s) => `<option value="${esc(s.id)}" ${s.id === S.scenario ? "selected" : ""}>${esc(s.label)}${s.has_results ? "" : " · belum dijalankan"}</option>`).join("")}</select></div>
  <div class="grow"></div>
  ${meta ? `<div class="runinfo num">Run <span>${esc(when)}</span> · ${meta.shells} shell · ${fmt(meta.duration_s, 0)} s<br><span class="${clean ? "good" : "bad"}">verifikasi ${v.walls}/${v.cone}/${v.schedule} pelanggaran</span></div>` : ""}
  ${localOnly('<button class="btn" data-act="manage" title="Proyek baru, ganti nama, hapus">Kelola</button>', "Hanya tersedia di instalasi lokal — tidak dapat membuat, mengganti nama, atau menghapus proyek di demo web.")}
  <button class="btn" data-act="tutorial" title="Panduan Estimasi Cadangan" aria-label="Panduan Estimasi Cadangan">?</button>
  <div class="tabs lang" role="group" aria-label="Language"><button data-act="lang" data-v="id" class="${lang === "id" ? "on" : ""}" aria-pressed="${lang === "id"}" title="Bahasa Indonesia">ID</button><button data-act="lang" data-v="en" class="${lang === "en" ? "on" : ""}" aria-pressed="${lang === "en"}" title="English">EN</button></div>
  <button class="btn" data-act="theme" title="Mode gelap / terang" aria-label="Mode gelap / terang" aria-pressed="${S.theme === "dark"}">${S.theme === "dark" ? "☀" : "☾"}</button>
  <button class="btn pitopt-ai-header-btn" id="pitoptAiHeaderBtn" data-act="aiChat" title="Chat AI opsional" aria-label="Chat AI opsional" aria-expanded="false"><span class="pitopt-ai-dot" aria-hidden="true"></span>AI</button>
  ${S.demoMode ? `<button class="btn primary" data-go="unggah">${t("Pakai data Anda →")}</button>` : `<button class="btn primary" data-act="package" ${r ? "" : "disabled"}>Ekspor .zip</button>`}
</header>
<div class="shell">
  <nav class="side ${RAIL.has(S.view) ? "rail" : ""}" aria-label="Alur kerja">
    <div class="navh">ALUR KERJA</div>
    ${S.demoMode ? "" : nav("workspace", "WS", "Workspace Proyek")}
    ${NAV.map(([id, no, label]) => nav(id, no, label, pillFor(id, r))).join("")}
    <a href="#/ringkasan" class="nav parent ${inResult ? "active" : ""}" data-go="ringkasan"><span class="no num">05</span><span class="grow">Hasil</span></a>
    <div class="subnav">
      ${sub("ringkasan", "Ringkasan")}${sub("pit-by-pit", "Pit by Pit")}${sub("pit-final", "Pit Final")}${sub("pushback", "Pushback")}${sub("rencana", "Rencana Periode")}${sub("desain", "Desain")}${sub("blok", "Model Blok")}${sub("sensitivitas", "Sensitivitas")}
    </div>
    <a href="#/d-sumber" class="nav parent ${inDesign ? "active" : ""}" data-go="d-sumber"><span class="no num">06</span><span class="grow">Desain Detail</span></a>
    <div class="subnav">${DESIGN.map(([id, label]) => `<a href="#/${id}" data-go="${id}" class="${S.view === id ? "active" : ""}" ${S.view === id ? 'aria-current="page"' : ""}><span>${label}</span>${designPill(id)}</a>`).join("")}</div>
    ${nav("3d", "07", "3D &amp; Penampang", `<span class="num xs muted">VE ${fmt(S.ve, 0)}×</span>`)}
    ${nav("bandingkan", "08", "Bandingkan", `<span class="num xs muted">${compareCount}</span>`)}
    ${nav("ekspor", "09", "Ekspor")}
    ${r ? `<div class="side-foot"><div class="navh" style="padding:0">PIT FINAL AKTIF</div><div class="num" style="font-size:13px;font-weight:600">RF ${fmt(r.final_pit.rf, 2)} · shell ${r.final_pit.shell}</div><div class="xs muted" style="line-height:1.45">${esc(tr(r.final_pit.reason).replace(/ \(puncak.*$/, ""))}</div></div>` : ""}
  </nav>
  <main id="main"></main>
</div>`;
}

function render() {
  const main = $("#main");
  const scroll = main ? main.scrollTop : 0;
  const same = mounted === S.view;
  if (mounted && VIEWS[mounted]?.unmount) VIEWS[mounted].unmount(S.view);
  $app.innerHTML = tx(shell());
  const mainEl = $("#main");
  const view = VIEWS[S.view];
  if (S.loading) mainEl.innerHTML = tx(`<div class="loading">Memuat…</div>`);
  else mainEl.innerHTML = tx(view.render(S.view));
  if (!S.loading && S.freshness && S.freshness.status !== "current") {
    mainEl.insertAdjacentHTML("afterbegin", `<div class="banner bad freshness-banner">${esc(t(S.freshness.reason))}</div>`);
  }
  mounted = S.view;
  if (view.mount && !S.loading) view.mount(mainEl, S.view);
  if (same) mainEl.scrollTop = scroll;
  window.__pitoptSyncAiHeaderBtn?.();
  if (window.PitOptChat?.isOpen?.()) window.PitOptChat.refreshI18n();
}

$app.addEventListener("click", (e) => {
  const go = e.target.closest("[data-go]");
  if (go && !e.target.closest("[data-act]")) { e.preventDefault(); location.hash = `#/${go.dataset.go}`; return; }
  const el = e.target.closest("[data-act]");
  if (el && !el.disabled && !el.hasAttribute("disabled") && !el.dataset.demoLocked && A[el.dataset.act]) A[el.dataset.act](el, e);
});
document.addEventListener("click", (e) => {
  const el = e.target.closest("#modal [data-act]");
  if (el && !el.disabled && !el.hasAttribute("disabled") && !el.dataset.demoLocked && A[el.dataset.act]) A[el.dataset.act](el, e);
});
$app.addEventListener("change", async (e) => {
  const on = e.target.dataset.on;
  if (on === "project") {
    const p = S.projects.find((x) => x.id === e.target.value);
    const sc = p.scenarios.find((x) => x.has_results) || p.scenarios[0];
    await select(p.id, sc.id);
  } else if (on === "scenario") await select(S.project, e.target.value);
  else if (on && A[on]) A[on](e.target, e);
});
$app.addEventListener("input", (e) => { const on = e.target.dataset.input; if (on && A[on]) A[on](e.target, e); });
$app.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const el = e.target.closest("[role='button'][data-act], a[data-act]");
  if (!el || el.disabled || el.hasAttribute("disabled") || el.dataset.demoLocked) return;
  e.preventDefault();
  if (A[el.dataset.act]) A[el.dataset.act](el, e);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.getElementById("modal")) {
    e.__pitoptModalClosed = true;
    closeModal();
  }
});

subscribe(render);
window.addEventListener("hashchange", route);
document.documentElement.dataset.theme = S.theme === "dark" ? "dark" : "";
window.__pitopt = { S, A, i18n: { seen, missing } };
let handoffBusy = false;
async function checkGeoSuiteHandoff() {
  if (S.demoMode || handoffBusy || upload.isGeoSuiteBusy?.()) return;
  handoffBusy = true;
  try {
    const res = await api("/api/geosuite/handoff/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (res?.claimed && res.is_geosuite_audit && res.preview) {
      await upload.openGeoSuiteStaged(res);
    }
  } catch { /* no queued handoff or offline */ }
  finally { handoffBusy = false; }
}

// Load demo mode before the first render so a new hosted-demo visitor sees English immediately.
loadDictionary().then(async () => {
  const meta = await api("/api/meta").catch(() => ({}));
  if (meta.demo) {
    document.body.classList.add("demo");
    if (!localStorage.getItem("pitopt-lang")) setLang("en");
  }
  setLang(lang);
  renderDemoBanner();
  await loadProjects();
  const job = await api("/api/current-job").catch(() => null);
  if (job?.status === "running") { S.job = { ...job, sourceScenario: S.project === job.project ? S.scenario : job.scenario, selectionVersion: S.selectionVersion }; pollJob(); }
  route();
  if (!S.demoMode) {
    await checkGeoSuiteHandoff();
    window.addEventListener("focus", checkGeoSuiteHandoff);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") checkGeoSuiteHandoff();
    });
  }
  window.PitOptChat?.boot?.();
  window.__pitoptAppReady = true;
}).catch((e) => { $app.innerHTML = `<div class="loading">${esc(t("Gagal memuat proyek"))}: ${esc(e.message)}</div>`; });
