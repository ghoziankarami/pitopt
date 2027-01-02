// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Interface language defaults to English. The screens are written in Indonesian;
// English is a dictionary applied to the HTML (and short strings) just before it reaches the DOM, so every
// screen, chart label, dialog and toast switches together and numbers, dates and
// decimal marks follow the language too.
//
// Keys are Indonesian text with every number replaced by {#}; the English value
// carries the same {#} in the same order. Text with no entry stays as written and is
// listed in `missing` (see window.__pitopt.i18n) so gaps are found, not guessed.
function detectInitialLang() {
  try {
    const qp = new URLSearchParams(location.search).get("lang");
    if (qp === "en" || qp === "id") {
      localStorage.setItem("pitopt-lang", qp);
      localStorage.setItem("orebit-lang", qp);
      return qp;
    }
    const saved = localStorage.getItem("orebit-language-choice") || localStorage.getItem("pitopt-lang") || localStorage.getItem("orebit-lang");
    if (saved === "en" || saved === "id") return saved;
    const ref = document.referrer ? new URL(document.referrer).hostname : "";
    const utm = new URLSearchParams(location.search).get("utm_source") || "";
    if (/(^|\.)instagram\.com$/i.test(ref) || /Instagram/i.test(navigator.userAgent || "") || /^(instagram|ig)$/i.test(utm)) return "id";
    if (/^id(-|$)/i.test(navigator.language || "")) return "id";
    if (/(^|\.)orebit\.id$/i.test(location.hostname || "")) {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
      if (/^Asia\/(Jakarta|Pontianak|Makassar|Jayapura)$/.test(tz)) return "id";
    }
  } catch { /* storage/intl unavailable */ }
  return "en";
}
export let lang = detectInitialLang();
if (lang !== "en" && lang !== "id") lang = "en";
export const locale = () => (lang === "en" ? "en-US" : "id-ID");
export const seen = new Set();
export const missing = new Set();
let dict = {};
let enValues = new Set();

export async function loadDictionary() {
  try {
    dict = await (await fetch("/static/i18n/en.json", { cache: "no-cache" })).json();
    enValues = new Set(Object.values(dict).map((v) => String(v).replace(/\s+/g, " ").replace(NUM, "{#}")));
  } catch {
    dict = {};
    enValues = new Set();
  }
}
export function setLang(l) {
  lang = l === "en" ? "en" : "id";
  try {
    localStorage.setItem("pitopt-lang", lang);
    localStorage.setItem("orebit-lang", lang);
    localStorage.setItem("orebit-language-choice", lang);
  } catch {}
  document.documentElement.lang = lang;
  document.title = "PitOpt";
}

const NUM = /\d+(?:[.,]\d+)*/g;
const LETTERS = /[A-Za-zÀ-ÿ]{2}/;
const decodeEnt = (s) => s.replace(/&amp;/g, "&").replace(/&gt;/g, ">").replace(/&lt;/g, "<").replace(/&quot;/g, '"').replace(/&#39;/g, "'");
const encodeEnt = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function applyDict(hit, nums) {
  let i = 0;
  return hit.replace(/\{#\}/g, () => nums[i++] ?? "");
}

function translateCore(core, report, isHtml = false) {
  const key = core.replace(/\s+/g, " ").replace(NUM, "{#}");
  if (report) seen.add(key);
  if (lang !== "en") return core;
  const nums = core.match(NUM) || [];
  let hit = dict[key];
  if (hit !== undefined) return applyDict(hit, nums);

  // Try matching entity-decoded text (e.g. "&amp;" -> "&", "&gt;" -> ">") when inside HTML
  const decoded = isHtml && /&(?:amp|gt|lt|quot|#39);/.test(core) ? decodeEnt(core) : core;
  const dKey = decoded.replace(/\s+/g, " ").replace(NUM, "{#}");
  const dNums = decoded.match(NUM) || [];
  if (decoded !== core) {
    hit = dict[dKey];
    if (hit !== undefined) return encodeEnt(applyDict(hit, dNums));
  }

  if (/ ·$|^· /.test(dKey)) {                        // dangling separator before/after an inline tag
    const inner = dKey.replace(/ ·$/, "").replace(/^· /, "");
    const en = dict[inner];
    if (en !== undefined) {
      const body = applyDict(en, dNums);
      const out = /^· /.test(dKey) ? `· ${body}` : `${body} ·`;
      return isHtml ? encodeEnt(out) : out;
    }
  }
  for (const [re, out] of patterns) {
    const m = decoded.match(re);
    if (m) {
      const res = out(...m.slice(1));
      return isHtml ? encodeEnt(res) : res;
    }
  }
  if (dKey.includes(" · ")) {                      // "label · status" fragments
    const rawParts = decoded.split(" · ");
    const parts = dKey.split(" · ");
    let n = 0;
    let anyHit = false;
    const translated = parts.map((p, i) => {
      const cnt = (p.match(/\{#\}/g) || []).length;
      const mine = dNums.slice(n, n + cnt); n += cnt;
      const dHit = dict[p];
      if (dHit !== undefined) {
        anyHit = true;
        let k = 0;
        return dHit.replace(/\{#\}/g, () => mine[k++]);
      }
      const raw = rawParts[i];
      for (const [re, out] of patterns) {
        const m = raw.match(re);
        if (m) {
          anyHit = true;
          return out(...m.slice(1));
        }
      }
      return raw;
    });
    if (anyHit) {
      const out = translated.join(" · ");
      return isHtml ? encodeEnt(out) : out;
    }
  }
  if (enValues.has(key) || enValues.has(dKey)) return core;
  if (report && /\s/.test(core)) missing.add(key);          // single tokens are names, units or identifiers
  return core;
}

// messages whose dynamic part is a name or a column, not a number
const patterns = [
  [/^ukuran blok target \(dx, dy, dz\) harus > 0$/, () => "target block size (dx, dy, dz) must be > 0"],
  [/^isi ukuran parent block \(dx, dy, dz\) atau pilih kolom ukuran blok$/, () => "fill in the parent block size (dx, dy, dz) or choose the block size columns"],
  [/^kolom (\w+) wajib dipilih$/, (n) => `column ${n} is required`],
  [/^kolom tidak ada di berkas: (.+)$/, (n) => `column not in the file: ${n}`],
  [/^reblock hanya untuk model blok CSV$/, () => "reblock only works on a CSV block model"],
  [/^Mengunggah (.+) — (\d+)%$/, (n, p) => `Uploading ${n} — ${p}%`],
  [/^folder: (.+)$/, (n) => `folder: ${n}`],
  [/^Rekomendasi engine: (.+)$/, (n) => `Engine recommendation: ${n}`],
  [/^Rekomendasi engine · (.+)$/, (n) => `Engine recommendation · ${dict[n] ?? translateCore(n, false)}`],
  // text the engine already wrote in English (results.json), possibly with a dangling separator
  [/^((?:smallest shell within .+|maximum (?:average|best|worst)-case NPV|\d+ \(auto: .+\)|\d+ \(set manually\)|\d+ pushbacks.+|no results.+|slope\.overall_angle_deg.+))$/, (n) => n],
  [/^Margin (.+)$/, (n) => `Margin ${n}`],
  [/^Cutoff (.+)$/, (n) => `Cutoff ${n}`],
  [/^Terakhir dibuka: (.+)$/, (dt) => `Last opened: ${dt}`],
  [/^Rev\. (.+)$/, (r) => `Rev. ${r}`],
  [/^([\d.,]+) t\/m³ \((.+)\)$/, (v, src) => `${v} t/m³ (${dict[src] ?? translateCore(src, false)})`],
  [/^tidak tersedia \((.+)\)$/, (r) => `unavailable (${dict[r] ?? translateCore(r, false)})`],
  [/^(\w{3} \d{1,2}, \d{4}, \d{1,2}:\d{2}(?::\d{2})?\s?(?:AM|PM)?)$/, (n) => n],       // run date in the header: a value, not text
  [/^(\d{1,2}) (Jan|Feb|Mar|Apr|Mei|May|Jun|Jul|Agu|Aug|Sep|Okt|Oct|Nov|Des|Dec) (\d{4})$/, (d, m, y) => `${d} ${{ Mei: "May", Agu: "Aug", Okt: "Oct", Des: "Dec" }[m] || m} ${y}`],
  [/^Jalankan (.+)$/, (n) => `Run ${n}`],
  [/^Hapus skenario "(.+)"$/, (n) => `Delete scenario "${n}"`],
  [/^Hapus proyek "(.+)"$/, (n) => `Delete project "${n}"`],
  [/^Skenario "(.+)" disimpan\.$/, (n) => `Scenario "${n}" saved.`],
  [/^Kadar (.+)$/, (n) => `Grade ${n}`],
  [/^Belum ada hasil untuk skenario “(.+)”$/, (n) => `No results yet for scenario “${translateCore(n, false)}”`],
  [/^tidak ditemukan: (.+)$/, (n) => `not found: ${n}`],
  [/^permintaan tidak valid: (.+)$/, (n) => `invalid request: ${n}`],
  [/^kesalahan server: (.+)$/, (n) => `server error: ${n}`],
  [/^ketik '(.+)' untuk mengonfirmasi$/, (n) => `type '${n}' to confirm`],
  [/^menolak menghapus (.+)$/, (n) => `refusing to delete ${n}`],
  [/^atribut tidak ada: (.+)$/, (n) => `attribute does not exist: ${n}`],
  [/^(.+) belum diunggah: (.+)$/, (a, b) => `${a} has not been uploaded: ${b}`],
  [/^path di luar folder proyek: (.+)$/, (n) => `path outside the project folder: ${n}`],
  [/^tidak ada produk bernama (.+) di (.+)$/, (a, b) => `no product named ${a} in ${b}`],
  [/^tidak bisa mengatur (.+)$/, (n) => `cannot set ${n}`],
  [/^jenis berkas tidak diterima \(pakai (.+)\): (.+)$/, (a, b) => `file type not accepted (use ${a}): ${b}`],
  [/^ukuran berkas harus 1 B – (\d+) GB$/, (n) => `file size must be 1 B – ${n} GB`],
  [/^Proyek '(.+)' sudah ada — pakai nama lain\.$/, (n) => `Project '${n}' already exists — use another name.`],
  [/^Ukuran blok (\w+) wajib diisi \(tidak ada kolom (\w+)\)$/, (a) => `Block size ${a} is required (there is no ${a} column)`],
  [/^block_model\.(\w+) wajib diisi$/, (a) => `block_model.${a} is required`],
  [/^Topografi: (Easting|Northing) \((.+)\) tidak beririsan dengan model blok \((.+)\)\. Sistem koordinat berbeda\?$/, (a, b, c) => `Topography: ${a} (${b}) does not overlap the block model (${c}). Different coordinate system?`],
  [/^(\d+) parameter belum dikonfirmasi pemilik studi — (.+)\.$/, (n, list) => `${n} parameters not yet confirmed by the study owner — ${list.split(", ").map((x) => dict[x] ?? x).join(", ")}.`],
  [/^mis\. (.+)$/, (n) => `e.g. ${n}`],
  [/^Berkas (.+) tidak ditemukan untuk skenario ini$/, (k) => `${k} file not found for this scenario`],
  [/^Terdeteksi nilai sentinel -999 \(blok belum terestimasi\) pada kolom (.+) — saring baris unestimated atau jalankan reblock sebelum optimasi\.$/, (cols) => `Sentinel value -999 (unestimated blocks) detected in column(s) ${cols} — filter unestimated rows or run reblock before optimising.`],
  [/^Hasil\/input tidak dapat diverifikasi: (.+)$/, (e) => `Results/inputs could not be verified: ${e}`],
  [/^proyek sumber tidak memiliki skenario: (.+)$/, (p) => `source project has no scenarios: ${p}`],
  [/^rute desain tidak dikenal: (.+)$/, (r) => `unknown design route: ${r}`],
  [/^domain (.+)$/, (d) => `domain ${d}`],
  [/^rock ([+−-]?[\d.,]+)% · ore ([+−-]?[\d.,]+)% · bench ([\d.,]+) m(?: · NPV raster ([+−-]?[\d.,]+|–) jt(?: ([^\s/]+))?)?$/, (r, o, b, n, c) => `rock ${r}% · ore ${o}% · bench ${b} m${n != null ? ` · raster NPV ${n}M${c ? ` ${c}` : ""}` : ""}`],
  [/^NPV raster ([+−-]?[\d.,]+|–) jt ([^\s/]+)$/, (n, c) => `raster NPV ${n}M ${c}`],
  [/^Rekonsiliasi volume memakai fraksi bench desain; jadwal raster memakai ambang in_design ≥ 0,5 \(selisih NPV ([+−-]?[\d.,]+) vs shell\)\. Biaya ramp\/desain detail belum dibuktikan oleh keduanya\.$/, (d) => `Volume reconciliation uses bench-design fractions; the raster schedule uses in_design ≥ 0.5 (NPV diff ${d} vs shell). Detailed ramp/haulage costs are not proved by either.`],
  [/^Jadwal raster \(in_design ≥ 0,5\)$/, () => "Raster schedule (in_design ≥ 0.5)"],
  [/^Rekonsiliasi volume memakai fraksi bench desain; jadwal raster memakai ambang in_design ≥ 0,5; biaya ramp\/desain detail belum dibuktikan oleh keduanya\.$/, () => "Volume reconciliation uses bench-design fractions; the raster schedule uses in_design ≥ 0.5; detailed ramp/haulage costs are not proved by either."],
  [/^Validasi desain detail berstatus BLOKIR pada: (.+)\. Selesaikan sebelum memakai desain ramp\.$/, (c) => `Detailed design validation is BLOCKED on: ${c}. Resolve before using the ramp design.`],
  [/^([+−-]?[\d.,]+) jt \(([+−-]?[\d.,]+)% vs shell\)$/, (n, p) => `${n}M (${p}% vs shell)`],
  [/^Dibanding shell optimasi, desain bench menggali ([\d.,]+)% (lebih banyak|lebih sedikit) batuan dan ([\d.,]+)% (lebih banyak|lebih sedikit) bijih, dengan nilai ([+−-]?[\d.,]+)%\. (.+)$/, (r, rd, o, od, v, tail) => `Compared with the optimiser shell, the bench design mines ${r}% ${rd === "lebih banyak" ? "more" : "less"} rock and ${o}% ${od === "lebih banyak" ? "more" : "less"} ore, with value ${v}%. ${translateCore(tail, false)}`],
  [/^Pembagian berbasis shell menghasilkan tahapan yang lebih sempit dari lebar kerja minimum ([\d.,]+) m; pembagian yang paling tidak sempit dipakai\.$/, (w) => `Shell-based division produced stages narrower than the ${w} m minimum working width; the least-narrow division is used.`],
  [/^NPV negatif pada faktor harga (.+)\. Pit final tetap; blok dinilai ulang pada harga itu\.$/, (list) => `Negative NPV at price factors ${list}. The final pit stays fixed; blocks are revalued at that price.`],
  [/^dari harga rencana\. Leverage ([\d.,]+)× — ([\d.,]+)% harga menggeser NPV ~([\d.,]+)%\.$/, (l1, p, l2) => `of plan price. Leverage ${l1}× — a ${p}% price change shifts NPV ~${l2}%.`],
  [/^(\d+) blok keluar dari shell yang lebih besar — periksa numerik\.$/, (n) => `${n} blocks exited the larger shell — check numerics.`],
  [/^Tidak ada pembagian shell yang memenuhi lebar kerja dan tonase minimum \((\d+) kandidat diuji\)\.$/, (n) => `No shell division satisfies minimum working width and tonnage (${n} candidates tested).`],
  [/^([\d.,]+) m³ \(([\d.,]+)% volume galian desain\) berada di antara topografi dan puncak model tanpa blok — tidak dihitung biaya maupun tonasenya\.$/, (v, p) => `${v} m³ (${p}% of design excavation volume) lies between topography and top of model with no blocks — neither costed nor counted in tonnage.`],
  [/^Parent ([\d.,]+)×([\d.,]+)×([\d.,]+) m → ([\d.,]+) blok (.+) m\. Selisih volume ([+−-]?[\d.,]+) m³\.$/, (px, py, pz, nb, tgt, diff) => `Parent ${px}×${py}×${pz} m → ${nb} blocks ${tgt} m. Volume difference ${diff} m³.`],
  [/^([\d.,]+)% blok terisi < 50% — volume sebenarnya dipakai, bukan ukuran nominal\.$/, (p) => `${p}% of blocks filled < 50% — actual volume is used, not nominal size.`],
  [/^(\d+) pushback dari (\d+) strip × ([\d.,]+) m, maju (.+)$/, (n, k, w, d) => `${n} pushbacks of ${k} strips × ${w} m, advancing ${{ "selatan → utara": "south → north", "utara → selatan": "north → south", "barat → timur": "west → east", "timur → barat": "east → west" }[d] || d}`],
  [/^RL ([−-]?[\d.,]+)$/, (v) => `RL ${v}`],
  [/^RL ([−-]?[\d.,]+) m$/, (v) => `RL ${v} m`],
  [/^crest ([+−-]?[\d.,]+) · lantai ([+−-]?[\d.,]+)$/, (a, b) => `crest ${a} · floor ${b}`],
  [/^Warna: kadar (.+), skala kontinu\.$/, (g) => `Colour: grade ${g}, continuous scale.`],
  [/^BLOCK MODEL · (.+)$/, (g) => `BLOCK MODEL · ${g}`],
  [/^PD_CREST_(.+) … PD_CREST_(.+)$/, (a, b) => `PD_CREST_${a} … PD_CREST_${b}`],
  [/^PD_TOE_(.+) … PD_TOE_(.+)$/, (a, b) => `PD_TOE_${a} … PD_TOE_${b}`],
  [/^folder hasil skenario (.+)$/, (s) => `scenario output folder ${s}`],
  [/^pelanggaran · skenario (.+)\.$/, (s) => `violations · scenario ${s}.`],
  [/^N=(\d+) · IRA (.+)$/, (n, ira) => `N=${n} · IRA ${ira}`],
  [/^Kosong = di azimut tempat dinding terlebar: ([−-]?[\d.,]+)°\.$/, (a) => `Blank = use the azimuth with the widest wall: ${a}°.`],
  [/^Bench (\d+) sudah tampil$/, (b) => `Bench ${b} shown`],
  [/^Bench (\d+) dari (\d+) sudah tampil$/, (b, tot) => `${b} of ${tot} benches shown`],
  [/^(\d+) skenario \((\d+) selesai\)$/, (n, d) => `${n} ${Number(n) === 1 ? "scenario" : "scenarios"} (${d} completed)`],
  [/^skenario (.+)$/, (s) => `scenario ${translateCore(s, false)}`],
  [/^Ramp putus di bench (\d+): (.+)$/, (b, r) => `Ramp broken at bench ${b}: ${r}`],
  [/^(Rock|Umpan|Nilai) desain ([+−-]?[\d.,]+) % terhadap shell \(peringatan > ([\d.,]+) %, blokir > ([\d.,]+) %\)\.$/, (name, v, w, b) => `Design ${{ Rock: "rock", Umpan: "ore", Nilai: "value" }[name]} is ${v}% relative to the shell (warning threshold >${w}%; blocking threshold >${b}%).`],
  [/^Desain mengikuti shell hingga ([\d.,]+) % di seluruh tumpukan \(titik terlemah (.+)\)\.$/, (v, s) => `Design follows the shell to ${v}% across the entire stack (weakest point ${translateCore(s, false)}).`],
  [/^Pada (.+), luas desain hanya ([\d.,]+) % dari luas shell asli di elevasi itu — offset dari satu titik acuan (tidak cocok dengan|mungkin kurang dari) lebar sebenarnya shell di sana\.(.*)$/, (sc, v, verb, tail) => `At ${translateCore(sc, false)}, design area is only ${v}% of the original shell area at that elevation — offset from a single reference point ${verb === "tidak cocok dengan" ? "does not match" : "may be narrower than"} the shell's true width there.${tail ? " This shell shape does not narrow to a single cone; reconciliation below should not be trusted at face value." : ""}`],
  [/^(Sudut inter-ramp|Sudut overall \(dengan ramp\)) ([\d.,]+)° (melampaui batas|hampir di batas|di dalam batas) ([\d.,]+)°(?: \(margin ([+−-]?[\d.,]+)°\))?\.$/, (what, v, st, l, m) => `${what === "Sudut inter-ramp" ? "Inter-ramp angle" : "Overall angle (with ramp)"} of ${v}° ${st === "melampaui batas" ? `exceeds the ${l}° limit (margin: ${m}°)` : st === "hampir di batas" ? `is near the ${l}° limit (margin: ${m}°)` : `is within the ${l}° limit`}.`],
  [/^(Sudut inter-ramp|Sudut overall \(dengan ramp\)) ([\d.,]+|–)°; belum ada batas\.$/, (what, v) => `${what === "Sudut inter-ramp" ? "Inter-ramp angle" : "Overall angle (with ramp)"} ${v}°; no limit set.`],
  [/^Dasar pit selebar ([+−-]?[\d.,]+) m; lebar kerja minimum ([+−-]?[\d.,]+) m\.$/, (v, l) => `Pit floor is ${v} m wide; minimum working width ${l} m.`],
  [/^bench (\d+) \((crest|toe), RL ([−-]?[\d.,]+)\)$/, (b, ct, rl) => `bench ${b} (${ct}, RL ${rl})`],
  [/^bench (\d+)\/(\d+)$/, (a, b) => `bench ${a}/${b}`],
  [/^bench (\d+)$/, (a) => `bench ${a}`],
  [/^Satu jalan menerus dari dasar ke puncak, ([\d.,]+) m dengan grade ([\d.,]+)%\.$/, (len, g) => `One continuous road from the floor to the crest, ${len} m at ${g}%.`],
  [/^Lebar jalan ([\d.,]+) m lebih sempit dari kebutuhan armada ([\d.,]+) m\.$/, (w, req) => `The road is ${w} m wide, narrower than the ${req} m the fleet needs.`],
  [/^(\d+) bench: seluruh kontur valid dan dinding tidak menggantung\.$/, (n) => `${n} benches: every outline is valid and no wall overhangs.`],
  [/^Kontur bukan poligon valid: (.+)$/, (why) => `Outline is not a valid polygon: ${why}`],
  [/^([A-Za-z0-9_-]+) t$/, (n) => `${n} t`],
  [/^(.+) — ([\d.,]+) facet\.$/, (f, n) => `${f} — ${n} facets.`],
  [/^([A-Za-z0-9_]+(?:, [A-Za-z0-9_]+)+)$/, (cols) => cols],
  // WP-56 dynamic currency / volumetric / calendar duration patterns
  [/^jt ([^\s/]+)$/, (c) => `M ${c}`],
  [/^([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (v, c) => `${v} M ${c}`],
  [/^NPV jt ([^\s/]+)$/, (c) => `NPV M ${c}`],
  [/^Value jt ([^\s/]+)$/, (c) => `Value M ${c}`],
  [/^NPV ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (v, c) => `NPV ${v} M ${c}`],
  [/^NPV kum\. jt ([^\s/]+)$/, (c) => `Cum. NPV M ${c}`],
  [/^Cash flow jt ([^\s/]+)$/, (c) => `Cash flow M ${c}`],
  [/^kiri: (Mt|Mm³|–) · kanan: jt ([^\s/]+)$/, (m, c) => `left: ${m} · right: M ${c}`],
  [/^(Rock|Umpan|Waste) (Mt|Mm³|–)$/, (w, m) => `${({ Rock: "Rock", Umpan: "Ore", Waste: "Waste" })[w]} ${m}`],
  [/^SR (t\/t|m³\/m³|–)$/, (u) => `SR ${u}`],
  [/^strip ratio ([−-]?[\d.,]+|–) (t\/t|m³\/m³|–)$/, (v, u) => `strip ratio ${v} ${u}`],
  [/^(.+) ([^\s/]+)\/(\w+) · recovery (.+)%$/, (p, c, u, r) => `${p} ${c}/${u} · recovery ${r}%`],
  [/^mata uang ([^\s/]+|–)$/, (c) => `currency ${c}`],
  [/^\/tahun$/, () => "/year"],
  [/^±([\d.,]+) (Mt|Mm³)\/periode$/, (v, m) => `±${v} ${m}/period`],
  [/^kapasitas ([\d.,]+) (Mt|Mm³)\/periode$/, (v, m) => `capacity ${v} ${m}/period`],
  [/^Kapasitas umpan ([\d.,]+) (Mt|Mm³)\/periode; umur tambang (\d+) periode(?: \(([\d.,]+) tahun\))?\. Periode (\d+) hanya ([\d.,]+) (Mt|Mm³) \((\d+)% kapasitas\), sisa cadangan\.$/, (v, m, p, y, p2, v2, m2, pct) => `Feed capacity ${v} ${m}/period; mine life ${p} periods${y ? ` (${y} ${y === "1" ? "year" : "years"})` : ""}. Period ${p2} has only ${v2} ${m2} (${pct}% of capacity), remaining reserve.`],
  [/^Kapasitas umpan ([\d.,]+) (Mt|Mm³)\/periode; umur tambang (\d+) periode(?: \(([\d.,]+) tahun\))?\.$/, (v, m, p, y) => `Feed capacity ${v} ${m}/period; mine life ${p} periods${y ? ` (${y} ${y === "1" ? "year" : "years"})` : ""}.`],
  [/^Periode (\d+) hanya ([\d.,]+) (Mt|Mm³) \((\d+)% kapasitas\), sisa cadangan\.$/, (p, v, m, pct) => `Period ${p} has only ${v} ${m} (${pct}% of capacity), remaining reserve.`],
  [/^([\d.,]+|–) (Mt|Mm³)$/, (v, m) => `${v} ${m}`],
  [/^(\d+) shell · nilai dalam jt ([^\s/]+) kecuali disebut lain$/, (n, c) => `${n} shells · values in M ${c} unless stated otherwise`],
  [/^Biaya proses ([^\s/]+)\/t$/, (c) => `Processing cost ${c}/t`],
  [/^Biaya jual ([^\s/]+)\/m³$/, (c) => `Selling cost ${c}/m³`],
  [/^Margin\/t produk$/, () => "Margin/t product"],
  [/^Nilai blok \((.+)\)$/, (c) => `Block value (${c})`],
  [/^Volume batuan \(m³\)$/, () => "Rock volume (m³)"],
  [/^Volume umpan \(m³\)$/, () => "Feed volume (m³)"],
  [/^\(selisih maks ([\d.,]+)% dari cash flow terbesar; total sama, selisih ([−-]?[\d.,]+|–) jt(?: ([^\s/]+))?\)\. Periksa rekonsiliasi penjadwalan blok utuh terhadap kolom$/, (p, d, c) => `(max difference ${p}% of the largest cash flow; totals equal, difference ${d} M${c ? ` ${c}` : ""}). Check whole-block schedule reconciliation against the`],
  [/^([−-]?[\d.,]+|–) ([^\s/]+)\/(t|m³)$/, (v, c, u) => `${v} ${c}/${u}`],
  [/^([^\s/]+)\/(t|m³)$/, (c, u) => `${c}/${u}`],
  [/^([^\s/]+)\/t\/m$/, (c) => `${c}/t/m`],
  [/^Nilai\/(t|m³) = nilai pushback ÷ rock tergali di pushback itu, pada harga rencana\.$/, (u) => `Value/${u} = pushback value ÷ rock mined in that pushback, at plan price.`],
  [/^Nilai jt ([^\s/]+)$/, (c) => `Value M ${c}`],
  [/^([\d.,]+) tahun$/, (y) => `${y} ${y === "1" ? "year" : "years"}`],
  [/^([\d.,]+)–([\d.,]+) th$/, (a, b) => `${a}–${b} yr`],
  [/^([\d.,]+) – ([\d.,]+) th$/, (a, b) => `${a} – ${b} yr`],
  [/^(\d+) · ([\d.,–-]+) th$/, (p, y) => `${p} · ${y} yr`],
  [/^(\d+) \(([\d.,]+) th\)$/, (p, y) => `${p} (${y} yr)`],
  [/^([−-]?[\d.,]+|–) \/ ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (a, b, c) => `${a} / ${b} M ${c}`],
  [/^shell demi shell$/, () => "shell by shell"],
  [/^bench demi bench$/, () => "bench by bench"],
  [/^best case · shell demi shell · diskonto ([\d.,]+)%\/tahun · NPV ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (d, v, c) => `best case · shell by shell · discount ${d}%/year · NPV ${v} M ${c}`],
  [/^worst case · bench demi bench · diskonto ([\d.,]+)%\/tahun · NPV ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (d, v, c) => `worst case · bench by bench · discount ${d}%/year · NPV ${v} M ${c}`],
  [/^([\d.,]+) blok shell tidak masuk desain \(([\d.,]+) bijih, ([−-]?[\d.,]+|–) jt ([^\s/]+)\)\.$/, (b, o, v, c) => `${b} shell blocks excluded from design (${o} ore, ${v} M ${c}).`],
  [/^([+−-]?[\d.,]+|–) jt ([^\s/]+) \(([+−-]?[\d.,]+|–)% vs shell\)$/, (v, c, p) => `${v} M ${c} (${p}% vs shell)`],
  [/^RF ([\d.,]+) · ([−-]?[\d.,]+|–) ([^\s/]+)$/, (rf, v, c) => `RF ${rf} · ${v} ${c}`],
  [/^RF ([\d.,]+) · shell (\d+) · rock ([\d.,]+|–) (Mt|Mm³) · NPV rata² ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (rf, sh, r, m, n, c) => `RF ${rf} · shell ${sh} · rock ${r} ${m} · avg NPV ${n} M ${c}`],
  [/^NPV rata² ([−-]?[\d.,]+|–) jt ([^\s/]+)$/, (n, c) => `avg NPV ${n} M ${c}`],
  [/^Umpan \((Mt|Mm³)\)$/, (m) => `Feed (${m})`],
  [/^In-Situ \((Mt|Mm³)\)$/, (m) => `In-Situ (${m})`],
  [/^ROM Terdilusi \((Mt|Mm³)\)$/, (m) => `Diluted ROM (${m})`],
  [/^batang = (volume shell|tonase shell), garis = NPV setelah tiap shell dijadwalkan dan didiskonto\. Pit final dipilih dari NPV terdiskonto, (bukan dari puncak nilai tak terdiskonto \(RF ([\d.,]+)\)|bukan dari nilai tak terdiskonto)\.$/, (w, tail, rf) => `bars = ${w === "volume shell" ? "shell volume" : "shell tonnage"}, lines = NPV after each shell is scheduled and discounted. The final pit is chosen on discounted NPV, ${rf ? `not from the peak undiscounted value (RF ${rf}).` : "not from undiscounted value."}`],
  [/^inkremental · (volume seimbang|tonase seimbang)$/, (w) => `incremental · ${w === "volume seimbang" ? "volume balanced" : "tonnage balanced"}`],
  [/^Setiap batang adalah pit yang berbeda — bentuk, (volume|tonase), dan batasnya ikut berubah\. Karena itu shell bersarang: shell kecil selalu ada di dalam shell besar\.$/, (w) => `Each bar is a different pit — its shape, ${w === "volume" ? "volume" : "tonnage"}, and outline change. Because of this, shells are nested: smaller shells always sit inside larger ones.`],
  [/^m³\/periode$/, () => "m³/period"],
  [/^t\/periode$/, () => "t/period"],
  [/^([\d.,]+) (Mt|Mm³)\/periode$/, (v, m) => `${v} ${m}/period`],
];
export const addPattern = (re, out) => patterns.push([re, out]);

function text(s, report = true, isHtml = false) {
  const m = s.match(/^(\s*)([\s\S]*?)(\s*)$/);
  if (!m[2] || !LETTERS.test(m[2])) return s;
  return m[1] + translateCore(m[2], report, isHtml) + m[3];
}

const SPLIT = /(<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<pre[\s\S]*?<\/pre>|<[^>]+>)/;   // <pre> holds the engine log: already English
const ATTR = /(\s(?:title|placeholder|aria-label|alt)=)("([^"]*)"|'([^']*)')/g;
export function tx(html) {
  return String(html).split(SPLIT).map((p, i) => (i % 2 ? (/^<pre/.test(p) ? p : p.replace(ATTR, (_m, a, _q, dq, sq) => {
    const q = dq !== undefined ? '"' : "'";
    const v = dq !== undefined ? dq : sq;
    return a + q + text(v, true, true) + q;
  })) : text(p, true, true))).join("");
}
export const t = (s) => text(String(s ?? ""), true, false);
