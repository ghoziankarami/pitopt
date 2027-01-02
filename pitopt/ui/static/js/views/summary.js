// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
import { S } from "../store.js";
import { A } from "../actions.js";
import { fmt, fmtInt, mUSD, mt, pcts, signed, esc, tr, reportUnits, unitLabels, matAmt, srAmt, formatYears } from "../util.js";
import { pitByPit, pitLegend, sensitivity } from "../charts.js";
import { kpi, pageHead, empty, banners, productsOf } from "./common.js";

export function render() {
  const r = S.results;
  if (!r) return empty("Ringkasan hasil");
  const k = r.kpis, p = r.params;
  const u = reportUnits(r), L = unitLabels(u);
  const prods = productsOf(r);
  const cls = p.block_model.include_classes?.length ? p.block_model.include_classes.join(" + ") : "semua kelas";
  const dom = p.block_model.ore_domains?.length ? `domain ${p.block_model.ore_domains.join(", ")}` : "semua domain";
  const be = k.breakeven, lev = k.leverage, dc = k.design_change;
  const rb = r.qa.reblock;
  const yrs = formatYears(k.periods, u);
  const lifeSubParts = [];
  if (yrs != null && u.periodYears !== 1) lifeSubParts.push(`${yrs} tahun`);
  if (k.capacity) lifeSubParts.push(`±${fmt(k.capacity / 1e6, 2)} ${esc(L.capUnit)}`);
  const lifeUnit = u.periodYears != null && u.periodYears !== 1 ? "periode" : (yrs != null ? "tahun" : "periode");
  const npvRasterNote = r.design?.reconciliation?.schedule_reconciliation
    ? ` · NPV raster ${signed(r.design.reconciliation.schedule_reconciliation.npv_diff / 1e6, 2)} ${esc(L.moneyM)}`
    : "";
  const cards = [
    kpi("Nilai tak terdiskonto", mUSD(k.value_undiscounted), esc(L.moneyM), `RF ${fmt(k.final_rf, 2)} · ${fmtInt(k.value_undiscounted)} ${esc(L.cur)}`),
    kpi("NPV rencana", mUSD(k.npv_plan), esc(L.moneyM), `${esc(k.plan_label.includes("strip") ? "strip" : "specified case")} · diskonto ${pcts(k.discount_rate, 0)}/tahun · ${k.periods ?? "–"} periode`, "", "accent"),
    kpi("NPV best case", mUSD(k.npv_best), esc(L.moneyM), "shell demi shell · batas atas", "", "good"),
    kpi("NPV worst case", mUSD(k.npv_worst), esc(L.moneyM), "bench demi bench · batas bawah", "", "bad"),
    kpi("Rock", mt(matAmt(k, "rock", u)), esc(L.matM), "total material tergali"),
    kpi("Umpan (ore)", mt(matAmt(k, "ore", u)), esc(L.matM), `${esc(dom)} · ${esc(cls)}`),
    kpi("Waste", mt(matAmt(k, "waste", u)), esc(L.matM), `strip ratio ${fmt(srAmt(k, u), 2)} ${esc(L.sr)}`),
    kpi("Kedalaman maks", fmt(k.max_depth_m, 0), "m", `crest RL ${fmt(k.crest_rl, 1)} · toe RL ${fmt(k.toe_rl, 1)}`),
    ...prods.slice(0, 2).map(([name, pr]) => kpi(name, fmtInt(pr.tonnes), "t", `${fmtInt(pr.price)} ${esc(L.cur)}/${esc(pr.price_unit)} · recovery ${pcts(pr.recovery, 2)}`)),
    kpi("Umur tambang", k.periods ?? "–", lifeUnit, lifeSubParts.join(" · ")),
    kpi("Pushback", k.pushbacks ?? "–", "tahapan", esc(tr(k.pushback_reason))),
    kpi("Break-even harga", be != null ? fmt(be * 100, 1) : "–", "% harga rencana", "pit final tetap, dinilai ulang", be != null && be > 0.85 ? "risk" : "", "bad"),
    kpi("Leverage harga", lev != null ? fmt(lev, 1) : "–", "× %NPV / %harga", "semua produk bersama"),
    kpi("Desain vs shell", dc ? signed(dc.value_change * 100, 1) : "–", "% value", dc ? `rock ${signed(dc.rock_tonnes_change * 100, 1)}% · ore ${signed(dc.ore_tonnes_change * 100, 1)}% · bench ${fmt(r.design.bench_height, 0)} m${npvRasterNote}` : "desain bench tidak aktif"),
    rb ? kpi("Rekonsiliasi reblock", fmt(rb.output_volume - rb.source_volume, 3), "m³ selisih", `${fmtInt(rb.blocks)} blok ${rb.target.map((v) => fmt(v, 0)).join("×")} m`, "", "good")
       : kpi("Blok dipakai", fmtInt(r.meta.blocks), "blok", `${fmt(p.block_model.dx, 0)}×${fmt(p.block_model.dy, 0)}×${fmt(p.block_model.dz, 0)} m`),
  ];
  const matWord = L.isVol ? "volume shell" : "tonase shell";
  const headSub = `Pit final RF <span class="num">${fmt(k.final_rf, 2)}</span> · ${esc(k.plan_label.includes("strip") ? "rencana strip" : "rencana specified case")} · diskonto <span class="num">${pcts(k.discount_rate, 0)}</span>/tahun${k.capacity ? ` · kapasitas <span class="num">${fmt(k.capacity / 1e6, 2)}</span> ${esc(L.capUnit)}` : ""} · mata uang ${esc(L.cur)}`;
  return `<div class="page">
  ${pageHead("Ringkasan hasil", headSub,
    ["Excel", "DXF", "PDF", "HTML 3D"].map((x) => `<button class="btn" data-act="exportKind" data-kind="${x}">${x}</button>`).join(""))}
  ${banners(r)}
  <div class="grid g4">${cards.join("")}</div>
  <div class="grid g2 g-summary" style="margin-top:16px">
    <div class="card"><div class="cardhead"><h2>Pit by pit</h2><span class="lbl">nilai &amp; NPV tiap shell RAF</span><a class="to" data-go="pit-by-pit">Buka layar penuh →</a></div>
      <p class="howto"><b>Cara baca:</b> batang = ${matWord}, garis = NPV setelah tiap shell dijadwalkan dan didiskonto. Pit final dipilih dari NPV terdiskonto, ${r.final_pit.peak_undiscounted ? `bukan dari puncak nilai tak terdiskonto (RF ${fmt(r.final_pit.peak_undiscounted.rf, 2)}).` : "bukan dari nilai tak terdiskonto."}</p>
      <div class="chart">${pitByPit(r.pit_by_pit, { w: 760, h: 340, compact: true, units: u })}</div>${pitLegend()}</div>
    <div class="card"><div class="cardhead"><h2>Sensitivitas harga</h2><a class="to" data-go="sensitivitas">Buka →</a></div>
      <p class="howto"><b>Cara baca:</b> pit final <b>tetap</b>, hanya dinilai ulang pada harga lain — berbeda dari RAF, yang mengoptimasi ulang pit di tiap harga.</p>
      <div class="chart">${r.sensitivity ? sensitivity(r.sensitivity, { w: 460, h: 320, units: u }) : `<div class="empty">Sensitivitas tidak dihitung di skenario ini.</div>`}</div>
      <div class="legend"><span class="li"><i class="ln" style="border-color:var(--accent)"></i>NPV rencana</span><span class="li"><i class="box" style="background:var(--bad-fill)"></i>Zona NPV negatif</span></div></div>
  </div>
  ${r.reserve_statement ? renderReserveCard(r.reserve_statement, prods, u, L) : ""}
</div>`;
}

function renderReserveCard(rs, prods, u, L) {
  const wf = rs.waterfall || {};
  const cats = (rs.scheduled_lom?.categories || rs.shell?.categories || []);
  const pNames = prods.map(([n]) => n);
  const inSituHdr = L.isVol ? `In-Situ (${L.matM})` : "In-Situ (Mt)";
  const romHdr = L.isVol ? `Umpan (${L.matM})` : "ROM Terdilusi (Mt)";
  return `<div class="card" style="margin-top:16px">
    <div class="cardhead">
      <h2>Pernyataan Cadangan Mineral &amp; Rekonsiliasi (Basis JORC / KCMI)</h2>
      <span class="lbl">luas bukaan shell ${fmt(wf.pit_shell_area_ha, 2)} ha · rencana LoM ${fmt(wf.scheduled_lom_area_ha, 2)} ha</span>
    </div>
    <p class="howto"><b>Konversi teraudit:</b> Terukur → Terbukti (Proved)${rs.downgraded_measured_to_probable ? " (diturunkan ke Probable)" : ""}, Tertunjuk → Terkira (Probable), Tereka (Inferred) → Waste di dalam pit (0 cadangan). Kadar ROM sudah mencakup dilusi.</p>
    <div style="overflow:auto">
      <table class="t">
        <thead>
          <tr>
            <th class="l">Kategori</th>
            <th>Luas (ha)</th>
            <th>${inSituHdr}</th>
            <th>${romHdr}</th>
            ${pNames.map((n) => `<th><span>Kadar ROM</span> <span class="num">${esc(n)}</span></th><th><span>Terambil</span> <span class="num">${esc(n)}</span> <span>(t)</span></th>`).join("")}
          </tr>
        </thead>
        <tbody>
          ${cats.map((c) => `<tr class="${c.category === "Total" ? "tot" : ""}">
            <td class="l"><b>${esc(c.category)}</b></td>
            <td class="num">${fmt(c.area_ha, 2)}</td>
            <td class="num">${mt(L.isVol ? c.volume_m3 : c.insitu_tonnes)}</td>
            <td class="num">${mt(L.isVol ? (c.volume_m3 == null ? null : (c.rom_tonnes > 0 ? c.volume_m3 * (S.results.params.economics.mining_recovery ?? 1) * (1 + (S.results.params.economics.dilution ?? 0)) : 0)) : c.rom_tonnes)}</td>
            ${pNames.map((n) => `<td class="num">${fmt(c.rom_grades?.[n] ?? 0, 3)}</td><td class="num">${fmtInt(c.payable_tonnes?.[n] ?? 0)}</td>`).join("")}
          </tr>`).join("")}
        </tbody>
      </table>
    </div>
  </div>`;
}

A.exportKind = (el) => {
  const ext = { Excel: ".xlsx", PDF: ".pdf", DXF: "_pit_face_position.dxf", "HTML 3D": "_3d_viewer.html" }[el.dataset.kind];
  const f = S.results.outputs.find((o) => o.name.endsWith(ext));
  if (!f) return import("../util.js").then((u) => u.toast(`Berkas ${el.dataset.kind} tidak ditemukan untuk skenario ini`));
  A.download({ dataset: { file: f.name } });
};
