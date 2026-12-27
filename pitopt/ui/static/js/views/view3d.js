// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// 3D & Penampang: the 3D Studio (layer tree, slices, section corridor, legend) over js/studio3d.js, and the
// two-point section below it. Everything here is display state: no result is changed.
import { S, notify, ensureGrids3d } from "../store.js";
import { A } from "../actions.js";
import { fmt, fmtInt, esc, api, qs, toast, stageColor } from "../util.js";
import { drawPlan, section } from "../charts.js";
import { pageHead, empty } from "./common.js";
import { PALETTE } from "./blocks.js";
import { Studio, loadThree, hasWebGL, makeScale, rgb, ramp } from "../studio3d.js";
import { t, tx } from "../i18n.js";

const LAYERS = ["surf", "pit", "pb", "per", "blk"];
const NAMES = { surf: "Topografi", pit: "Pit final", pb: "Pushback", per: "Akhir periode", blk: "Model blok" };
const hexOf = (c) => (c[0] === "#" ? c : `#${c.match(/\d+/g).map((v) => (+v).toString(16).padStart(2, "0")).join("")}`);
const ui = {
  order: [...LAYERS], on: { surf: true, pit: true }, open: { pit: true }, gone: {}, dock: innerWidth > 820 ? "layers" : null, add: false, lab: false, fs: false,
  topo: { color: "#7d8b5c", opacity: 1 }, pit: { surface: "face", colorBy: "elev", palette: "viridis", color: "#b8a37a", opacity: 1 },
  pb: {}, per: { n: 1, opacity: 1 }, blk: { attr: null, scale: "quantile", palette: "viridis", min: null, max: null, inPit: true, opacity: 1 },
  labels: { axes: true, tags: false }, slice: { x: 100, y: 100, z: 100 }, sec: { az: 90, offset: 0, width: 15, ortho: true, plan: false },
  playing: null, line: null, sec2: null,
};
let studio = null, shown = null, blocks = null, blockTimer = 0;

// ── html ──
const isOn = (k) => ui.on[k] && !ui.gone[k];
const nPb = () => S.results.pushbacks.rows.length, nPer = () => S.results.schedule.plan.length;
const pbStyle = (i) => (ui.pb[i] ||= { on: true, color: hexOf(stageColor(i, nPb())), opacity: 1 });
const row = (label, control) => `<label class="s3d-row"><span>${label}</span>${control}</label>`;
const pickOne = (id, k, opts, cur) => `<select id="${id}" data-on="s3set" data-k="${k}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
const opacity = (k, v) => row("Opasitas", `<input type="range" id="s3-op-${k}" min="10" max="100" value="${Math.round(v * 100)}" data-input="s3num" data-k="${k}.opacity" data-scale="100">`);
const tick = (k, label, v) => `<label class="s3d-check"><input type="checkbox" id="s3-${k.replaceAll(".", "-")}" data-on="s3bool" data-k="${k}" ${v ? "checked" : ""}><span>${label}</span></label>`;
const colour = (k, v, label) => `<input type="color" id="s3-col-${k}" value="${v}" data-input="s3col" data-k="${k}.color" aria-label="${label}">`;
const PALS = [["viridis", "Viridis"], ["warm", "Hangat"], ["cividis", "Cividis"]];

const BODY = {
  surf: () => row("Warna", colour("topo", ui.topo.color, "Warna topografi")) + opacity("topo", ui.topo.opacity) + tick("topo.wire", "Tampilkan jaring", ui.topo.wire),
  pit: () => row("Permukaan", pickOne("s3-pit-surface", "pit.surface", [["face", "Face position (bench)"], ...(shown?.grids3d.layers.bowl ? [["bowl", "Pit shell (mangkok)"]] : [])], ui.pit.surface))
    + row("Warnai dengan", pickOne("s3-pit-by", "pit.colorBy", [["elev", "Elevasi (RL)"], ["depth", "Kedalaman dari topografi"], ["solid", "Satu warna"]], ui.pit.colorBy))
    + (ui.pit.colorBy === "solid" ? row("Warna", colour("pit", ui.pit.color, "Warna pit")) : row("Palet", pickOne("s3-pit-pal", "pit.palette", PALS, ui.pit.palette)))
    + opacity("pit", ui.pit.opacity) + tick("pit.wire", "Tampilkan jaring", ui.pit.wire),
  pb: () => Array.from({ length: nPb() }, (_, n) => { const i = n + 1, s = pbStyle(i); return `<div class="s3d-sub">${tick(`pb.${i}.on`, `PB${i}`, s.on)}${colour(`pb.${i}`, s.color, `Warna PB${i}`)}<input type="range" min="10" max="100" value="${Math.round(s.opacity * 100)}" data-input="s3num" data-k="pb.${i}.opacity" data-scale="100" aria-label="Opasitas PB${i}"></div>`; }).join(""),
  per: () => `<div class="s3d-sub"><button class="btn" id="s3-play" data-act="s3play">${ui.playing ? "Berhenti" : "Putar"}</button><input type="range" id="s3-per" min="1" max="${nPer()}" value="${ui.per.n}" data-input="s3per" aria-label="Periode"><b class="num" id="s3-pern">P${ui.per.n}</b></div>${opacity("per", ui.per.opacity)}`,
  blk: () => {
    if (blocks?.err) return `<p class="s3d-note bad">${esc(blocks.err)}</p>`;
    if (!blocks?.meta) return `<p class="s3d-note">${isOn("blk") ? "Memuat…" : "Dimuat saat layer dinyalakan."}</p>`;
    const a = attr(), numeric = a.type === "numeric", num = (k, label) => row(label, `<input type="number" step="any" id="s3-blk-${k}" value="${ui.blk[k] ?? ""}" data-input="s3cut" data-k="${k}">`);
    return row("Warnai dengan", pickOne("s3-blk-attr", "blk.attr", blocks.meta.attrs.map((x) => [x.key, t(x.label)]), a.key))
      + (numeric ? row("Skala", pickOne("s3-blk-scale", "blk.scale", [["quantile", "Kuantil"], ["linear", "Linear"]], ui.blk.scale)) + row("Palet", pickOne("s3-blk-pal", "blk.palette", PALS, ui.blk.palette)) + num("min", "Batas bawah") + num("max", "Batas atas") : "")
      + tick("blk.inPit", "Hanya blok di dalam pit", ui.blk.inPit) + opacity("blk", ui.blk.opacity);
  },
};
const META = { surf: () => "", pit: () => (ui.pit.surface === "bowl" ? "shell" : "bench"), pb: () => String(nPb()), per: () => `P${ui.per.n}/${nPer()}`, blk: () => (isOn("blk") && studio?.shownBlocks != null && blocks?.data ? fmtInt(studio.shownBlocks) : "") };

function card(k) {
  const n = NAMES[k], open = !!ui.open[k], b = (act, sym, label, extra = "") => `<button data-act="${act}" id="${act}-${k}${extra && extra.includes("-1") ? "-up" : ""}" data-k="${k}" ${extra} aria-label="${label}: ${n}" title="${label}">${sym}</button>`;
  return `<div class="s3d-layer ${open ? "open" : ""}" data-layer="${k}"><div class="s3d-lhead">
    <button class="s3d-tw" id="s3open-${k}" data-act="s3open" data-k="${k}" aria-expanded="${open}" aria-label="Pengaturan layer: ${n}">▸</button>
    <label class="s3d-lname"><input type="checkbox" id="s3on-${k}" data-on="s3on" data-k="${k}" ${isOn(k) ? "checked" : ""}><span>${n}</span></label>
    <span class="s3d-lmeta num">${META[k]()}</span>${b("s3move", "↑", "Naikkan", 'data-d="-1"')}${b("s3move", "↓", "Turunkan", 'data-d="1"')}${b("s3gone", "×", "Keluarkan dari scene")}</div>
    ${open ? `<div class="s3d-lbody">${BODY[k]()}</div>` : ""}</div>`;
}

function layersDock() {
  const live = ui.order.filter((k) => !ui.gone[k]), gone = LAYERS.filter((k) => ui.gone[k]);
  return `<section class="s3d-dock" id="s3-layers" aria-label="Layer scene"><div class="s3d-dhead"><b>Layer scene</b><span class="grow"></span>
    <button data-act="s3all" id="s3all">${live.every((k) => ui.open[k]) ? "Lipat" : "Buka semua"}</button><button data-act="s3dock" data-k="layers" id="s3x" aria-label="Tutup panel">×</button></div>
    <div class="s3d-dbody">${live.map(card).join("") || `<p class="s3d-note">Semua layer dikeluarkan dari scene. Data hasil tidak terhapus.</p>`}
    ${gone.length ? `<div class="s3d-gone"><span>Pulihkan layer</span>${gone.map((k) => `<button class="btn" id="s3back-${k}" data-act="s3back" data-k="${k}"><span>+</span> <span>${NAMES[k]}</span></button>`).join("")}</div>` : ""}</div></section>`;
}
const secRange = (k, label, lo, hi, step, unit) => row(`${label} <b class="num" id="s3-${k}v">${fmt(ui.sec[k], 0)} ${unit}</b>`, `<input type="range" id="s3-sec-${k}" min="${lo}" max="${hi}" step="${step}" value="${ui.sec[k]}" data-input="s3sec" data-k="${k}" data-u="${unit}">`);
function sectionDock() {
  const c = ui.sec, half = shown ? Math.ceil(Math.hypot(studio.o.xr, studio.o.yr) / 2) : 500, cell = shown?.grids3d.step_m || 10;
  const pre = [["E–W", 90], ["N–S", 0], ["NE–SW", 45], ["NW–SE", 135]].map(([l, az]) => `<button id="s3az${az}" data-act="s3az" data-v="${az}" class="${!c.plan && c.az === az ? "on" : ""}" aria-pressed="${!c.plan && c.az === az}">${l}</button>`).join("");
  return `<section class="s3d-dock" id="s3-section" aria-label="Penampang"><div class="s3d-dhead"><b>Penampang</b><span class="grow"></span><button data-act="s3dock" data-k="section" id="s3x" aria-label="Tutup panel">×</button></div>
    <div class="s3d-dbody"><div class="s3d-seg">${pre}<button id="s3plan" data-act="s3plan" class="${c.plan ? "on" : ""}" aria-pressed="${c.plan}">Plan</button></div>
    ${c.plan ? "" : `${secRange("az", "Azimut garis", 0, 175, 5, "°")}${secRange("offset", "Geser garis", -half, half, 1, "m")}
      <div class="s3d-seg"><button id="s3prev" data-act="s3step" data-d="-1">◀ ${fmt(c.width * 2, 0)} m</button><button id="s3zero" data-act="s3step" data-d="0">Tengah</button><button id="s3next" data-act="s3step" data-d="1">${fmt(c.width * 2, 0)} m ▶</button></div>
      ${secRange("width", "Setengah lebar koridor", Math.ceil(cell / 2), Math.max(100, cell * 5), 1, "m")}${tick("sec.ortho", "Kunci tampilan 2D ortografik", c.ortho)}`}
    <canvas id="s3-map" width="256" height="170" role="img" aria-label="Peta lokasi garis penampang, klik untuk memindahkan garis"></canvas></div></section>`;
}
function sliceDock() {
  return `<section class="s3d-dock" id="s3-slice" aria-label="Iris"><div class="s3d-dhead"><b>Iris kotak</b><span class="grow"></span><button data-act="s3reset" id="s3reset">Reset</button><button data-act="s3dock" data-k="slice" id="s3x" aria-label="Tutup panel">×</button></div>
    <div class="s3d-dbody">${[["x", "Timur"], ["y", "Utara"], ["z", "Elevasi"]].map(([k, l]) => row(l, `<input type="range" id="s3-sl-${k}" min="1" max="100" value="${ui.slice[k]}" data-input="s3slice" data-k="${k}">`)).join("")}</div></section>`;
}
/** Decimals that keep the printed breaks apart: grade quantiles can sit within 0.01 of each other. */
export function decimals(ticks) {
  let d = Math.abs(ticks[ticks.length - 1] - ticks[0]) < 20 ? 2 : 0;
  while (d < 4 && ticks.some((v, i) => i && v !== ticks[i - 1] && v.toFixed(d) === ticks[i - 1].toFixed(d))) d++;
  return d;
}
function legend() {
  const bar = (title, pal, ticks) => `<div class="s3d-leg"><b>${title}</b><div class="s3d-ramp"><i style="background:${ramp(pal)}"></i><span class="num">${[...ticks].reverse().map((v) => `<em>${fmt(v, decimals(ticks))}</em>`).join("")}</span></div></div>`;
  const chips = (title, list) => `<div class="s3d-leg"><b>${title}</b>${list.map(([l, c]) => `<div class="s3d-chip"><i style="background:${c}"></i>${esc(l)}</div>`).join("")}</div>`;
  const out = [];
  if (isOn("pit") && ui.pit.colorBy !== "solid") { const [lo, hi] = studio.range(ui.pit.colorBy, shown.grids3d.layers[ui.pit.surface]); out.push(bar(ui.pit.colorBy === "elev" ? "Pit · RL (m)" : "Pit · kedalaman (m)", ui.pit.palette, [0, 1, 2, 3, 4].map((i) => lo + ((hi - lo) * i) / 4))); }
  if (isOn("pb")) out.push(chips("Pushback", Array.from({ length: nPb() }, (_, i) => i + 1).filter((i) => pbStyle(i).on).map((i) => [`PB${i}`, pbStyle(i).color])));
  if (isOn("per")) out.push(chips("Akhir periode", [[`P${ui.per.n}`, stageColor(ui.per.n, nPer())]]));
  if (isOn("blk") && blocks?.data) {
    const a = attr();
    if (a.type === "numeric") out.push(bar(esc(t(a.label)), ui.blk.palette, blocks.scale.breaks));
    else if (a.type === "category") out.push(chips(esc(t(a.label)), a.values.slice(0, 12).map((v, i) => [t(v), PALETTE[i % PALETTE.length]])));
    else out.push(chips(esc(t(a.label)), Array.from({ length: Math.min(a.max, 12) }, (_, i) => [String(i + 1), stageColor(i + 1, a.max)])));
  }
  return out.join("");
}
const docks = () => `${ui.dock === "layers" ? layersDock() : ui.dock === "section" ? sectionDock() : ui.dock === "slice" ? sliceDock() : ""}
  ${ui.lab ? `<div class="s3d-pop" id="s3-labels">${tick("labels.axes", "Koordinat sumbu", ui.labels.axes)}${tick("labels.tags", "Nama layer", ui.labels.tags)}</div>` : ""}<div class="s3d-legend">${shown && studio ? legend() : ""}</div>`;
function bar() {
  const b = (act, id, label, on, extra = "") => `<button id="${id}" data-act="${act}" ${extra} class="${on ? "on" : ""}" aria-pressed="${!!on}">${label}</button>`;
  const views = [["iso", "Iso"], ["top", "Atas"], ["north", "Utara"], ["east", "Timur"], ["fit", "Muat"]].map(([v, l]) => `<button id="s3v-${v}" data-act="s3view" data-v="${v}">${l}</button>`).join("");
  return `${b("s3dock", "s3b-layers", "Layer", ui.dock === "layers", 'data-k="layers"')}${b("s3dock", "s3b-section", "Penampang", ui.dock === "section", 'data-k="section"')}${b("s3dock", "s3b-slice", "Iris", ui.dock === "slice" || Object.values(ui.slice).some((v) => v < 100), 'data-k="slice"')}
    <span class="s3d-sep"></span>${views}<span class="grow"></span>${b("s3lab", "s3b-lab", "Label", ui.lab)}<button id="s3b-png" data-act="s3png">PNG</button>${b("s3fs", "s3b-fs", ui.fs ? "Keluar layar penuh" : "Layar penuh", ui.fs)}`;
}

export function render() {
  const r = S.results;
  if (!r) return empty("3D & Penampang");
  if (r !== shown) ui.per.n = Math.min(ui.per.n, nPer());
  const ves = [1, 2, 3, 5, 10].map((v) => `<button role="tab" aria-selected="${S.ve === v}" data-act="ve" data-v="${v}" class="${S.ve === v ? "on" : ""}">${v}×</button>`).join("");
  return `<div class="page wide">${pageHead("3D & Penampang", "surface pit, face position, pushback, dan posisi akhir periode", `<span class="small muted">Skala vertikal</span><div class="tabs" role="tablist">${ves}</div><span class="ve ${S.ve === 1 ? "one" : ""}">VE ${S.ve}×</span>`)}
  <div class="s3d ${ui.fs ? "fs" : ""}" id="studio3d"><div class="s3d-bar">${bar()}</div><div class="s3d-stage" id="s3-stage"><div class="s3d-over" id="s3-over"></div><div class="s3d-tip" id="s3-tip" hidden></div><div class="s3d-hud num" id="s3-hud"></div>
    <div class="s3d-msg" id="s3-msg">Memuat…</div><div id="s3-docks">${docks()}</div></div></div>
  <div class="split" style="margin-top:16px"><div class="card"><div class="cardhead"><h2>Garis penampang</h2></div><p class="howto">Klik dua titik pada plan view untuk menarik garis penampang.</p><canvas id="secplan" class="plan" style="cursor:crosshair"></canvas></div>
   <div style="display:flex;flex-direction:column;gap:16px"><div class="card"><div class="cardhead"><h2>Penampang 1:1</h2></div><div id="sec1" class="chart">${ui.sec2 ? section(ui.sec2, { ve: 1, layers: secLayers(), title: "Penampang 1:1" }) : `<div class="empty">Belum ada garis.</div>`}</div></div>
   <div class="card"><div class="cardhead"><h2>Penampang VE ${S.ve}×</h2></div><div id="secv" class="chart">${ui.sec2 ? section(ui.sec2, { ve: S.ve, layers: secLayers(), title: "Penampang VE" }) : `<div class="empty">Belum ada garis.</div>`}</div></div></div></div></div>`;
}
const secLayers = () => ["face", ...(isOn("pit") && ui.pit.surface === "bowl" ? ["bowl"] : [])];

// ── scene ──
const $id = (id) => document.getElementById(id);
/** Redraw the panels only: the canvas, the scroll position and the keyboard focus stay where they are. */
function panels() {
  const box = $id("s3-docks"); if (!box) return;
  const focus = document.activeElement?.id, scroll = box.querySelector(".s3d-dbody")?.scrollTop;
  box.innerHTML = tx(docks()); document.querySelector(".s3d-bar").innerHTML = tx(bar());
  $id("studio3d").classList.toggle("fs", ui.fs);
  const body = box.querySelector(".s3d-dbody"); if (body && scroll) body.scrollTop = scroll;
  if (focus && document.activeElement?.id !== focus) $id(focus)?.focus({ preventScroll: true });
  minimap();
}
function legendOnly() { const l = document.querySelector(".s3d-legend"); if (l && shown) l.innerHTML = tx(legend()); }

function surfaces() {
  if (!studio || !shown) return;
  const L = shown.grids3d.layers, list = [];
  for (const k of [...ui.order].reverse()) {                    // the top of the tree is drawn last
    if (!isOn(k)) continue;
    if (k === "surf") list.push({ key: "topo", topo: true, z: shown.grids3d.topo, colorBy: "solid", ...ui.topo, label: t("Topografi") });
    if (k === "pit" && L[ui.pit.surface]) list.push({ key: ui.pit.surface, z: L[ui.pit.surface], ...ui.pit, label: ui.pit.surface === "bowl" ? t("Pit shell") : t("Face position") });
    if (k === "pb") for (let i = nPb(); i >= 1; i--) if (pbStyle(i).on && L[`pushback_${i}`]) list.push({ key: `pushback_${i}`, z: L[`pushback_${i}`], colorBy: "solid", ...pbStyle(i), label: `PB${i}` });
    if (k === "per" && L[`period_${ui.per.n}`]) list.push({ key: `period_${ui.per.n}`, z: L[`period_${ui.per.n}`], colorBy: "solid", color: hexOf(stageColor(ui.per.n, nPer())), opacity: ui.per.opacity, label: `${t("Akhir")} P${ui.per.n}` });
  }
  studio.setSurfaces(list);
}
const attr = () => blocks.meta.attrs.find((a) => a.key === ui.blk.attr) || blocks.meta.attrs.find((a) => a.type === "numeric") || blocks.meta.attrs[0];
async function blockLayer() {
  if (!studio || !shown) return;
  if (!isOn("blk")) { studio.blockStyle(ui.blk.opacity, false); return; }
  const r = shown, q = { project: S.project, scenario: S.scenario };
  if (blocks?.for !== r) blocks = { for: r };
  const b = blocks;
  try {
    b.meta ||= await api(`/api/blockmeta?${qs(q)}`);
    if (blocks !== b || shown !== r) return;
    const want = attr().key;
    if (b.data?.attr !== want) { const d = await api(`/api/blocks3d?${qs({ ...q, attr: want })}`); if (blocks !== b || shown !== r || attr().key !== want) return; b.data = d; }
    const a = attr(), { min, max, inPit } = ui.blk, d = b.data, numeric = a.type === "numeric";
    b.scale = numeric ? makeScale(d.values, ui.blk.scale) : null;
    studio.setBlocks(b.meta, d, (k) => d.values[k] !== null && (!inPit || d.in_pit[k]) && (!numeric || ((min === null || d.values[k] >= min) && (max === null || d.values[k] <= max))),
      (v) => (numeric ? `rgb(${rgb(ui.blk.palette, b.scale.map(v))})` : a.type === "category" ? PALETTE[v % PALETTE.length] : v ? stageColor(v, a.max) : "#C9CED4"), ui.blk.opacity);
    studio.blockStyle(ui.blk.opacity, isOn("blk"));
  } catch (e) { if (blocks === b) b.err = e.message; }
  panels();
}
const sectionState = () => studio?.setSection(ui.dock === "section" ? { ...ui.sec } : null);

async function start(root) {
  const stage = root.querySelector("#s3-stage"), r = S.results, say = (m) => { const el = $id("s3-msg"); if (el) { el.hidden = !m; el.textContent = m || ""; } };
  if (!hasWebGL()) return say(t("WebGL tidak tersedia di peramban ini. Penampang 2D di bawah tetap dapat dipakai."));
  const [T, g] = await Promise.all([loadThree(), ensureGrids3d()]);
  if (S.results !== r || !stage.isConnected) return;
  if (!g) return say(t("Permukaan 3D belum ada pada hasil ini. Jalankan ulang optimasi."));
  studio ||= new Studio(T, overlay);
  studio.onHover = tip;
  if (shown !== r) { studio.setGrid(g); shown = r; blocks = null; ui.pb = {}; ui.sec.offset = 0; ui.sec.width = Math.max(ui.sec.width, Math.ceil(g.step_m / 2)); if (!g.layers[ui.pit.surface]) ui.pit.surface = "face"; studio.preset("iso"); }
  studio.canvas.setAttribute("aria-label", t("Scene 3D. Panah memutar, Shift dan panah menggeser, tombol plus dan minus memperbesar."));
  studio.attach(stage); studio.setTheme(document.documentElement.dataset.theme === "dark"); studio.setVE(S.ve); studio.setSlice(ui.slice); sectionState(); surfaces();
  say(""); panels(); blockLayer();
}

// ── overlay: rulers, labels, status ──
function overlay(st) {
  const box = $id("s3-over"), hud = $id("s3-hud"); if (!box || !shown) return;
  st.stage.classList.toggle("flat", st.flat);
  const o = st.o, c = ui.sec, out = [], put = (p, text, cls) => { if (p) out.push(`<span class="${cls}" style="left:${p[0].toFixed(1)}px;top:${p[1].toFixed(1)}px">${esc(text)}</span>`); };
  const ticks = Studio.ticks;
  if (st.flat && ui.labels.axes) {
    const a = st.unproject(0, st.h), b = st.unproject(st.w, 0), X = (v, lo, hi) => ((v - lo) / (hi - lo)) * st.w, Y = (v, lo, hi) => (1 - (v - lo) / (hi - lo)) * st.h;
    const along = c.plan || c.az === 90 ? ["E", (p) => p.x] : c.az === 0 ? ["N", (p) => p.y] : ["", (p) => (p.x - o.x) * Math.sin((c.az * Math.PI) / 180) + (p.y - o.y) * Math.cos((c.az * Math.PI) / 180)];
    const up = c.plan ? ["N", (p) => p.y] : ["RL", (p) => p.z];
    for (const v of ticks(along[1](a), along[1](b), 7)) put([X(v, along[1](a), along[1](b)), st.h - 12], `${along[0]} ${fmt(v, 0)}${along[0] ? "" : " m"}`.trim(), "s3d-rx");
    for (const v of ticks(up[1](a), up[1](b), 7)) put([st.w - 6, Y(v, up[1](a), up[1](b))], `${up[0]} ${fmt(v, 0)}`, "s3d-ry");
  } else if (ui.labels.axes) for (const [p, text] of st.axes()) put(p, text, "s3d-ax");
  if (ui.labels.tags && !st.flat) for (const s of st.surfaces.values()) if (s.mesh.visible) {
    const g = st.grid; let best = -Infinity, at = null;                  // the topography at its summit, a pit at its floor
    s.z.forEach((col, i) => col.forEach((z, j) => { const v = s.topo ? z : -z; if (z !== null && v > best) { best = v; at = [g.x[i], g.y[j], z]; } }));
    if (at) put(st.project(...at), s.label, "s3d-tag");
  }
  box.innerHTML = out.join("");
  const cut = !studio.section ? "" : c.plan ? ` · ${t("Plan")}` : ` · ${t("Penampang")} Az ${fmt(c.az, 0)}° · ${fmt(c.offset, 0)} m · ±${fmt(c.width, 0)} m`;
  if (hud) hud.textContent = `VE ${fmt(S.ve, 0)}×${cut} · ${t("grid tampilan")} ${fmt(shown.grids3d.step_m, 0)} m`;
}
function tip(hit, ev) {
  const el = $id("s3-tip"); if (!el) return;
  el.hidden = !hit; if (!hit) return;
  const b = $id("s3-stage").getBoundingClientRect(), a = hit.block != null && blocks?.data ? attr() : null, v = a && blocks.data.values[hit.block];
  const value = !a ? hit.label : `${t(a.label)}: ${a.type === "numeric" ? fmt(v, 3) : a.type === "category" ? t(a.values[v]) : v || "–"}`;
  el.textContent = `${value}\nE ${fmt(hit.x, 0)} · N ${fmt(hit.y, 0)} · RL ${fmt(hit.z, 1)}`;
  el.style.left = `${Math.min(ev.clientX - b.left + 14, b.width - el.offsetWidth - 6)}px`; el.style.top = `${Math.min(ev.clientY - b.top + 14, b.height - el.offsetHeight - 6)}px`;
}
function minimap() {
  const cv = $id("s3-map"); if (!cv || !studio || !shown) return;
  const g = cv.getContext("2d"), o = studio.o, pv = S.results.plan_view, k = Math.min((cv.width - 16) / o.xr, (cv.height - 16) / o.yr), P = (e, n) => [cv.width / 2 + e * k, cv.height / 2 - n * k];
  g.fillStyle = "#0b1220"; g.fillRect(0, 0, cv.width, cv.height);
  const top = Math.max(...pv.depth, 1);
  pv.depth.forEach((d, i) => { if (!d) return; const [x, y] = P(pv.x0 + (i % pv.nx) * pv.dx - o.x, pv.y0 + (Math.floor(i / pv.nx) + 1) * pv.dy - o.y); g.fillStyle = `rgb(${rgb("viridis", 1 - d / top)})`; g.fillRect(x, y, pv.dx * k + 0.6, pv.dy * k + 0.6); });
  const [ox, oy] = P(-o.xr / 2, o.yr / 2); g.strokeStyle = "#64748b"; g.strokeRect(ox, oy, o.xr * k, o.yr * k);
  if (ui.sec.plan) return;
  const a = (ui.sec.az * Math.PI) / 180, n = [Math.cos(a), -Math.sin(a)], u = [Math.sin(a), Math.cos(a)], len = o.h;
  g.save(); g.beginPath(); g.rect(ox, oy, o.xr * k, o.yr * k); g.clip();
  g.strokeStyle = "rgba(255,255,255,.35)"; g.lineWidth = Math.max(2, ui.sec.width * 2 * k); g.beginPath(); g.moveTo(...P(n[0] * ui.sec.offset - u[0] * len, n[1] * ui.sec.offset - u[1] * len)); g.lineTo(...P(n[0] * ui.sec.offset + u[0] * len, n[1] * ui.sec.offset + u[1] * len)); g.stroke();
  g.strokeStyle = "#fff"; g.lineWidth = 1.5; g.stroke(); g.restore();
  cv.onclick = (e) => { const b = cv.getBoundingClientRect(), x = (((e.clientX - b.left) / b.width) * cv.width - cv.width / 2) / k, y = (cv.height / 2 - ((e.clientY - b.top) / b.height) * cv.height) / k; ui.sec.offset = Math.round(x * n[0] + y * n[1]); sectionState(); panels(); };
}

export function mount(root) {
  const r = S.results; if (!r) return;
  start(root).catch((e) => { const m = $id("s3-msg"); if (m) m.textContent = t(e.message); toast(e.message); });
  const canvas = root.querySelector("#secplan"); if (!canvas) return;
  const pv = r.plan_view, sc = drawPlan(canvas, pv, "depth", 1, { maxWidth: 560 });
  if (ui.line) { const g = canvas.getContext("2d"); g.strokeStyle = "#B3261E"; g.lineWidth = 2; g.beginPath(); g.moveTo(...ui.line[0]); if (ui.line[1]) g.lineTo(...ui.line[1]); g.stroke(); }
  canvas.onclick = async (e) => {
    const b = canvas.getBoundingClientRect(), px = ((e.clientX - b.left) / b.width) * canvas.width, py = ((e.clientY - b.top) / b.height) * canvas.height;
    if (!ui.line || ui.line.length === 2) ui.line = [[px, py]]; else ui.line.push([px, py]);
    if (ui.line.length < 2) return notify();
    const xy = ui.line.map(([x, y]) => [pv.x0 + (x / sc) * pv.dx, pv.y0 + (pv.ny - y / sc) * pv.dy]);
    try { ui.sec2 = await api(`/api/section?${qs({ project: S.project, scenario: S.scenario, x1: xy[0][0], y1: xy[0][1], x2: xy[1][0], y2: xy[1][1], layers: secLayers().join(",") })}`); } catch (err) { toast(err.message); }
    notify();
  };
}
export function unmount() { clearInterval(ui.playing); ui.playing = null; clearTimeout(blockTimer); studio?.detach(); if (S.view !== "3d") ui.fs = false; }

// ── actions ──
/** "pb.2.color" -> [the object that holds it, its last key]. */
const slot = (path) => { const p = path.split("."), k = p.pop(); return [p.reduce((o, x) => o[x], ui), k]; };
const apply = (path) => { if (path.startsWith("blk")) return blockLayer(); if (path.startsWith("sec")) return sectionState(); if (path.startsWith("labels")) return studio?.touch(); surfaces(); };
const later = () => { clearTimeout(blockTimer); blockTimer = setTimeout(blockLayer, 150); };

A.ve = (el) => { S.ve = +el.dataset.v; localStorage.setItem("pitopt-ve", S.ve); notify(); };
A.s3set = (el) => { const [o, k] = slot(el.dataset.k); o[k] = el.value; if (el.dataset.k === "blk.attr") ui.blk.min = ui.blk.max = null; apply(el.dataset.k); panels(); };
A.s3bool = (el) => { const [o, k] = slot(el.dataset.k); o[k] = el.checked; apply(el.dataset.k); panels(); };
A.s3num = (el) => { const [o, k] = slot(el.dataset.k); o[k] = +el.value / +el.dataset.scale; if (el.dataset.k === "blk.opacity") studio?.blockStyle(ui.blk.opacity, isOn("blk")); else surfaces(); };
A.s3col = (el) => { const [o, k] = slot(el.dataset.k); o[k] = el.value; surfaces(); legendOnly(); };
A.s3cut = (el) => { const v = parseFloat(el.value); ui.blk[el.dataset.k] = Number.isFinite(v) ? v : null; later(); };
A.s3on = (el) => { const k = el.dataset.k; ui.on[k] = el.checked; if (k === "blk") blockLayer(); else surfaces(); panels(); };
A.s3open = (el) => { ui.open[el.dataset.k] = !ui.open[el.dataset.k]; panels(); };
A.s3all = () => { const v = !ui.order.filter((k) => !ui.gone[k]).every((k) => ui.open[k]); for (const k of LAYERS) ui.open[k] = v; panels(); };
A.s3move = (el) => { const live = ui.order.filter((k) => !ui.gone[k]), a = live.indexOf(el.dataset.k), b = a + +el.dataset.d; if (b < 0 || b >= live.length) return; const i = ui.order.indexOf(live[a]), j = ui.order.indexOf(live[b]); [ui.order[i], ui.order[j]] = [ui.order[j], ui.order[i]]; surfaces(); panels(); };
A.s3gone = (el) => { ui.gone[el.dataset.k] = true; surfaces(); blockLayer(); panels(); };
A.s3back = (el) => { const k = el.dataset.k; ui.gone[k] = false; ui.on[k] = true; surfaces(); blockLayer(); panels(); };
A.s3dock = (el) => { ui.dock = ui.dock === el.dataset.k ? null : el.dataset.k; sectionState(); panels(); };
A.s3lab = () => { ui.lab = !ui.lab; panels(); };
A.s3view = (el) => studio?.preset(el.dataset.v);
A.s3fs = () => { ui.fs = !ui.fs; panels(); };
A.s3slice = (el) => { ui.slice[el.dataset.k] = +el.value; studio?.setSlice(ui.slice); };
A.s3reset = () => { ui.slice = { x: 100, y: 100, z: 100 }; studio?.setSlice(ui.slice); panels(); };
A.s3az = (el) => { Object.assign(ui.sec, { az: +el.dataset.v, offset: 0, plan: false }); sectionState(); panels(); };
A.s3plan = () => { ui.sec.plan = !ui.sec.plan; sectionState(); panels(); };
A.s3step = (el) => { const d = +el.dataset.d; ui.sec.offset = d ? ui.sec.offset + d * ui.sec.width * 2 : 0; sectionState(); panels(); };
A.s3sec = (el) => { ui.sec[el.dataset.k] = +el.value; $id(`s3-${el.dataset.k}v`).textContent = `${fmt(+el.value, 0)} ${el.dataset.u}`; sectionState(); minimap(); };
const period = (n) => { ui.per.n = n; surfaces(); legendOnly(); const s = $id("s3-per"), l = $id("s3-pern"), m = document.querySelector('[data-layer="per"] .s3d-lmeta'); if (s) s.value = n; if (l) l.textContent = `P${n}`; if (m) m.textContent = META.per(); };
A.s3per = (el) => period(+el.value);
A.s3play = () => {
  if (ui.playing) { clearInterval(ui.playing); ui.playing = null; return panels(); }
  if (!isOn("per")) ui.on.per = true;
  // stepping the period is only visible once the finished pit is out of the way
  ui.on.pit = ui.on.pb = false;
  ui.playing = setInterval(() => period((ui.per.n % nPer()) + 1), 900); surfaces(); panels();
};
A.s3png = () => {
  if (!studio || !shown) return;
  studio.png(`${S.project} / ${S.scenario} · ${$id("s3-hud").textContent}`, `${S.scenario}_3d.png`);
};
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || S.view !== "3d" || document.getElementById("modal") || e.__pitoptModalClosed) return;
  if (ui.lab) ui.lab = false; else if (ui.fs) ui.fs = false; else return;
  panels();
});
