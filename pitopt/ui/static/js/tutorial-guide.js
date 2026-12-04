// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// 5-step offline interactive Guided Reserve Estimation Tutorial (strict DOM construction, zero external CDN).
import { t } from "./i18n.js";

const STORAGE_KEY = "pitopt-tutorial-done";

const STEPS = [
  {
    route: "unggah",
    title: "Impor Model Blok & Topografi",
    body: "Mulai di layar Estimasi Cepat atau Pengaturan Lengkap. Unggah model blok CSV dan topografi DXF Anda, atau impor dataset sampel Orebit. Pastikan CRS, datum vertikal, dan ukuran blok terdeteksi benar.",
  },
  {
    route: "qa",
    title: "Audit QA Data & Blok Belum Terestimasi",
    body: "Buka QA Data untuk memeriksa apakah ada blok belum terestimasi (-999), kelas sumberdaya Inferred yang perlu dikecualikan, atau peringatan batas model sebelum menjalankan optimasi.",
  },
  {
    route: "parameter",
    title: "Konfirmasi Parameter Ekonomi & Geoteknik",
    body: "Tinjau biaya tambang, biaya proses, recovery, royalti, dan sudut lereng overall. Setiap nilai bawaan ditandai ASUMSI — ganti dengan angka studi Anda agar provenance tercatat jelas.",
  },
  {
    route: "ringkasan",
    title: "Optimasi Pit Final, Pushback & Jadwal",
    body: "Jalankan optimasi untuk menghasilkan shell bertingkat (RF), tinjau kurva Pit by Pit, pilih Revenue Factor pit final, lalu periksa strip ratio, NPV rencana, dan jadwal produksi per periode.",
  },
  {
    route: "ekspor",
    title: "Desain Detail, Verifikasi & Ekspor Laporan",
    body: "Hasilkan desain bench dan ramp di Desain Detail, pastikan status verifikasi nol pelanggaran (0/0/0), lalu ekspor paket DXF, Excel, PDF laporan, dan viewer 3D luring untuk tinjauan Competent Person.",
  },
];

let open = false;
let stepIdx = 0;
let cardEl = null;

function el(tag, attrs, text) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null) continue;
      if (k === "class") node.className = v;
      else node.setAttribute(k, String(v));
    }
  }
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderCard() {
  if (!open) {
    if (cardEl) { cardEl.remove(); cardEl = null; }
    return;
  }
  if (!cardEl) {
    cardEl = el("aside", { class: "pitopt-tut-card", role: "dialog", "aria-label": t("Panduan Estimasi Cadangan") });
    document.body.appendChild(cardEl);
  }
  while (cardEl.firstChild) cardEl.removeChild(cardEl.firstChild);

  const step = STEPS[stepIdx];
  const head = el("div", { class: "pitopt-tut-head" });
  head.appendChild(el("span", { class: "pitopt-tut-badge num" }, `${t("Langkah")} ${stepIdx + 1}/${STEPS.length}`));
  const closeBtn = el("button", { type: "button", class: "btn sm", "aria-label": t("Tutup panduan") }, "×");
  closeBtn.addEventListener("click", stop);
  head.appendChild(closeBtn);
  cardEl.appendChild(head);

  cardEl.appendChild(el("h3", { class: "pitopt-tut-title" }, t(step.title)));
  cardEl.appendChild(el("p", { class: "pitopt-tut-body" }, t(step.body)));

  const nav = el("div", { class: "pitopt-tut-actions" });
  const goBtn = el("button", { type: "button", class: "btn sm" }, t("Buka layar ini"));
  goBtn.addEventListener("click", () => { location.hash = `#/${step.route}`; });
  nav.appendChild(goBtn);

  const spacer = el("span", { class: "grow" });
  nav.appendChild(spacer);

  if (stepIdx > 0) {
    const prevBtn = el("button", { type: "button", class: "btn sm" }, t("Sebelumnya"));
    prevBtn.addEventListener("click", prev);
    nav.appendChild(prevBtn);
  }

  if (stepIdx < STEPS.length - 1) {
    const nextBtn = el("button", { type: "button", class: "btn primary sm" }, t("Berikutnya"));
    nextBtn.addEventListener("click", next);
    nav.appendChild(nextBtn);
  } else {
    const doneBtn = el("button", { type: "button", class: "btn primary sm" }, t("Selesai"));
    doneBtn.addEventListener("click", () => {
      try { localStorage.setItem(STORAGE_KEY, "1"); } catch { /* ignore */ }
      stop();
    });
    nav.appendChild(doneBtn);
  }

  cardEl.appendChild(nav);
}

export function start(initialStep = 0) {
  stepIdx = Math.max(0, Math.min(STEPS.length - 1, initialStep));
  open = true;
  renderCard();
}

export function stop() {
  open = false;
  renderCard();
}

export function next() {
  if (stepIdx < STEPS.length - 1) {
    stepIdx += 1;
    location.hash = `#/${STEPS[stepIdx].route}`;
    renderCard();
  }
}

export function prev() {
  if (stepIdx > 0) {
    stepIdx -= 1;
    location.hash = `#/${STEPS[stepIdx].route}`;
    renderCard();
  }
}

export function refreshI18n() {
  if (open) renderCard();
}

export function isOpen() {
  return open;
}

window.PitOptTutorial = { start, stop, next, prev, isOpen, refreshI18n, steps: STEPS.length };
