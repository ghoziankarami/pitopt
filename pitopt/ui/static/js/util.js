// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Formatting, colours and tiny helpers shared by every screen.
import { locale, lang, t as tt } from "./i18n.js";
const nf = (d) => new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d });
const cache = {};
export function fmt(v, d = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  return (cache[locale() + d] ||= nf(d)).format(v);
}
export const fmtInt = (v) => fmt(v, 0);
export const mUSD = (v, d = 2) => (v === null || v === undefined ? "–" : fmt(v / 1e6, d));
export const mt = (v, d = 2) => (v === null || v === undefined ? "–" : fmt(v / 1e6, d));
export const pct = (v, d = 1) => (v === null || v === undefined ? "–" : fmt(v * 100, d));
export const pcts = (v, d = 1) => (v === null || v === undefined ? "–" : fmt(v * 100, d) + "%");
export const signed = (v, d = 1) => (v === null || v === undefined ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d));

const VOLUMETRIC_MASS_BASES = new Set(["kgm3", "gm3"]);
export function reportUnits(result) {
  if (!result || typeof result !== "object") {
    return { currency: null, materialUnit: null, periodYears: null, densityKnown: null };
  }
  const rawCur = result.meta?.currency ?? result.params?.economics?.currency ?? null;
  const currency = typeof rawCur === "string" && rawCur.trim() ? rawCur.trim() : null;
  const densityKnown = result.meta?.density_known ?? result.kpis?.density_known ?? result.params?.block_model?.density_known ?? null;
  let materialUnit = null;
  const explicit = result.meta?.material_unit ?? result.kpis?.material_unit ?? null;
  if (explicit === "m3" || explicit === "t") {
    materialUnit = explicit;
  } else if (densityKnown === false) {
    materialUnit = "m3";
  } else {
    const gb = result.params?.economics?.grade_basis;
    const products = result.params?.economics?.products;
    const allVolMass = Array.isArray(products) && products.length > 0
      ? products.every((p) => VOLUMETRIC_MASS_BASES.has(p.grade_basis || gb))
      : VOLUMETRIC_MASS_BASES.has(gb);
    if (allVolMass) {
      materialUnit = "m3";
    } else if (result.kpis?.rock_t != null) {
      materialUnit = "t";
    }
  }
  const rawPy = result.params?.schedule?.period_years;
  const py = rawPy != null && Number.isFinite(Number(rawPy)) && Number(rawPy) > 0 ? Number(rawPy) : null;
  return { currency, materialUnit, periodYears: py, densityKnown };
}

export function unitLabels(u) {
  const cur = u?.currency || "–";
  const isVol = u?.materialUnit === "m3";
  const isMass = u?.materialUnit === "t";
  return {
    cur,
    isVol,
    moneyM: u?.currency ? `jt ${u.currency}` : "jt",
    matM: isVol ? "Mm³" : isMass ? "Mt" : "–",
    matBase: isVol ? "m³" : isMass ? "t" : "–",
    sr: isVol ? "m³/m³" : isMass ? "t/t" : "–",
    capUnit: isVol ? "Mm³/periode" : isMass ? "Mt/periode" : "–",
    perMat: u?.currency && (isVol || isMass) ? `${u.currency}/${isVol ? "m³" : "t"}` : "–",
    unknown: !isVol && !isMass,
  };
}

export function matAmt(row, kind, u) {
  if (!row || !u) return null;
  if (u.materialUnit === "m3") {
    const m3Key = `${kind}_m3`;
    if (row[m3Key] !== undefined && row[m3Key] !== null) return row[m3Key];
    if (kind === "rock" && row.volume_m3 !== undefined && row.volume_m3 !== null) return row.volume_m3;
    if (kind === "rock" && row.volume !== undefined && row.volume !== null) return row.volume;
    if (u.densityKnown === false) {
      return row[`${kind}_t`] ?? row[`${kind}_tonnes`] ?? null;
    }
    return null;
  }
  if (u.materialUnit === "t") {
    return row[`${kind}_t`] ?? row[`${kind}_tonnes`] ?? null;
  }
  return null;
}

export function srAmt(row, u) {
  if (!row || !u) return null;
  if (u.materialUnit === "m3") {
    if (row.strip_ratio_m3 !== undefined && row.strip_ratio_m3 !== null) return row.strip_ratio_m3;
    const o = matAmt(row, "ore", u), w = matAmt(row, "waste", u);
    if (o != null && o > 0 && w != null) return w / o;
    if (u.densityKnown === false) return row.strip_ratio ?? row.sr ?? null;
    return null;
  }
  if (u.materialUnit === "t") return row.strip_ratio ?? row.sr ?? null;
  return null;
}

export function formatYears(periods, u) {
  if (periods == null || u?.periodYears == null) return null;
  const yrs = periods * u.periodYears;
  const dec = Math.abs(yrs - Math.round(yrs)) < 1e-6 ? 0 : Math.abs(yrs * 10 - Math.round(yrs * 10)) < 1e-6 ? 1 : 2;
  return fmt(yrs, dec);
}
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export const isDemo = () => document.body.classList.contains("demo");

export function localOnly(btnHtml, reason = "Hanya tersedia di instalasi lokal — klik Pakai data Anda untuk panduan instalasi.") {
  if (!isDemo()) return btnHtml;
  const msg = esc(reason);
  return String(btnHtml).replace(/<button\b([^>]*)>([\s\S]*?)<\/button>/i, (_m, attrs, inner) => {
    let a = attrs
      .replace(/\sdata-act=(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, (m) => m.replace("data-act", "data-locked-act"))
      .replace(/\stitle=(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "");
    if (!/\bdisabled\b/i.test(a)) a += " disabled";
    if (!/\baria-disabled=/i.test(a)) a += ' aria-disabled="true"';
    if (!/\bdata-demo-locked=/i.test(a)) a += ' data-demo-locked="1"';
    if (/\bclass=(["'])(.*?)\1/i.test(a)) {
      a = a.replace(/\bclass=(["'])(.*?)\1/i, (_cm, q, cls) => `class=${q}${cls} demo-locked${q}`);
    } else {
      a += ' class="btn demo-locked"';
    }
    return `<button${a} title="${msg}"><span class="lock-ico" aria-hidden="true">🔒</span> ${inner}</button>`;
  });
}

export async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "X-PitOpt": "1", ...(opts.headers || {}) } });
  const type = res.headers.get("Content-Type") || "";
  const body = type.includes("json") ? await res.json() : await res.text();
  // A 403 in the public demo means "this needs a local install": show how instead of a bare error.
  if (res.status === 403 && document.body.classList.contains("demo")) { document.getElementById("modal")?.remove(); location.hash = "#/unggah"; }
  if (!res.ok) throw new Error(tt((body && body.error) || res.statusText));
  return body;
}
export const qs = (o) => new URLSearchParams(o).toString();

// viridis, sampled — the sequential palette for pushbacks and periods
const V = ["#440154", "#482878", "#3E4A89", "#31688E", "#26828E", "#1F9E89", "#35B779", "#6DCD59", "#B4DE2C", "#FDE725"];
export function viridis(t) {
  const x = Math.min(1, Math.max(0, t)) * (V.length - 1);
  const i = Math.floor(x), f = x - i;
  if (i >= V.length - 1) return V[V.length - 1];
  const a = hex(V[i]), b = hex(V[i + 1]);
  return `rgb(${[0, 1, 2].map((k) => Math.round(a[k] + (b[k] - a[k]) * f)).join(",")})`;
}
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
export const stageColor = (n, total) => viridis(total <= 1 ? 0.5 : (n - 1) / (total - 1));

export function niceMax(v) {
  if (v <= 0) return 1;
  const e = Math.pow(10, Math.floor(Math.log10(v)));
  const m = v / e;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * e;
}
export function toast(msg, ms = 3500) {
  const t = document.createElement("div");
  t.className = "toast"; t.textContent = tt(msg);
  document.body.appendChild(t);
  setTimeout(() => t.remove(), ms);
}
export const clone = (o) => JSON.parse(JSON.stringify(o));
export function getPath(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : Array.isArray(o) ? o.find((p) => p.name === k) : o[k]), obj);
}

// Engine strings are English; the UI is Indonesian. Only the few phrases the
// engine emits into the results are translated here.
export function tr(t) {
  if (lang === "en") return String(t ?? "");          // the engine already speaks English
  return String(t ?? "")
    .replace(/auto: target ([\d.]+) y, lengthened to ([\d.]+) y so a (\d+) m pit sinks at <= (\d+) m\/y/, (m, a, b, c, d) => `otomatis: target ${a.replace(".", ",")} th, diperpanjang ke ${b.replace(".", ",")} th agar pit ${c} m turun ≤ ${d} m/th`)
    .replace(/auto: target ([\d.]+) y/, (m, a) => `otomatis: target ${a.replace(".", ",")} th`)
    .replace(/manual duration ([\d.]+) y/, (m, a) => `durasi manual ${a.replace(".", ",")} th`)
    .replace(/mine life (\d+) y/, "umur tambang $1 th")
    .replace(/set manually/, "diatur manual")
    .replace("smallest shell within", "shell terkecil dalam")
    .replace(/of the maximum (\w+)-case NPV/, (m, k) => `dari NPV ${{ average: "rata-rata", best: "best case", worst: "worst case" }[k] || k} maksimum`)
    .replace(/\(peak at RF ([\d.]+)\)/, (m, x) => `(puncak di RF ${x.replace(".", ",")})`)
    .replace(/maximum (\w+)-case NPV/, (m, k) => `NPV ${{ average: "rata-rata", best: "best case", worst: "worst case" }[k] || k} maksimum`)
    .replace(/^(\d+) pushbacks of (\d+) strips x ([\d.]+) m, advancing (.+)$/, (m, n, k, w, d) => `${n} pushback dari ${k} strip × ${w.replace(".0", "")} m, maju ${{ "south to north": "selatan → utara", "north to south": "utara → selatan", "west to east": "barat → timur", "east to west": "timur → barat" }[d] || d}`)
    .replace(/^(\d+) pushbacks, specified case with (\d+) bench lag$/, "$1 pushback, specified case, lag $2 bench");
}
