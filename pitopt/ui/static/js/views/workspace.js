// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Workspace Hub: cleanly separates real user reserve-estimation projects from bundled sample datasets.
import { S, select, loadProjects2, notify } from "../store.js";
import { A } from "../actions.js";
import { esc, api, toast } from "../util.js";
import { pageHead } from "./common.js";
import { t } from "../i18n.js";

function projectCard(p) {
  const active = p.id === S.project;
  const sc = p.scenarios.find((x) => x.has_results) || p.scenarios[0];
  const ranCount = p.scenarios.filter((x) => x.has_results).length;
  return `<div class="ws-card ${active ? "active" : ""}">
    <div class="row" style="gap:8px;align-items:flex-start">
      <div class="grow">
        <div style="font-weight:600;font-size:14px">${esc(p.title || p.id)}</div>
        <div class="xs muted num" style="margin-top:2px"><span>projects/${esc(p.id)}</span> · <span>${p.scenarios.length} skenario (${ranCount} selesai)</span></div>
      </div>
      ${active ? `<span class="pill ok">Aktif</span>` : ""}
    </div>
    <div class="row" style="margin-top:12px;gap:8px;flex-wrap:wrap">
      <button class="btn ${active ? "" : "primary"}" data-act="wsOpen" data-p="${esc(p.id)}" data-s="${esc(sc?.id || "project")}">${active ? "Buka Ringkasan" : "Buka Proyek"}</button>
      <button class="btn" data-act="wsOpenParams" data-p="${esc(p.id)}" data-s="${esc(sc?.id || "project")}">Parameter</button>
    </div>
  </div>`;
}

export function render() {
  const userProjects = S.projects.filter((p) => p.kind === "user");
  const sampleProjects = S.projects.filter((p) => p.kind !== "user");
  const actions = S.demoMode
    ? `<button class="btn primary" data-act="tutorial">Panduan Estimasi Cadangan</button>`
    : `<div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn" data-act="tutorial">Panduan Estimasi Cadangan</button><a class="btn primary" href="#/unggah" data-go="unggah">+ Proyek Baru (CSV/DXF)</a></div>`;

  const userSection = S.demoMode
    ? `<div class="card" style="margin-bottom:16px">
        <div class="cardhead"><h2>Proyek Web Workspace</h2><span class="lbl">studi kasus baca-saja</span></div>
        <p class="small muted" style="margin:0">Workspace web ini menampilkan dataset studi kasus terverifikasi. Untuk memproses model blok dan DXF Anda sendiri, gunakan aplikasi desktop PitOpt lokal.</p>
      </div>`
    : `<div class="card" style="margin-bottom:16px">
        <div class="cardhead"><h2>Proyek Estimasi Cadangan Saya</h2><span class="lbl">${userProjects.length} proyek lokal</span></div>
        ${userProjects.length
          ? `<div class="ws-grid">${userProjects.map(projectCard).join("")}</div>`
          : `<div class="empty" style="padding:24px">Belum ada proyek cadangan milik Anda. Unggah model blok CSV dan topografi DXF untuk memulai estimasi cadangan lokal.<div style="margin-top:12px"><a class="btn primary" href="#/unggah" data-go="unggah">Buat Proyek Pertama →</a></div></div>`}
      </div>`;

  const sampleSection = `<div class="card" style="margin-bottom:16px">
    <div class="cardhead"><h2>Pustaka Dataset Sampel</h2><span class="lbl">referensi sintetis CC BY 4.0</span></div>
    <p class="small muted" style="margin:0 0 12px">Dataset sampel terpisah dari proyek cadangan Anda. Gunakan untuk belajar alur kerja atau memverifikasi solver sebelum memakai data tambang riil.</p>
    <div class="ws-grid">${sampleProjects.map(projectCard).join("")}</div>
    ${S.demoMode ? "" : `<div class="row" style="margin-top:14px;gap:8px;flex-wrap:wrap;padding-top:12px;border-top:1px solid var(--line)">
      <span class="small muted grow">Sinkronkan dataset referensi langsung dari Orebit Datasets (verifikasi SHA-256):</span>
      <button class="btn" data-act="wsImportDataset" data-v="openpit_gold">Impor Emas Open-Pit (Au-Ag)</button>
      <button class="btn" data-act="wsImportDataset" data-v="openpit_nickel">Impor Nikel Laterit (Ni-Co)</button>
    </div>`}
  </div>`;

  const guideSection = `<div class="card">
    <div class="cardhead"><h2>Alur Kerja Estimasi Cadangan</h2><span class="lbl">panduan interaktif luring</span></div>
    <p class="small muted" style="margin:0 0 12px">Ikuti panduan terstruktur dari impor model blok CSV/DXF, audit QA dan asumsi geoteknik, optimasi pit final, hingga desain bench-ramp dan ekspor laporan Competent Person.</p>
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <button class="btn primary" data-act="tutorial">Mulai Panduan Interaktif</button>
      <a class="btn" href="#/qa" data-go="qa">Buka QA Data</a>
      <a class="btn" href="#/ekspor" data-go="ekspor">Buka Ekspor Laporan</a>
    </div>
  </div>`;

  return `<div class="page">${pageHead("Workspace Proyek", "pisahkan proyek cadangan riil Anda dari pustaka dataset sampel", actions)}${userSection}${sampleSection}${guideSection}</div>`;
}

A.wsOpen = async (el) => {
  const p = el.dataset.p, s = el.dataset.s;
  if (p) await select(p, s);
  location.hash = "#/ringkasan";
};

A.wsOpenParams = async (el) => {
  const p = el.dataset.p, s = el.dataset.s;
  if (p) await select(p, s);
  location.hash = "#/parameter";
};

A.wsImportDataset = async (el) => {
  const id = el.dataset.v;
  if (!id || S.demoMode) return;
  el.disabled = true;
  try {
    const res = await api("/api/datasets/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    await loadProjects2();
    await select(res.project || id, res.scenario || "project");
    toast(t("Dataset Orebit berhasil diimpor dan diverifikasi SHA-256."));
    notify();
  } catch (e) {
    toast(e.message);
  } finally {
    el.disabled = false;
  }
};
