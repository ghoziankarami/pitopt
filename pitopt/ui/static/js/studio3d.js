// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// 3D Studio engine: the Three.js scene behind "3D & Penampang" and the detailed design viewer, on the same model as the GeoSuite 3D Studio
// (orebit-ops src/ui/shell/viewer3d.js). It draws what it is given and never changes a result.
//
// Frame: Three.js X = East, Y = RL, Z = -North, centred on the grid in Float64 before the Float32 cast (so UTM
// coordinates do not jitter) and divided by the horizontal extent. Vertical exaggeration is the group's Y scale
// and nothing else, so the VE shown on screen is the VE drawn.
import { t } from "./i18n.js";
import { fmt, niceMax } from "./util.js";

const PALETTES = {
  viridis: [[68, 1, 84], [58, 82, 139], [33, 145, 140], [94, 201, 98], [253, 231, 37]],
  warm: [[255, 255, 177], [254, 204, 92], [253, 141, 60], [240, 59, 32], [189, 0, 38]],
  cividis: [[0, 34, 78], [47, 74, 132], [113, 111, 118], [186, 149, 135], [254, 232, 87]],
};
export const rgb = (name, v) => {
  const p = PALETTES[name] || PALETTES.viridis, x = Math.min(1, Math.max(0, v)) * (p.length - 1), i = Math.min(p.length - 2, Math.floor(x));
  return p[i].map((c, k) => Math.round(c + (p[i + 1][k] - c) * (x - i)));
};
export const ramp = (name) => `linear-gradient(0deg,${[0, 0.25, 0.5, 0.75, 1].map((v) => `rgb(${rgb(name, v)})`).join(",")})`;

/** Value -> 0..1, plus the five class breaks the legend prints. */
export function makeScale(values, mode) {
  const v = values.filter(Number.isFinite).sort((a, b) => a - b), n = v.length;
  if (!n) return { breaks: [], map: () => 0 };
  const lo = v[0], hi = v[n - 1];
  const breaks = [0, 1, 2, 3, 4].map((i) => (mode === "quantile" ? v[Math.round(((n - 1) * i) / 4)] : lo + ((hi - lo) * i) / 4));
  if (mode !== "quantile") return { breaks, map: (x) => (hi > lo ? (x - lo) / (hi - lo) : 0.5) };
  return { breaks, map: (x) => {
    if (x <= breaks[0]) return 0;
    for (let k = 1; k < 5; k++) if (x <= breaks[k]) return (k - 1 + (breaks[k] > breaks[k - 1] ? (x - breaks[k - 1]) / (breaks[k] - breaks[k - 1]) : 0)) / 4;
    return 1;
  } };
}

let three = null;
export function loadThree() {
  if (window.THREE) return Promise.resolve(window.THREE);
  return (three ||= new Promise((ok, no) => {
    const s = document.createElement("script"); s.src = "/static/vendor/three.min.js";
    s.onload = () => ok(window.THREE); s.onerror = () => { three = null; no(new Error(t("Three.js gagal dimuat"))); };
    document.head.appendChild(s);
  }));
}
// probed before Three.js tries, which would log a console error where there is no WebGL
let webgl = null;
export function hasWebGL() {
  if (webgl === null) {
    const g = document.createElement("canvas").getContext("webgl2") || document.createElement("canvas").getContext("webgl");
    webgl = !!g; g?.getExtension("WEBGL_lose_context")?.loseContext();
  }
  return webgl;
}

const PRESETS = { iso: [Math.PI / 4, 0.95], top: [0, 0.001], north: [0, Math.PI / 2], east: [-Math.PI / 2, Math.PI / 2] };
const EPS = 0.05;                                   // m: closer than this to the topography is unmined ground

export class Studio {
  constructor(T, onChange) {
    this.T = T; this.onChange = onChange;
    this.renderer = new T.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.localClippingEnabled = true;
    this.canvas = this.renderer.domElement;
    this.canvas.className = "s3d-canvas"; this.canvas.tabIndex = 0;
    this.scene = new T.Scene();
    this.persp = new T.PerspectiveCamera(42, 1, 0.01, 100);
    this.ortho = new T.OrthographicCamera(-1, 1, 1, -1, 0.01, 100);
    this.lights = new T.Group(); this.flatLight = new T.AmbientLight(0xffffff, 1); this.scene.add(this.lights, this.flatLight);
    this.lights.add(new T.HemisphereLight(0xffffff, 0x475569, 0.6));
    for (const [x, y, z, i] of [[0.6, 1, 0.4, 0.5], [-0.7, 0.5, -0.6, 0.2]]) { const l = new T.DirectionalLight(0xffffff, i); l.position.set(x, y, z); this.lights.add(l); }
    this.surfaces = new Map(); this.blocks = null; this.planes = []; this.section = null;
    this.cam = { theta: PRESETS.iso[0], phi: PRESETS.iso[1], r: 1.75, target: new T.Vector3() };
    this.sec = { zoom: 1, x: 0, y: 0 };
    this.ro = new ResizeObserver(() => this.resize());
    this.controls();
  }

  attach(stage) { stage.prepend(this.canvas); this.ro.disconnect(); this.ro.observe(stage); this.stage = stage; this.resize(); }
  detach() { this.ro.disconnect(); cancelAnimationFrame(this.raf); this.raf = 0; }

  // ── data ──
  /** frame {x0,x1,y0,y1,lo,hi}: what to centre and size the scene on, when that is not the whole grid. */
  setGrid(g, frame) {
    const T = this.T;
    if (this.group) { this.scene.remove(this.group); this.group.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); }
    this.surfaces.clear(); this.shapes = []; this.blocks = this.blockSrc = null; this.grid = g;
    const nx = g.x.length, ny = g.y.length, topo = g.topo.flat().filter((v) => v !== null);
    let lo = Infinity, hi = -Infinity;
    for (const z of [topo, ...Object.values(g.layers).map((l) => l.flat())]) for (const v of z) if (v !== null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    const f = frame || { x0: g.x[0], x1: g.x[nx - 1], y0: g.y[0], y1: g.y[ny - 1], lo, hi }, xr = f.x1 - f.x0, yr = f.y1 - f.y0; ({ lo, hi } = f);
    this.o = { x: (f.x0 + f.x1) / 2, y: (f.y0 + f.y1) / 2, z: (lo + hi) / 2, h: Math.max(xr, yr, 1e-6), xr, yr, lo, hi, zr: hi - lo };
    this.group = new T.Group(); this.scene.add(this.group);
    const floor = (lo - this.o.z) / this.o.h - 0.01;
    this.frame = new T.GridHelper(1.3, 13, 0x64748b, 0x64748b); this.frame.position.y = floor;
    Object.assign(this.frame.material, { transparent: true, opacity: 0.28 }); this.group.add(this.frame);
  }
  pt(x, y, z) { const o = this.o; return [(x - o.x) / o.h, (z - o.z) / o.h, -(y - o.y) / o.h]; }
  world(v) { const o = this.o; return { x: v.x * o.h + o.x, y: -v.z * o.h + o.y, z: (v.y / this.ve) * o.h + o.z }; }

  mesh(z) {
    const T = this.T, g = this.grid, nx = g.x.length, ny = g.y.length, pos = new Float32Array(nx * ny * 3);
    for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) pos.set(this.pt(g.x[i], g.y[j], z[i][j] ?? this.o.z), (i * ny + j) * 3);
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.BufferAttribute(pos, 3));
    geo.setAttribute("color", new T.BufferAttribute(new Float32Array(nx * ny * 3).fill(1), 3));
    // the shader derives flat normals from the faces, so benches read as benches at any exaggeration
    const mesh = new T.Mesh(geo, new T.MeshLambertMaterial({ side: T.DoubleSide, flatShading: true, vertexColors: true, polygonOffset: true }));
    const wire = new T.LineSegments(new T.BufferGeometry(), new T.LineBasicMaterial({ transparent: true, opacity: 0.35 }));
    wire.geometry.setAttribute("position", geo.getAttribute("position"));
    this.group.add(mesh, wire);
    return { mesh, wire, z, cells: "" };
  }

  /** Cells to draw: a mined surface only where it is below the topography, the topography only where nothing drawn has mined it. */
  index(s, isTopo, cutters, whole) {
    const g = this.grid, nx = g.x.length, ny = g.y.length, tri = [], lin = [];
    const mined = (z, i, j) => { const a = z[i][j], b = g.topo[i][j]; return a !== null && b !== null && b - a > EPS; };
    const cell = (z, i, j) => mined(z, i, j) || mined(z, i + 1, j) || mined(z, i, j + 1) || mined(z, i + 1, j + 1);
    const all = (z, i, j) => mined(z, i, j) && mined(z, i + 1, j) && mined(z, i, j + 1) && mined(z, i + 1, j + 1);      // beside vector geometry: overlap, never a gap
    for (let i = 0; i < nx - 1; i++) for (let j = 0; j < ny - 1; j++) {
      if (s.z[i][j] === null || s.z[i + 1][j] === null || s.z[i][j + 1] === null || s.z[i + 1][j + 1] === null) continue;
      if (isTopo ? cutters.some((z) => (whole ? all(z, i, j) : cell(z, i, j))) : !cell(s.z, i, j)) continue;
      const a = i * ny + j, b = a + ny;
      tri.push(a, b, a + 1, b, b + 1, a + 1); lin.push(a, b, a, a + 1);
    }
    s.mesh.geometry.setIndex(tri); s.wire.geometry.setIndex(lin);
  }

  colour(s, d) {
    const g = this.grid, ny = g.y.length, attr = s.mesh.geometry.getAttribute("color"), key = `${d.colorBy}/${d.palette}/${d.color}`;
    if (s.colourKey === key) return;
    s.colourKey = key;
    s.mesh.material.color.set(d.colorBy === "solid" ? d.color : "#ffffff");
    const range = this.range(d.colorBy, s.z), c = new this.T.Color();
    for (let k = 0; k < attr.count; k++) {
      const i = Math.floor(k / ny), j = k % ny, z = s.z[i][j], v = d.colorBy === "depth" ? g.topo[i][j] - z : z;
      if (d.colorBy === "solid" || z === null) c.setRGB(1, 1, 1);
      else c.setStyle(`rgb(${rgb(d.palette, (v - range[0]) / (range[1] - range[0] || 1))})`);
      attr.setXYZ(k, c.r, c.g, c.b);
    }
    attr.needsUpdate = true;
  }
  range(by, z) {
    let lo = Infinity, hi = -Infinity;
    z.forEach((col, i) => col.forEach((v, j) => { const top = this.grid.topo[i][j]; if (v === null || top === null) return; const x = by === "depth" ? top - v : v; if (x < lo) lo = x; if (x > hi) hi = x; }));
    return by === "depth" ? [0, Math.max(hi, 0)] : [lo, hi];
  }

  /** list: [{key, z, topo, color, colorBy, palette, opacity, wire}] bottom of the layer tree first. */
  setSurfaces(list) {
    const cutters = list.filter((d) => !d.topo).map((d) => d.z), cutKey = list.map((d) => d.key).join();
    for (const s of this.surfaces.values()) s.mesh.visible = s.wire.visible = false;
    list.forEach((d, n) => {
      let s = this.surfaces.get(d.key);
      if (!s) this.surfaces.set(d.key, (s = this.mesh(d.z)));
      if (!s.cells || (d.topo && s.cells !== cutKey)) { this.index(s, d.topo, d.cut ? [d.cut] : cutters, !!d.cut); s.cells = cutKey || "-"; }
      this.colour(s, d);
      const m = s.mesh.material, clear = d.opacity < 1;
      if (m.transparent !== clear) { m.transparent = clear; m.needsUpdate = true; }
      m.opacity = d.opacity; m.depthWrite = !clear;
      m.polygonOffsetFactor = 1 + list.length - n; m.polygonOffsetUnits = 1;       // coincident stages: the upper layer wins
      s.mesh.renderOrder = s.wire.renderOrder = n;
      s.mesh.visible = true; s.wire.visible = !!d.wire; s.wire.material.color.set(d.color); s.label = d.label; s.topo = d.topo;
      s.mesh.userData = { label: d.label, kind: "surface" };
    });
    this.clip(); this.touch();
  }

  /** Vector geometry in real coordinates. list: [{pos: [x,y,z,...], tri, color, opacity, dashed, label}]; without `tri`, pos is line segment pairs. */
  setShapes(list) {
    const T = this.T;
    for (const m of this.shapes) { this.group.remove(m); m.geometry.dispose(); m.material.dispose(); }
    this.shapes = list.filter((d) => d.pos.length).map((d) => {
      const pos = new Float32Array(d.pos.length), geo = new T.BufferGeometry(), clear = (d.opacity ?? 1) < 1, look = { color: d.color, transparent: clear, opacity: d.opacity ?? 1 };
      for (let i = 0; i < pos.length; i += 3) pos.set(this.pt(d.pos[i], d.pos[i + 1], d.pos[i + 2]), i);
      geo.setAttribute("position", new T.BufferAttribute(pos, 3));
      if (d.tri) geo.setIndex(d.tri);
      const m = d.tri ? new T.Mesh(geo, new T.MeshLambertMaterial({ ...look, side: T.DoubleSide, flatShading: true, depthWrite: !clear, polygonOffset: true, polygonOffsetFactor: d.lift ? -2 : 1, polygonOffsetUnits: 1 }))
        : new T.LineSegments(geo, d.dashed ? new T.LineDashedMaterial({ ...look, dashSize: 0.012, gapSize: 0.008 }) : new T.LineBasicMaterial(look));
      if (d.dashed) m.computeLineDistances();
      m.userData = { label: d.label, kind: "shape" }; this.group.add(m); return m;
    });
    this.clip(); this.touch();
  }

  /** Blocks passing `keep`. m: /api/blockmeta, d: /api/blocks3d. */
  setBlocks(m, d, keep, colourOf, opacity) {
    this.blockSrc = { m, d, colourOf, opacity, visible: true, kept: d.cell.map((_, k) => k).filter(keep) };
    this.shownBlocks = this.blockSrc.kept.length; this.stale = true; this.touch();
  }
  /** Exterior faces only. A section or slice keeps whole blocks by their centre, so a cut shows the blocks inside, not a hollow shell. */
  buildBlocks() {
    const T = this.T; this.stale = false;
    if (this.blocks) { this.group.remove(this.blocks); this.blocks.geometry.dispose(); this.blocks.material.dispose(); this.blocks = null; }
    if (!this.blockSrc) return;
    const { m, d, kept, colourOf } = this.blockSrc, { nx, ny, nz } = m, at = new Int32Array(nx * ny * nz).fill(-1), shown = [], v = new T.Vector3();
    for (const k of kept) {
      const i = d.cell[k], p = this.pt(m.x0 + (i % nx) * m.dx, m.y0 + (Math.floor(i / nx) % ny) * m.dy, m.ztop - Math.floor(i / (nx * ny)) * m.dz);
      if (this.planes.every((q) => q.distanceToPoint(v.set(p[0], p[1] * this.ve, p[2])) >= -1e-9)) { at[i] = k; shown.push(k); }
    }
    const has = (x, y, z) => x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz && at[x + nx * (y + ny * z)] >= 0;
    const DIR = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], QUAD = [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]];
    const pos = [], col = [], owner = [], half = [m.dx / 2, m.dy / 2, m.dz / 2], c = new T.Color();
    for (const k of shown) {
      const i = d.cell[k], ix = i % nx, iy = Math.floor(i / nx) % ny, iz = Math.floor(i / (nx * ny));       // iz 0 = top bench
      const centre = [m.x0 + ix * m.dx, m.y0 + iy * m.dy, m.ztop - iz * m.dz];
      c.setStyle(colourOf(d.values[k]));
      for (const n of DIR) {
        if (has(ix + n[0], iy + n[1], iz - n[2])) continue;
        const ax = n.findIndex(Boolean), u = (ax + 1) % 3, w = (ax + 2) % 3;
        for (const q of QUAD) {
          const p = [...centre]; p[ax] += n[ax] * half[ax]; p[u] += q[0] * half[u]; p[w] += q[1] * half[w];
          pos.push(...this.pt(...p)); col.push(c.r, c.g, c.b);
        }
        owner.push(k);
      }
    }
    if (pos.length) {
      const geo = new T.BufferGeometry();
      geo.setAttribute("position", new T.Float32BufferAttribute(pos, 3)); geo.setAttribute("color", new T.Float32BufferAttribute(col, 3));
      this.blocks = new T.Mesh(geo, new T.MeshLambertMaterial({ vertexColors: true, flatShading: true, side: T.DoubleSide }));
      this.blocks.userData = { kind: "block", owner };
      this.group.add(this.blocks);
      this.paintBlocks();
    }
  }
  blockStyle(opacity, visible) {
    if (!this.blockSrc) return;
    Object.assign(this.blockSrc, { opacity, visible }); this.paintBlocks(); this.touch();
  }
  paintBlocks() {
    if (!this.blocks) return;
    const m = this.blocks.material, { opacity, visible } = this.blockSrc;
    m.opacity = opacity; m.transparent = opacity < 1; m.depthWrite = opacity >= 1; m.needsUpdate = true; this.blocks.visible = visible;
  }

  // ── view state ──
  setVE(v) { this.ve = v; if (this.group) this.group.scale.y = v; this.clip(); this.touch(); }
  setTheme(dark) { this.scene.background = new this.T.Color(dark ? "#0b1220" : "#f8fafc"); this.touch(); }
  setSlice(s) { this.slice = s; this.clip(); this.touch(); }
  setSection(s) {
    if (s && (!this.section || s.az !== this.section.az || s.plan !== this.section.plan)) this.sec = { zoom: 1, x: 0, y: 0 };
    this.section = s; this.clip(); this.resize();
  }
  get flat() { return !!(this.section && (this.section.ortho || this.section.plan)); }
  clip() {
    if (!this.group) return;
    const T = this.T, o = this.o, V = (x, y, z) => new T.Vector3(x, y, z), s = this.section, pl = [];
    if (s && !s.plan) {
      const a = (s.az * Math.PI) / 180, n = V(Math.cos(a), 0, Math.sin(a)), d = s.offset / o.h, w = s.width / o.h;      // normal: 90 degrees right of the strike
      pl.push(new T.Plane(n, w - d), new T.Plane(n.clone().negate(), w + d));
    }
    const c = this.slice || { x: 100, y: 100, z: 100 };
    if (c.x < 100) pl.push(new T.Plane(V(-1, 0, 0), ((c.x / 100 - 0.5) * o.xr) / o.h));
    if (c.y < 100) pl.push(new T.Plane(V(0, 0, 1), ((c.y / 100 - 0.5) * o.yr) / o.h));
    if (c.z < 100) pl.push(new T.Plane(V(0, -1, 0), (((c.z / 100 - 0.5) * o.zr) / o.h) * (this.ve || 1)));
    this.planes = pl; this.stale = true;
    this.group.traverse((x) => { if (x.material && x !== this.frame && x !== this.blocks) { if (x.material.clippingPlanes?.length !== pl.length) x.material.needsUpdate = true; x.material.clippingPlanes = pl; } });
    this.frame.visible = !this.flat;
  }
  preset(name) {
    if (this.flat) { this.sec = { zoom: 1, x: 0, y: 0 }; return this.touch(); }
    if (PRESETS[name]) [this.cam.theta, this.cam.phi] = PRESETS[name];
    this.cam.target.set(0, 0, 0); this.cam.r = 1.75; this.touch();
  }
  resize() {
    if (!this.stage) return;
    const w = this.stage.clientWidth, h = this.stage.clientHeight; if (!w || !h) return;
    this.w = w; this.h = h; this.renderer.setSize(w, h, false); this.touch();
  }
  touch() { if (!this.raf && this.stage?.isConnected && this.group) this.raf = requestAnimationFrame(() => { this.raf = 0; this.draw(); }); }

  camera() {
    const a = this.w / this.h;
    if (this.flat) {
      const s = this.section, az = (s.az * Math.PI) / 180, o = this.o, c = this.ortho;
      const need = s.plan ? Math.max(o.yr, o.xr / a) / o.h / 2 : Math.max(0.55 / a, ((o.zr / o.h) * this.ve) / 2);
      const hh = (need * 1.18) / this.sec.zoom;
      Object.assign(c, { left: -hh * a, right: hh * a, top: hh, bottom: -hh }); c.updateProjectionMatrix();
      if (s.plan) { c.up.set(0, 0, -1); c.position.set(this.sec.x, 10, -this.sec.y); c.lookAt(this.sec.x, 0, -this.sec.y); }
      else {
        const n = [Math.cos(az), Math.sin(az)], u = [Math.sin(az), -Math.cos(az)], d = s.offset / o.h;                // u: along strike, to the right of the screen
        const px = n[0] * d + u[0] * this.sec.x, pz = n[1] * d + u[1] * this.sec.x;
        c.up.set(0, 1, 0); c.position.set(px + n[0] * 10, this.sec.y, pz + n[1] * 10); c.lookAt(px, this.sec.y, pz);
      }
      c.updateMatrixWorld(); return c;
    }
    const k = this.cam, c = this.persp, r = k.r * Math.max(1, 1.25 / a);
    c.aspect = a; c.updateProjectionMatrix(); c.up.set(0, k.phi < 0.01 ? 0 : 1, k.phi < 0.01 ? -1 : 0);
    c.position.set(k.target.x + r * Math.sin(k.phi) * Math.sin(k.theta), k.target.y + r * Math.cos(k.phi), k.target.z + r * Math.sin(k.phi) * Math.cos(k.theta));
    c.lookAt(k.target); c.updateMatrixWorld(); return c;
  }
  draw() {
    if (this.stale) this.buildBlocks();
    this.flatLight.visible = this.flat; this.lights.visible = !this.flat;      // no shading in 2D: colours read straight off the legend
    this.active = this.camera(); this.renderer.render(this.scene, this.active); this.onChange(this);
  }

  /** Round values covering lo..hi, about n of them. */
  static ticks(lo, hi, n) { const s = niceMax(Math.abs(hi - lo) / n), a = []; for (let v = Math.ceil(Math.min(lo, hi) / s) * s; v <= Math.max(lo, hi); v += s) a.push(v); return a; }
  /** E, N and RL along the edges of the 3D frame: [[screen position or null, text]]. */
  axes() {
    const o = this.o, x0 = o.x - o.xr / 2, y0 = o.y - o.yr / 2, x1 = x0 + o.xr, pad = o.h * 0.05;
    return [...Studio.ticks(x0, x1, 4).map((v) => [this.project(v, y0 - pad, o.lo), `E ${fmt(v, 0)}`]),
      ...Studio.ticks(y0, y0 + o.yr, 4).map((v) => [this.project(x1 + pad, v, o.lo), `N ${fmt(v, 0)}`]),
      ...Studio.ticks(o.lo, o.hi, 4).map((v) => [this.project(x0 - pad, y0 - pad, v), `RL ${fmt(v, 0)}`])];
  }
  /** Save the picture with its caption: an image that leaves the app keeps its VE. */
  png(caption, name) {
    this.draw();
    const src = this.canvas, c = document.createElement("canvas"), g = c.getContext("2d"), px = Math.round(src.width / this.w), h = 30 * px;
    c.width = src.width; c.height = src.height + h; g.drawImage(src, 0, 0);
    g.fillStyle = "#0b1220"; g.fillRect(0, src.height, c.width, h); g.fillStyle = "#e2e8f0"; g.font = `${13 * px}px sans-serif`; g.textBaseline = "middle";
    g.fillText(caption, 12 * px, src.height + h / 2);
    const a = document.createElement("a"); a.href = c.toDataURL("image/png"); a.download = name; a.click();
  }

  /** Screen position (px) of a real coordinate, or null when it is outside the picture. */
  project(x, y, z) {
    const p = this.pt(x, y, z), v = new this.T.Vector3(p[0], p[1] * this.ve, p[2]).project(this.active);
    return Math.abs(v.x) > 1 || Math.abs(v.y) > 1 || v.z > 1 ? null : [((v.x + 1) / 2) * this.w, ((1 - v.y) / 2) * this.h];
  }
  /** Real coordinate at a screen pixel of the 2D section or plan. */
  unproject(px, py) { return this.world(new this.T.Vector3((px / this.w) * 2 - 1, 1 - (py / this.h) * 2, 0).unproject(this.active)); }

  pick(ev) {
    if (!this.group || !this.active) return null;
    const b = this.canvas.getBoundingClientRect(), ray = new this.T.Raycaster();
    ray.setFromCamera({ x: ((ev.clientX - b.left) / b.width) * 2 - 1, y: 1 - ((ev.clientY - b.top) / b.height) * 2 }, this.active);
    const list = [...this.surfaces.values()].map((s) => s.mesh).concat(this.shapes.filter((m) => m.isMesh), this.blocks || []).filter((m) => m.visible);
    const hit = ray.intersectObjects(list, false).find((h) => h.object === this.blocks || this.planes.every((p) => p.distanceToPoint(h.point) >= -1e-9));
    return hit ? { ...this.world(hit.point), ...hit.object.userData, block: hit.object.userData.owner?.[Math.floor(hit.faceIndex / 2)] } : null;
  }

  // ── orbit / pan / zoom: mouse, touch and keyboard ──
  orbit(dx, dy) { this.cam.theta -= dx; this.cam.phi = Math.min(Math.PI - 0.05, Math.max(0.02, this.cam.phi - dy)); this.touch(); }
  pan(dx, dy) {                                      // px
    if (this.flat) { const k = (this.ortho.top - this.ortho.bottom) / this.h; this.sec.x -= dx * k; this.sec.y += dy * k; return this.touch(); }
    const k = (2 * this.cam.r * Math.tan((21 * Math.PI) / 180)) / this.h, m = this.persp.matrixWorld, V = () => new this.T.Vector3();
    this.cam.target.addScaledVector(V().setFromMatrixColumn(m, 0), -dx * k).addScaledVector(V().setFromMatrixColumn(m, 1), dy * k); this.touch();
  }
  zoom(f) { if (this.flat) this.sec.zoom = Math.min(40, Math.max(0.3, this.sec.zoom / f)); else this.cam.r = Math.min(8, Math.max(0.12, this.cam.r * f)); this.touch(); }
  controls() {
    const c = this.canvas, pts = new Map(); let gap = 0, mid = null;
    const two = () => { const [a, b] = [...pts.values()]; return { gap: Math.hypot(a[0] - b[0], a[1] - b[1]), mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] }; };
    c.addEventListener("pointerdown", (e) => { c.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); if (pts.size === 2) ({ gap, mid } = two()); this.onHover?.(null); });
    c.addEventListener("pointermove", (e) => {
      const p = pts.get(e.pointerId);
      if (!p) { this.hover = e; if (!this.hoverRaf) this.hoverRaf = requestAnimationFrame(() => { this.hoverRaf = 0; if (this.hover) this.onHover?.(this.pick(this.hover), this.hover); }); return; }
      const dx = e.clientX - p[0], dy = e.clientY - p[1]; pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 2) { const n = two(); this.zoom(gap / (n.gap || 1)); this.pan(n.mid[0] - mid[0], n.mid[1] - mid[1]); ({ gap, mid } = n); }
      else if (this.flat || e.shiftKey || e.buttons & 6) this.pan(dx, dy);
      else this.orbit(dx * 0.006, dy * 0.006);
    });
    const up = (e) => pts.delete(e.pointerId);
    c.addEventListener("pointerup", up); c.addEventListener("pointercancel", up);
    c.addEventListener("pointerleave", () => { this.hover = null; this.onHover?.(null); });
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener("wheel", (e) => { e.preventDefault(); this.zoom(Math.exp(Math.max(-60, Math.min(60, e.deltaY)) * 0.003)); }, { passive: false });
    c.addEventListener("keydown", (e) => {
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (d) { if (this.flat || e.shiftKey) this.pan(-d[0] * 30, -d[1] * 30); else this.orbit(-d[0] * 0.1, -d[1] * 0.1); }
      else if (e.key === "+" || e.key === "=") this.zoom(0.85); else if (e.key === "-") this.zoom(1.18); else return;
      e.preventDefault();
    });
  }
}
