// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Application state: the projects, the selected scenario, its results and
// the parameter edits not yet run. Views read S and call the actions.
import { api, qs, clone } from "./util.js";

export const S = {
  projects: [], project: null, scenario: null,
  demoMode: false, demoRepoUrl: "https://github.com/ghoziankarami/pitopt", appVersion: "1.1.0",
  results: null, freshness: null, selectionVersion: 0, raw: null, cfg: null, error: null, loading: false,
  view: "ringkasan", draft: {}, ve: +localStorage.getItem("pitopt-ve") || 5, theme: localStorage.getItem("pitopt-theme") || "light",
  job: null, compare: {}, pendingFinal: null,
};
const listeners = new Set();
let selectionGeneration = 0;
export const subscribe = (fn) => listeners.add(fn);
export const notify = () => listeners.forEach((fn) => fn());

export async function loadProjects() {
  const [projects, meta] = await Promise.all([
    api("/api/projects"), api("/api/meta").catch(() => ({})),
  ]);
  S.demoMode = !!meta.demo;
  S.demoRepoUrl = meta.repo_url || S.demoRepoUrl;
  S.appVersion = meta.version || S.appVersion;
  S.projects = projects;
  if (!S.project && S.projects.length) {
    const saved = localStorage.getItem("pitopt-scenario-v2");
    const [p, s] = saved ? saved.split("/") : [];
    // demo: the showcase default wins; local/desktop: the user's last selection wins, the default only fills a first run
    const savedProject = S.projects.find((x) => x.id === p);
    const preferred = meta.demo
      ? S.projects.find((x) => x.id === meta.default_project && x.scenarios.some((sc) => sc.has_results))
      : !savedProject && S.projects.find((x) => x.id === meta.default_project);
    const proj = preferred || S.projects.find((x) => x.id === p) || S.projects.find((x) => x.scenarios.some((s2) => s2.has_results)) || S.projects[0];
    const sc = (!preferred && proj.scenarios.find((x) => x.id === s)) || proj.scenarios.find((x) => x.has_results) || proj.scenarios[0];
    await select(proj.id, sc.id);
  }
  notify();
}

export async function select(project, scenario) {
  const generation = ++selectionGeneration;
  S.selectionVersion = generation;
  S.freshness = null;
  S.project = project; S.scenario = scenario; S.loading = true; S.error = null; S.draft = {}; S.pendingFinal = null;
  S.cfg = null; S.raw = null; S.results = null; S.cfgError = null;
  localStorage.setItem("pitopt-scenario-v2", `${project}/${scenario}`);
  notify();
  try {
    const cfg = await api(`/api/config?${qs({ project, scenario })}`);
    if (generation !== selectionGeneration) return;
    S.cfg = cfg; S.raw = cfg.raw;
  } catch (e) {
    if (generation !== selectionGeneration) return;
    S.cfgError = e.message;
  }
  const meta = S.projects.find((p) => p.id === project)?.scenarios.find((s) => s.id === scenario);
  if (meta?.freshness?.status === "stale") { S.freshness = meta.freshness; S.error = meta.freshness.reason; }
  if (meta?.has_results !== false) {
    try {
      const results = await api(`/api/results?${qs({ project, scenario })}`);
      if (generation !== selectionGeneration) return;
      S.results = results; S.freshness = results.freshness;
    } catch (e) {
      if (generation !== selectionGeneration) return;
      S.error = e.message;
    }
  }
  S.loading = false;
  notify();
}

export async function refreshCurrent() { await loadProjects2(); await select(S.project, S.scenario); }
export async function loadProjects2() { S.projects = await api("/api/projects"); }

export async function loadCompare(ids) {
  for (const id of ids) {
    if (S.compare[id]) continue;
    const [p, s] = id.split("/");
    try { S.compare[id] = await api(`/api/results?${qs({ project: p, scenario: s })}`); } catch { S.compare[id] = null; }
  }
}
export function setTheme(t) {
  S.theme = t; document.documentElement.dataset.theme = t === "dark" ? "dark" : "";
  localStorage.setItem("pitopt-theme", t); notify();
}
export const scenarioMeta = () => {
  const p = S.projects.find((x) => x.id === S.project);
  return { project: p, scenario: p?.scenarios.find((x) => x.id === S.scenario) };
};
export const isChanged = () => Object.keys(S.draft).length > 0;
export function setDraft(path, value, original) {
  if (JSON.stringify(value) === JSON.stringify(original)) delete S.draft[path]; else S.draft[path] = value;
}

// 3D grids are large, so /api/results omits them; fetch once per loaded result when a 3D view needs them.
export async function ensureGrids3d() {
  const r = S.results;
  if (!r || r.grids3d || !r.has_grids3d) return r?.grids3d || null;
  r.grids3d = await api(`/api/grids3d?${qs({ project: S.project, scenario: S.scenario })}`);
  return r.grids3d;
}
