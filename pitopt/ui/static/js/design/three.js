// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// The 3D view of the design, on the same 3D Studio engine as "3D & Penampang": bench faces and berms as they
// arrive, crest and toe lines, the road at its real width, the shell, the sector lines and the topography.
// The vertical exaggeration is applied to the whole scene and always shown, so the exaggerated wall is never
// mistaken for the real one.
import { D, benches, running } from "./core.js";
import { css, dark } from "./plan.js";
import { S, ensureGrids3d } from "../store.js";
import { A } from "../actions.js";
import { esc, fmt } from "../util.js";
import { Studio, loadThree, hasWebGL } from "../studio3d.js";
import { t, tx } from "../i18n.js";

let studio = null, built = null, fs = false;
const $id = (id) => document.getElementById(id);

export const viewer = () => `<div class="s3d dd-3d ${fs ? "fs" : ""}" id="d3d"><div class="s3d-bar">${[["iso", "Iso"], ["top", "Atas"], ["north", "Utara"], ["east", "Timur"], ["fit", "Muat"]].map(([v, l]) => `<button data-act="d3view" data-v="${v}">${l}</button>`).join("")}
  <span class="grow"></span><button data-act="d3png">PNG</button><button data-act="d3fs" id="d3fs" aria-pressed="${fs}" class="${fs ? "on" : ""}">${fs ? "Keluar layar penuh" : "Layar penuh"}</button></div>
  <div class="s3d-stage" id="d3-stage"><div class="s3d-over" id="d3-over"></div><div class="s3d-tip" id="d3-tip" hidden></div><div class="s3d-hud num" id="d3-hud"></div><div class="s3d-legend" id="d3-legend"></div><div class="s3d-msg" id="d3-msg">Memuat…</div></div></div>`;

// ── geometry ──
// Display-only ring simplification: design polygons arrive at centimetre resolution and can hold tens of
// thousands of vertices per bench (millions across a deep pit). Simplify per bench and cache by bench object
// so streaming rebuilds never re-simplify earlier benches and design/export data stays untouched.
const simplified = new WeakMap();
function dp(pts, tol2) {
  const n = pts.length;
  if (n <= 2) return pts;
  const keep = new Uint8Array(n);
  keep[0] = keep[n - 1] = 1;
  const stack = [0, n - 1];
  while (stack.length) {
    const b = stack.pop(), a = stack.pop();
    const ax = pts[a][0], ay = pts[a][1], dx = pts[b][0] - ax, dy = pts[b][1] - ay, l2 = dx * dx + dy * dy;
    let best = -1, at = -1;
    for (let i = a + 1; i < b; i++) {
      const p = pts[i], px = p[0], py = p[1];
      let d2;
      if (l2 === 0) { const ux = px - ax, uy = py - ay; d2 = ux * ux + uy * uy; }
      else {
        const s = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2));
        const ux = px - ax - s * dx, uy = py - ay - s * dy;
        d2 = ux * ux + uy * uy;
      }
      if (d2 > best) { best = d2; at = i; }
    }
    if (best > tol2 && at !== -1) { keep[at] = 1; stack.push(a, at, at, b); }
  }
  const out = [];
  for (let i = 0; i < n; i++) if (keep[i]) out.push(pts[i]);
  return out;
}
function simplifyRing(ring, tol) {
  if (ring.length <= 4 || tol <= 0) return ring;
  const r2 = (tol * 0.5) ** 2, pts = [ring[0]];
  let lx = ring[0][0], ly = ring[0][1];
  for (let i = 1; i < ring.length; i++) {
    const p = ring[i], dx = p[0] - lx, dy = p[1] - ly;
    if (dx * dx + dy * dy >= r2) { pts.push(p); lx = p[0]; ly = p[1]; }
  }
  if (pts.length > 3) {
    const dx = pts[pts.length - 1][0] - pts[0][0], dy = pts[pts.length - 1][1] - pts[0][1];
    if (dx * dx + dy * dy < r2) pts.pop();
  }
  if (pts.length <= 4) return pts.length >= 3 ? pts : ring;
  let far = 1, best = -1;
  const x0 = pts[0][0], y0 = pts[0][1];
  for (let i = 1; i < pts.length; i++) {
    const dx = pts[i][0] - x0, dy = pts[i][1] - y0, d = dx * dx + dy * dy;
    if (d > best) { best = d; far = i; }
  }
  const tol2 = tol * tol, a = dp(pts.slice(0, far + 1), tol2), b = dp([...pts.slice(far), pts[0]], tol2);
  const res = [...a.slice(0, -1), ...b.slice(0, -1)];
  return res.length >= 3 ? res : ring;
}
export function displayBench(b) {
  let v = simplified.get(b);
  if (!v) {
    const tol = Math.min(0.5, Math.max(0.05, Math.abs(b.crest_rl - b.toe_rl) * 0.08));
    const polys = (ps) => ps.map((p) => ({ o: simplifyRing(p.o, tol), h: p.h.map((h) => simplifyRing(h, tol)) }));
    v = { ...b, crest: polys(b.crest), toe: polys(b.toe) };
    simplified.set(b, v);
    simplified.set(v, v);
  }
  return v;
}

const inside = ([x, y], ring) => {
  let c = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [a, b] = ring[i], [p, q] = ring[j]; if ((b > y) !== (q > y) && x < ((p - a) * (y - b)) / (q - b) + a) c = !c; }
  return c;
};
// by majority: rings of neighbouring benches share vertices where the berm closes
const within = (ring, outer) => { const some = ring.filter((_, i) => i % Math.ceil(ring.length / 24) === 0); return some.filter((p) => inside(p, outer)).length * 2 > some.length; };
const lines = (polys, z, out) => { for (const p of polys) for (const r of [p.o, ...p.h]) r.forEach((a, i) => { const b = r[(i + 1) % r.length]; out.push(a[0], a[1], z, b[0], b[1], z); }); };
/** The area between one ring and the rings inside it, each at its own level: a bench face when they differ, a berm when they do not. */
function fill(T, out, ring, z, holes, zh) {
  const V = (r) => r.map(([x, y]) => new T.Vector2(x - ring[0][0], y - ring[0][1])), at = out.pos.length / 3;
  for (const [r, l] of [[ring, z], ...holes.map((h) => [h, zh])]) for (const [x, y] of r) out.pos.push(x, y, l);
  for (const f of T.ShapeUtils.triangulateShape(V(ring), holes.map(V))) out.tri.push(...f.map((i) => i + at));
}
/** Bench faces (crest down to toe) and floors (toe in to the next crest), islands included. */
export function solid(T, list) {
  const out = { pos: [], tri: [] }, items = list.map(displayBench);
  items.forEach((b, n) => {
    const next = items[n + 1]?.crest || [], islands = (polys) => polys.flatMap((p) => p.h), pick = (rings, ring) => rings.filter((r) => within(r, ring));
    const crestIn = islands(b.crest), toeOut = b.toe.map((p) => p.o), toeIn = islands(b.toe), nextOut = next.map((p) => p.o), nextIn = islands(next);
    for (const p of b.crest) { const h = pick(toeOut, p.o); if (h.length) fill(T, out, p.o, b.crest_rl, h, b.toe_rl); }
    for (const r of toeIn) fill(T, out, r, b.toe_rl, pick(crestIn, r), b.crest_rl);
    for (const p of b.toe) fill(T, out, p.o, b.toe_rl, [...pick(nextOut, p.o), ...p.h.filter((h) => !nextOut.some((o) => within(h, o)))], b.toe_rl);
    for (const r of nextIn) fill(T, out, r, b.toe_rl, pick(toeIn, r), b.toe_rl);
  });
  return out;
}
/** The road surface: a strip between its two edges, at the centreline's level. */
function road(r) {
  const out = { pos: [], tri: [] }, { left, right } = r.edges || {};
  if (!left || left.length !== r.x.length) return null;
  r.x.forEach((_, i) => { out.pos.push(left[i][0], left[i][1], r.z[i], right[i][0], right[i][1], r.z[i]); if (i) { const a = 2 * i - 2; out.tri.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); } });
  return out;
}
/** Topography nodes the design has mined, at the floor of the deepest bench over them. */
const mined = (g, list) => g.x.map((x, i) => g.y.map((y, j) => {
  let z = g.topo[i][j];
  for (const b of list) if (b.crest.some((p) => inside([x, y], p.o) && !p.h.some((h) => inside([x, y], h)))) z = Math.min(z ?? Infinity, b.toe_rl); else break;
  return z;
}));

function frameOf(list) {
  const f = { x0: Infinity, x1: -Infinity, y0: Infinity, y1: -Infinity, lo: Infinity, hi: -Infinity };
  for (const b of list) {
    f.lo = Math.min(f.lo, b.toe_rl); f.hi = Math.max(f.hi, b.crest_rl);
    for (const p of b.crest) for (const [x, y] of p.o) { f.x0 = Math.min(f.x0, x); f.x1 = Math.max(f.x1, x); f.y0 = Math.min(f.y0, y); f.y1 = Math.max(f.y1, y); }
  }
  return f;
}

export async function draw(el) {
  const stage = el.querySelector("#d3-stage"), say = (m) => { const e = $id("d3-msg"); if (e) { e.hidden = !m; e.textContent = m || ""; } };
  if (!hasWebGL()) return say(t("WebGL tidak tersedia di peramban ini. Layar Penampang tetap dapat dipakai."));
  const T = await loadThree(), L = D.layers, key = D.key;
  const g = L.topo ? await ensureGrids3d().catch(() => null) : null;
  if (!stage.isConnected || D.key !== key) return;
  const list = [...benches()].sort((a, b) => b.crest_rl - a.crest_rl), R = running() ? null : D.result;
  if (!studio) { studio = new Studio(T, overlay); studio.onHover = tip; }
  studio.setVE(D.ve); studio.setTheme(dark());
  studio.canvas.setAttribute("aria-label", t("Scene 3D. Panah memutar, Shift dan panah menggeser, tombol plus dan minus memperbesar."));
  if (!list.length) { built = null; studio.detach(); studio.canvas.remove(); return say(t("Memuat…")); }
  // the page re-renders on every progress tick; the geometry is rebuilt only when what it shows has changed
  const stamp = [key, R ? R.generated : `live${list.length}`, JSON.stringify(L), dark(), !!g].join("|");
  if (built !== stamp) {
    if (built?.split("|")[0] !== key) studio.preset("iso");
    const shown = list.map(displayBench), f = frameOf(shown);
    studio.setGrid(g || { x: [f.x0, f.x1], y: [f.y0, f.y1], topo: [[null, null], [null, null]], layers: {} }, f);
    studio.setVE(D.ve);
    if (g) studio.setSurfaces([{ key: "topo", topo: true, z: g.topo, cut: mined(g, shown), colorBy: "solid", color: "#7d8b5c", opacity: 1, label: t("Topografi") }]);
    studio.setShapes(shapes(T, shown, R, L)); built = stamp;
  }
  studio.attach(stage); say("");
  $id("d3-legend").innerHTML = tx(legend(R, L));
}
const colours = () => ({ face: dark() ? "#B08D57" : "#C9A97A", crest: css("--pit"), toe: dark() ? "#6E5430" : "#8A6A3B", ramp: css("--accent"), shell: css("--text"), sector: css("--accent") });
function shapes(T, list, R, L) {
  const c = colours(), out = [], crest = [], toe = [];
  if (L.face) out.push({ ...solid(T, list), color: c.face, label: t("Permukaan bench") });
  if (L.bench) { for (const b of list) { lines(b.crest, b.crest_rl, crest); lines(b.toe, b.toe_rl, toe); } out.push({ pos: crest, color: c.crest }, { pos: toe, color: c.toe }); }
  if (L.shell && R) { const pos = []; for (const l of R.shell) lines(l.polys, l.rl, pos); out.push({ pos, color: c.shell, opacity: 0.55, dashed: true }); }
  if (L.ramp && R?.ramp) {
    const strip = road(R.ramp), pos = [], { x, y, z } = R.ramp;
    for (let i = 1; i < x.length; i++) pos.push(x[i - 1], y[i - 1], z[i - 1], x[i], y[i], z[i]);
    if (strip) out.push({ ...strip, color: c.ramp, lift: true, label: "Ramp" });
    out.push({ pos, color: strip ? c.shell : c.ramp });
  }
  if (L.sector && R?.sector_lines?.length > 1) { const top = list[0].crest_rl, pos = []; for (const l of R.sector_lines) pos.push(R.centre[0], R.centre[1], top, l.to[0], l.to[1], top); out.push({ pos, color: c.sector, dashed: true }); }
  return out;
}
function legend(R, L) {
  const c = colours(), rows = [L.topo && ["Topografi", "#7d8b5c"], L.face && ["Permukaan bench", c.face], L.bench && ["Crest", c.crest], L.bench && ["Toe", c.toe], L.shell && R && ["Shell PitOpt", c.shell], L.ramp && R?.ramp && ["Ramp", c.ramp], L.sector && R?.sector_lines?.length > 1 && ["Sektor", c.sector]].filter(Boolean);
  return rows.length ? `<div class="s3d-leg">${rows.map(([l, k]) => `<div class="s3d-chip"><i style="background:${k}"></i>${l}</div>`).join("")}</div>` : "";
}
function overlay(st) {
  const box = $id("d3-over"), hud = $id("d3-hud"); if (!box) return;
  box.innerHTML = st.axes().map(([p, text]) => (p ? `<span class="s3d-ax" style="left:${p[0].toFixed(1)}px;top:${p[1].toFixed(1)}px">${esc(text)}</span>` : "")).join("");
  hud.textContent = `VE ${fmt(D.ve, 0)}× · Bench: ${fmt(benches().length, 0)}`;
}
function tip(hit, ev) {
  const el = $id("d3-tip"); if (!el) return;
  el.hidden = !hit; if (!hit) return;
  const b = $id("d3-stage").getBoundingClientRect();
  el.textContent = `${hit.label}\nE ${fmt(hit.x, 0)} · N ${fmt(hit.y, 0)} · RL ${fmt(hit.z, 1)}`;
  el.style.left = `${Math.min(ev.clientX - b.left + 14, b.width - el.offsetWidth - 6)}px`; el.style.top = `${Math.min(ev.clientY - b.top + 14, b.height - el.offsetHeight - 6)}px`;
}
export function detach() { studio?.detach(); if (S.view !== "d-generate") fs = false; }

const full = (on) => { fs = on; const el = $id("d3d"), b = $id("d3fs"); if (!el) return; el.classList.toggle("fs", on); b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); b.textContent = t(on ? "Keluar layar penuh" : "Layar penuh"); };
A.d3view = (el) => built && studio.preset(el.dataset.v);
A.d3fs = () => full(!fs);
A.d3png = () => built && studio.png(`${S.project} / ${S.scenario} · ${$id("d3-hud").textContent}`, `${S.scenario}_design_3d.png`);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && fs && !$id("modal") && !e.__pitoptModalClosed) full(false); });
