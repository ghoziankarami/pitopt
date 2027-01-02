// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Unified command adapter (`window.PitOptCommands` + `window.OrebitCommands` alias).
// Backed by live PitOpt store S, detailed design state D, and local UI actions.
// Enforces PRD §4.2 human-click guardrails (approve, delete, export stay manual),
// blocks mutating/solver actions in demo mode, and never exposes raw block CSV rows without opt-in.
import { S, scenarioMeta, select, notify, setDraft, loadProjects2 } from "./store.js";
import { D } from "./design/core.js";
import { A } from "./actions.js";
import { startRun } from "./run.js";
import { api, qs, clone, getPath, reportUnits, unitLabels, matAmt } from "./util.js";

const ALLOWED_VIEWS = Object.freeze([
  "ringkasan", "pit-by-pit", "pit-final", "pushback", "rencana", "desain", "blok", "sensitivitas", "3d",
  "parameter", "data", "qa", "jalankan", "bandingkan", "ekspor", "unggah",
  "d-sumber", "d-sektor", "d-ramp", "d-generate", "d-validasi", "d-penampang", "d-ekspor",
]);

const PLOT_VIEW_MAP = Object.freeze({
  "pit-by-pit": "pit-by-pit",
  pitbypit: "pit-by-pit",
  shells: "pit-by-pit",
  pushback: "pushback",
  rencana: "rencana",
  schedule: "rencana",
  sensitivitas: "sensitivitas",
  sensitivity: "sensitivitas",
  "3d": "3d",
  pit3d: "3d",
  blok: "blok",
  blockmodel: "blok",
  "d-generate": "d-generate",
  design3d: "d-generate",
  "d-penampang": "d-penampang",
  section: "d-penampang",
});

const FORBIDDEN_REASONS = Object.freeze({
  "reserve.approve": "Approving a reserve estimate stays a human click (PRD §4.2).",
  "design.approve": "Approving a pit design stays a human click (PRD §4.2).",
  "project.delete": "Deleting a project stays a human click (PRD §4.2).",
  "project.remove": "Removing a project stays a human click (PRD §4.2).",
  "scenario.delete": "Deleting a scenario stays a human click (PRD §4.2).",
  "export": "Exporting a file stays a human click (PRD §4.2).",
  "export.pdf": "Exporting a PDF report stays a human click (PRD §4.2).",
  "export.xlsx": "Exporting an Excel report stays a human click (PRD §4.2).",
  "export.dxf": "Exporting a DXF surface stays a human click (PRD §4.2).",
  "export.zip": "Exporting a ZIP bundle stays a human click (PRD §4.2).",
});

const FORBIDDEN_PATTERNS = [
  /\bapprove\b/i,
  /\bsignoff\b/i,
  /\bdelete\b/i,
  /\bremove\b/i,
  /\bexport\b/i,
];

const DEFAULT_SHELL_LIMIT = 30;
const DEFAULT_SCHEDULE_LIMIT = 50;
const MAX_TABLE_LIMIT = 100;
let plotlyPromise = null;

function ok(data) {
  return { ok: true, data };
}

function fail(reason, remedy) {
  return {
    ok: false,
    reason: String(reason || "Command failed."),
    remedy: String(remedy || "Check command name and arguments."),
  };
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function validateLimit(raw, fallback) {
  if (raw === undefined) return { valid: true, value: fallback };
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1 || raw > MAX_TABLE_LIMIT) {
    return { valid: false, error: fail(`Argument "limit" must be an integer between 1 and ${MAX_TABLE_LIMIT}.`) };
  }
  return { valid: true, value: raw };
}

function summarizeProvenance(prov) {
  const counts = { input: 0, terukur: 0, asumsi: 0, dokumen: 0, default: 0, other: 0 };
  const entries = {};
  for (const [key, info] of Object.entries(prov || {})) {
    const src = info && typeof info === "object" ? String(info.source || "default") : "default";
    if (src in counts) counts[src] += 1;
    else counts.other += 1;
    entries[key] = {
      source: src,
      note: info?.note || "",
      ref: info?.ref || "",
    };
  }
  return { counts, entries };
}

function sanitizeParams(rawParams) {
  if (!rawParams || typeof rawParams !== "object") return null;
  const clean = clone(rawParams);
  if (clean.block_model && typeof clean.block_model === "object") {
    if ("path" in clean.block_model) clean.block_model.path = "[omitted]";
  }
  if (clean.surface && typeof clean.surface === "object") {
    if ("path" in clean.surface) clean.surface.path = "[omitted]";
    if ("topography" in clean.surface) clean.surface.topography = "[omitted]";
  }
  return clean;
}

function storeCapturedPlot(dataUrl) {
  if (!dataUrl || typeof dataUrl !== "string" || !dataUrl.startsWith("data:image/")) return null;
  if (!window.__pitoptChatCapturedPlots) window.__pitoptChatCapturedPlots = Object.create(null);
  const key = "plot_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7);
  window.__pitoptChatCapturedPlots[key] = dataUrl;
  return key;
}

function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  return (plotlyPromise ||= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "/static/vendor/plotly.min.js";
    s.onload = () => resolve(window.Plotly);
    s.onerror = () => reject(new Error("Local Plotly bundle failed to load."));
    document.head.appendChild(s);
  }));
}

async function svgToPngDataUrl(svgEl, width, height) {
  // Detached SVG images lose the page theme. A black selection band can look like a full-height bar.
  const copy = svgEl.cloneNode(true);
  const nodes = copy.querySelectorAll("*");
  svgEl.querySelectorAll("*").forEach((el, i) => {
    const style = getComputedStyle(el);
    for (const key of ["fill", "stroke", "fontFamily"]) nodes[i].style[key] = style[key];
  });
  const xml = new XMLSerializer().serializeToString(copy);
  const svg64 = btoa(unescape(encodeURIComponent(xml)));
  const img = new Image();
  const rect = svgEl.getBoundingClientRect();
  const w = Math.max(320, Math.min(1400, Number(width) || Math.round(rect.width) || 820));
  const h = Math.max(220, Math.min(900, Number(height) || Math.round(rect.height) || 460));
  await new Promise((resolve, reject) => {
    img.onload = resolve;
    img.onerror = reject;
    img.src = "data:image/svg+xml;base64," + svg64;
  });
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--panel").trim() || "#ffffff";
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(img, 0, 0, w, h);
  return canvas.toDataURL("image/png");
}

function renderFallbackCanvasChart(args, width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = "#1d2430";
  ctx.font = "bold 16px sans-serif";
  ctx.fillText(String(args.title || "PitOpt Chart"), 24, 30);

  const xs = Array.isArray(args.x) ? args.x : [];
  const ys = (Array.isArray(args.y) ? args.y : []).map(Number).filter(Number.isFinite);
  if (!ys.length) return canvas.toDataURL("image/png");

  const padL = 64, padR = 28, padT = 50, padB = 48;
  const pw = width - padL - padR, ph = height - padT - padB;
  const minY = Math.min(0, ...ys), maxY = Math.max(...ys, minY + 1);
  ctx.strokeStyle = "#d0d7de";
  ctx.strokeRect(padL, padT, pw, ph);

  const n = ys.length;
  const xPos = (i) => padL + (n <= 1 ? pw / 2 : (i / (n - 1)) * pw);
  const yPos = (v) => padT + ph - ((v - minY) / (maxY - minY)) * ph;

  if (args.type === "bar") {
    const bw = Math.max(6, (pw / Math.max(1, n)) * 0.65);
    ctx.fillStyle = "#08665a";
    ys.forEach((v, i) => {
      const cx = padL + ((i + 0.5) / n) * pw;
      const y0 = yPos(0), y1 = yPos(v);
      ctx.fillRect(cx - bw / 2, Math.min(y0, y1), bw, Math.max(2, Math.abs(y1 - y0)));
    });
  } else {
    ctx.strokeStyle = "#08665a";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ys.forEach((v, i) => {
      const px = xPos(i), py = yPos(v);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    });
    if (args.type !== "scatter") ctx.stroke();
    ctx.fillStyle = "#1d2430";
    ys.forEach((v, i) => {
      ctx.beginPath();
      ctx.arc(xPos(i), yPos(v), 4, 0, Math.PI * 2);
      ctx.fill();
    });
  }
  ctx.fillStyle = "#5b6575";
  ctx.font = "11px sans-serif";
  if (xs.length) {
    ctx.fillText(String(xs[0]), padL, height - 16);
    ctx.fillText(String(xs[xs.length - 1]), width - padR - 48, height - 16);
  }
  return canvas.toDataURL("image/png");
}

async function captureActiveVisual(width, height) {
  const main = document.querySelector("main") || document.body;
  const plotlyDiv = main.querySelector(".js-plotly-plot");
  if (plotlyDiv && window.Plotly && typeof window.Plotly.toImage === "function") {
    try {
      return await window.Plotly.toImage(plotlyDiv, { format: "png", width, height });
    } catch { /* fallback to canvas/svg */ }
  }
  const canvases = Array.from(main.querySelectorAll("canvas")).filter((c) => c.width > 80 && c.height > 80);
  if (canvases.length) {
    try {
      return canvases[0].toDataURL("image/png");
    } catch { /* fallback to svg */ }
  }
  const svgs = Array.from(main.querySelectorAll("svg")).filter((s) => {
    const r = s.getBoundingClientRect();
    return r.width > 120 && r.height > 80;
  });
  if (svgs.length) {
    try {
      return await svgToPngDataUrl(svgs[0], width, height);
    } catch { /* ignore */ }
  }
  return null;
}

const COMMANDS = {
  "project.summary": {
    kind: "read",
    title: "Summarize active project, scenario, readiness, freshness, and pit KPIs",
    params: {},
    async run() {
      const { project, scenario } = scenarioMeta();
      const r = S.results;
      const k = r?.kpis || null;
      const v = r?.verification || null;
      return ok({
        project: S.project,
        scenario: S.scenario,
        project_title: project?.title || S.project || null,
        scenario_label: scenario?.label || S.scenario || null,
        available_projects: (S.projects || []).map((p) => ({
          id: p.id,
          title: p.title,
          scenarios: (p.scenarios || []).map((sc) => ({ id: sc.id, label: sc.label, has_results: !!sc.has_results })),
        })),
        demoMode: !!S.demoMode,
        appVersion: S.appVersion || null,
        active_view: S.view || null,
        has_results: !!r,
        freshness: S.freshness || r?.freshness || null,
        readiness: r?.readiness || null,
        final_pit: r?.final_pit ? {
          shell: r.final_pit.shell,
          rf: r.final_pit.rf,
          reason: r.final_pit.reason,
          criterion: r.final_pit.criterion,
          tolerance: r.final_pit.tolerance,
        } : null,
        kpis: k ? {
          final_rf: k.final_rf,
          final_shell: k.final_shell,
          value_undiscounted: k.value_undiscounted,
          npv_plan: k.npv_plan,
          npv_best: k.npv_best,
          npv_worst: k.npv_worst,
          rock_t: k.rock_t,
          ore_t: k.ore_t,
          waste_t: k.waste_t,
          strip_ratio: k.strip_ratio,
          max_depth_m: k.max_depth_m,
          crest_rl: k.crest_rl,
          toe_rl: k.toe_rl,
          periods: k.periods,
          pushbacks: k.pushbacks,
          capacity: k.capacity,
          discount_rate: k.discount_rate,
          breakeven: k.breakeven,
          leverage: k.leverage,
          products: k.products,
          design_change: k.design_change,
        } : null,
        verification: v ? {
          walls: v.walls,
          cone: v.cone,
          schedule: v.schedule,
          clean: v.walls === 0 && v.cone === 0 && v.schedule === 0,
        } : null,
      });
    },
  },

  "reserve.statement": {
    kind: "read",
    title: "Return JORC/KCMI Mineral Reserve Statement, conversion waterfall, footprint area (ha), and financial metrics",
    params: {},
    async run() {
      const r = S.results;
      if (!r) return ok({ has_results: false, reserve_statement: null });
      const stmt = r.reserve_statement || null;
      return ok({
        has_results: true,
        project: S.project,
        scenario: S.scenario,
        has_reserve_statement: !!stmt,
        reserve_statement: stmt,
        financial_metrics: r.kpis?.financial_metrics || stmt?.financial_metrics || null,
      });
    },
  },

  "qa.findings": {
    kind: "read",
    title: "Return QA checks, active warnings/blockers, and unconfirmed assumptions",
    params: {},
    async run() {
      const r = S.results;
      if (!r) return ok({ has_results: false, checks: [], warnings: [], blockers: [], assumptions: [] });
      const checks = Array.isArray(r.qa?.checks) ? r.qa.checks : [];
      const warnings = Array.isArray(r.warnings) ? r.warnings : [];
      const blockers = [
        ...checks.filter((c) => c.status === "blokir"),
        ...warnings.filter((w) => w.level === "blokir"),
      ];
      const assumptions = Array.isArray(r.assumptions) ? r.assumptions : [];
      return ok({
        has_results: true,
        checks: checks.map((c) => ({ name: c.name, status: c.status, detail: c.detail })),
        warnings: warnings.map((w) => ({ level: w.level, tag: w.tag, text: w.text, link: w.link })),
        blockers_count: blockers.length,
        blockers,
        warnings_count: warnings.length,
        assumptions_count: assumptions.length,
        assumptions,
      });
    },
  },

  "shells.table": {
    kind: "read",
    title: "Return pit-by-pit RAF shells summary table",
    params: {
      limit: {
        type: "integer",
        description: `Optional max number of shell rows to return (1-${MAX_TABLE_LIMIT}, default ${DEFAULT_SHELL_LIMIT}).`,
      },
    },
    async run(args) {
      const lim = validateLimit(args.limit, DEFAULT_SHELL_LIMIT);
      if (!lim.valid) return lim.error;
      const r = S.results;
      if (!r) return ok({ has_results: false, total_shells: 0, rows: [] });
      const all = Array.isArray(r.pit_by_pit) ? r.pit_by_pit : [];
      const rows = all.slice(0, lim.value).map((row) => ({
        rf: row.rf,
        shell: row.shell,
        rock_t: row.rock_t,
        ore_t: row.ore_t,
        waste_t: row.waste_t,
        strip_ratio: row.sr ?? row.strip_ratio ?? null,
        npv_best: row.npv_best,
        npv_worst: row.npv_worst,
        npv_avg: row.npv_avg,
        value: row.value,
        final: !!row.final,
        empty: !!row.empty,
        note: row.note || "",
      }));
      return ok({
        has_results: true,
        final_pit: r.final_pit ? { rf: r.final_pit.rf, shell: r.final_pit.shell, reason: r.final_pit.reason } : null,
        total_shells: all.length,
        returned_shells: rows.length,
        truncated: all.length > rows.length,
        rows,
      });
    },
  },

  "schedule.summary": {
    kind: "read",
    title: "Return period schedule, pushbacks, and practical-design schedule summary",
    params: {
      limit: {
        type: "integer",
        description: `Optional max number of period rows to return (1-${MAX_TABLE_LIMIT}, default ${DEFAULT_SCHEDULE_LIMIT}).`,
      },
    },
    async run(args) {
      const lim = validateLimit(args.limit, DEFAULT_SCHEDULE_LIMIT);
      if (!lim.valid) return lim.error;
      const r = S.results;
      if (!r) return ok({ has_results: false, period_plan: [], pushbacks: [] });
      const plan = Array.isArray(r.schedule?.plan) ? r.schedule.plan : [];
      const best = Array.isArray(r.schedule?.best) ? r.schedule.best : [];
      const worst = Array.isArray(r.schedule?.worst) ? r.schedule.worst : [];
      const pbRows = Array.isArray(r.pushbacks?.rows) ? r.pushbacks.rows : [];
      const doc = D.result?.document || r.design_detail || null;
      return ok({
        has_results: true,
        plan_label: r.pushbacks?.plan_label || r.kpis?.plan_label || null,
        method: r.pushbacks?.method || null,
        discount_rate: r.kpis?.discount_rate ?? null,
        capacity: r.kpis?.capacity ?? null,
        products: r.schedule?.products || [],
        contiguity: r.schedule?.contiguity || null,
        npv_summary: {
          plan: plan.length ? plan[plan.length - 1].npv : null,
          best: best.length ? best[best.length - 1].npv : null,
          worst: worst.length ? worst[worst.length - 1].npv : null,
        },
        pushbacks_count: pbRows.length,
        pushbacks: pbRows.slice(0, lim.value).map((p) => ({
          pushback: p.pushback,
          ore_tonnes: p.ore_tonnes,
          waste_tonnes: p.waste_tonnes,
          strip_ratio: p.strip_ratio,
          value: p.value,
          periods: p.periods || null,
        })),
        total_periods: plan.length,
        truncated: plan.length > lim.value,
        period_plan: plan.slice(0, lim.value),
        practical_design_summary: {
          optimiser_design: r.design || null,
          detail_reconciliation: doc?.reconciliation ? {
            shell: doc.reconciliation.shell,
            practical_design: doc.reconciliation.practical_design,
            change_pct: doc.reconciliation.change_pct,
            status: doc.reconciliation.status,
          } : null,
        },
      });
    },
  },

  "design.status": {
    kind: "read",
    title: "Return detailed design status, validation checks, findings, sectors, ramp, and reconciliation",
    params: {},
    async run() {
      let resultObj = D.result;
      if (!resultObj && D.state?.session && S.project && S.scenario) {
        try {
          resultObj = await api(`/api/design/result?${qs({ project: S.project, scenario: S.scenario })}`);
        } catch (e) {
          return ok({
            available: false,
            error: e?.message || "Failed to fetch detailed design result.",
            session: D.state.session,
          });
        }
      }
      const doc = resultObj?.document || S.results?.design_detail || null;
      if (!doc) {
        return ok({
          available: false,
          has_results: !!S.results,
          design_enabled: !!S.results?.design,
          state_loaded: !!D.state,
          session: D.state?.session || null,
        });
      }
      const sectors = Array.isArray(doc.sectors) ? doc.sectors : (Array.isArray(D.state?.sectors) ? D.state.sectors : []);
      const findings = Array.isArray(doc.findings) ? doc.findings : [];
      return ok({
        available: true,
        source: resultObj?.document ? "design_session" : "saved_results",
        session: D.state?.session || null,
        validation: D.state?.session?.status || null,
        findings_count: findings.length,
        findings,
        sectors: sectors.map((s) => ({
          name: s.name,
          azimuth_from: s.azimuth_from,
          azimuth_to: s.azimuth_to,
          bench_height: s.bench_height,
          face_angle_deg: s.face_angle_deg,
          berm_width: s.berm_width,
          ira_deg: s.ira_deg,
          ira_max_deg: s.ira_max_deg,
          ira_status: s.ira_status,
          osa_deg: s.osa_deg,
          osa_max_deg: s.osa_max_deg,
          osa_status: s.osa_status,
        })),
        ramp: doc.ramp ? {
          pattern: doc.ramp.pattern,
          direction: doc.ramp.direction,
          width_m: doc.ramp.width_m,
          required_width_m: doc.ramp.required_width_m,
          grade_pct: doc.ramp.grade_pct,
          complete: doc.ramp.complete,
          broken: doc.ramp.broken || null,
          horizontal_length_m: doc.ramp.horizontal_length_m,
          turns: doc.ramp.turns,
        } : null,
        reconciliation: doc.reconciliation || null,
        warnings: doc.warnings || [],
      });
    },
  },

  "params.summary": {
    kind: "read",
    title: "Return resolved parameters and provenance (input/terukur/asumsi/dokumen) without raw paths or block rows",
    params: {},
    async run() {
      const resolved = S.cfg?.resolved || S.results?.params || null;
      const prov = S.cfg?.provenance || S.results?.provenance || {};
      const { counts, entries } = summarizeProvenance(prov);
      return ok({
        has_config: !!resolved,
        project: S.project,
        scenario: S.scenario,
        params: sanitizeParams(resolved),
        provenance_counts: counts,
        provenance: entries,
        draft_keys: Object.keys(S.draft || {}),
        draft: clone(S.draft || {}),
      });
    },
  },

  "navigate.view": {
    kind: "navigate",
    title: "Navigate to an allowed PitOpt UI view slug",
    params: {
      view: {
        type: "string",
        enum: ALLOWED_VIEWS,
        required: true,
        description: "Target PitOpt UI route slug.",
      },
    },
    async run(args) {
      if (typeof args.view !== "string" || !args.view.trim()) {
        return fail('Argument "view" is required.', `Provide one of: ${ALLOWED_VIEWS.join(", ")}`);
      }
      const view = args.view.trim();
      if (!ALLOWED_VIEWS.includes(view)) {
        return fail(`Invalid view slug: "${view}".`, `Use an allowed PitOpt view slug: ${ALLOWED_VIEWS.join(", ")}`);
      }
      location.hash = `#/${view}`;
      return ok({ ok: true, view });
    },
  },

  "project.select": {
    kind: "act",
    title: "Switch the active PitOpt project and scenario in the UI",
    params: {
      project: { type: "string", required: true, description: "Project id (e.g. openpit_gold, porphyry_synthetic)." },
      scenario: { type: "string", required: false, description: "Optional scenario id (defaults to first scenario)." },
    },
    async run(args) {
      const proj = (S.projects || []).find((p) => p.id === args.project);
      if (!proj) {
        return fail(`Unknown project "${args.project}".`, `Available: ${(S.projects || []).map((p) => p.id).join(", ")}`);
      }
      const sc = args.scenario
        ? proj.scenarios.find((s) => s.id === args.scenario)
        : (proj.scenarios.find((s) => s.has_results) || proj.scenarios[0]);
      if (!sc) {
        return fail(`Unknown scenario "${args.scenario}" in project "${args.project}".`);
      }
      await select(proj.id, sc.id);
      return ok({ project: proj.id, scenario: sc.id, has_results: !!S.results });
    },
  },

  "params.setDraft": {
    kind: "act",
    title: "Stage parameter edits into the UI draft (non-destructive until user confirms run) and open Parameters view",
    params: {
      updates: {
        type: "object",
        required: true,
        description: "Key-value map of dotted parameter paths (e.g. {'slope.overall_angle_deg': 42, 'economics.dilution': 0.05}).",
      },
      navigate: {
        type: "boolean",
        required: false,
        description: "Open #/parameter after staging (default true).",
      },
    },
    async run(args) {
      if (S.demoMode || document.body.classList.contains("demo")) {
        return fail("Parameter editing is disabled in public web demo mode.", "Run PitOpt locally to edit and save parameters.");
      }
      if (!isPlainObject(args.updates) || !Object.keys(args.updates).length) {
        return fail('Argument "updates" must be a non-empty JSON object of dotted paths.');
      }
      const resolved = S.cfg?.resolved || S.results?.params || {};
      const applied = {};
      for (const [path, val] of Object.entries(args.updates)) {
        if (!/^[a-zA-Z0-9_.-]+$/.test(path) || path.includes("path")) {
          return fail(`Unsupported or protected parameter path "${path}".`);
        }
        const orig = getPath(resolved, path);
        setDraft(path, val, orig);
        applied[path] = { previous: orig ?? null, staged: val };
      }
      if (args.navigate !== false) location.hash = "#/parameter";
      notify();
      return ok({ staged: applied, draft_keys: Object.keys(S.draft || {}), note: "Staged in UI draft; user must confirm run to save." });
    },
  },

  "run.validate": {
    kind: "read",
    title: "Compute live derived cutoffs, product margins, and effective slope for current parameters and staged draft",
    params: {},
    async run() {
      if (S.demoMode || document.body.classList.contains("demo")) {
        return ok({ demoMode: true, derived: S.results?.derived || null });
      }
      if (!S.project || !S.scenario) return fail("No active project/scenario selected.");
      const res = await api("/api/derive", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project: S.project, scenario: S.scenario, overrides: S.draft || {} }),
      });
      return ok({ project: S.project, scenario: S.scenario, draft_keys: Object.keys(S.draft || {}), derived: res });
    },
  },

  "run.optimize": {
    kind: "act",
    title: "Open PitOpt run confirmation dialog for the active scenario (and any staged draft edits)",
    params: {
      scenario_name: {
        type: "string",
        required: false,
        description: "Suggested new scenario name when staged parameter edits exist.",
      },
    },
    async run(args) {
      if (S.demoMode || document.body.classList.contains("demo")) {
        return fail("Running the optimisation solver is disabled in public web demo mode.", "Install PitOpt locally to run optimisations.");
      }
      if (!S.project || !S.scenario) return fail("No active project/scenario selected.");
      const overrides = clone(S.draft || {});
      startRun(overrides, String(args.scenario_name || ""));
      return ok({
        awaiting_user_confirmation: true,
        project: S.project,
        scenario: S.scenario,
        staged_keys: Object.keys(overrides),
        note: "Confirmation modal opened in the UI. Click Run / Save & Run to start the solver.",
      });
    },
  },

  "design.generate": {
    kind: "act",
    title: "Navigate to Detailed Design and trigger interactive bench + ramp generation",
    params: {},
    async run() {
      if (!S.project || !S.scenario || !S.results) {
        return fail("No solved pit shell loaded.", "Select a scenario with results first.");
      }
      location.hash = "#/d-generate";
      await new Promise((r) => setTimeout(r, 120));
      if (typeof A.dGenerate !== "function") {
        return fail("Detailed design generator action is not ready yet.", "Open #/d-generate and retry.");
      }
      A.dGenerate();
      return ok({ triggered: true, view: "d-generate", project: S.project, scenario: S.scenario });
    },
  },

  "data.importAttached": {
    kind: "act",
    title: "Upload and inspect CSV/DXF files attached in AI Chat into a local PitOpt project",
    params: {
      project: {
        type: "string",
        required: false,
        description: "Target project slug (defaults to active project or 'chat_import').",
      },
    },
    async run(args) {
      if (S.demoMode || document.body.classList.contains("demo")) {
        return fail("File upload is disabled in public web demo mode.", "Run PitOpt locally to upload CSV/DXF files.");
      }
      const files = Array.isArray(window.__pitoptChatFiles) ? window.__pitoptChatFiles : [];
      if (!files.length) {
        return fail("No CSV/DXF files are currently attached in AI Chat.", "Attach a CSV block model or DXF surface with the paperclip button first.");
      }
      const slug = String(args.project || S.project || "chat_import").trim().toLowerCase().replace(/[^0-9a-z_-]+/g, "_");
      const uploaded = [];
      for (const file of files) {
        const res = await fetch(`/api/upload?${qs({ project: slug, name: file.name })}`, {
          method: "POST",
          headers: { "X-PitOpt": "1" },
          body: file,
        });
        const data = await res.json();
        if (!res.ok) return fail(data?.error || `Upload failed for ${file.name}`);
        uploaded.push({
          file: data.file,
          bytes: data.bytes,
          kind: data.inspect?.kind || null,
          rows: data.inspect?.rows ?? null,
          regular: data.inspect?.regular ?? null,
          spacing: data.inspect?.spacing || null,
          crs: data.inspect?.crs || null,
          vertical_datum: data.inspect?.vertical_datum || null,
          guess: data.inspect?.guess || null,
          warnings: data.inspect?.warnings || [],
        });
      }
      await loadProjects2();
      return ok({ project: slug, uploaded });
    },
  },

  "report.sharePdf": {
    kind: "act",
    title: "Ask for permission in PitOpt, then return the active run PDF to the requesting chat",
    params: {},
    async run() {
      if (S.demoMode) return fail("Open PitOpt Desktop to share a report through MCP.");
      const file = S.results?.outputs?.find(f => f.name.endsWith("_report.pdf"));
      if (!S.project || !S.scenario || !file) return fail("Run the active PitOpt scenario to generate its PDF first.");
      const { project, scenario, results } = S;
      const query = qs({ project, scenario, file: file.name });
      if (!window.confirm("Lampirkan PDF hasil PitOpt ke chat yang meminta?")) return fail("PDF sharing was cancelled.");
      const response = await fetch(`/api/download?${query}`);
      if (!response.ok) return fail("PitOpt could not read the current run PDF. Check the result and try again.");
      const blob = await response.blob();
      if (blob.size > 4.5 * 1024 * 1024) return fail("This PDF is too large for MCP. Download it from Export.");
      const data = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",", 2)[1]);
        reader.onerror = reject;
        reader.readAsDataURL(blob);
      });
      if (project !== S.project || scenario !== S.scenario || results !== S.results) return fail("The active result changed. Request the PDF again.");
      if (!data.startsWith("JVBERi0")) return fail("Invalid PDF report.");
      return { ...ok({ filename: file.name }), _mcp_attachment: { mime: "application/pdf", name: file.name, data } };
    },
  },

  "plot.capture": {
    kind: "read",
    title: "Capture a live PitOpt chart, plan view, section, or 3D view as a PNG image directly in AI Chat",
    params: {
      plot: {
        type: "string",
        required: false,
        description: "Plot alias: pit-by-pit, pushback, rencana, sensitivitas, 3d, d-generate, d-penampang, blok, or auto.",
      },
      width: { type: "integer", required: false, description: "PNG width in pixels (400-1400, default 820)." },
      height: { type: "integer", required: false, description: "PNG height in pixels (260-900, default 460)." },
    },
    async run(args) {
      const width = Math.max(400, Math.min(1400, Number(args.width) || 820));
      const height = Math.max(260, Math.min(900, Number(args.height) || 460));
      const rawPlot = String(args.plot || "auto").trim().toLowerCase();
      const targetView = PLOT_VIEW_MAP[rawPlot] || null;
      if (targetView && S.view !== targetView) {
        location.hash = `#/${targetView}`;
        await new Promise((r) => setTimeout(r, 350));
      }
      const dataUrl = await captureActiveVisual(width, height);
      if (!dataUrl) {
        return fail("No rendered chart or canvas found on the active view.", "Open a view with a chart (e.g. pit-by-pit, pushback, 3d) or use plot.custom.");
      }
      const imageKey = storeCapturedPlot(dataUrl);
      const title = `PitOpt — ${targetView || S.view || "plot"}`;
      return ok({ imageKey, title, plot: targetView || S.view, renderedInChat: !!imageKey });
    },
  },

  "plot.custom": {
    kind: "read",
    title: "Generate a custom line, bar, or scatter chart PNG (supports dual Y-axis) directly inside AI Chat",
    params: {
      title: { type: "string", required: true, description: "Chart title." },
      type: { type: "string", enum: ["line", "bar", "scatter"], required: true, description: "Chart type: line, bar, or scatter." },
      x: { type: "array", items: {}, required: true, description: "X-axis labels or numeric values (max 500)." },
      y: { type: "array", items: { type: "number" }, required: true, description: "Primary Y-axis numeric values." },
      xLabel: { type: "string", required: false, description: "Optional X-axis title." },
      yLabel: { type: "string", required: false, description: "Optional primary Y-axis title." },
      y2: { type: "array", items: { type: "number" }, required: false, description: "Optional secondary Y-axis numeric values." },
      y2Label: { type: "string", required: false, description: "Optional secondary Y-axis title." },
    },
    async run(args) {
      if (!Array.isArray(args.x) || !Array.isArray(args.y) || !args.x.length || args.x.length !== args.y.length) {
        return fail('Arguments "x" and "y" must be non-empty arrays of equal length.');
      }
      if (args.x.length > 500) return fail('Maximum 500 data points allowed for plot.custom.');
      if (typeof args.title !== "string" || !args.title.trim()) return fail("Missing chart title.");
      if (!["line", "bar", "scatter"].includes(args.type)) return fail("Unknown chart type.");
      if (!args.y.every(Number.isFinite)) return fail("All y values must be finite numbers.");
      if (args.y2 != null && (!Array.isArray(args.y2) || args.y2.length !== args.x.length || !args.y2.every(Number.isFinite))) {
        return fail("y2 must match x length and contain finite numbers.");
      }
      const width = 820, height = 460;
      let dataUrl = null;
      try {
        const Plotly = await loadPlotly();
        const host = document.createElement("div");
        host.style.cssText = "position:fixed;left:-9999px;top:-9999px;width:820px;height:460px;";
        document.body.appendChild(host);
        try {
          const trace1 = {
            x: args.x,
            y: args.y,
            name: args.yLabel || "Series 1",
            type: args.type === "bar" ? "bar" : "scatter",
            mode: args.type === "scatter" ? "markers" : "lines+markers",
            marker: { color: "#08665a" },
          };
          const traces = [trace1];
          const layout = {
            title: String(args.title || "PitOpt Chart"),
            paper_bgcolor: "#ffffff",
            plot_bgcolor: "#ffffff",
            margin: { l: 64, r: Array.isArray(args.y2) ? 64 : 28, t: 48, b: 52 },
            xaxis: { title: args.xLabel || "" },
            yaxis: { title: args.yLabel || "" },
          };
          if (Array.isArray(args.y2) && args.y2.length === args.x.length) {
            traces.push({
              x: args.x,
              y: args.y2,
              name: args.y2Label || "Series 2",
              type: "scatter",
              mode: "lines+markers",
              yaxis: "y2",
              marker: { color: "#985322" },
            });
            layout.yaxis2 = { title: args.y2Label || "", overlaying: "y", side: "right" };
          }
          await Plotly.newPlot(host, traces, layout, { staticPlot: true });
          dataUrl = await Plotly.toImage(host, { format: "png", width, height });
          Plotly.purge(host);
        } finally {
          host.remove();
        }
      } catch {
        if (args.y2 != null) return fail("Dual-axis chart requires Plotly. Reload PitOpt and retry.");
        dataUrl = renderFallbackCanvasChart(args, width, height);
      }
      const imageKey = storeCapturedPlot(dataUrl);
      if (!imageKey) return fail("Failed to generate chart PNG image.");
      return ok({
        imageKey,
        title: String(args.title || "PitOpt Chart"),
        type: args.type,
        points: args.x.length,
        renderedInChat: true,
      });
    },
  },

  "workflow.autoReserve": {
    kind: "act",
    title: "Run guided reserve inspection: inspect active scenario KPIs, QA blockers, design status, and capture pit-by-pit chart",
    params: {},
    async run() {
      const summary = await COMMANDS["project.summary"].run({});
      const qa = await COMMANDS["qa.findings"].run({});
      const design = await COMMANDS["design.status"].run({});
      const shells = await COMMANDS["shells.table"].run({ limit: 15 });
      let chart = null;
      if (shells.ok && shells.data?.rows?.length) {
        const rows = shells.data.rows.filter((r) => !r.empty);
        const u = reportUnits(S.results), L = unitLabels(u);
        const curEn = u.currency ? `M ${u.currency}` : "M";
        const custom = await COMMANDS["plot.custom"].run({
          title: `${S.project || "PitOpt"} — Pit-by-Pit Ore & NPV`,
          type: "bar",
          x: rows.map((r) => `RF ${Number(r.rf).toFixed(2)}`),
          y: rows.map((r) => Number(matAmt(r, "ore", u) || 0) / 1e6),
          xLabel: "Revenue Factor",
          yLabel: `Ore (${L.matM})`,
          y2: rows.map((r) => Number(r.npv_avg ?? r.value ?? 0) / 1e6),
          y2Label: `NPV / Value (${curEn})`,
        });
        if (custom.ok) chart = custom.data;
      }
      return ok({
        summary: summary.data,
        qa: qa.data,
        design: design.data,
        imageKey: chart?.imageKey || null,
        title: chart?.title || "Pit-by-Pit Summary",
        renderedInChat: !!chart?.imageKey,
      });
    },
  },
};

function list() {
  return Object.entries(COMMANDS).map(([name, spec]) => ({
    name,
    kind: spec.kind,
    title: spec.title,
    params: spec.params,
  }));
}

async function run(name, args, opts) {
  if (typeof name !== "string" || !name.trim()) {
    return fail("Command name must be a non-empty string.");
  }
  const cleanName = name.trim();
  if (Object.prototype.hasOwnProperty.call(FORBIDDEN_REASONS, cleanName)) {
    return fail(FORBIDDEN_REASONS[cleanName], "Perform this decision directly in the UI.");
  }
  const cmd = Object.prototype.hasOwnProperty.call(COMMANDS, cleanName) ? COMMANDS[cleanName] : null;
  if (!cmd) {
    if (FORBIDDEN_PATTERNS.some((rx) => rx.test(cleanName))) {
      return fail(`Command "${cleanName}" is not permitted (PRD §4.2 human-click actions stay manual).`, "Perform this action directly in the UI.");
    }
    return fail(`Unknown or unsupported command: "${cleanName}".`, "Choose a command from PitOptCommands.list().");
  }

  let safeArgs = {};
  if (args !== undefined && args !== null) {
    if (!isPlainObject(args)) {
      return fail("Command arguments must be a plain JSON object.");
    }
    safeArgs = args;
  }

  if (safeArgs.raw !== undefined && typeof safeArgs.raw !== "boolean") {
    return fail('Argument "raw" must be a boolean.');
  }
  if (safeArgs.includeRaw !== undefined && typeof safeArgs.includeRaw !== "boolean") {
    return fail('Argument "includeRaw" must be a boolean.');
  }
  if ((safeArgs.raw === true || safeArgs.includeRaw === true) && !(opts && opts.allowRaw === true)) {
    return fail("Raw data access requires explicit user opt-in for this message.");
  }

  const allowedKeys = new Set([...Object.keys(cmd.params || {}), "raw", "includeRaw"]);
  for (const k of Object.keys(safeArgs)) {
    if (!allowedKeys.has(k)) {
      return fail(`Unexpected argument "${k}" for command "${cleanName}".`);
    }
  }

  return cmd.run(safeArgs);
}

const apiObj = Object.freeze({ list, run });
window.PitOptCommands = apiObj;
window.OrebitCommands = apiObj;

// Opt-in loopback Desktop MCP bridge poller (local mode only; never active in public demo).
const mcpClientId = `ui-${Math.random().toString(36).slice(2, 10)}`;
let mcpPolling = false;
let mcpAbort = null;

async function mcpPollLoop() {
  if (mcpPolling) return;
  mcpPolling = true;
  while (mcpPolling) {
    if (S.demoMode || document.body.classList.contains("demo")) {
      mcpPolling = false;
      break;
    }
    try {
      mcpAbort = new AbortController();
      const resp = await fetch(`/api/mcp/poll?client_id=${encodeURIComponent(mcpClientId)}&timeout=2.0`, {
        signal: mcpAbort.signal,
        cache: "no-store",
      });
      if (!resp.ok) {
        mcpPolling = false;
        break;
      }
      const data = await resp.json();
      if (!data?.enabled) {
        mcpPolling = false;
        break;
      }
      const job = data.job;
      if (!job || !job.id) continue;
      if (job.type === "list") {
        const cmds = list().map((c) => ({ name: c.name, kind: c.kind, description: c.title, params: c.params }));
        await fetch("/api/mcp/reply", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-PitOpt": "1" },
          body: JSON.stringify({ id: job.id, ok: true, result: cmds }),
        });
      } else if (job.type === "call") {
        let res = await run(job.name, job.arguments || {});
        const plot = window.__pitoptChatCapturedPlots?.[res.data?.imageKey];
        if (plot?.startsWith("data:image/png;base64,") && plot.length <= 6 * 1024 * 1024) {
          res._mcp_attachment = { mime: "image/png", data: plot.split(",", 2)[1] };
        } else if (res.data?.imageKey) {
          res = fail("PNG exceeds the MCP transfer limit. Use the plot in PitOpt.");
        }
        await fetch("/api/mcp/reply", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-PitOpt": "1" },
          body: JSON.stringify({ id: job.id, ok: true, result: { command: job.name, ...res } }),
        });
      }
    } catch (_err) {
      if (!mcpPolling) break;
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  mcpAbort = null;
}

function stopMcpBridge() {
  mcpPolling = false;
  if (mcpAbort) {
    try { mcpAbort.abort(); } catch (_e) { /* ignore */ }
    mcpAbort = null;
  }
}

async function syncMcpBridge() {
  if (S.demoMode || document.body.classList.contains("demo")) {
    stopMcpBridge();
    return false;
  }
  try {
    const resp = await fetch("/api/mcp/status", { cache: "no-store" });
    if (!resp.ok) return false;
    const st = await resp.json();
    if (st?.enabled) {
      mcpPollLoop();
      return true;
    }
    stopMcpBridge();
  } catch (_e) { /* offline / shutting down */ }
  return false;
}

window.PitOptMcp = Object.freeze({
  start: () => { if (!S.demoMode && !document.body.classList.contains("demo")) mcpPollLoop(); },
  stop: stopMcpBridge,
  sync: syncMcpBridge,
  isPolling: () => mcpPolling,
  clientId: mcpClientId,
});

setTimeout(() => {
  if (S.appVersion && !S.demoMode && !document.body.classList.contains("demo")) {
    syncMcpBridge();
  }
}, 800);
