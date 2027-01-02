// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// New project & 1-screen Quick Pit Estimation: sample/CSV → instant pre-validation & RAM → run → KPI & 3D.
import { S, notify, loadProjects2, select, ensureGrids3d } from "../store.js";
import { A } from "../actions.js";
import { fmt, fmtInt, mUSD, mt, pcts, esc, api, qs, toast, tr, reportUnits, unitLabels, matAmt, srAmt } from "../util.js";
import { pageHead, kpi } from "./common.js";
import { pollJob } from "../run.js";
import { t } from "../i18n.js";

const fresh = () => ({
  mode: "quick",
  title: "", slug: "", sampleSource: "", block: null, surface: null, progress: null, busy: false, error: null, warnings: [],
  map: {}, size: {}, density: "", uniques: {}, include_classes: [], ore_domains: [],
  eco: { grade_basis: "mass_percent", mining_recovery: 1, dilution: 0, royalty_rate: 0, mining_cost_per_tonne: "", processing_cost_per_tonne: 0 },
  products: [{ name: "", grade_col: "", price: "", price_unit: "t", plant_recovery: 1, processing_cost_per_tonne: 0, selling_cost_per_tonne: 0, density: "" }],
  rb: { target: { dx: "", dy: "", dz: "" }, parent: { dx: "", dy: "", dz: "" }, grades: [], grade_bases: {}, strip: false, busy: false, err: null, result: null },
  crs: "", vertical_datum: "", volume_col: "", unestimated_action: "reject", slope_angle: 45, capacity: "", total_capacity: "", periods: "", discount_rate: 0.1, bench_height: "", bench_face_angle: 65, ramp_truck_width: 6.5, touched: new Set(),
  ram: null, ramBusy: false, quickProject: null,
});
let w = fresh();
let gs = null;
let plotlyLoader = null;
const slug = () => (w.slug || w.title).trim().toLowerCase().replace(/[^0-9a-z_-]+/g, "_").replace(/^_+|_+$/g, "");

function gsSlug(text) {
  return String(text || "").trim().toLowerCase().replace(/[^0-9a-z_-]+/g, "_").replace(/^_+|_+$/g, "");
}

function initGeoSuiteAnswers(preview) {
  return {
    product_name: "",
    grade_unit: "",
    price: "",
    price_unit: "",
    currency: "",
    cost_basis: preview.volumetric ? "m3" : "t",
    mining_cost: "",
    processing_cost: "",
    rehabilitation_cost: "",
    selling_cost: "",
    royalty_rate: "",
    mining_recovery: "",
    dilution: "",
    plant_recovery: "",
    density: "",
    overall_slope_deg: "",
    ore_capacity: "",
    periods: "",
    discount_rate: "",
    unestimated_action: "",
  };
}

export function isGeoSuiteBusy() {
  return Boolean(gs?.busy);
}

export async function openGeoSuiteStaged(data) {
  if (!data || !data.upload_id || !data.preview || S.demoMode || gs?.busy) return;
  if (gs?.upload_id && gs.upload_id !== data.upload_id) {
    const oldId = gs.upload_id;
    gs = null;
    try {
      await api("/api/geosuite/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id: oldId }),
      });
    } catch { /* ignore cleanup error */ }
  }
  const p = data.preview;
  const fname = data.file_name || p.file_name || "model.csv";
  const defaultName = p.project_name || fname.replace(/\.csv$/i, "").replace(/[_-]+/g, " ").trim() || "GeoSuite Project";
  gs = {
    upload_id: data.upload_id,
    file_name: fname,
    preview: p,
    project_name: defaultName,
    default_name: defaultName,
    grade_col: p.grade_col || "",
    answers: initGeoSuiteAnswers(p),
    error: null,
    questions: [],
    busy: false,
    profileKey: "",
    profile: null,
    profileApplied: false,
    approvedProfileKeys: [],
  };
  location.hash = "#/unggah";
  notify();
}

export async function openGeoSuiteFile(file) {
  if (!file || S.demoMode) return;
  if (gs?.upload_id) {
    const oldId = gs.upload_id;
    gs = null;
    try {
      await api("/api/geosuite/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id: oldId }),
      });
    } catch { /* ignore cleanup error */ }
  }
  w.error = null;
  w.progress = { kind: "block", name: file.name, pct: 0 };
  notify();
  const res = await new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/geosuite/upload?${qs({ name: file.name })}`);
    xhr.setRequestHeader("X-PitOpt", "1");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) { w.progress.pct = e.loaded / e.total; notify(); }
    };
    xhr.onload = () => {
      let data;
      try { data = JSON.parse(xhr.responseText); } catch { data = { error: "respon tidak valid" }; }
      resolve({ status: xhr.status, data });
    };
    xhr.onerror = () => resolve({ status: 0, data: { error: "Unggah gagal (koneksi)." } });
    xhr.send(file);
  });
  w.progress = null;
  if (res.status !== 200) {
    w.error = res.data?.error || "Unggah gagal";
    location.hash = "#/unggah";
    notify();
    return;
  }
  if (res.data.is_geosuite_audit && res.data.preview) {
    const p = res.data.preview;
    const defaultName = p.project_name || file.name.replace(/\.csv$/i, "").replace(/[_-]+/g, " ").trim() || "GeoSuite Project";
    gs = {
      upload_id: res.data.upload_id,
      file_name: res.data.file_name,
      preview: p,
      project_name: defaultName,
      default_name: defaultName,
      grade_col: p.grade_col || "",
      answers: initGeoSuiteAnswers(p),
      error: null,
      questions: [],
      busy: false,
      profileKey: "",
      profile: null,
      profileApplied: false,
      approvedProfileKeys: [],
    };
    location.hash = "#/unggah";
    notify();
    return;
  }
  // Not a GeoSuite audit CSV: clean up staging ID if server returned one, and route to legacy wizard.
  if (res.data.upload_id) {
    try {
      await api("/api/geosuite/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id: res.data.upload_id }),
      });
    } catch { /* ignore cleanup error */ }
  }
  gs = null;
  location.hash = "#/unggah";
  uploadLegacy(file, "block");
}

function ensureQuickTitle(prefix = "Quick Pit") {
  if (!slug()) {
    const tag = Date.now().toString(36).slice(-4);
    w.title = `${prefix} ${tag}`;
    w.slug = slug();
  }
}

function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  return (plotlyLoader ||= new Promise((ok, no) => {
    const s = document.createElement("script"); s.src = "/static/vendor/plotly.min.js";
    s.onload = () => ok(window.Plotly); s.onerror = () => no(new Error(t("Plotly gagal dimuat"))); document.head.appendChild(s);
  }));
}

async function upload(file, kind) {
  if (kind === "block") {
    await openGeoSuiteFile(file);
    return;
  }
  uploadLegacy(file, kind);
}

function uploadLegacy(file, kind) {
  if (w.mode === "quick") ensureQuickTitle("Quick Pit");
  const project = slug();
  if (!project) return toast("Isi nama proyek dulu.");
  w.error = null; w.progress = { kind, name: file.name, pct: 0 }; notify();
  const xhr = new XMLHttpRequest();
  xhr.open("POST", `/api/upload?${qs({ project, name: file.name })}`);
  xhr.setRequestHeader("X-PitOpt", "1");
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) { w.progress.pct = e.loaded / e.total; notify(); } };
  xhr.onload = async () => {
    w.progress = null;
    let res; try { res = JSON.parse(xhr.responseText); } catch { res = { error: "respon tidak valid" }; }
    if (xhr.status !== 200) { w.error = res.error || "Unggah gagal"; return notify(); }
    if (kind === "block") await acceptBlock(res); else acceptSurface(res);
    notify();
  };
  xhr.onerror = () => { w.progress = null; w.error = "Unggah gagal (koneksi)."; notify(); };
  xhr.send(file);
}

const _RB_QA_COL_RE = /^(KRIGE_?VAR|KRIG_?VAR|NEAR_?DIST|N_?NEIGHBORS?|N_?HOLES?|NSAMP|N_?COMP|PASS|SUPPORT_VOLUME_M3|KV|KE|SLOPE_EFF|VOLUME|FILL|EST_PASS|SEARCH_PASS)$/i;

function _rbStructuralSet() {
  const m = w.map || {};
  return new Set([m.x_col, m.y_col, m.z_col, m.density_col, m.dx_col, m.dy_col, m.dz_col, w.volume_col].filter(Boolean));
}

function _pruneRbGrades() {
  const skip = _rbStructuralSet();
  w.rb.grades = (w.rb.grades || []).filter((c) => !skip.has(c));
  for (const col of Object.keys(w.rb.grade_bases || {})) {
    if (!w.rb.grades.includes(col)) delete w.rb.grade_bases[col];
  }
}

async function acceptBlock(res) {
  const info = res.inspect;
  if (info.kind === "surface" || info.kind === "surface_csv") { w.error = "Berkas ini terlihat seperti topografi, bukan model blok. Unggah di kotak Topografi."; return; }
  w.block = { file: res.file, info };
  w.crs = info.crs || "";
  w.vertical_datum = info.vertical_datum || "";
  w.map = { x_col: info.guess?.x || "", y_col: info.guess?.y || "", z_col: info.guess?.z || "", density_col: info.guess?.density || "", domain_col: info.guess?.domain || "", class_col: info.guess?.class || "", dx_col: info.guess?.dx || "", dy_col: info.guess?.dy || "", dz_col: info.guess?.dz || "" };
  w.size = { dx: info.spacing?.x || "", dy: info.spacing?.y || "", dz: info.spacing?.z || "" };
  w.bench_height = info.spacing?.z || "";
  w.volume_col = "";
  const skip = _rbStructuralSet();
  w.rb = { ...fresh().rb, grades: (info.numeric || []).filter((c) => !skip.has(c) && !_RB_QA_COL_RE.test(c)) };
  const grades = Object.keys(info.stats || {}).filter((c) => c !== w.map.density_col);
  if (grades.length === 1 && !w.products[0].grade_col) { w.products[0].grade_col = grades[0]; w.products[0].name ||= grades[0].replace(/_?(PCT|PPM|GPT)$/i, ""); }
  w.warnings = [...(info.warnings || [])];
  w.ram = info.ram_default || null;
  await loadUniques("domain_col"); await loadUniques("class_col");
  checkExtents();
  if (w.mode === "quick" && !w.ram) await refreshRam();
}

function acceptSurface(res) {
  const i = res.inspect;
  w.surface = { file: res.file, info: i, format: i.format };
  if (i.format === "csv") w.surface.map = { x_col: i.guess.x || "", y_col: i.guess.y || "", z_col: i.guess.z || "" };
  checkExtents();
}

function checkExtents() {
  w.warnings = w.warnings.filter((x) => !x.startsWith("Topografi"));
  const e = w.block?.info.extent, s = w.surface?.info.extent;
  if (!e || !s) return;
  for (const [k, label] of [["x", "Easting"], ["y", "Northing"]]) if (s[k][1] < e[k][0] || s[k][0] > e[k][1]) w.warnings.push(`Topografi: ${label} (${fmt(s[k][0], 0)}–${fmt(s[k][1], 0)}) tidak beririsan dengan model blok (${fmt(e[k][0], 0)}–${fmt(e[k][1], 0)}). Sistem koordinat berbeda?`);
}

async function loadUniques(key) {
  const col = w.map[key];
  if (!col) { delete w.uniques[key]; return; }
  try { w.uniques[key] = await api(`/api/uniques?${qs({ project: slug(), file: w.block.file, col })}`); } catch { delete w.uniques[key]; }
}

async function refreshRam() {
  const rows = w.block?.info?.rows, dx = Number(w.size.dx), dy = Number(w.size.dy), dz = Number(w.size.dz), angle = Number(w.slope_angle);
  if (!(rows > 0 && dx > 0 && dy > 0 && dz > 0 && angle > 0 && angle < 90)) { w.ram = null; return; }
  w.ramBusy = true;
  try {
    w.ram = await api("/api/quick/ram", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rows, dx, dy, dz, slope_angle: angle }) });
  } catch { /* keep previous or null */ }
  w.ramBusy = false;
}

const upId = (path) => "up-" + String(path).replace(/[^a-zA-Z0-9_-]+/g, "-");
const sel = (path, options, value, blank = "— tidak ada —", attrs = "") => `<select id="${esc(upId(path))}" data-on="wset" data-path="${path}" ${attrs}>${blank === null ? "" : `<option value="">${blank}</option>`}${options.map((o) => `<option ${o === value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
const num = (path, value, ph = "", attrs = "") => `<input id="${esc(upId(path))}" type="text" inputmode="decimal" data-on="wset" data-path="${path}" data-num="1" value="${esc(value ?? "")}" placeholder="${esc(ph)}" ${attrs}>`;
const fld = (label, input, hint = "") => {
  let ctl = input;
  let idMatch = ctl.match(/<(?:input|select|textarea)\b[^>]*\bid="([^"]+)"/);
  let id = idMatch ? idMatch[1] : "";
  if (!id) {
    const pathMatch = ctl.match(/<(?:input|select|textarea)\b[^>]*\bdata-path="([^"]+)"/);
    if (pathMatch) {
      id = upId(pathMatch[1]);
      ctl = ctl.replace(/<(input|select|textarea)\b/, `<$1 id="${esc(id)}"`);
    }
  }
  return `<div class="fld"><label${id ? ` for="${esc(id)}"` : ""}>${label}</label>${ctl}${hint ? `<div class="hint">${hint}</div>` : ""}</div>`;
};
const drop = (kind, title, hint, done) => `<label class="drop ${done ? "done" : ""}"><input type="file" hidden data-on="wfile" data-kind="${kind}" accept="${kind === "block" ? ".csv" : ".dxf,.csv"}">
  <b>${title}</b><span class="muted small">${done ? `<span class="good">✓</span> ${esc(done)}` : hint}</span></label>`;

function renderQuick() {
  const b = w.block, i = b?.info, cols = i?.columns || [], numeric = i?.numeric || [];
  const sampleOpts = S.projects.map((p) => `<option value="${esc(p.id)}" ${(w.sampleSource || S.projects[0]?.id) === p.id ? "selected" : ""}>${esc(p.title || p.id)}</option>`).join("");
  const uploading = w.progress ? `<div class="banner small" style="margin-top:12px">Mengunggah ${esc(w.progress.name)} — ${fmt(w.progress.pct * 100, 0)}%<div class="bar"><div style="width:${w.progress.pct * 100}%"></div></div></div>` : "";

  const ram = w.ram;
  const ramPill = !ram ? "" : ram.status === "ok"
    ? `<span class="pill ok">RAM cukup</span>`
    : ram.status === "warn"
      ? `<span class="pill warn">Mendekati batas RAM</span>`
      : `<span class="pill bad">Melebihi RAM</span>`;
  const precheck = !b
    ? `<div class="empty" style="padding:28px">Pilih dataset contoh atau unggah CSV untuk melihat pra-validasi dan estimasi memori instan.</div>`
    : `<div class="kv">
        <span>Jumlah blok</span><span>${fmtInt(i.rows)}</span>
        <span>Ukuran blok</span><span>${w.size.dx ? `${fmt(w.size.dx, 1)} × ${fmt(w.size.dy, 1)} × ${fmt(w.size.dz, 1)} m` : "–"}</span>
        <span>Kisi reguler</span><span><span class="pill ${i.regular === false ? "warn" : "ok"}">${i.regular === false ? "Tidak reguler" : "OK"}</span></span>
        <span>Kolom X / Y / Z</span><span>${esc(w.map.x_col || "–")} / ${esc(w.map.y_col || "–")} / ${esc(w.map.z_col || "–")}</span>
        ${ram ? `<span>Estimasi RAM solver</span><span>${fmt(ram.need_gb, 2)} GB ${ramPill}</span>` : ""}
        ${ram?.available_gb != null ? `<span>RAM tersedia</span><span>${fmt(ram.available_gb, 1)} GB</span>` : ""}
      </div>
      ${ram && !ram.fits ? `<div class="banner bad small" style="margin-top:10px">Model melebihi kapasitas RAM tersedia. Gunakan reblock di Pengaturan Lengkap atau kecilkan area model.</div>` : ""}
      ${i.regular === false ? `<div class="banner warn small" style="margin-top:10px">Model tidak reguler — gunakan Pengaturan Lengkap untuk reblock sebelum optimasi.</div>` : ""}
      ${(w.warnings || []).map((x) => `<div class="banner warn small" style="margin-top:8px">${esc(x)}</div>`).join("")}`;

  const p0 = w.products[0];
  const needsDensity = b && !w.map.density_col;
  const quickReady = b && (i.regular !== false) && w.map.x_col && w.map.y_col && w.map.z_col && slug()
    && (w.capacity || w.periods) && w.eco.mining_cost_per_tonne !== ""
    && (!needsDensity || Number(w.density) > 0)
    && p0.name && p0.grade_col && Number(p0.price) > 0
    && Number(w.slope_angle) > 0 && Number(w.slope_angle) < 90
    && (!ram || ram.fits);
  const jobRunning = S.job && S.job.project === w.quickProject && S.job.status === "running";
  const jobError = S.job && S.job.project === w.quickProject && S.job.status === "error";
  const hasQuickResults = w.quickProject && S.project === w.quickProject && S.results && !jobRunning;

  const paramsCard = b ? `<div class="card" style="margin-top:16px">
    <div class="cardhead"><h2>2 · Parameter kunci</h2><span class="lbl">cukup untuk estimasi cepat; detail lain dicatat sebagai ASUMSI</span></div>
    <div class="pgrid">
      ${fld("Nama produk", `<input type="text" data-on="wset" data-path="products.0.name" value="${esc(p0.name)}" placeholder="mis. SN">`)}
      ${fld("Kolom kadar", sel("products.0.grade_col", numeric, p0.grade_col, "pilih…"))}
      ${fld("Basis kadar", sel("eco.grade_basis", ["mass_percent", "volume_percent", "ppm", "gpt", "kgm3", "gm3"], w.eco.grade_basis, null))}
      ${fld("Harga produk", num("products.0.price", p0.price, "mis. 30000"))}
      ${fld("Satuan harga", sel("products.0.price_unit", ["t", "kg", "g", "oz", "lb"], p0.price_unit, null))}
      ${fld("Biaya tambang <span class='muted xs'>USD/t</span>", num("eco.mining_cost_per_tonne", w.eco.mining_cost_per_tonne, "mis. 2.5"))}
      ${fld("Biaya proses <span class='muted xs'>USD/t</span>", num("eco.processing_cost_per_tonne", w.eco.processing_cost_per_tonne, "0"))}
      ${fld("Sudut lereng overall <span class='muted xs'>°</span>", num("slope_angle", w.slope_angle, "45"))}
      ${fld("Kapasitas umpan <span class='muted xs'>t/periode</span>", num("capacity", w.capacity, "mis. 250000"))}
      ${needsDensity ? fld("Densitas seragam <span class='muted xs'>t/m³</span>", num("density", w.density, "mis. 1.8")) : ""}
    </div>
    <div class="row" style="margin-top:16px;gap:10px">
      <span class="grow small muted">Parameter lain memakai nilai bawaan dan ditandai sebagai ASUMSI di Parameter.</span>
      <button class="btn primary" data-act="qRun" ${quickReady && !w.busy && !jobRunning ? "" : "disabled"}>${w.busy || jobRunning ? "Optimasi berjalan…" : "Jalankan Optimasi Cepat"}</button>
    </div>
  </div>` : "";

  let resultCard = "";
  if (jobRunning) {
    const j = S.job;
    const st = j.stages?.[j.stage] ? tr(j.stages[j.stage]) : "Memproses…";
    resultCard = `<div class="card" style="margin-top:16px">
      <div class="cardhead"><h2>3 · Progres optimasi</h2><span class="num small muted">${fmt(j.elapsed, 0)} s · ${fmt(j.fraction * 100, 0)}%</span></div>
      <div class="small muted" style="margin-bottom:8px">${esc(st)}</div>
      <div class="bar"><div style="width:${fmt(j.fraction * 100, 0)}%"></div></div>
    </div>`;
  } else if (jobError) {
    resultCard = `<div class="card" style="margin-top:16px"><div class="banner bad small">${esc(S.job.error)}</div></div>`;
  } else if (hasQuickResults) {
    const r = S.results, k = r.kpis;
    const u = reportUnits(r), L = unitLabels(u);
    resultCard = `<div class="card" style="margin-top:16px">
      <div class="cardhead"><h2>3 · Ringkasan KPI &amp; Pratinjau 3D</h2><span class="lbl">RF ${fmt(k.final_rf, 2)} · ${k.periods ?? "–"} periode</span></div>
      <div class="grid g3">
        ${kpi("NPV rencana", mUSD(k.npv_plan), esc(L.moneyM), `diskonto ${pcts(k.discount_rate, 0)}/tahun`, "", "accent")}
        ${kpi("Nilai tak terdiskonto", mUSD(k.value_undiscounted), esc(L.moneyM), `RF ${fmt(k.final_rf, 2)}`)}
        ${kpi("Rock", mt(matAmt(k, "rock", u)), esc(L.matM), "total material tergali")}
        ${kpi("Umpan (ore)", mt(matAmt(k, "ore", u)), esc(L.matM), `strip ratio ${fmt(srAmt(k, u), 2)} ${esc(L.sr)}`)}
        ${kpi("Waste", mt(matAmt(k, "waste", u)), esc(L.matM), "")}
        ${kpi("Kedalaman maks", fmt(k.max_depth_m, 0), "m", `crest RL ${fmt(k.crest_rl, 1)} · toe RL ${fmt(k.toe_rl, 1)}`)}
      </div>
      <div id="quick-plot3d" style="height:400px;margin-top:16px;border:1px solid var(--line);border-radius:6px"></div>
      <div class="row" style="margin-top:14px;gap:10px;flex-wrap:wrap">
        <a class="btn primary" data-go="ringkasan">Buka Ringkasan Lengkap →</a>
        <a class="btn" data-go="3d">Buka 3D &amp; Penampang →</a>
        <a class="btn" data-go="parameter">Ubah Parameter Lengkap →</a>
      </div>
    </div>`;
  }

  return `<div class="grid g2">
    <div class="card">
      <div class="cardhead"><h2>1 · Sumber data</h2><span class="lbl">sampel atau CSV lokal</span></div>
      ${fld("Nama proyek", `<input type="text" data-on="wset" data-path="title" value="${esc(w.title)}" placeholder="mis. Quick Pit Blok A">`, slug() ? `folder: projects/${esc(slug())}` : "")}
      <div class="fld" style="margin-top:12px">
        <label for="q-sample">Dataset contoh</label>
        <div class="row" style="gap:8px;flex-wrap:wrap">
          <select id="q-sample" data-on="qSamplePick" style="flex:1;min-width:0">${sampleOpts || `<option value="">— tidak ada sampel —</option>`}</select>
          <button class="btn" data-act="qUseSample" ${S.projects.length ? "" : "disabled"}>Muat sampel</button>
        </div>
      </div>
      <div class="fld" style="margin-top:10px">
        <label>Orebit Datasets (satu klik, verifikasi SHA-256)</label>
        <div class="row" style="gap:8px;flex-wrap:wrap">
          <button class="btn" data-act="qImportOrebit" data-v="openpit_gold" ${w.busy ? "disabled" : ""}>Emas Open-Pit (Au-Ag)</button>
          <button class="btn" data-act="qImportOrebit" data-v="openpit_nickel" ${w.busy ? "disabled" : ""}>Nikel Laterit (Ni-Co)</button>
        </div>
      </div>
      <div class="drops" style="margin-top:12px">
        ${drop("block", "Unggah model blok CSV", "CSV (pusat blok, satu baris per blok)", b && `${b.file} · ${fmtInt(i.rows)} blok`)}
        ${drop("surface", "Topografi (opsional)", "DXF atau CSV XYZ", w.surface && `${w.surface.file}`)}
      </div>
      ${uploading}
    </div>
    <div class="card">
      <div class="cardhead"><h2>Pra-validasi &amp; Estimasi RAM</h2><span class="lbl">instan sebelum run</span></div>
      ${precheck}
    </div>
  </div>${paramsCard}${resultCard}`;
}

function renderGeoSuiteReview() {
  const p = gs.preview;
  const a = gs.answers;
  const costBasis = a.cost_basis || (p.volumetric ? "m3" : "t");
  const isVol = p.volumetric || a.grade_unit === "kg/m3" || a.grade_unit === "g/m3";
  const capBasis = isVol ? "m3" : "t";
  const needsDensity = !p.density_known && (!p.volumetric || costBasis === "t");
  const needsUnest = p.unestimated_blocks > 0;
  const availCols = p.available_grade_cols || [];
  const gradeOpts = availCols.length
    ? `${!gs.grade_col ? `<option value="" selected>${t("— pilih —")}</option>` : ""}${availCols.map((c) => `<option value="${esc(c)}" ${c === gs.grade_col ? "selected" : ""}>${esc(c)}</option>`).join("")}`
    : "";
  const metalText = p.contained_t != null ? `${fmt(p.contained_t, 2)} t` : t("menunggu parameter");
  const selMetal = p.selection?.selected_metal_t != null ? `${fmt(p.selection.selected_metal_t, 2)} t` : "–";
  const sup = p.support || {};
  const densLabel = p.density_known
    ? `${t("tersedia")} (${esc(p.density_source || "csv")})`
    : `${t("tidak diketahui")} (${esc(p.density_source || "absent")})`;
  const gsFld = (id, label, input, hint = "") => `<div class="fld"><label for="gs-${esc(id)}">${label}</label>${input}${hint ? `<div class="hint">${hint}</div>` : ""}</div>`;
  const gsInput = (key, ph = "", mode = "decimal") => `<input id="gs-${esc(key)}" data-gs="${esc(key)}" data-input="gsInput" data-on="gsSet" type="text" inputmode="${mode}" value="${esc(a[key] ?? "")}" placeholder="${esc(ph)}">`;
  const gsSel = (key, opts, blank = "— pilih —") => `<select id="gs-${esc(key)}" data-gs="${esc(key)}" data-on="gsSet">${blank === null ? "" : `<option value="">${blank}</option>`}${opts.map(([val, lbl]) => `<option value="${esc(val)}" ${String(a[key] ?? "") === String(val) ? "selected" : ""}>${esc(lbl)}</option>`).join("")}</select>`;
  const questionsHtml = (gs.questions || []).length
    ? `<ul class="small" style="margin:6px 0 0;padding-left:18px">${gs.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>`
    : "";
  const errBanner = gs.error
    ? `<div class="banner bad small" style="margin-bottom:12px" role="alert"><div>${esc(gs.error)}</div>${questionsHtml}</div>`
    : "";
  const clsSummary = Object.entries(p.classes || {}).map(([k, v]) => `${k}: ${fmtInt(v)}`).join(", ");
  const headerActions = `<div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn" type="button" data-act="gsReplace" ${gs.busy ? "disabled" : ""}>Ganti berkas</button><button class="btn" type="button" data-act="gsCancel" ${gs.busy ? "disabled" : ""}>Batal</button></div>`;
  const blockSizeStr = (p.block_size || []).map((v) => fmt(v, 1)).join(" × ");
  const localProfileOpts = [];
  for (const proj of S.projects || []) {
    if (proj.kind !== "user") continue;
    for (const sc of proj.scenarios || []) {
      const val = `${proj.id}::${sc.id}`;
      const tags = [proj.commodity, proj.domain, proj.revision ? `Rev. ${proj.revision}` : ""].filter(Boolean).join(" · ");
      const lbl = `${proj.title || proj.id} — ${sc.label || sc.id}${tags ? ` (${tags})` : ""}`;
      localProfileOpts.push(`<option value="${esc(val)}" ${gs.profileKey === val ? "selected" : ""}>${esc(lbl)}</option>`);
    }
  }
  const prof = gs.profile;
  const profileBody = !prof ? "" : (() => {
    const openBtn = prof.same_project
      ? `<div class="banner ok small" style="margin-top:8px"><div class="row" style="gap:8px;flex-wrap:wrap;align-items:center;width:100%"><span class="grow">Identitas model cocok dengan proyek lokal ini.</span><button class="btn primary" type="button" data-act="gsOpenExisting">Buka proyek yang sama</button></div></div>`
      : "";
    const diffRows = (prof.changes || []).map((ch) => `<tr><td class="l">${esc(ch.field)}</td><td class="num">${esc(ch.old ?? "–")}</td><td class="num">${esc(ch.new ?? "–")}</td></tr>`).join("");
    const diffTbl = diffRows
      ? `<div style="overflow:auto;margin-top:8px"><table class="t"><thead><tr><th class="l">Atribut</th><th>Sebelumnya</th><th>Baru</th></tr></thead><tbody>${diffRows}</tbody></table></div>`
      : "";
    const suggEntries = Object.entries(prof.suggestions || {});
    const suggRows = suggEntries.map(([k, info]) => `<tr><td class="l num">${esc(k)}</td><td class="num">${esc(info.value)}</td><td class="l">${esc(info.unit || "–")}</td><td class="l">${esc(info.source || "–")}</td></tr>`).join("");
    const suggTbl = suggRows
      ? `<div style="overflow:auto;margin-top:8px"><table class="t"><thead><tr><th class="l">Parameter diusulkan</th><th>Nilai</th><th class="l">Satuan</th><th class="l">Sumber</th></tr></thead><tbody>${suggRows}</tbody></table></div>`
      : "";
    const clearedEntries = Object.entries(prof.cleared || {});
    const clearedHtml = clearedEntries.length
      ? `<div class="small muted" style="margin-top:8px"><b>Tidak disalin:</b> ${clearedEntries.map(([k, why]) => `${esc(k)} (<span>${esc(why)}</span>)`).join(", ")}</div>`
      : "";
    const applyBtn = !prof.same_project && suggEntries.length
      ? `<div class="row" style="margin-top:10px;gap:8px;flex-wrap:wrap"><button class="btn ${gs.profileApplied ? "" : "primary"}" type="button" data-act="gsApplyProfile" ${gs.busy ? "disabled" : ""}>${gs.profileApplied ? "Usulan telah diterapkan" : "Terapkan usulan yang disetujui"}</button></div>`
      : "";
    return `${openBtn}${diffTbl}${suggTbl}${clearedHtml}${applyBtn}`;
  })();
  const profileCard = `<div class="card" style="margin-bottom:16px">
    <div class="cardhead"><h2>Profil proyek lokal</h2><span class="lbl">opsional dengan persetujuan</span></div>
    <div class="fld"><label for="gs-profile">Pilih profil pengaturan</label><select id="gs-profile" data-gs="profile" data-on="gsProfilePick" ${gs.busy ? "disabled" : ""}><option value="">Mulai kosong</option>${localProfileOpts.join("")}</select></div>
    ${profileBody}
  </div>`;
  return `<div class="page">${pageHead("Tinjau model GeoSuite", esc(gs.file_name), headerActions)}
    ${errBanner}
    ${profileCard}
    <div class="grid g2">
      <div class="card">
        <div class="cardhead"><h2>Ringkasan model</h2><span class="lbl">${esc(p.source_sha256 ? p.source_sha256.slice(0, 12) : "")}</span></div>
        <div class="kv">
          <span>Berkas sumber</span><span class="num">${esc(gs.file_name)}</span>
          <span>Revisi estimasi</span><span class="num">${esc(p.revision || "–")}${p.source_revision ? ` (sumber ${esc(p.source_revision)})` : ""}</span>
          <span>Komoditas / elemen</span><span>${esc(p.product_name || "–")}${p.element ? ` (${esc(p.element)})` : ""}</span>
          <span>Domain</span><span>${esc(p.domain || (p.domains || []).join(", ") || "–")}</span>
          <span>Jumlah blok</span><span class="num">${fmtInt(p.blocks)}</span>
          <span>Ukuran blok</span><span class="num">${esc(blockSizeStr)} m</span>
          <span>Kolom kadar</span><span>${gradeOpts ? `<select id="gs-grade_col" data-gs="grade_col" data-on="gsGradeCol" aria-label="Kolom kadar">${gradeOpts}</select>` : esc(gs.grade_col || "–")}</span>
          <span>Satuan kadar</span><span>${esc(p.grade_unit || "–")}</span>
          <span>Produk di model</span><span class="num">${esc(metalText)}</span>
          <span>Seleksi GeoSuite</span><span class="num">${esc(selMetal)}</span>
          <span>CRS</span><span>${esc(p.crs || "–")}</span>
          <span>Densitas</span><span>${densLabel}</span>
          <span>Dukungan solid</span><span>${esc(sup.status || "–")} (${fmt(sup.total_support_m3 || 0, 0)} m³)</span>
          ${clsSummary ? `<span>Kelas skrining</span><span>${esc(clsSummary)}</span>` : ""}
        </div>
        ${(p.warnings || []).map((msg) => `<div class="banner warn small" style="margin-top:8px">${esc(msg)}</div>`).join("")}
      </div>
      <div class="card">
        <div class="cardhead"><h2>Lengkapi parameter proyek</h2><span class="lbl">tanpa nilai bawaan diam-diam</span></div>
        <div class="pgrid gs-form">
          ${gsFld("project_name", "Nama proyek", `<input id="gs-project_name" data-gs="project_name" data-input="gsName" data-on="gsName" type="text" value="${esc(gs.project_name)}">`, gsSlug(gs.project_name) ? `projects/${esc(gsSlug(gs.project_name))}` : "")}
          ${p.grade_unit ? "" : gsFld("grade_unit", "Satuan kadar", gsSel("grade_unit", [["%", "%"], ["g/t", "g/t"], ["ppm", "ppm"], ["kg/m3", "kg/m³"], ["g/m3", "g/m³"]]))}
          ${p.product_name ? "" : gsFld("product_name", "Nama produk", gsInput("product_name", "mis. Ni", "text"))}
          ${gsFld("currency", "Mata uang", gsInput("currency", "USD / IDR", "text"))}
          ${gsFld("price", "Harga jual", gsInput("price", "mis. 18000"))}
          ${gsFld("price_unit", "Satuan harga", gsSel("price_unit", [["t", "t"], ["kg", "kg"], ["g", "g"], ["oz", "oz"], ["lb", "lb"]]))}
          ${gsFld("cost_basis", "Basis biaya", gsSel("cost_basis", [["m3", "per m³"], ["t", "per ton"]], null))}
          ${gsFld("mining_cost", `Biaya tambang (${costBasis})`, gsInput("mining_cost", "mis. 1.5"))}
          ${gsFld("processing_cost", `Biaya proses (${costBasis})`, gsInput("processing_cost", "mis. 2.0"))}
          ${gsFld("rehabilitation_cost", `Biaya rehabilitasi (${costBasis})`, gsInput("rehabilitation_cost", "0 jika tidak ada"))}
          ${gsFld("selling_cost", "Biaya jual", gsInput("selling_cost", "0 jika tidak ada"))}
          ${gsFld("royalty_rate", "Royalti (0–1)", gsInput("royalty_rate", "mis. 0.03"))}
          ${gsFld("mining_recovery", "Mining recovery (0–1)", gsInput("mining_recovery", "mis. 1"))}
          ${gsFld("dilution", "Dilusi (0–1)", gsInput("dilution", "mis. 0"))}
          ${gsFld("plant_recovery", "Plant recovery (0–1)", gsInput("plant_recovery", "mis. 0.9"))}
          ${gsFld("overall_slope_deg", "Sudut lereng overall (°)", gsInput("overall_slope_deg", "mis. 30"))}
          ${gsFld("discount_rate", "Diskonto tahunan (0–1)", gsInput("discount_rate", "mis. 0.1"))}
          ${gsFld("periods", "Umur tambang (periode)", gsInput("periods", "mis. 3", "numeric"))}
          ${gsFld("ore_capacity", `Atau kapasitas umpan (${capBasis}/th)`, gsInput("ore_capacity", "kosongkan bila isi periode"))}
          ${needsDensity ? gsFld("density", "Densitas (t/m³)", gsInput("density", "mis. 1.6")) : ""}
          ${needsUnest ? gsFld("unestimated_action", "Kebijakan blok -999", gsSel("unestimated_action", [["zero_waste", "zero_waste"], ["drop", "drop"]])) : ""}
        </div>
        <div class="row" style="margin-top:16px;gap:8px;flex-wrap:wrap;justify-content:flex-end">
          <button class="btn" type="button" data-act="gsCancel" ${gs.busy ? "disabled" : ""}>${t("Batal")}</button>
          <button class="btn primary" type="button" data-act="gsCreate" ${gs.busy ? "disabled" : ""}>${gs.busy ? "Menyimpan…" : (gs.profileApplied ? "Simpan sebagai revisi baru" : "Buat proyek")}</button>
        </div>
        <p class="xs muted" style="margin:8px 0 0">Menyimpan proyek tidak langsung menjalankan optimasi. Anda dapat meninjau parameter terlebih dahulu.</p>
      </div>
    </div>
  </div>`;
}

export function render() {
  if (S.demoMode) return `<div class="page">${pageHead(t("Gunakan data Anda sendiri"), t("Jalankan PitOpt secara lokal untuk mengolah model blok Anda."), "")}
    <div class="card demo-own-data"><span class="tagc info">${t("WEB WORKSPACE")}</span><h2>${t("Gunakan model blok Anda sendiri")}</h2>
      <p>${t("Workspace web ini memakai dataset studi kasus yang sudah dihitung. Unggah data dan optimasi pit baru dijalankan di aplikasi desktop lokal, sehingga block model dan DXF Anda tetap di komputer Anda. Hasil desain wajib ditinjau Competent Person sesuai standar industri.")}</p>
      <ul class="demo-gets"><li>${t("Unggah model blok CSV dan topografi DXF Anda sendiri")}</li><li>${t("Jalankan optimasi pit penuh: shell RAF, pit by pit, pushback, jadwal, sensitivitas")}</li><li>${t("Ekspor Excel, PDF, DXF dan viewer 3D")}</li><li>${t("Gratis dan open source (AGPL) — data tidak pernah meninggalkan komputer Anda")}</li></ul>
      <div class="demo-actions"><a class="btn primary" href="${esc(S.demoRepoUrl)}/blob/main/docs/INSTALLATION.md" target="_blank" rel="noopener noreferrer">${t("Panduan instalasi lokal →")}</a><a class="btn" href="${esc(S.demoRepoUrl)}" target="_blank" rel="noopener noreferrer"><span aria-hidden="true">★</span> ${t("Star di GitHub")}</a></div>
      <div class="note demo-install"><b>${t("Mulai cepat · Windows, macOS, Linux (Python 3.10+)")}</b><pre class="demo-install-code">git clone ${esc(S.demoRepoUrl)}.git\ncd pitopt\nPitOpt.bat            # Windows\nbash PitOpt.command   # macOS\nbash scripts/start_ui.sh  # Linux</pre><span class="small">${t("Instalasi pertama beberapa menit; dataset studi kasus sudah dijalankan saat aplikasi terbuka. Panduan lengkap ada di panduan instalasi lokal.")}</span></div>
    </div>
    <div class="card demo-own-data"><h2>${t("Coba workflow data sampel di sini")}</h2><p>${t("Pilih salah satu project sintetis dari menu project. Di Desain Detail, Anda bisa mengubah parameter bench, sektor, dan ramp, lalu generate ulang desain. Perubahan hanya disimpan sementara di memori demo ini; upload data dan optimasi pit strategis baru perlu dijalankan secara lokal.")}</p><a class="btn" href="#/d-generate">${t("Buka Desain Detail →")}</a></div>
  </div>`;

  if (gs) return renderGeoSuiteReview();

  const modeTabs = `<div class="tabs" role="tablist"><button role="tab" aria-selected="${w.mode === "quick"}" data-act="wMode" data-v="quick" class="${w.mode === "quick" ? "on" : ""}">Estimasi Cepat (1 layar)</button><button role="tab" aria-selected="${w.mode === "full"}" data-act="wMode" data-v="full" class="${w.mode === "full" ? "on" : ""}">Pengaturan Lengkap</button></div>`;
  if (w.mode === "quick") {
    return `<div class="page">${pageHead("Estimasi Pit Cepat", "pilih sampel atau unggah CSV, validasi RAM instan, jalankan, dan lihat KPI serta 3D", modeTabs)}
    ${w.error ? `<div class="banner bad small" style="margin-bottom:12px">${esc(w.error)}</div>` : ""}
    ${renderQuick()}</div>`;
  }

  const b = w.block, i = b?.info, cols = i?.columns || [], numeric = i?.numeric || [];
  const uploading = w.progress ? `<div class="banner small" style="margin-top:12px">Mengunggah ${esc(w.progress.name)} — ${fmt(w.progress.pct * 100, 0)}%<div class="bar"><div style="width:${w.progress.pct * 100}%"></div></div></div>` : "";
  const step2 = b ? `<div class="card" style="margin-top:16px"><div class="cardhead"><h2>2 · Kolom &amp; ukuran blok</h2><span class="lbl">${fmtInt(i.rows)} blok · ${cols.length} kolom</span></div>
    ${(w.warnings || []).map((x) => `<div class="banner warn small" style="margin-bottom:10px">${esc(x)}</div>`).join("")}
    <div class="pgrid">
      ${fld("CRS (opsional)", `<input type="text" data-on="wset" data-path="crs" value="${esc(w.crs)}" placeholder="EPSG:32748">`)}${fld("Datum vertikal (opsional)", `<input type="text" data-on="wset" data-path="vertical_datum" value="${esc(w.vertical_datum)}">`)}
      ${fld("Easting (X)", sel("map.x_col", cols, w.map.x_col, "pilih…"))}${fld("Northing (Y)", sel("map.y_col", cols, w.map.y_col, "pilih…"))}${fld("Elevasi (Z)", sel("map.z_col", cols, w.map.z_col, "pilih…"), "Koordinat harus pusat blok.")}
      ${fld("Densitas", sel("map.density_col", numeric, w.map.density_col, "seragam (isi angka)"))}
      ${w.map.density_col ? "" : fld("Densitas seragam <span class='muted xs'>t/m³</span>", num("density", w.density))}
      ${fld("Domain / litologi", sel("map.domain_col", cols, w.map.domain_col))}${fld("Kelas sumberdaya", sel("map.class_col", cols, w.map.class_col))}
      ${fld("Kolom volume parsial (opsional)", sel("volume_col", numeric, w.volume_col))}${fld("Blok belum terestimasi (-999)", sel("unestimated_action", ["reject", "zero_waste", "drop"], w.unestimated_action, null), "zero_waste disarankan untuk batuan samping bawah permukaan.")}
      ${["dx", "dy", "dz"].map((k) => w.map[`${k}_col`] ? fld(`Ukuran ${k}`, sel(`map.${k}_col`, numeric, w.map[`${k}_col`], "seragam")) : fld(`Ukuran ${k} <span class='muted xs'>m</span>`, `${num(`size.${k}`, w.size[k])}`, i.spacing?.[k[1]] ? `Terdeteksi dari jarak antar-pusat: ${fmt(i.spacing[k[1]], 2)} m` : "")).join("")}
    </div>
    ${w.uniques.class_col ? `<div class="fld" style="margin-top:14px"><label>Kelas yang boleh diproses (bijih)</label><div class="row" style="flex-wrap:wrap;gap:12px">${w.uniques.class_col.values.map((u) => `<label class="chk"><input type="checkbox" data-on="wlist" data-list="include_classes" data-v="${esc(u.value)}" ${w.include_classes.includes(u.value) ? "checked" : ""}> ${esc(u.value)} <span class="muted xs">${fmtInt(u.count)}</span></label>`).join("")}</div><div class="hint">Kelas lain tetap digali bila di dalam pit, tanpa pendapatan. Kosong = semua kelas.</div></div>` : ""}
    ${w.uniques.domain_col ? `<div class="fld" style="margin-top:14px"><label>Domain yang boleh jadi umpan</label><div class="row" style="flex-wrap:wrap;gap:12px">${w.uniques.domain_col.values.map((u) => `<label class="chk"><input type="checkbox" data-on="wlist" data-list="ore_domains" data-v="${esc(u.value)}" ${w.ore_domains.includes(u.value) ? "checked" : ""}> ${esc(u.value)} <span class="muted xs">${fmtInt(u.count)}</span></label>`).join("")}</div><div class="hint">Overburden dan batuan dasar bukan umpan berapa pun kadarnya. Kosong = semua domain.</div></div>` : ""}
    <div style="overflow:auto;margin-top:14px"><table class="t"><thead><tr>${cols.map((c) => `<th class="l">${esc(c)}</th>`).join("")}</tr></thead><tbody>${i.preview.map((r) => `<tr>${r.map((v) => `<td class="l num">${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>` : "";

  const rb = w.rb, needs = b && (i.regular === false);
  const sizeCols = w.map.dx_col && w.map.dy_col && w.map.dz_col;
  const rbNum = (path, v) => num(path, v);
  const step2b = b && (needs || rb.result) ? `<div class="card" style="margin-top:16px;border-color:${rb.result ? "var(--good)" : "var(--warn-line)"}"><div class="cardhead"><h2>${rb.result ? "Hasil reblock" : "Reblock — model tidak reguler"}</h2><span class="lbl">${rb.result ? "model blok diganti dengan hasil reblock" : "wajib sebelum optimasi"}</span></div>
    ${rb.result ? reblockResult(rb.result) : `<p class="small muted" style="margin:0 0 12px">Optimasi butuh satu grid reguler. Reblock menggabungkan sub-cell ke blok penambangan: kadar dirata-ratakan menurut basis per kolom (volume untuk kg/m³, g/m³, vol%; massa untuk %, g/t, ppm), domain/kelas diambil yang volumenya terbesar, dan volume dijaga persis.</p>
    ${rb.err ? `<div class="banner bad small" style="margin-bottom:10px">${esc(rb.err)}</div>` : ""}
    <div class="pgrid">
      ${sizeCols ? fld("Ukuran parent", `<div class="small muted" style="padding:8px 0">dari kolom ${esc(w.map.dx_col)}, ${esc(w.map.dy_col)}, ${esc(w.map.dz_col)}</div>`) : ["dx", "dy", "dz"].map((k) => fld(`Parent block ${k} <span class='muted xs'>m</span>`, rbNum(`rb.parent.${k}`, rb.parent[k]), k === "dx" ? "Ukuran blok induk sebelum dipecah." : "")).join("")}
      ${["dx", "dy", "dz"].map((k) => fld(`Blok penambangan ${k} <span class='muted xs'>m</span>`, rbNum(`rb.target.${k}`, rb.target[k]), k === "dx" ? "Kelipatan ukuran parent agar grid sejajar." : "")).join("")}
    </div>
    <div class="fld" style="margin-top:14px"><label>Kolom grade yang dirata-ratakan</label><div class="row" style="flex-wrap:wrap;gap:12px">${(i.numeric || []).filter((c) => !_rbStructuralSet().has(c)).map((c) => `<label class="chk"><input type="checkbox" data-on="rbGrade" data-v="${esc(c)}" ${rb.grades.includes(c) ? "checked" : ""}> ${esc(c)}</label>`).join("")}</div></div>
    ${rb.grades.length ? `<div class="fld" style="margin-top:10px"><label>Basis kadar per kolom</label><div class="pgrid">${rb.grades.map((c) => fld(esc(c), `<select data-on="rbBasis" data-col="${esc(c)}"><option value="">bawaan (${w.map.density_col ? "massa" : "volume"})</option>${["mass_percent", "volume_percent", "ppm", "gpt", "kgm3", "gm3"].map((u) => `<option value="${u}" ${rb.grade_bases?.[c] === u ? "selected" : ""}>${u}</option>`).join("")}</select>`)).join("")}</div></div>` : ""}
    ${w.map.class_col ? `<label class="chk" style="margin-top:12px"><input type="checkbox" data-on="wset" data-path="rb.strip" data-bool="1" ${rb.strip ? "checked" : ""}> Gabungkan kelas berakhiran angka (mis. TERTUNJUK1 dan TERTUNJUK2)</label>` : ""}
    <div class="row" style="margin-top:14px"><span class="grow small muted">Domain dan kelas mengikuti pemetaan di atas.</span><button class="btn primary" data-act="rbRun" ${rb.busy ? "disabled" : ""}>${rb.busy ? "Reblock berjalan…" : "Jalankan reblock"}</button></div>`}</div>` : "";

  const step3 = b ? `<div class="card" style="margin-top:16px"><div class="cardhead"><h2>3 · Ekonomi</h2><span class="lbl">semua angka Anda; yang tidak diubah ditandai asumsi</span></div>
    <div class="pgrid">
      ${fld("Basis kadar", sel("eco.grade_basis", ["mass_percent", "volume_percent", "ppm", "gpt", "kgm3", "gm3"], w.eco.grade_basis, null))}
      ${fld("Mining recovery <span class='muted xs'>0–1</span>", num("eco.mining_recovery", w.eco.mining_recovery))}${fld("Dilusi <span class='muted xs'>0–1</span>", num("eco.dilution", w.eco.dilution))}${fld("Royalti <span class='muted xs'>0–1</span>", num("eco.royalty_rate", w.eco.royalty_rate))}
      ${fld("Biaya tambang <span class='muted xs'>USD/t</span>", num("eco.mining_cost_per_tonne", w.eco.mining_cost_per_tonne), "Wajib diisi.")}${fld("Biaya proses (umpan) <span class='muted xs'>USD/t</span>", num("eco.processing_cost_per_tonne", w.eco.processing_cost_per_tonne))}
    </div>
    <h3 style="margin:18px 0 8px;font-size:13px">Produk</h3>
    <div style="overflow:auto"><table class="t"><thead><tr><th class="l" id="up-col-name">Nama</th><th class="l" id="up-col-grade">Kolom kadar</th><th id="up-col-price">Harga</th><th class="l" id="up-col-unit">Satuan</th><th id="up-col-rec">Recovery pabrik</th><th id="up-col-proc">Biaya proses USD/t</th><th id="up-col-sell">Biaya jual USD/t</th>${w.eco.grade_basis === "volume_percent" ? '<th id="up-col-dens">Densitas produk</th>' : ""}<th></th></tr></thead><tbody>
    ${w.products.map((p, n) => `<tr><td class="l"><input id="${esc(upId(`products.${n}.name`))}" type="text" style="width:96px" data-on="wset" data-path="products.${n}.name" aria-labelledby="up-col-name" value="${esc(p.name)}"></td><td class="l">${sel(`products.${n}.grade_col`, numeric, p.grade_col, "pilih…", 'aria-labelledby="up-col-grade"')}</td>
      <td>${num(`products.${n}.price`, p.price, "", 'aria-labelledby="up-col-price"')}</td><td class="l">${sel(`products.${n}.price_unit`, ["t", "kg", "g", "oz", "lb"], p.price_unit, null, 'aria-labelledby="up-col-unit"')}</td>
      <td>${num(`products.${n}.plant_recovery`, p.plant_recovery, "", 'aria-labelledby="up-col-rec"')}</td><td>${num(`products.${n}.processing_cost_per_tonne`, p.processing_cost_per_tonne, "", 'aria-labelledby="up-col-proc"')}</td><td>${num(`products.${n}.selling_cost_per_tonne`, p.selling_cost_per_tonne, "", 'aria-labelledby="up-col-sell"')}</td>
      ${w.eco.grade_basis === "volume_percent" ? `<td>${num(`products.${n}.density`, p.density, "", 'aria-labelledby="up-col-dens"')}</td>` : ""}<td>${w.products.length > 1 ? `<a data-act="wDelProduct" data-n="${n}">hapus</a>` : ""}</td></tr>`).join("")}</tbody></table></div>
    <button class="btn" style="margin-top:8px" data-act="wAddProduct">+ Produk</button>
    <h3 style="margin:18px 0 8px;font-size:13px">Geoteknik, jadwal</h3>
    <div class="pgrid">${fld("Sudut lereng overall <span class='muted xs'>°</span>", num("slope_angle", w.slope_angle), "Ganti dengan angka studi geoteknik.")}
      ${fld("Tinggi bench <span class='muted xs'>m</span>", num("bench_height", w.bench_height))}${fld("Sudut muka bench <span class='muted xs'>°</span>", num("bench_face_angle", w.bench_face_angle))}
      ${fld("Kapasitas umpan <span class='muted xs'>t/periode</span>", num("capacity", w.capacity), "Isi ini <b>atau</b> umur tambang; salah satu wajib untuk jadwal.")}${fld("Batas gali total <span class='muted xs'>t/periode (opsional)</span>", num("total_capacity", w.total_capacity))}${fld("Umur tambang <span class='muted xs'>periode</span>", num("periods", w.periods), "Kapasitas mengikuti umur yang Anda tetapkan.")}${fld("Diskonto <span class='muted xs'>0–1</span>", num("discount_rate", w.discount_rate))}${fld("Lebar truk ramp <span class='muted xs'>m (Desain Detail)</span>", num("ramp_truck_width", w.ramp_truck_width), "Dipakai saat Generate desain ramp.")}</div></div>` : "";

  const ready = b && (w.block.info.regular !== false || w.rb.result) && w.map.x_col && w.map.y_col && w.map.z_col && slug() && (w.capacity || w.periods) && w.eco.mining_cost_per_tonne !== "" && w.products.every((p) => p.name && p.grade_col && p.price);
  return `<div class="page">${pageHead("Proyek baru dari data Anda", "unggah model blok (dan topografi), petakan kolom, isi ekonomi", modeTabs)}
  ${w.error ? `<div class="banner bad small" style="margin-bottom:12px">${esc(w.error)}</div>` : ""}
  <div class="card"><div class="cardhead"><h2>1 · Berkas</h2><span class="lbl">berkas tetap di komputer ini (server lokal)</span></div>
    <div class="pgrid" style="margin-bottom:14px">${fld("Nama proyek", `<input type="text" data-on="wset" data-path="title" value="${esc(w.title)}" placeholder="mis. Tambang Nikel Blok A">`, slug() ? `folder: projects/${esc(slug())}` : "")}</div>
    <div class="drops">${drop("block", "Model blok", "CSV (pusat blok, satu baris per blok)", b && `${b.file} · ${fmtInt(i.rows)} blok`)}${drop("surface", "Topografi (opsional)", "DXF (3DFACE/MESH/POLYLINE/POINT) atau CSV XYZ", w.surface && `${w.surface.file}${w.surface.info.points ? ` · ${fmtInt(w.surface.info.points)} titik` : ""}`)}</div>${uploading}
    <p class="xs muted" style="margin:10px 0 0">Tanpa topografi, seluruh model diperlakukan sebagai batuan dan pit dipotong pada puncak model. Data mentah tidak meninggalkan mesin ini.</p></div>
  ${step2}${step2b}${step3}
  ${b ? `<div class="row" style="margin-top:16px;gap:10px"><span class="grow small muted">Tidak ada nilai yang diisi otomatis tanpa tanda: yang tidak Anda ubah muncul sebagai ASUMSI di layar Parameter.</span><button class="btn primary" data-act="wCreate" ${ready && !w.busy ? "" : "disabled"}>${w.busy ? "Membuat…" : "Buat proyek"}</button></div>` : ""}</div>`;
}

const T = (m) => m[0].map((_, j) => m.map((row) => row[j]));
async function plotQuick3D(root) {
  const el = root.querySelector("#quick-plot3d");
  if (!el) return;
  try {
    const g = await ensureGrids3d();
    if (!g) return;
    const P = await loadPlotly();
    const surf = (z, color, name, opacity = 1) => ({ type: "surface", x: g.x, y: g.y, z: T(z), name, showscale: false, opacity, colorscale: [[0, color], [1, color]], hoverinfo: "name+z", lighting: { ambient: 0.65, diffuse: 0.6 } });
    const data = [surf(g.topo, "#6B7A3A", t("Topografi"), 0.85), surf(g.layers.face, "#8A6A3B", t("Face position"), 1)];
    const dark = document.documentElement.dataset.theme === "dark";
    const xr = g.x[g.x.length - 1] - g.x[0], yr = g.y[g.y.length - 1] - g.y[0], zs = g.topo.flat().filter((v) => v != null);
    const zr = Math.max(...zs) - Math.min(...zs) || 1;
    await P.react(el, data, {
      margin: { l: 0, r: 0, t: 0, b: 0 }, paper_bgcolor: "rgba(0,0,0,0)", font: { color: dark ? "#ddd" : "#14181D" },
      scene: { aspectmode: "manual", aspectratio: { x: 1, y: yr / xr, z: (zr / xr) * S.ve }, xaxis: { title: "E" }, yaxis: { title: "N" }, zaxis: { title: "RL" } },
      showlegend: false,
    }, { responsive: true, displaylogo: false });
  } catch (e) { toast(e.message); }
}

export function mount(root) {
  if (w.error) root.querySelector(".page")?.scrollIntoView();
  if (w.mode === "quick" && w.quickProject && S.project === w.quickProject && S.results) plotQuick3D(root);
}

function setPath(path, value) {
  const parts = path.split(".");
  let node = w;
  for (const k of parts.slice(0, -1)) node = node[k];
  node[parts[parts.length - 1]] = value;
}

function buildSpec() {
  const m = w.map, size = w.size;
  const block_model = { crs: w.crs || null, vertical_datum: w.vertical_datum || null, volume_col: w.volume_col || null, unestimated_action: w.unestimated_action || "reject", file: w.block.file, x_col: m.x_col, y_col: m.y_col, z_col: m.z_col, domain_col: m.domain_col || null, class_col: m.class_col || null, density_col: m.density_col || null, density: w.density, include_classes: w.include_classes, ore_domains: w.ore_domains };
  for (const k of ["dx", "dy", "dz"]) { if (m[`${k}_col`]) block_model[`${k}_col`] = m[`${k}_col`]; else block_model[k] = size[k]; }
  return {
    title: w.title, slug: slug(), block_model,
    economics: { ...w.eco, products: w.products.map((p) => ({ ...p, density: p.density || undefined })) },
    surface: w.surface ? { file: w.surface.file, format: w.surface.format, ...(w.surface.map || {}) } : null,
    slope_angle: w.slope_angle, capacity: w.capacity || null, total_capacity: w.total_capacity || null, periods: w.periods || null,
    discount_rate: w.discount_rate, bench_height: w.bench_height, bench_face_angle: w.bench_face_angle, ramp_truck_width: w.ramp_truck_width || null, touched: [...w.touched],
  };
}

A.gsInput = (el) => {
  if (!gs) return;
  gs.answers[el.dataset.gs] = el.value;
};
A.gsName = (el) => {
  if (!gs) return;
  gs.project_name = el.value;
};
A.gsSet = (el) => {
  if (!gs) return;
  const k = el.dataset.gs;
  gs.answers[k] = el.value;
  if (k === "cost_basis") {
    if (gs.preview.volumetric && el.value === "m3" && !gs.preview.density_known) gs.answers.density = "";
    notify();
  } else if (k === "grade_unit") {
    notify();
  } else if (k === "unestimated_action" && gs.profileKey) {
    refreshGeoSuiteProfile();
  }
};
async function refreshGeoSuiteProfile() {
  if (!gs || !gs.profileKey) return;
  const cur = gs;
  const key = cur.profileKey;
  const gradeCol = cur.grade_col || "";
  const unest = cur.answers.unestimated_action || "";
  const sep = key.indexOf("::");
  if (sep <= 0) return;
  const project = key.slice(0, sep);
  const scenario = key.slice(sep + 2);
  try {
    const cmp = await api("/api/geosuite/profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        upload_id: cur.upload_id,
        project,
        scenario,
        grade_col: gradeCol || undefined,
        unestimated_action: unest || undefined,
      }),
    });
    if (
      gs !== cur
      || cur.profileKey !== key
      || (cur.grade_col || "") !== gradeCol
      || (cur.answers.unestimated_action || "") !== unest
    ) return;
    cur.profile = cmp;
  } catch (e) {
    if (
      gs !== cur
      || cur.profileKey !== key
      || (cur.grade_col || "") !== gradeCol
      || (cur.answers.unestimated_action || "") !== unest
    ) return;
    cur.error = e.message;
  }
  notify();
}
A.gsGradeCol = async (el) => {
  if (!gs) return;
  const cur = gs;
  const col = el.value;
  const wasApplied = cur.profileApplied;
  cur.grade_col = col;
  cur.error = null;
  cur.questions = [];
  cur.profileKey = "";
  cur.profile = null;
  cur.profileApplied = false;
  cur.approvedProfileKeys = [];
  if (wasApplied) {
    cur.answers = initGeoSuiteAnswers(cur.preview);
    cur.project_name = cur.default_name || cur.project_name;
  }
  if (!col) { notify(); return; }
  notify();
  try {
    const next = await api("/api/geosuite/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ upload_id: cur.upload_id, grade_col: col }),
    });
    if (gs !== cur || cur.grade_col !== col) return;
    cur.preview = next;
    if (wasApplied) cur.answers = initGeoSuiteAnswers(next);
  } catch (e) {
    if (gs !== cur || cur.grade_col !== col) return;
    cur.error = e.message;
  }
  notify();
};
A.gsProfilePick = async (el) => {
  if (!gs) return;
  const cur = gs;
  const key = el.value || "";
  const wasApplied = cur.profileApplied;
  cur.profileKey = key;
  cur.profile = null;
  cur.profileApplied = false;
  cur.approvedProfileKeys = [];
  cur.error = null;
  if (wasApplied) {
    cur.answers = initGeoSuiteAnswers(cur.preview);
    cur.project_name = cur.default_name || cur.project_name;
  }
  if (!key) { notify(); return; }
  notify();
  await refreshGeoSuiteProfile();
};
A.gsApplyProfile = () => {
  if (!gs || !gs.profile || gs.profile.same_project || gs.busy) return;
  const approved = [];
  for (const info of Object.values(gs.profile.suggestions || {})) {
    if (info && info.answer_key && info.value !== undefined && info.value !== null) {
      gs.answers[info.answer_key] = String(info.value);
      approved.push(info.answer_key);
    }
  }
  if (gs.profile.suggested_name) gs.project_name = gs.profile.suggested_name;
  gs.profileApplied = true;
  gs.approvedProfileKeys = [...new Set(approved)].sort();
  notify();
};
A.gsOpenExisting = async () => {
  if (!gs || !gs.profile?.same_project || gs.busy) return;
  const { project, scenario } = gs.profile;
  try {
    const raw = JSON.parse(localStorage.getItem("pitopt-last-opened") || "{}");
    const map = raw && typeof raw === "object" ? raw : {};
    map[project] = new Date().toISOString();
    localStorage.setItem("pitopt-last-opened", JSON.stringify(map));
  } catch { /* storage unavailable */ }
  await cancelGeoSuite(false);
  await select(project, scenario);
  location.hash = "#/ringkasan";
  notify();
};
async function cancelGeoSuite(goWorkspace = true) {
  const prev = gs;
  gs = null;
  if (prev?.upload_id) {
    try {
      await api("/api/geosuite/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id: prev.upload_id }),
      });
    } catch { /* ignore */ }
  }
  if (goWorkspace) location.hash = "#/workspace";
  notify();
}
A.gsCancel = async () => { if (!gs?.busy) await cancelGeoSuite(true); };
A.gsReplace = async () => { if (!gs?.busy) await cancelGeoSuite(false); };
A.gsCreate = async () => {
  if (!gs || gs.busy) return;
  const cur = gs;
  cur.busy = true; cur.error = null; cur.questions = []; notify();
  try {
    const answers = { ...cur.answers };
    const costBasis = answers.cost_basis || (cur.preview.volumetric ? "m3" : "t");
    if (!cur.preview.density_known && cur.preview.volumetric && costBasis === "m3") {
      delete answers.density;
    }
    const payload = {
      upload_id: cur.upload_id,
      source_sha256: cur.preview.source_sha256,
      project_name: cur.project_name,
      grade_col: cur.grade_col || undefined,
      answers,
    };
    if (cur.profileApplied && cur.profile?.project && cur.profile?.scenario) {
      const suggByKey = {};
      for (const info of Object.values(cur.profile.suggestions || {})) {
        if (info && info.answer_key && info.value !== undefined && info.value !== null) {
          suggByKey[info.answer_key] = String(info.value);
        }
      }
      const unchangedApproved = cur.approvedProfileKeys.filter(
        (k) => Object.prototype.hasOwnProperty.call(suggByKey, k) && String(answers[k] ?? "") === suggByKey[k]
      );
      payload.profile_id = { project: cur.profile.project, scenario: cur.profile.scenario };
      payload.approved_profile_keys = unchangedApproved;
    }
    const resp = await fetch("/api/geosuite/create", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-PitOpt": "1" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({ error: "respon tidak valid" }));
    if (gs !== cur) return;
    if (!resp.ok) {
      cur.busy = false;
      cur.error = data.error || "Gagal membuat proyek";
      cur.questions = Array.isArray(data.questions) ? data.questions : [];
      notify();
      return;
    }
    gs = null;
    await loadProjects2();
    await select(data.project, data.scenario);
    toast(t("Proyek GeoSuite dibuat. Periksa parameter lalu jalankan optimasi."));
    location.hash = "#/parameter";
  } catch (e) {
    if (gs === cur) { cur.busy = false; cur.error = e.message; notify(); }
  }
};
A.wMode = (el) => { w.mode = el.dataset.v; notify(); };
A.qSamplePick = (el) => { w.sampleSource = el.value; };
A.qImportOrebit = async (el) => {
  const dsId = el.dataset.v;
  if (!dsId) return;
  w.busy = true; w.error = null; notify();
  try {
    const res = await api("/api/datasets/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: dsId }),
    });
    await loadProjects2();
    await select(res.project, res.scenario);
    w.busy = false;
    toast(`Dataset ${res.title} siap dipakai.`);
    location.hash = "#/ringkasan";
  } catch (e) {
    w.busy = false; w.error = e.message; notify();
  }
};
A.qUseSample = async () => {
  const src = w.sampleSource || document.getElementById("q-sample")?.value || S.projects[0]?.id;
  if (!src) return toast("Pilih dataset contoh dulu.");
  w.sampleSource = src;
  const target = `quick_${src}_${Date.now().toString(36).slice(-4)}`;
  w.title = `Quick ${src}`;
  w.slug = target;
  w.error = null; w.quickProject = null;
  try {
    const res = await api("/api/quick/sample", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source_project: src, target_project: target }) });
    const d = res.defaults || {}, bm = d.block_model || {}, eco = d.economics || {};
    w.block = { file: res.file, info: res.inspect };
    w.surface = res.surface || null;
    w.map = {
      x_col: bm.x_col || res.inspect.guess?.x || "", y_col: bm.y_col || res.inspect.guess?.y || "", z_col: bm.z_col || res.inspect.guess?.z || "",
      density_col: bm.density_col || res.inspect.guess?.density || "", domain_col: bm.domain_col || res.inspect.guess?.domain || "",
      class_col: bm.class_col || res.inspect.guess?.class || "", dx_col: "", dy_col: "", dz_col: "",
    };
    w.size = { dx: bm.dx || res.inspect.spacing?.x || "", dy: bm.dy || res.inspect.spacing?.y || "", dz: bm.dz || res.inspect.spacing?.z || "" };
    w.density = bm.density ?? "";
    w.include_classes = bm.include_classes || [];
    w.ore_domains = bm.ore_domains || [];
    w.eco = {
      grade_basis: eco.grade_basis || "mass_percent",
      mining_recovery: eco.mining_recovery ?? 1, dilution: eco.dilution ?? 0, royalty_rate: eco.royalty_rate ?? 0,
      mining_cost_per_tonne: eco.mining_cost_per_tonne ?? "", processing_cost_per_tonne: eco.processing_cost_per_tonne ?? 0,
    };
    w.products = (eco.products?.length ? eco.products : fresh().products).map((p) => ({
      name: p.name || "", grade_col: p.grade_col || "", price: p.price ?? "", price_unit: p.price_unit || "t",
      plant_recovery: p.plant_recovery ?? 1, processing_cost_per_tonne: p.processing_cost_per_tonne ?? 0,
      selling_cost_per_tonne: p.selling_cost_per_tonne ?? 0, density: p.density ?? "",
    }));
    w.slope_angle = d.slope_angle ?? 45;
    w.capacity = d.capacity ?? "";
    w.periods = d.periods ?? "";
    w.discount_rate = d.discount_rate ?? 0.1;
    w.bench_height = d.bench_height || w.size.dz || "";
    w.bench_face_angle = d.bench_face_angle ?? 65;
    w.warnings = [...(res.inspect.warnings || [])];
    w.touched = new Set(["slope_angle", "mining_cost_per_tonne", "processing_cost_per_tonne"]);
    if (w.capacity) w.touched.add("capacity");
    if (w.periods) w.touched.add("periods");
    if (w.density) w.touched.add("density");
    checkExtents();
    await refreshRam();
    notify();
  } catch (e) { w.error = e.message; notify(); }
};

A.qRun = async () => {
  w.busy = true; w.error = null; notify();
  try {
    const r = await api("/api/create-project", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(buildSpec()) });
    await loadProjects2();
    await select(r.project, r.scenario);
    w.quickProject = r.project;
    const job = await api("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project: r.project, scenario: r.scenario, overrides: {}, save_as: null }) });
    S.job = { id: job.job, project: r.project, sourceScenario: r.scenario, selectionVersion: S.selectionVersion, status: "running", scenario: job.scenario, log: [], stage: 0, stages: [], fraction: 0, next: 0, elapsed: 0 };
    w.busy = false;
    notify();
    pollJob();
  } catch (e) { w.busy = false; w.error = e.message; notify(); }
};

A.wfile = (el) => { const f = el.files[0]; if (f) upload(f, el.dataset.kind); };
A.wset = async (el) => {
  const path = el.dataset.path;
  let v = el.type === "checkbox" ? el.checked : el.dataset.num ? (el.value.trim() === "" ? "" : Number(el.value.replace(",", "."))) : el.value;
  if (el.dataset.num && v !== "" && Number.isNaN(v)) { toast("Angka tidak valid."); return notify(); }
  setPath(path, v);
  if (path === "title" && !w.slug) w.slug = "";
  const touch = { slope_angle: "slope_angle", capacity: "capacity", periods: "periods", discount_rate: "discount_rate", bench_height: "bench_height", bench_face_angle: "bench_face_angle", "eco.mining_recovery": "mining_recovery", "eco.dilution": "dilution", density: "density", "eco.mining_cost_per_tonne": "mining_cost_per_tonne", "eco.processing_cost_per_tonne": "processing_cost_per_tonne" }[path];
  if (touch) w.touched.add(touch);
  if (path.startsWith("map.") || path === "volume_col") _pruneRbGrades();
  if (path === "map.domain_col") { w.ore_domains = []; await loadUniques("domain_col"); }
  if (path === "map.class_col") { w.include_classes = []; await loadUniques("class_col"); }
  if (w.mode === "quick" && (path === "slope_angle" || path.startsWith("size."))) await refreshRam();
  notify();
};
A.wlist = (el) => { const l = w[el.dataset.list], v = el.dataset.v; el.checked ? l.push(v) : l.splice(l.indexOf(v), 1); notify(); };
A.wAddProduct = () => { w.products.push({ name: "", grade_col: "", price: "", price_unit: "t", plant_recovery: 1, processing_cost_per_tonne: 0, selling_cost_per_tonne: 0, density: "" }); notify(); };
A.wDelProduct = (el) => { w.products.splice(+el.dataset.n, 1); notify(); };
A.wCreate = async () => {
  w.busy = true; w.error = null; notify();
  try {
    const r = await api("/api/create-project", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(buildSpec()) });
    await loadProjects2(); await select(r.project, r.scenario);
    w = fresh(); toast("Proyek dibuat. Periksa parameter lalu jalankan optimasi."); location.hash = "#/parameter";
  } catch (e) { w.busy = false; w.error = e.message; notify(); }
};
A.newProject = async () => { document.getElementById("modal")?.remove(); w = fresh(); await cancelGeoSuite(false); location.hash = "#/unggah"; notify(); };

function reblockResult(r) {
  const diff = r.volume_difference;
  const p = r.parent_size;
  return `<div class="kv" style="margin-bottom:12px"><span>Blok hasil</span><span>${fmtInt(r.blocks)}</span><span>Parent terdeteksi</span><span>${fmt(p.x, 1)} × ${fmt(p.y, 1)} × ${fmt(p.z, 1)} m</span>
    <span>Volume sumber</span><span>${fmtInt(r.source_volume)} m³</span><span>Volume hasil</span><span>${fmtInt(r.output_volume)} m³</span>
    <span>Selisih volume</span><span class="${Math.abs(diff) < 1e-3 ? "good" : "bad"}">${fmt(diff, 3)} m³</span><span>Bobot grade</span><span>${r.grade_weighting === "mass" ? "massa" : r.grade_weighting === "mixed" ? "campuran" : "volume"}</span>
    ${r.grade_weighting_by_column && Object.keys(r.grade_weighting_by_column).length ? `<span>Bobot per kolom</span><span class="num small">${Object.entries(r.grade_weighting_by_column).map(([col, wt]) => `<span>${esc(col)}</span>: <span>${wt === "mass" ? "massa" : "volume"}</span>`).join(", ")}</span>` : ""}
    <span>Blok terisi &lt; 50% (tepi)</span><span>${fmt(r.partial_fill_below_half * 100, 1)}%</span></div>
    ${r.by_category.length ? `<div style="overflow:auto;max-height:180px"><table class="t"><thead><tr>${Object.keys(r.by_category[0]).map((c) => `<th class="l">${esc(c)}</th>`).join("")}</tr></thead><tbody>${r.by_category.map((row) => `<tr>${Object.values(row).map((v, n) => `<td class="${n < Object.keys(row).length - 1 ? "l" : ""}">${typeof v === "number" ? fmtInt(v) : esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div><p class="xs muted">Bandingkan volume per kategori dengan tabel sumberdaya resmi sebelum melanjutkan.</p>` : ""}`;
}
A.rbGrade = (el) => {
  const l = w.rb.grades, v = el.dataset.v;
  if (el.checked) { if (!l.includes(v)) l.push(v); }
  else { l.splice(l.indexOf(v), 1); delete w.rb.grade_bases[v]; }
  notify();
};
A.rbBasis = (el) => {
  const col = el.dataset.col, val = el.value;
  if (val) w.rb.grade_bases[col] = val;
  else delete w.rb.grade_bases[col];
  notify();
};
A.rbRun = async () => {
  _pruneRbGrades();
  const rb = w.rb, m = w.map, sizeCols = m.dx_col && m.dy_col && m.dz_col;
  rb.busy = true; rb.err = null; notify();
  const body = { project: slug(), file: w.block.file, x: m.x_col, y: m.y_col, z: m.z_col, density: m.density_col || null,
    grades: rb.grades, grade_bases: rb.grade_bases || {}, unestimated_action: w.unestimated_action || "reject",
    categories: [m.domain_col, m.class_col].filter(Boolean), strip_digits: rb.strip && m.class_col ? [m.class_col] : [],
    target: [rb.target.dx, rb.target.dy, rb.target.dz].map(Number) };
  if (sizeCols) Object.assign(body, { size_x: m.dx_col, size_y: m.dy_col, size_z: m.dz_col });
  else body.parent = [rb.parent.dx, rb.parent.dy, rb.parent.dz].map(Number);
  try {
    const r = await api("/api/reblock", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const c = r.columns;
    w.block = { file: r.file, info: r.inspect, reblocked: true };
    w.map = { x_col: c.x, y_col: c.y, z_col: c.z, density_col: c.density || "", domain_col: m.domain_col || "", class_col: m.class_col || "", dx_col: "", dy_col: "", dz_col: "" };
    w.size = { dx: rb.target.dx, dy: rb.target.dy, dz: rb.target.dz };
    w.bench_height = rb.target.dz; w.volume_col = "volume"; w.include_classes = []; w.ore_domains = [];
    w.warnings = (r.inspect.warnings || []).slice(); rb.result = r; rb.busy = false;
    await loadUniques("domain_col"); await loadUniques("class_col"); checkExtents();
  } catch (e) { rb.busy = false; rb.err = e.message; }
  notify();
};
