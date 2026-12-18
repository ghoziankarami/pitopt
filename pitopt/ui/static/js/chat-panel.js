// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Optional user-endpoint AI chat drawer (`window.PitOptChat`) with GeoSuite v3.3.0 parity:
// Off by default, zero network calls at boot or before consent, single-host CSP,
// 1-click OpenRouter Free AI (OAuth PKCE S256), loopback local proxy fallback for Ollama,
// multimodal image & CSV/DXF attachments, inline PNG plot cards, safe DOM Markdown rendering,
// multi-turn history, wire-safe tool names (`toWireName`), and strict DOM element construction only.
import { t } from "./i18n.js";
import { S } from "./store.js";

const KEY_ENABLED = "pitopt.aiChat.enabled.v1";
const KEY_ORIGIN = "pitopt.aiChat.cspOrigin.v1";
const KEY_ENDPOINT = "pitopt.aiChat.endpoint.v1";
const KEY_MODEL = "pitopt.aiChat.model.v1";
const KEY_REMEMBER = "pitopt.aiChat.rememberKey.v1";
const KEY_APIKEY = "pitopt.aiChat.apiKey.v1"; // pragma: allowlist secret
const KEY_REOPEN = "pitopt.aiChat.reopenOnce.v1";
const KEY_PKCE_VERIFIER = "pitopt.aiChat.pkceVerifier.v1";

const OPENROUTER_ORIGIN = "https://openrouter.ai";
const OPENROUTER_AUTH_URL = "https://openrouter.ai/auth";
const OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions";
const OPENROUTER_FREE_MODEL = "openrouter/free";

const MAX_TOOL_TURNS = 8;
const MAX_HISTORY = 10;
const MAX_IMG_BYTES = 4 * 1024 * 1024;
const MAX_IMGS = 3;

const PRESETS = [
  { id: "ollama", label: "Ollama", endpoint: "http://127.0.0.1:11434/v1/chat/completions", model: "qwen2.5:7b" },
  { id: "lmstudio", label: "LM Studio", endpoint: "http://127.0.0.1:1234/v1/chat/completions", model: "local-model" },
  { id: "openai", label: "OpenAI", endpoint: "https://api.openai.com/v1/chat/completions", model: "gpt-4o-mini" },
  { id: "openrouter", label: "OpenRouter (Free)", endpoint: OPENROUTER_ENDPOINT, model: OPENROUTER_FREE_MODEL },
];

const PROMPT_CHIPS = [
  "Ringkas KPI pit final, NPV rencana, dan status verifikasi",
  "Temuan BLOCKED atau peringatan apa saja di QA dan Desain Detail?",
  "Bandingkan tabel shell pit-by-pit dan pemilihan RF pit final",
  "Ringkas jadwal periode, pushback, dan asumsi ekonomi",
];

let inMemoryApiKey = "";
let sessionConsent = false;
let customMode = false;
let isOpen = false;
let isSending = false;
let openerEl = null;
let ui = null;
let pkceStatusMsg = "";
const transcript = [];
const history = [];
let pendingFiles = [];
let pendingImages = [];

function lsGet(k) {
  try { return localStorage.getItem(k); } catch { return null; }
}
function lsSet(k, v) {
  try { localStorage.setItem(k, String(v)); } catch {}
}
function lsRemove(k) {
  try { localStorage.removeItem(k); } catch {}
}

// Enforce memory-only API key at boot unless explicitly opted in.
if (lsGet(KEY_REMEMBER) === "1") {
  inMemoryApiKey = lsGet(KEY_APIKEY) || "";
} else {
  lsRemove(KEY_APIKEY);
}

function tr(idText, vars) {
  let out = t(idText);
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      out = out.replaceAll("{" + k + "}", String(v));
    }
  }
  return out;
}

const INVALID_URL_ID = "Gunakan URL https:// atau loopback http://{loopback} / http://localhost tanpa kredensial atau wildcard.";

function base64Url(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function generatePkcePair() {
  const raw = new Uint8Array(32);
  crypto.getRandomValues(raw);
  const verifier = base64Url(raw);
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return { verifier, challenge: base64Url(new Uint8Array(digest)) };
}

async function startOpenRouterPkce() {
  if (!window.crypto || !window.crypto.subtle || typeof location === "undefined" || !/^https?:$/.test(location.protocol)) {
    pkceStatusMsg = tr("Masuk satu klik OpenRouter memerlukan akses melalui https:// atau localhost.");
    syncUiState();
    return;
  }
  try {
    const { verifier, challenge } = await generatePkcePair();
    try {
      sessionStorage.setItem(KEY_PKCE_VERIFIER, verifier);
      sessionStorage.setItem(KEY_REOPEN, "1");
    } catch {}
    lsSet(KEY_ENABLED, "1");
    lsSet(KEY_ORIGIN, OPENROUTER_ORIGIN);
    lsSet(KEY_ENDPOINT, OPENROUTER_ENDPOINT);
    lsSet(KEY_MODEL, OPENROUTER_FREE_MODEL);
    const callbackUrl = location.origin + location.pathname;
    const authUrl = OPENROUTER_AUTH_URL +
      "?callback_url=" + encodeURIComponent(callbackUrl) +
      "&code_challenge=" + encodeURIComponent(challenge) +
      "&code_challenge_method=S256";
    window.location.assign(authUrl);
  } catch (err) {
    pkceStatusMsg = tr("Gagal memulai koneksi OpenRouter:") + " " + (err?.message || String(err));
    syncUiState();
  }
}

async function handlePkceCallback() {
  if (typeof location === "undefined" || !location.search) return false;
  const params = new URLSearchParams(location.search);
  const code = params.get("code");
  if (!code) return false;
  let verifier = null;
  try {
    verifier = sessionStorage.getItem(KEY_PKCE_VERIFIER);
    sessionStorage.removeItem(KEY_PKCE_VERIFIER);
  } catch {}
  params.delete("code");
  const qsStr = params.toString();
  try {
    window.history.replaceState(null, "", location.pathname + (qsStr ? "?" + qsStr : "") + location.hash);
  } catch {}
  if (!verifier) return false;
  const origin = activeCspOrigin();
  if (!origin || !isOriginAllowed(origin)) {
    pkceStatusMsg = tr("Callback masuk diblokir: host yang disetujui belum aktif.");
    open(null);
    return true;
  }
  open(null);
  pkceStatusMsg = tr("Menyelesaikan koneksi AI gratis...");
  syncUiState();
  try {
    const res = await fetch(origin + "/api/v1/auth/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, code_verifier: verifier, code_challenge_method: "S256" }),
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    if (!data || typeof data.key !== "string" || !data.key.trim()) {
      throw new Error(tr("Penyedia tidak mengembalikan kunci API."));
    }
    inMemoryApiKey = data.key.trim();
    if (ui) {
      ui.apiKeyInput.value = inMemoryApiKey;
      if (ui.rememberBox.checked) {
        lsSet(KEY_REMEMBER, "1");
        lsSet(KEY_APIKEY, inMemoryApiKey);
      }
    }
    pkceStatusMsg = tr("AI gratis terhubung (kunci disimpan di memori saja). Centang persetujuan di bawah untuk mulai.");
  } catch (err) {
    pkceStatusMsg = tr("Gagal menyelesaikan koneksi AI gratis:") + " " + (err?.message || String(err));
  }
  syncUiState();
  return true;
}

function validateEndpointUrl(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return { ok: false, empty: true, reason: "" };
  if (/[\s;,*'"\\]/.test(trimmed)) {
    return { ok: false, empty: false, reason: tr(INVALID_URL_ID, { loopback: "127.0.0.1" }) };
  }
  let u;
  try {
    u = new URL(trimmed);
  } catch {
    return { ok: false, empty: false, reason: tr(INVALID_URL_ID, { loopback: "127.0.0.1" }) };
  }
  if (u.username || u.password || !u.origin || u.origin === "null" || /[\s;,*'"\\]/.test(u.origin)) {
    return { ok: false, empty: false, reason: tr(INVALID_URL_ID, { loopback: "127.0.0.1" }) };
  }
  const isHttps = u.protocol === "https:";
  const isLoopbackHttp = u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost");
  if (!isHttps && !isLoopbackHttp) {
    return { ok: false, empty: false, reason: tr(INVALID_URL_ID, { loopback: "127.0.0.1" }) };
  }
  u.pathname = u.pathname.replace(/\/v1\/?$/, "/v1/chat/completions");
  return { ok: true, href: u.href, origin: u.origin, isLoopback: isLoopbackHttp };
}

function selfOrigin() {
  if (typeof window.location === "object" && window.location.origin && window.location.origin !== "null") {
    return window.location.origin;
  }
  return null;
}

function activeCspOrigin() {
  return (typeof window.__PITOPT_CSP_CHAT_ORIGIN__ === "string" && window.__PITOPT_CSP_CHAT_ORIGIN__)
    ? window.__PITOPT_CSP_CHAT_ORIGIN__
    : null;
}

function isOriginAllowed(origin) {
  if (!origin || origin === "null") return false;
  const self = selfOrigin();
  const csp = activeCspOrigin();
  return (self !== null && origin === self) || (csp !== null && origin === csp);
}

function isChatActive() {
  return lsGet(KEY_ENABLED) === "1" && !!activeCspOrigin();
}

function syncHeaderBtn() {
  const btn = document.getElementById("pitoptAiHeaderBtn");
  if (!btn) return;
  btn.classList.toggle("is-active", isChatActive());
  btn.setAttribute("aria-expanded", isOpen ? "true" : "false");
}

window.__pitoptSyncAiHeaderBtn = syncHeaderBtn;

function el(tag, attrs, text) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null) continue;
      if (k === "className") node.className = v;
      else if (k === "type" || k === "id" || k === "placeholder" || k === "value" || k === "autocomplete") node[k] = v;
      else node.setAttribute(k, String(v));
    }
  }
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

const toWireName = (n) => String(n || "").replace(/\./g, "_");

function buildToolsPayload() {
  if (!window.PitOptCommands || typeof window.PitOptCommands.list !== "function") {
    return { tools: [], wireToCmd: new Map() };
  }
  const wireToCmd = new Map();
  const tools = window.PitOptCommands.list().map((cmd) => {
    const properties = {};
    const required = [];
    const params = cmd.params || {};
    for (const [pName, spec] of Object.entries(params)) {
      const prop = { type: spec.type || "string" };
      if (spec.type === "array") prop.items = spec.items || {};
      if (spec.description) prop.description = spec.description;
      if (Array.isArray(spec.enum)) prop.enum = spec.enum.slice();
      properties[pName] = prop;
      if (spec.required) required.push(pName);
    }
    const wire = toWireName(cmd.name);
    wireToCmd.set(wire, cmd.name);
    return {
      type: "function",
      function: {
        name: wire,
        description: `[${cmd.kind}] ${cmd.title || cmd.name}`,
        parameters: {
          type: "object",
          properties,
          required,
        },
      },
    };
  });
  return { tools, wireToCmd };
}

async function gatherSummaryContext() {
  if (!window.PitOptCommands || typeof window.PitOptCommands.run !== "function") return {};
  const names = new Set((window.PitOptCommands.list() || []).map((c) => c.name));
  const ctx = {};
  for (const cmdName of ["project.summary", "qa.findings", "design.status", "params.summary"]) {
    if (!names.has(cmdName)) continue;
    ctx[cmdName] = await window.PitOptCommands.run(cmdName, {});
  }
  return ctx;
}

function appendInline(parent, text) {
  const rx = /(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)/g;
  let last = 0;
  let m;
  while ((m = rx.exec(text))) {
    if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    const tok = m[0];
    const k = tok.startsWith("**") ? 2 : 1;
    const node = document.createElement(k === 2 ? "strong" : tok[0] === "*" ? "em" : "code");
    node.textContent = tok.slice(k, -k);
    parent.appendChild(node);
    last = rx.lastIndex;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}

function renderMarkdown(text) {
  const root = el("div", { className: "pitopt-chat-md" });
  const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
  const ce = document.createElement.bind(document);
  const isTbl = (j) => j + 1 < lines.length && /^\|.*\|$/.test(lines[j].trim()) && /^\|[\s:|-]+\|$/.test(lines[j + 1].trim());
  const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length;) {
    const ln = lines[i];
    const trm = ln.trim();
    if (!trm) { i++; continue; }
    if (trm.startsWith("```")) {
      i++;
      const codeLines = [];
      while (i < lines.length && !lines[i].trim().startsWith("```")) codeLines.push(lines[i++]);
      if (i < lines.length) i++;
      const pre = ce("pre");
      const cd = ce("code");
      cd.textContent = codeLines.join("\n");
      pre.appendChild(cd);
      root.appendChild(pre);
      continue;
    }
    if (isTbl(i)) {
      const tbl = el("table", { className: "pitopt-chat-tbl" });
      const thd = ce("thead");
      const thr = ce("tr");
      const tbd = ce("tbody");
      const wrap = el("div", { className: "pitopt-chat-tbl-wrap" });
      for (const h of cells(lines[i])) {
        const th = ce("th");
        appendInline(th, h);
        thr.appendChild(th);
      }
      thd.appendChild(thr);
      tbl.append(thd, tbd);
      i += 2;
      while (i < lines.length && /^\|.*\|$/.test(lines[i].trim())) {
        const rowEl = ce("tr");
        for (const v of cells(lines[i++])) {
          const td = ce("td");
          appendInline(td, v);
          rowEl.appendChild(td);
        }
        tbd.appendChild(rowEl);
      }
      wrap.appendChild(tbl);
      root.appendChild(wrap);
      continue;
    }
    const hm = ln.match(/^#{1,4}\s+(.+)$/);
    const ulm = !hm && /^[-*]\s+/.test(ln);
    const olm = !hm && !ulm && /^\d+\.\s+/.test(ln);
    if (hm) {
      const h = ce("h4");
      appendInline(h, hm[1].trim());
      root.appendChild(h);
      i++;
      continue;
    }
    if (ulm || olm) {
      const lst = ce(ulm ? "ul" : "ol");
      const rx = ulm ? /^[-*]\s+/ : /^\d+\.\s+/;
      while (i < lines.length && rx.test(lines[i])) {
        const li = ce("li");
        appendInline(li, lines[i++].replace(rx, ""));
        lst.appendChild(li);
      }
      root.appendChild(lst);
      continue;
    }
    const p = ce("p");
    let first = true;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith("```") &&
      !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+)/.test(lines[i]) &&
      !isTbl(i)
    ) {
      if (!first) p.appendChild(ce("br"));
      appendInline(p, lines[i++]);
      first = false;
    }
    root.appendChild(p);
  }
  return root;
}

function renderAttachments() {
  if (!ui) return;
  const bar = ui.attachBar;
  bar.replaceChildren();
  bar.hidden = !pendingFiles.length && !pendingImages.length;
  const addRm = (fn) => {
    const b = el("button", { type: "button", "aria-label": tr("Hapus lampiran") }, "×");
    b.addEventListener("click", fn);
    return b;
  };
  pendingImages.forEach((im, idx) => {
    const chip = el("span", { className: "pitopt-chat-attach-chip" });
    const img = el("img", { className: "pitopt-chat-thumb", alt: im.name });
    img.src = im.url;
    chip.append(img, document.createTextNode(im.name), addRm(() => {
      pendingImages.splice(idx, 1);
      renderAttachments();
      syncUiState();
    }));
    bar.appendChild(chip);
  });
  pendingFiles.forEach((f, idx) => {
    const chip = el("span", { className: "pitopt-chat-attach-chip" }, f.file.name + (f.rows != null ? ` (${f.rows})` : ""));
    chip.appendChild(addRm(() => {
      pendingFiles.splice(idx, 1);
      window.__pitoptChatFiles = pendingFiles.map((x) => x.file);
      renderAttachments();
      syncUiState();
    }));
    bar.appendChild(chip);
  });
}

async function handleFileSelect(fileList) {
  let addedData = false;
  for (const file of Array.from(fileList || [])) {
    if (/^image\/(png|jpeg|webp)$/i.test(file.type) || /\.(png|jpe?g|webp)$/i.test(file.name)) {
      if (pendingImages.length >= MAX_IMGS || file.size > MAX_IMG_BYTES) continue;
      const url = await new Promise((res, rej) => {
        const r = new FileReader();
        r.onload = () => res(String(r.result || ""));
        r.onerror = rej;
        r.readAsDataURL(file);
      }).catch(() => "");
      if (url) pendingImages.push({ name: file.name, url });
    } else if (/\.(csv|dxf|txt)$/i.test(file.name)) {
      let cols = [];
      let rows = null;
      if (/\.(csv|txt)$/i.test(file.name)) {
        const sample = await file.slice(0, 65536).text().catch(() => "");
        const lines = sample.split(/\r?\n/).filter((l) => l.trim() && !l.trim().startsWith("#"));
        cols = lines[0] ? lines[0].split(",").map((c) => c.trim().replace(/^"|"$/g, "")).slice(0, 20) : [];
        rows = Math.max(0, lines.length - 1);
      }
      pendingFiles.push({ file, cols, rows });
      addedData = true;
    }
  }
  if (addedData) window.__pitoptChatFiles = pendingFiles.map((x) => x.file);
  renderAttachments();
  syncUiState();
}

function renderMessages() {
  if (!ui) return;
  const box = ui.messagesBox;
  box.replaceChildren();
  if (!transcript.length && !isSending) {
    box.appendChild(
      el("p", { className: "pitopt-chat-empty" }, tr("Nonaktif secara bawaan. Atur endpoint kompatibel OpenAI Anda sendiri di atas; tidak ada server AI PitOpt yang dipakai.")),
    );
    return;
  }
  for (const item of transcript) {
    const card = el("div", { className: "pitopt-chat-msg", "data-chat-role": item.role });
    const head = el("div", { className: "pitopt-chat-msg-head" });
    const badgeText = item.role === "tool-result"
      ? tr("Data terverifikasi PitOpt")
      : item.role === "model"
        ? tr("Keluaran model")
        : tr("Anda");
    head.appendChild(el("span", { className: "pitopt-chat-role-badge" }, badgeText));
    if (item.toolName) {
      const mark = item.ok === true ? " ✓" : item.ok === false ? " ✗" : "";
      head.appendChild(el("span", null, item.toolName + mark));
    }
    card.appendChild(head);
    if (item.files?.length) {
      const fRow = el("div", { className: "pitopt-chat-attach-bar" });
      item.files.forEach((fn) => fRow.appendChild(el("span", { className: "pitopt-chat-attach-chip" }, fn)));
      card.appendChild(fRow);
    }
    if (item.images?.length) {
      const tRow = el("div", { className: "pitopt-chat-msg-thumbs" });
      item.images.forEach((im) => {
        const img = el("img", { alt: im.name || "image" });
        img.src = im.url;
        tRow.appendChild(img);
      });
      card.appendChild(tRow);
    }
    if (item.plotImage?.url) {
      const pCard = el("div", { className: "pitopt-chat-plot-card" });
      const img = el("img", { className: "pitopt-chat-plot-img", alt: item.plotImage.title || "PitOpt chart" });
      img.src = item.plotImage.url;
      const foot = el("div", { className: "pitopt-chat-plot-foot" });
      const cap = el("span", null, item.plotImage.title || "Plot");
      const fname = String(item.plotImage.title || "pitopt-plot").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-|-$/g, "") || "pitopt-plot";
      const dl = el("a", { className: "pitopt-chat-btn", href: item.plotImage.url, download: fname + ".png" }, tr("Unduh PNG"));
      foot.append(cap, dl);
      pCard.append(img, foot);
      card.appendChild(pCard);
    }
    if (item.pdf) {
      card.appendChild(el("a", {
        className: "pitopt-chat-btn",
        href: "data:application/pdf;base64," + item.pdf.data,
        download: item.pdf.name,
      }, tr("Unduh PDF")));
    }
    if (item.text) {
      card.appendChild(item.role === "model" ? renderMarkdown(item.text) : el("p", { className: "pitopt-chat-msg-body" }, item.text));
    }
    if (item.jsonText) {
      const det = el("details", { className: "pitopt-chat-json-details" });
      det.append(el("summary", null, "JSON"), el("pre", { className: "pitopt-chat-msg-json" }, item.jsonText));
      card.appendChild(det);
    }
    box.appendChild(card);
  }
  if (isSending) {
    box.appendChild(el("div", { id: "pitoptChatThinking", className: "pitopt-chat-thinking" }, tr("Sedang berpikir...")));
  }
  box.scrollTop = box.scrollHeight;
}

function syncUiState() {
  if (!ui) return;
  const active = isChatActive();
  ui.titleEl.textContent = tr("Chat AI");
  ui.panel.setAttribute("aria-label", tr("Panel Chat AI"));
  ui.closeBtn.setAttribute("aria-label", tr("Tutup"));
  ui.clearBtn.textContent = tr("Bersihkan");
  ui.clearBtn.hidden = !transcript.length;
  ui.disableBtn.textContent = tr("Nonaktifkan");
  ui.disableBtn.hidden = !active && !lsGet(KEY_ENABLED);
  ui.statusBadge.textContent = active ? tr("Aktif") : tr("Mati");
  ui.statusBadge.className = "pitopt-ai-badge" + (active ? " on" : "");

  ui.configSummary.textContent = tr("Endpoint & kunci");
  ui.freeTitle.textContent = tr("Coba AI gratis dalam satu klik");
  ui.freeDesc.textContent = tr("Daftar gratis di OpenRouter dan hubungkan otomatis. Tidak perlu salin kunci API manual; memakai model gratis dan kunci hanya disimpan di memori.");
  ui.freeBtn.textContent = tr("Hubungkan AI Gratis (OpenRouter)");
  ui.freeStatus.textContent = pkceStatusMsg;
  ui.freeStatus.hidden = !pkceStatusMsg;

  ui.presetsLabel.textContent = tr("Preset penyedia cepat");
  const epVal = ui.endpointInput.value.trim();
  const modVal = ui.modelInput.value.trim();
  const isFixedPreset = PRESETS.some((p) => epVal === p.endpoint && modVal === p.model);
  const isCustomActive = customMode || (!!epVal && !isFixedPreset);
  for (const item of ui.presetBtns) {
    item.btn.classList.toggle("is-active", !customMode && epVal === item.spec.endpoint && modVal === item.spec.model);
  }
  ui.customBtn.textContent = tr("Kustom");
  ui.customBtn.classList.toggle("is-active", isCustomActive);
  ui.customHint.textContent = tr("Endpoint /{ver}/chat/completions kompatibel OpenAI; origin HTTPS harus mengaktifkan CORS browser.", { ver: "v1" });
  ui.customHint.hidden = !isCustomActive;

  ui.chipsLabel.textContent = tr("Saran pertanyaan");
  for (const item of ui.chipBtns) {
    item.btn.textContent = tr(item.idText);
  }

  ui.endpointLabel.textContent = tr("URL Endpoint");
  ui.endpointInput.placeholder = "http://127.0.0.1:11434/v1/chat/completions";
  ui.modelLabel.textContent = tr("Model");
  ui.modelInput.placeholder = "openrouter/free / qwen2.5:7b / gpt-4o-mini";
  ui.apiKeyLabel.textContent = tr("Kunci API (opsional)");
  ui.apiKeyInput.placeholder = tr("Hanya disimpan di memori secara bawaan");
  ui.rememberText.textContent = tr("Ingat kunci API di perangkat ini");
  ui.includeRawText.textContent = tr("Izinkan baris mentah untuk pesan ini");
  ui.attachBtn.title = tr("Lampirkan CSV, DXF, atau gambar");
  ui.attachBtn.setAttribute("aria-label", tr("Lampirkan CSV, DXF, atau gambar"));
  ui.inputLabel.textContent = tr("Pesan");
  ui.promptInput.placeholder = tr("Tanyakan tentang pit, jadwal, QA, atau jalankan perintah PitOptCommands…");
  ui.sendBtn.textContent = isSending ? tr("Mengirim…") : tr("Kirim");

  const check = validateEndpointUrl(ui.endpointInput.value);
  const allowed = check.ok && isOriginAllowed(check.origin);
  const displayOrigin = check.ok ? check.origin : "—";

  ui.configErr.textContent = (!check.ok && !check.empty) ? check.reason : "";
  ui.configErr.hidden = !(!check.ok && !check.empty);

  const setBanner = (show, okState, text, allowText, showAllow, showReload) => {
    ui.cspBanner.hidden = !show;
    ui.cspBanner.className = "pitopt-chat-banner" + (okState ? " ok" : "");
    if (text) ui.cspBannerText.textContent = text;
    if (allowText) ui.allowHostBtn.textContent = allowText;
    ui.allowHostBtn.hidden = !showAllow;
    ui.reloadBtn.hidden = !showReload;
  };
  if (check.empty) {
    setBanner(true, false, tr("Pilih preset atau isi URL endpoint Anda, lalu izinkan host tersebut untuk mengaktifkan chat."), tr("Aktifkan Chat"), true, false);
  } else if (check.ok && !allowed) {
    setBanner(true, false, tr("CSP memblokir {origin}. Izinkan hanya satu host ini dan muat ulang untuk mengaktifkan chat?", { origin: check.origin }), tr("Izinkan host & muat ulang"), true, false);
  } else if (activeCspOrigin() && lsGet(KEY_ENABLED) !== "1") {
    ui.reloadBtn.textContent = tr("Muat ulang sekarang");
    setBanner(true, false, tr("Chat dinonaktifkan. Muat ulang halaman untuk memulihkan CSP bawaan hanya-'self'."), null, false, true);
  } else if (allowed) {
    setBanner(true, true, tr("CSP aktif untuk satu host: {origin}", { origin: check.origin }), null, false, false);
  } else {
    setBanner(false, false, "", "", false, false);
  }

  ui.disclosure.classList.toggle("is-consented", !!sessionConsent);
  ui.disclosureTitle.textContent = tr("Sebelum kirim pertama — data dikirim ke {origin}:", { origin: displayOrigin });
  ui.disclosureItems[0].textContent = tr("Tujuan host: {origin}", { origin: displayOrigin });
  ui.disclosureItems[1].textContent = tr("Teks pesan Anda");
  ui.disclosureItems[2].textContent = tr("Ringkasan JSON skenario aktif dari PitOptCommands (hanya ringkasan — tanpa baris blok CSV mentah)");
  ui.disclosureItems[3].textContent = tr("Definisi alat PitOptCommands yang tersedia");
  ui.consentText.textContent = tr("Saya memahami dan menyetujui pengiriman data ini ke {origin}.", { origin: displayOrigin });

  ui.sendBtn.disabled = isSending || !sessionConsent || !allowed;
  renderMessages();
  syncHeaderBtn();
}

function hasOpenModalDialog() {
  if (document.getElementById("modal")) return true;
  return Array.from(document.querySelectorAll('[role="dialog"][aria-modal="true"]')).some((d) => {
    if (d.inert || d.closest("[inert]") || d.hasAttribute("hidden")) return false;
    const st = getComputedStyle(d);
    if (st.display === "none" || st.visibility === "hidden") return false;
    const r = d.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
}

function ensurePanel() {
  if (ui) return ui;
  const panel = el("aside", {
    id: "pitoptChatPanel",
    className: "pitopt-chat-panel",
    role: "complementary",
    hidden: "",
  });

  const head = el("div", { className: "pitopt-chat-head" });
  const titleEl = el("h2", { id: "pitoptChatTitle" });
  const statusBadge = el("span", { id: "pitoptChatStatusBadge", className: "pitopt-ai-badge" });
  const headActs = el("div", { className: "pitopt-chat-head-acts" });
  const clearBtn = el("button", { type: "button", id: "pitoptChatClearBtn", className: "pitopt-chat-btn", hidden: "" });
  const disableBtn = el("button", { type: "button", id: "pitoptChatDisableBtn", className: "pitopt-chat-btn" });
  const closeBtn = el("button", { type: "button", id: "pitoptChatCloseBtn", className: "pitopt-chat-btn pitopt-chat-close" }, "×");
  headActs.append(clearBtn, disableBtn, closeBtn);
  head.append(titleEl, statusBadge, headActs);

  const body = el("div", { className: "pitopt-chat-body" });

  const configDetails = el("details", { id: "pitoptChatConfig", className: "pitopt-chat-config", open: "" });
  const configSummary = el("summary");
  const form = el("div", { className: "pitopt-chat-form" });

  const freeCard = el("div", { id: "pitoptChatFreeCard", className: "pitopt-chat-free-card" });
  const freeTitle = el("strong", { className: "pitopt-chat-free-title" });
  const freeDesc = el("p", { className: "pitopt-chat-free-desc" });
  const freeBtn = el("button", { type: "button", id: "pitoptChatFreeConnectBtn", className: "pitopt-chat-btn primary" });
  const freeStatus = el("p", { id: "pitoptChatFreeStatus", className: "pitopt-chat-hint", role: "status", hidden: "" });
  freeBtn.addEventListener("click", () => { startOpenRouterPkce(); });
  freeCard.append(freeTitle, freeDesc, freeBtn, freeStatus);

  const presetsWrap = el("div", { className: "pitopt-chat-presets" });
  const presetsLabel = el("span", { className: "pitopt-chat-presets-lbl" });
  const presetsRow = el("div", { className: "pitopt-chat-preset-row" });
  const presetBtns = PRESETS.map((p) => {
    const b = el("button", { type: "button", className: "pitopt-chat-preset-btn", "data-chat-preset": p.id }, p.label);
    b.addEventListener("click", () => {
      customMode = false;
      endpointInput.value = p.endpoint;
      modelInput.value = p.model;
      syncUiState();
    });
    presetsRow.appendChild(b);
    return { spec: p, btn: b };
  });
  const customBtn = el("button", { type: "button", className: "pitopt-chat-preset-btn", "data-chat-preset": "custom" });
  const customHint = el("p", { id: "pitoptChatCustomHint", className: "pitopt-chat-hint", hidden: "" });
  customBtn.addEventListener("click", () => {
    customMode = true;
    const curEp = endpointInput.value.trim();
    const curMod = modelInput.value.trim();
    const matched = PRESETS.find((p) => p.endpoint === curEp);
    if (matched) {
      endpointInput.value = "";
      if (curMod === matched.model) modelInput.value = "";
    }
    syncUiState();
    endpointInput.focus({ preventScroll: true });
  });
  presetsRow.appendChild(customBtn);
  presetsWrap.append(presetsLabel, presetsRow, customHint);

  const epWrap = el("div", { className: "pitopt-chat-field" });
  const endpointLabel = el("label", { for: "pitoptChatEndpoint" });
  const endpointInput = el("input", { id: "pitoptChatEndpoint", type: "url", autocomplete: "off", value: lsGet(KEY_ENDPOINT) || "" });
  epWrap.append(endpointLabel, endpointInput);

  const modelWrap = el("div", { className: "pitopt-chat-field" });
  const modelLabel = el("label", { for: "pitoptChatModel" });
  const modelInput = el("input", { id: "pitoptChatModel", type: "text", autocomplete: "off", value: lsGet(KEY_MODEL) || "" });
  modelWrap.append(modelLabel, modelInput);

  const keyWrap = el("div", { className: "pitopt-chat-field" });
  const apiKeyLabel = el("label", { for: "pitoptChatApiKey" });
  const apiKeyInput = el("input", { id: "pitoptChatApiKey", type: "password", autocomplete: "off", value: inMemoryApiKey });
  keyWrap.append(apiKeyLabel, apiKeyInput);

  const rememberLbl = el("label", { className: "pitopt-chat-check", for: "pitoptChatRememberKey" });
  const rememberBox = el("input", { id: "pitoptChatRememberKey", type: "checkbox" });
  rememberBox.checked = lsGet(KEY_REMEMBER) === "1";
  const rememberText = el("span");
  rememberLbl.append(rememberBox, rememberText);

  const configErr = el("p", { id: "pitoptChatConfigErr", className: "pitopt-chat-err", hidden: "" });

  const cspBanner = el("div", { id: "pitoptChatCspBanner", className: "pitopt-chat-banner", hidden: "" });
  const cspBannerText = el("span");
  const allowHostBtn = el("button", { type: "button", id: "pitoptChatAllowHostBtn", className: "pitopt-chat-btn primary", hidden: "" });
  const reloadBtn = el("button", { type: "button", id: "pitoptChatReloadBtn", className: "pitopt-chat-btn", hidden: "" });
  cspBanner.append(cspBannerText, allowHostBtn, reloadBtn);

  form.append(freeCard, presetsWrap, epWrap, modelWrap, keyWrap, rememberLbl, configErr, cspBanner);
  configDetails.append(configSummary, form);

  const disclosure = el("div", { id: "pitoptChatDisclosure", className: "pitopt-chat-disclosure" });
  const disclosureTitle = el("strong");
  const disclosureList = el("ul");
  const disclosureItems = [el("li"), el("li"), el("li"), el("li")];
  disclosureItems.forEach((li) => disclosureList.appendChild(li));
  const consentLbl = el("label", { className: "pitopt-chat-check", for: "pitoptChatConsent" });
  const consentBox = el("input", { id: "pitoptChatConsent", type: "checkbox" });
  consentBox.checked = false;
  const consentText = el("span");
  consentLbl.append(consentBox, consentText);
  disclosure.append(disclosureTitle, disclosureList, consentLbl);

  const chipsWrap = el("div", { className: "pitopt-chat-chips" });
  const chipsLabel = el("span", { className: "pitopt-chat-chips-lbl" });
  const chipsRow = el("div", { className: "pitopt-chat-chips-row" });
  const chipBtns = PROMPT_CHIPS.map((idText, idx) => {
    const b = el("button", { type: "button", className: "pitopt-chat-chip", "data-chat-chip": `chip${idx + 1}` });
    b.addEventListener("click", () => {
      promptInput.value = b.textContent;
      promptInput.focus({ preventScroll: true });
    });
    chipsRow.appendChild(b);
    return { idText, btn: b };
  });
  chipsWrap.append(chipsLabel, chipsRow);

  const messagesBox = el("div", { id: "pitoptChatMessages", className: "pitopt-chat-messages", "aria-live": "polite" });
  body.append(configDetails, disclosure, chipsWrap, messagesBox);

  const foot = el("div", { className: "pitopt-chat-foot" });
  const rawLbl = el("label", { className: "pitopt-chat-check", for: "pitoptChatIncludeRaw" });
  const rawBox = el("input", { id: "pitoptChatIncludeRaw", type: "checkbox" });
  rawBox.checked = false;
  const includeRawText = el("span");
  rawLbl.append(rawBox, includeRawText);

  const attachBar = el("div", { id: "pitoptChatAttachBar", className: "pitopt-chat-attach-bar", hidden: "" });
  const fileInput = el("input", {
    id: "pitoptChatFileInput",
    type: "file",
    multiple: "",
    accept: ".csv,.dxf,.txt,image/png,image/jpeg,image/webp",
    hidden: "",
  });
  const compose = el("div", { className: "pitopt-chat-compose" });
  const attachBtn = el("button", { type: "button", id: "pitoptChatAttachBtn", className: "pitopt-chat-btn pitopt-chat-attach-btn" }, "📎");
  const inputLabel = el("label", { for: "pitoptChatInput", className: "pitopt-sr-only" });
  const promptInput = el("textarea", { id: "pitoptChatInput", rows: "2" });
  const sendBtn = el("button", { type: "button", id: "pitoptChatSendBtn", className: "pitopt-chat-btn primary" });
  compose.append(attachBtn, fileInput, inputLabel, promptInput, sendBtn);
  foot.append(rawLbl, attachBar, compose);

  panel.append(head, body, foot);
  document.body.appendChild(panel);

  ui = {
    panel, titleEl, statusBadge, clearBtn, disableBtn, closeBtn,
    configDetails, configSummary, freeCard, freeTitle, freeDesc, freeBtn, freeStatus,
    presetsLabel, presetBtns, customBtn, customHint,
    endpointLabel, endpointInput, modelLabel, modelInput, apiKeyLabel, apiKeyInput,
    rememberBox, rememberText, configErr, cspBanner, cspBannerText, allowHostBtn, reloadBtn,
    disclosure, disclosureTitle, disclosureItems, consentBox, consentText,
    chipsLabel, chipBtns,
    messagesBox, rawBox, includeRawText, attachBar, fileInput, attachBtn, inputLabel, promptInput, sendBtn,
  };

  closeBtn.addEventListener("click", () => close(true));
  clearBtn.addEventListener("click", () => {
    transcript.length = 0;
    history.length = 0;
    renderMessages();
    syncUiState();
  });
  disableBtn.addEventListener("click", disableChat);
  attachBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    const fs = fileInput.files;
    handleFileSelect(fs);
    fileInput.value = "";
  });
  reloadBtn.addEventListener("click", () => window.location.reload());
  endpointInput.addEventListener("input", () => syncUiState());
  modelInput.addEventListener("input", () => {
    if (isChatActive()) lsSet(KEY_MODEL, modelInput.value.trim());
  });
  apiKeyInput.addEventListener("input", () => {
    inMemoryApiKey = apiKeyInput.value;
    if (rememberBox.checked) {
      lsSet(KEY_REMEMBER, "1");
      lsSet(KEY_APIKEY, inMemoryApiKey);
    } else {
      lsRemove(KEY_APIKEY);
    }
  });
  rememberBox.addEventListener("change", () => {
    if (rememberBox.checked) {
      lsSet(KEY_REMEMBER, "1");
      if (inMemoryApiKey) lsSet(KEY_APIKEY, inMemoryApiKey);
    } else {
      lsRemove(KEY_REMEMBER);
      lsRemove(KEY_APIKEY);
    }
  });
  consentBox.addEventListener("change", () => {
    sessionConsent = !!consentBox.checked;
    syncUiState();
  });
  allowHostBtn.addEventListener("click", () => {
    const check = validateEndpointUrl(endpointInput.value);
    if (check.empty) {
      configDetails.open = true;
      configErr.textContent = tr("Isi URL endpoint terlebih dahulu sebelum mengizinkan host.");
      configErr.hidden = false;
      endpointInput.focus({ preventScroll: true });
      return;
    }
    if (!check.ok) {
      syncUiState();
      return;
    }
    lsSet(KEY_ENABLED, "1");
    lsSet(KEY_ORIGIN, check.origin);
    lsSet(KEY_ENDPOINT, check.href);
    lsSet(KEY_MODEL, modelInput.value.trim());
    if (rememberBox.checked) {
      lsSet(KEY_REMEMBER, "1");
      if (inMemoryApiKey) lsSet(KEY_APIKEY, inMemoryApiKey);
    } else {
      lsRemove(KEY_REMEMBER);
      lsRemove(KEY_APIKEY);
    }
    try { sessionStorage.setItem(KEY_REOPEN, "1"); } catch {}
    window.location.reload();
  });
  sendBtn.addEventListener("click", () => { sendMessage(); });
  promptInput.addEventListener("keydown", (e) => {
    if (((e.key === "Enter" && !e.shiftKey && !e.isComposing) || ((e.ctrlKey || e.metaKey) && e.key === "Enter")) && !sendBtn.disabled) {
      e.preventDefault();
      sendMessage();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && isOpen) {
      if (e.__pitoptModalClosed || hasOpenModalDialog()) return;
      e.preventDefault();
      close(true);
    }
  });

  syncUiState();
  return ui;
}

function disableChat() {
  lsRemove(KEY_ENABLED);
  lsRemove(KEY_ORIGIN);
  lsRemove(KEY_APIKEY);
  lsRemove(KEY_REMEMBER);
  inMemoryApiKey = "";
  pkceStatusMsg = "";
  sessionConsent = false;
  history.length = 0;
  pendingFiles = [];
  pendingImages = [];
  window.__pitoptChatFiles = [];
  if (ui) {
    ui.apiKeyInput.value = "";
    ui.rememberBox.checked = false;
    ui.consentBox.checked = false;
    ui.rawBox.checked = false;
    renderAttachments();
  }
  syncUiState();
}

function open(opener) {
  ensurePanel();
  if (opener) openerEl = opener;
  isOpen = true;
  ui.panel.hidden = false;
  if (isChatActive() && transcript.length) ui.configDetails.open = false;
  syncUiState();
  (isChatActive() && sessionConsent ? ui.promptInput : ui.endpointInput).focus({ preventScroll: true });
}

function close(restoreFocus) {
  if (!ui || !isOpen) return;
  isOpen = false;
  ui.panel.hidden = true;
  syncHeaderBtn();
  if (restoreFocus) {
    const target = (openerEl && openerEl.isConnected)
      ? openerEl
      : document.getElementById("pitoptAiHeaderBtn");
    if (target && target.isConnected) target.focus({ preventScroll: true });
  }
}

function toggle(opener) {
  if (isOpen) close(true);
  else open(opener);
}

function pushHistory(role, content) {
  history.push({ role, content });
  while (history.length > MAX_HISTORY) history.shift();
}

async function postCompletions(endpointCheck, payload) {
  if (!sessionConsent || !ui || !ui.consentBox.checked) {
    throw new Error(tr("Persetujuan diperlukan sebelum mengirim."));
  }
  const recheck = validateEndpointUrl(endpointCheck.href);
  if (!recheck.ok || !isOriginAllowed(recheck.origin) || recheck.origin !== endpointCheck.origin) {
    throw new Error(tr("Origin tujuan tidak cocok dengan CSP satu host yang disetujui."));
  }
  const headers = { "Content-Type": "application/json" };
  if (inMemoryApiKey) headers.Authorization = "Bearer " + inMemoryApiKey;
  let cspErr = null;
  let res;
  const ev = "securitypolicyviolation";
  const onCsp = (e) => {
    if ((e.violatedDirective || e.effectiveDirective || "").includes("connect-src")) {
      cspErr = e.blockedURI || "";
    }
  };
  document.addEventListener(ev, onCsp);
  try {
    res = await fetch(recheck.href, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
    });
  } catch (e) {
    await new Promise((r) => setTimeout(r, 20));
    if (cspErr !== null) {
      throw new Error(tr("Diblokir oleh CSP (connect-src): {origin}", { origin: cspErr || recheck.origin }));
    }
    // Loopback CORS fallback (e.g. local Ollama without OLLAMA_ORIGINS=*) in local non-demo mode only.
    // Never bypasses redirect-error paths.
    if (recheck.isLoopback && !S.demoMode && !document.body.classList.contains("demo") && !recheck.href.includes("redirect")) {
      const proxyRes = await fetch("/api/ai/local/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-PitOpt": "1" },
        body: JSON.stringify({ endpoint: recheck.href, payload, api_key: inMemoryApiKey }),
        credentials: "same-origin",
        cache: "no-store",
      });
      if (proxyRes.ok) return await proxyRes.json();
    }
    throw e;
  } finally {
    document.removeEventListener(ev, onCsp);
  }
  if (!res.ok) {
    const rawBody = await res.text().catch(() => "");
    let detail = rawBody;
    try {
      const parsed = JSON.parse(rawBody);
      detail = parsed?.error?.message || parsed?.message || rawBody;
    } catch {}
    detail = String(detail || "").trim().slice(0, 160);
    throw Object.assign(new Error("HTTP " + res.status + (detail ? ": " + detail : "")), { status: res.status });
  }
  return await res.json();
}

async function sendMessage() {
  if (!ui || isSending) return;
  const rawPrompt = ui.promptInput.value.trim();
  const hasFiles = pendingFiles.length > 0;
  const hasImages = pendingImages.length > 0;
  if ((!rawPrompt && !hasFiles && !hasImages) || !sessionConsent || !ui.consentBox.checked) return;

  const endpointCheck = validateEndpointUrl(ui.endpointInput.value);
  if (!endpointCheck.ok || !isOriginAllowed(endpointCheck.origin)) {
    syncUiState();
    return;
  }

  const prompt = rawPrompt || tr("Periksa berkas lampiran dan lanjutkan analisis.");
  const imgs = pendingImages.slice();
  const fileMeta = pendingFiles.map((f) => ({ name: f.file.name, rows: f.rows, cols: f.cols }));
  pendingImages = [];
  pendingFiles = [];
  renderAttachments();

  const allowRawForTurn = !!ui.rawBox.checked;
  ui.rawBox.checked = false;
  ui.promptInput.value = "";
  isSending = true;
  transcript.push({
    role: "user",
    text: prompt,
    images: imgs.length ? imgs : undefined,
    files: fileMeta.length ? fileMeta.map((f) => f.name) : undefined,
  });
  syncUiState();

  try {
    const model = ui.modelInput.value.trim() || OPENROUTER_FREE_MODEL;
    const { tools, wireToCmd } = buildToolsPayload();
    const summaryContext = await gatherSummaryContext();
    const systemPrompt =
      "You are the interactive PitOpt open-pit mine planning assistant (Orebit ecosystem). " +
      "You can actively drive the PitOpt UI using PitOptCommands tools (underscore wire names such as project_summary, qa_findings, shells_table, schedule_summary, design_status, params_summary, navigate_view, project_select, params_setDraft, run_validate, run_optimize, design_generate, data_importAttached, plot_capture, plot_custom, and workflow_autoReserve). " +
      "Use plot_capture to capture live PitOpt charts/3D/sections directly into chat, or plot_custom to generate custom line/bar/scatter charts PNGs inside chat. " +
      "Never invent project numbers, shell values, or design checks; cite verified tool outputs and respect PRD §4.2 manual human-click steps (approve, delete, file exports). " +
      "Respond clearly in the user's language.";

    let fileNote = "";
    if (fileMeta.length) {
      fileNote = "\n\nAttached data files ready for data_importAttached (no raw rows sent):\n" +
        fileMeta.map((f) => `- ${f.name}${f.rows != null ? ` (${f.rows} rows, cols: ${f.cols.join(", ")})` : ""}`).join("\n");
    }
    const userText = prompt + fileNote + "\n\nActive scenario summary (no raw block CSV rows):\n" + JSON.stringify(summaryContext);
    const userContent = imgs.length
      ? [{ type: "text", text: userText }].concat(imgs.map((im) => ({ type: "image_url", image_url: { url: im.url } })))
      : userText;

    const apiMessages = [
      { role: "system", content: systemPrompt },
      ...history.slice(),
      { role: "user", content: userContent },
    ];

    let completed = false;
    let toolsDropped = false;
    for (let turn = 0; turn < MAX_TOOL_TURNS; turn++) {
      let data;
      const payload = (tools.length && !toolsDropped) ? { model, messages: apiMessages, tools } : { model, messages: apiMessages };
      try {
        data = await postCompletions(endpointCheck, payload);
      } catch (err) {
        if (turn || (err.status !== 400 && err.status !== 422)) throw err;
        if (imgs.length) {
          apiMessages[apiMessages.length - 1] = { role: "user", content: userText };
          try {
            data = await postCompletions(endpointCheck, tools.length ? { model, messages: apiMessages, tools } : { model, messages: apiMessages });
          } catch (err2) {
            if ((err2.status !== 400 && err2.status !== 422) || !tools.length) throw err2;
            toolsDropped = true;
            data = await postCompletions(endpointCheck, { model, messages: apiMessages });
          }
        } else {
          toolsDropped = tools.length > 0;
          data = await postCompletions(endpointCheck, { model, messages: apiMessages });
        }
      }
      const choice = data && Array.isArray(data.choices) ? data.choices[0] : null;
      const msg = choice && choice.message ? choice.message : null;
      if (!msg) throw new Error(tr("Respons chat completion tidak valid."));

      const calls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
      if (!calls.length) {
        const replyText = String(msg.content || "");
        pushHistory("user", prompt + fileNote);
        pushHistory("assistant", replyText);
        transcript.push({ role: "model", text: replyText });
        renderMessages();
        completed = true;
        break;
      }

      apiMessages.push({
        role: "assistant",
        content: msg.content || null,
        tool_calls: calls,
      });
      if (msg.content) {
        transcript.push({ role: "model", text: String(msg.content) });
        renderMessages();
      }

      for (const call of calls) {
        const fn = call && call.function ? call.function : {};
        const fnName = String(fn.name || "").trim();
        const cmdName = wireToCmd.get(fnName) || fnName;
        let parsedArgs = {};
        let parseError = null;
        if (typeof fn.arguments === "string" && fn.arguments.trim()) {
          try {
            parsedArgs = JSON.parse(fn.arguments);
          } catch {
            parseError = { ok: false, reason: tr("Argumen JSON alat tidak valid.") };
          }
        } else if (fn.arguments && typeof fn.arguments === "object") {
          parsedArgs = fn.arguments;
        }

        let result;
        if (parseError) {
          result = parseError;
        } else if (!parsedArgs || typeof parsedArgs !== "object" || Array.isArray(parsedArgs)) {
          result = { ok: false, reason: tr("Argumen alat harus berupa objek JSON.") };
        } else if (!allowRawForTurn && (parsedArgs.raw === true || parsedArgs.includeRaw === true)) {
          result = { ok: false, reason: tr("Akses baris mentah memerlukan centang izin pengguna untuk pesan ini.") };
        } else if (!window.PitOptCommands || typeof window.PitOptCommands.run !== "function") {
          result = { ok: false, reason: tr("PitOptCommands tidak tersedia.") };
        } else {
          result = await window.PitOptCommands.run(cmdName, parsedArgs, { allowRaw: allowRawForTurn });
        }

        // Attachments belong to the local UI, never the model or its text transcript.
        const attachment = result?._mcp_attachment;
        if (attachment) {
          result = { ...result };
          delete result._mcp_attachment;
        }
        const pdf = cmdName === "report.sharePdf" && result?.ok && attachment?.mime === "application/pdf"
          && typeof attachment.data === "string" && attachment.data.startsWith("JVBERi0")
          ? { data: attachment.data, name: /^[a-zA-Z0-9_-]+\.pdf$/.test(attachment.name) ? attachment.name : "pitopt-report.pdf" }
          : undefined;
        const imgKey = result && result.ok && result.data && result.data.imageKey;
        const capturedUrl = (imgKey && window.__pitoptChatCapturedPlots) ? window.__pitoptChatCapturedPlots[imgKey] : null;
        transcript.push({
          role: "tool-result",
          toolName: cmdName,
          ok: !!(result && result.ok),
          pdf,
          plotImage: capturedUrl ? { url: capturedUrl, title: (result.data && (result.data.title || result.data.plot)) || cmdName } : undefined,
          jsonText: JSON.stringify(result, null, 2),
        });
        renderMessages();
        apiMessages.push({
          role: "tool",
          tool_call_id: String(call.id || fnName),
          name: fnName,
          content: JSON.stringify(result),
        });
      }
    }

    if (!completed) {
      transcript.push({ role: "model", text: tr("Berhenti setelah mencapai batas giliran pemanggilan alat.") });
      renderMessages();
    }
  } catch (err) {
    const errText = err && err.message ? err.message : String(err);
    const corsNote = location?.protocol === "https:" ? " " + tr("(CORS/CSP HTTPS diperlukan.)") : "";
    transcript.push({ role: "model", text: tr("Permintaan gagal:") + " " + errText + corsNote });
    renderMessages();
  } finally {
    if (ui) ui.rawBox.checked = false;
    isSending = false;
    syncUiState();
  }
}

function refreshI18n() {
  if (ui) syncUiState();
  else syncHeaderBtn();
}

let booted = false;

function boot() {
  if (booted) {
    syncHeaderBtn();
    return;
  }
  booted = true;
  let reopen = false;
  try {
    reopen = sessionStorage.getItem(KEY_REOPEN) === "1";
    if (reopen) sessionStorage.removeItem(KEY_REOPEN);
  } catch {}
  syncHeaderBtn();
  handlePkceCallback().then((handled) => {
    if (!handled && reopen && isChatActive()) {
      open(null);
    }
  });
}

window.PitOptChat = Object.freeze({
  open,
  close,
  toggle,
  boot,
  isOpen: () => isOpen,
  isActive: isChatActive,
  refreshI18n,
});
