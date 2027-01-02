# PitOpt Tutorial: Step-by-Step Optimization on Real Public Data (MineLib `marvin` Cu-Au)

**Panduan lengkap (`ID / EN`)** untuk menjalankan PitOpt secara lokal dari nol hingga ekspor CAD/Excel/PDF menggunakan dataset nyata publik **MineLib `marvin`** (tambang tembaga-emas *Cu-Au*, 53.271 blok, lisensi **CC BY-SA 3.0 Unported**).

**Complete walkthrough (`ID / EN`)** for running PitOpt locally from scratch through CAD/Excel/PDF export on the public **MineLib `marvin`** dataset (copper-gold *Cu-Au* deposit, 53,271 blocks, **CC BY-SA 3.0 Unported** license).

**Hanya ingin melihat hasil? / Just want to look?** Buka [demo publik](https://pitopt.orebit.id/demo), tanpa instalasi / open the public demo, nothing to install.
**Ingin memakainya lewat asisten AI? / Prefer your AI app?** Ikuti [tutorial MCP / MCP tutorial](https://orebit.id/mcp.html).

> **Mengapa tutorial ini memakai unduhan skrip (bukan berkas mentah di Git)?**
> **Why does this tutorial use a fetch script instead of committing raw data?**
> Data mentah MineLib dilisensikan terpisah di bawah **CC BY-SA 3.0 Unported**. Agar repositori kode tetap ringkas dan atribusi lisensi tetap bersih, berkas mentah `marvin.blocks` diunduh langsung dari sumber resmi, diverifikasi dengan `SHA256`, lalu dikonversi ke CSV PitOpt secara lokal oleh [`scripts/fetch_tutorial_data.py`](../scripts/fetch_tutorial_data.py).

---

## 1. Sumber Data, Sitasi & Lisensi / Dataset Source, Citation & License

- **Dataset:** MineLib `marvin` (Cu-Au open-pit test mine, 53.271 blok ukuran `30 × 30 × 30 m`, 17 jenjang `z = 0..16`, kemiringan referensi `45°` pada 8 tingkat jenjang).
- **Sumber resmi / Official source:** [https://minelib.org/v1/marvin.xhtml](https://minelib.org/v1/marvin.xhtml) (cermin cadangan / fallback mirror: `douglasmazzinghy/2026-MME` di GitHub).
- **SHA256 `marvin.blocks`:** `3d83fa827faf90ec5e71dd8b0d83ec4928052e1881a00f78d3eadbe64dd83538`.
- **Lisensi / License:** [Creative Commons Attribution-ShareAlike 3.0 Unported (CC BY-SA 3.0)](https://creativecommons.org/licenses/by-sa/3.0/) — terpisah dari lisensi kode AGPL-3.0 PitOpt (lihat [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)).
- **Sitasi / Citation:** Daniel Espinoza, Marcos Goycoolea, Eduardo Moreno, & Alexandra N. Newman (2013), *"MineLib: A Library of Open Pit Mining Problems"*, Annals of Operations Research 206(1), 91–114, DOI `10.1007/s10479-012-1258-3`.

---

## 2. Langkah 1 — Instalasi & Persiapan Lingkungan / Install & Environment

Ikuti panduan [`docs/INSTALLATION.md`](INSTALLATION.md) sesuai sistem operasi Anda (membutuhkan Python 3.10+):

```bash
git clone https://github.com/ghoziankarami/pitopt.git
cd pitopt
```

Jalankan launcher sesuai OS untuk membuat `.venv` dan memasang PitOpt secara otomatis, atau pasang manual:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -e .
```

---

## 3. Langkah 2 — Unduh & Konversi Dataset Nyata / Fetch & Convert `marvin`

Jalankan skrip pengambil data tutorial. Skrip ini mengunduh `marvin.blocks` ke `projects/tutorial_marvin/raw/marvin.blocks` (diabaikan oleh Git), memverifikasi `SHA256`, mengonversi koordinat serta unit ke `projects/tutorial_marvin/data/marvin_blocks.csv`, dan memeriksa grid lewat `inspect_csv`:

```bash
python scripts/fetch_tutorial_data.py
```

**Keluaran yang diharapkan / Expected output:**

```text
Verified marvin.blocks SHA256 : 3d83fa827faf90ec5e71dd8b0d83ec4928052e1881a00f78d3eadbe64dd83538
Converted CSV                 : .../projects/tutorial_marvin/data/marvin_blocks.csv (53,271 blocks)
Total tonnage / volume        : 3,186,618,240 t / 1,379,934,905 m3
PitOpt inspect_csv            : regular=True, spacing={'x': 30.0, 'y': 30.0, 'z': 30.0}, warnings=0
```

**Cara konversi unit yang dilakukan skrip / Unit conversion notes:**
- **Koordinat metrik / Metric centroids:** MineLib menyimpan indeks kisi `(x, y, z)` (`0..60 × 0..59 × 0..16`); skrip mengubahnya ke titik pusat blok dalam meter (`X = x*30 + 15`, `Y = y*30 + 15`, `Z = z*30 + 15`, `Z` naik ke atas).
- **Tonase & blok tepi topografi / Tonnage & partial surface blocks:** Blok bawah tanah penuh bervolume `27.000 m³` dengan densitas bervariasi `tonn / 27.000` (`2,267–2,750 t/m³`). Blok permukaan yang terpotong topografi (`tonn < 61.200,012 t`) diberi volume parsial `VOLUME = tonn / 2,266667` dan `DENSITY = 2,266667` agar total massa `3.186.618.240 t` terkonservasi 100%.
- **Basis kadar seragam / Uniform grade basis:** Karena PitOpt menggunakan satu `grade_basis: mass_percent` untuk seluruh produk dalam satu proyek, `au_ppm` (`g/t`) dikonversi menjadi `AU_PCT = au_ppm / 10.000` dan dipasangkan dengan `price_unit: g` (`12 USD/g`).

---

## 4. Langkah 3 — Luncurkan UI Lokal & Buat/Buka Proyek / Launch Local UI & Project

Jalankan aplikasi web lokal:

```bash
python -m pitopt ui --root . --port 8765
```

Browser akan membuka `http://127.0.0.1:8765`. Ada dua cara memakai dataset `marvin`:

1. **Cara A — Proyek siap pakai (disarankan untuk mencocokkan angka tutorial):**
   Pilih proyek **`MineLib Marvin (Cu-Au)`** (`tutorial_marvin`) dan skenario **`Dasar · shells`** pada pemilih di bagian atas halaman (`projects/tutorial_marvin/project.yaml` sudah terisi lengkap beserta catatan provenance).
2. **Cara B — Unggah CSV dari nol lewat UI (`00 Estimasi Cepat` › `Pengaturan Lengkap`):**
   - Klik **`00 Estimasi Cepat`** di sidebar, pilih tab **`Pengaturan Lengkap`**.
   - Isi **Nama proyek** (mis. `marvin_unggah`), lalu unggah `projects/tutorial_marvin/data/marvin_blocks.csv` (topografi dikosongkan — PitOpt memakai puncak block model).
   - Pada **2 · Kolom & ukuran blok**, pastikan pemetaan kolom **`X`**, **`Y`**, **`Z`**, **`DENSITY`**, serta ukuran **`dx = 30`**, **`dy = 30`**, **`dz = 30`**.
   - Pada **3 · Ekonomi & Geoteknik, jadwal**, isi seluruh field wajib agar tombol **`Buat proyek`** aktif:
     - `Basis kadar`: `mass_percent`
     - `Biaya tambang`: `0.9` (`USD/t`) · `Biaya proses (umpan)`: `4.0` (`USD/t`)
     - Produk 1: `AU` · kolom `AU_PCT` · harga `12` · satuan `g` · recovery `0.60` · biaya jual `0.2`
     - Klik **`+ Produk`** untuk Produk 2: `CU` · kolom `CU_PCT` · harga `2000` · satuan `t` · recovery `0.88` · biaya jual `720`
     - `Sudut lereng overall`: `45` · `Tinggi bench`: `30` · `Sudut muka bench`: `70`
     - `Kapasitas umpan`: `20000000` (`t/periode`) · `Diskonto`: `0.1`
   - Klik **`Buat proyek`**.
   - **Catatan penting tentang paritas MineLib:** Formulir **`Pengaturan Lengkap`** di UI saat ini tidak menyediakan pemetaan kolom **`VOLUME`** (`volume_col`), batas tonase tambang total **`schedule.total_capacity`** (`60.000.000 t/periode`), maupun **`design.detail.ramp`** (`truck_width_m`). Tanpa `volume_col: VOLUME`, seluruh blok permukaan dihitung penuh `30 × 30 × 30 m` (menghasilkan UPIT `RF 1.00` sebesar `$1.378.294.682`, bukan `$1.415.655.436`). Untuk mereproduksi angka persis MineLib `marvin` (`527,15 Mt` dan `$1.415.655.436`), gunakan **Cara A (`projects/tutorial_marvin/project.yaml`)** atau tambahkan `volume_col: VOLUME`, `schedule.total_capacity: 60000000.0`, serta blok `design.detail` pada `project.yaml` hasil wizard.

---

## 5. Langkah 4 — Periksa `02 QA Data` / Inspect Data QA

Sebelum menjalankan solver, buka **`02 QA Data`** (`#/qa`) atau validasi lewat CLI:

```bash
python -m pitopt validate --config projects/tutorial_marvin/project.yaml
```

![02 QA Data MineLib Marvin](images/tutorial/01-qa.png)

Periksa arti setiap baris pemeriksaan pada `02 QA Data`:

| Pemeriksaan / Check | Status | Arti pada MineLib `marvin` / Meaning on `marvin` |
|---|---|---|
| **Grid reguler** / Regular grid | `OK` | 53.271 blok terkonfirmasi berukuran seragam `30 × 30 × 30 m` (kisi kerucut lereng presisi). |
| **Topografi** / Topography | `Peringatan` | Tidak ada file DXF terpisah; PitOpt otomatis menurunkan permukaan dari puncak block model (`marvin.blocks` sudah membuang blok udara). |
| **Model menutupi topografi di dalam pit** | `Peringatan` | Selisih `17.758.243 m³` (`9,0%` volume galian desain) muncul karena sebagian blok puncak di `z = 12..16` hanya terisi parsial (`VOLUME < 27.000 m³`), sedangkan elevasi puncak blok diukur pada muka atas penuh `z + 15 m`. Normal untuk blok parsial tanpa DXF permukaan halus. |
| **Pit tertutup di dalam model** | `Peringatan` | Pada RF 0,80 pit akhir menyentuh dasar model di **29 blok** (`z = 0`, 0 blok di tepi samping). Lihat penjelasannya di Bagian 8. |

---

## 6. Langkah 5 — Pahami `03 Parameter` & Sumber Angka / Parameters & Provenance

Buka **`03 Parameter`** (`#/parameter`). Setiap parameter menampilkan badge sumber (**`DOKUMEN`** dari publikasi MineLib atau **`ASUMSI`** untuk parameter desain praktis yang tidak dipublikasikan MineLib):

![03 Parameter MineLib Marvin](images/tutorial/02-parameter.png)

| Parameter | Nilai / Value | Sumber / Source |
|---|---|---|
| Ukuran blok (`dx × dy × dz`) | `30 × 30 × 30 m` | `DOKUMEN` — `marvin.xhtml` (`30x30x30 meters`) |
| Sudut lereng & template (`overall_angle_deg`, `max_bench_levels`) | `45.0°`, `8` tingkat | `DOKUMEN` — `marvin.xhtml` (`45 degrees using 8 levels`) |
| Biaya tambang (`mining_cost_per_tonne`) | `0.90 USD/t` | `DOKUMEN` — `marvin.xhtml` (`mine cost = 0.9 per ton`) |
| Biaya proses (`processing_cost_per_tonne`) | `4.00 USD/t` | `DOKUMEN` — `marvin.xhtml` (`Proc_cost = 4.0`) |
| Emas (`AU`: `price`, `price_unit`, `plant_recovery`, `selling_cost_per_tonne`) | `12.0 USD/g`, `0.60`, `0.20 USD/g` | `DOKUMEN` — `marvin.xhtml` (`Price_AU=12, Rec_AU=0.6, Selling_AU=0.2`) |
| Tembaga (`CU`: `price`, `price_unit`, `plant_recovery`, `selling_cost_per_tonne`) | `2,000 USD/t`, `0.88`, `720 USD/t` | `DOKUMEN` — `marvin.xhtml` (`Price_CU=20×100, Rec_CU=0.88, Selling_CU=7.2×100`) |
| Kapasitas olah & tambang (`ore_capacity`, `total_capacity`) | `20 Mt/th`, `60 Mt/th` | `DOKUMEN` — `marvin.xhtml` (`C1 < 20M`, `C0 < 60M`) |
| Tingkat diskonto (`discount_rate`) | `10%` (`0.10`) | `DOKUMEN` — `marvin.xhtml` (`Discount rate = 0.1`) |
| Sudut muka bench & parameter ramp (`bench_face_angle_deg`, `truck_width_m`, `grade_pct`) | `70°`, `6.5 m`, `10%` | `ASUMSI` — MineLib hanya menerbitkan sudut overall `45°`, tidak menerbitkan geometri armada/jenjang. |

---

## 7. Langkah 6 — Jalankan Optimasi (`04 Jalankan` / CLI `pitopt run`)

Klik **`04 Jalankan`** › **`Jalankan tutorial_marvin`** di UI, atau jalankan dari terminal:

```bash
python -m pitopt run --config projects/tutorial_marvin/project.yaml
```

Pada laptop modern (Python 3.12 + solver `scipy_dinic`), 53.271 blok (1.055.539 busur presedensi) dan 7 shell RF (`0.50 .. 1.10`) selesai dalam **~11 detik** dengan kebutuhan estimasi memori `1,17 GB` (tanpa perlu menonaktifkan pemeriksaan RAM).

---

## 8. Langkah 7 — Baca Hasil, Peringatan & `Pit by Pit` / Read Results & Warnings

Buka **`05 Hasil › Ringkasan`** (`#/ringkasan`):

![05 Ringkasan Hasil MineLib Marvin](images/tutorial/03-ringkasan.png)

### Ringkasan KPI Teramati (Pit Final Terpilih: Shell 4 · RF `0.80`)

| Metrik / Metric | Nilai / Value | Catatan / Notes |
|---|---|---|
| **Pit final terpilih** (`criterion: average`) | Shell **4** (`RF 0.80`) | Dipilih otomatis oleh `maximum average-case NPV` (`tolerance 0.01`). |
| **Nilai tak terdiskonto** (`value_undiscounted`) | **$1.362.535.140** | `1.362,54 jt USD` |
| **NPV Rencana** (`npv_plan`, specified case) | **$610.232.204** | `610,23 jt USD` · 14 periode · diskonto `10%/th` |
| **NPV Best Case / Worst Case** | **$687.868.257** / **$602.842.891** | Batas atas shell-demi-shell vs batas bawah bench-demi-bench |
| **Total batuan (`rock`) / Umpan (`ore`) / `waste`** | **417,00 Mt** / **269,69 Mt** / **147,31 Mt** | Strip ratio **0,55 t/t** · volume **164,63 Mm³** |
| **Logam terambil (`AU` / `CU`)** | **92,3 t** (`92 t`) / **1.349.439 t** | Pada recovery 60% Au dan 88% Cu |
| **Pushback & kedalaman maks** | **2** pushback (RF `0.60`, `0.80`) · **450 m** | Crest RL `450.0 m`, Toe RL `0.0 m` |
| **Desain bench seragam vs shell** | Rock `+8,4%`, Ore `+3,7%`, Value `+0,3%` | Tinggi bench `30 m`, muka `70°`, berm `19,08 m` (`45,0°` overall) |
| **Verifikasi independen (`walls / cone / schedule`)** | **0 / 0 / 0 pelanggaran** | Seluruh kendala lereng dan presedensi jadwal terpenuhi |

### Arti 3 Peringatan Aktif di Kotak Peringatan / Meaning of Active Warnings

1. **`BASIS DESAIN RASTER`** — Jadwal `14 periode` dan NPV `$610,23 jt` dihitung dari blok di dalam cangkang optimasi (*shell*). PitOpt juga menjadwalkan ulang blok di dalam desain bench (`+8,4% rock`, `+0,3% value`): `15 periode`, dengan NPV `$56,03 jt` lebih tinggi dari shell. Jadwal ini memakai ambang blok `in_design ≥ 0,5`, dan biaya ramp serta desain detail belum dibuktikan. Periksa layar **`05 Hasil › Desain`** sebelum menerbitkan angka cadangan final.
2. **`PIT TIDAK TERTUTUP`** — Cangkang pit RF `0.80` menyentuh lantai terbawah model (`z = 0`) di **29 blok** (dan pada RF `1.00` di **72 blok**), sementara 0 blok menyentuh batas samping (`lateral`). Ini sifat asli grid `marvin` (`17` jenjang saja) — bila ini data tambang Anda sendiri, perluas blok ke bawah agar optimasi berhenti murni karena ekonomi.
3. **`ASUMSI`** — Menandai `3` parameter yang belum berasal dari dokumen studi (`sudut muka bench`, `truck_width_m`, `grade_pct`). Ganti nilainya dengan spesifikasi geoteknik dan armada tambang Anda.

> **Mengapa `BREAK-EVEN HARGA` tampil `–`?**
> Pada layar **`05 Hasil › Sensitivitas`**, faktor harga terendah yang diuji secara bawaan adalah `0.70` (`70%` harga rencana), dan pada faktor `0.70` NPV pit RF `0.80` masih positif (`+$89,61 jt`), sehingga titik impas berada di bawah `70%` harga rencana.

Buka **`05 Hasil › Pit by Pit`** (`#/pit-by-pit`) untuk melihat seluruh 7 shell (`RF 0.50` hingga `1.10`):

![05 Pit by Pit MineLib Marvin](images/tutorial/04-pit-by-pit.png)

---

## 9. Langkah 8 — Desain Detail (`06 Desain Detail`) & Ekspor (`09 Ekspor`)

1. Buka **`06 Desain Detail › Generate & Tinjau`** (`#/d-generate`), lalu klik **`Generate desain`** (atau atur sektor/ramp lebih dulu di `Crest & Sektor` dan `Ramp`).
   - PitOpt membangun 15 jenjang praktis (`H = 30 m`, berm `19,08 m`, spiral ramp 2 lajur lebar `25 m`, grade `10%`) dan langsung menampilkan **3 peringatan `BLOKIR / DILUSI`** (`rock -11,0%`, `ore -10,7%`, `value -10,4%` terhadap shell).
   - **Kenapa muncul?** Dengan `anchor: floor`, offset jenjang dari kontur dasar yang sempit + jalan angkut 25 m memangkas sebagian tonase di dinding atas dibanding shell blok `RF 0.80`. Anda dapat mengatur sudut muka bench, kriteria berm, dan sektor di **`Crest & Sektor`** (`#/d-sektor`), mengubah lebar jalan (`truck_width_m` / `width_m`) dan kemiringan tanjakan (`grade_pct`) di **`06 Desain Detail › Ramp`** (`#/d-ramp`), atau mengubah `design.detail.anchor` (`floor` vs `crest`) di `project.yaml` sebelum mengekspor DXF jenjang/ramp di **`06 Desain Detail › Ekspor`**.

![06 Desain Detail MineLib Marvin](images/tutorial/05-desain-detail.png)

2. Buka **`09 Ekspor`** (`#/ekspor`) untuk mengunduh laporan **`Excel` (`.xlsx`)**, **`PDF` (`.pdf`)**, **`DXF` (`.dxf`)**, **`HTML 3D` (`.html`, 100% offline 0-CDN)**, atau **`Paket lengkap (.zip)`**:

![09 Ekspor MineLib Marvin](images/tutorial/06-ekspor.png)

---

## 10. Cek Kewajaran / Sanity Check vs Referensi Publikasi MineLib

Membandingkan hasil PitOpt dengan nilai optimum terpublikasi MineLib ([`marvin.xhtml`](https://minelib.org/v1/marvin.xhtml)) memvalidasi kebenaran konversi data, valuasi multi-produk, dan solver maximum-closure:

| Tolok Ukur / Benchmark | Nilai Referensi MineLib | Hasil PitOpt (`tutorial_marvin`) | Penjelasan Perbedaan / Explanation |
|---|---|---|---|
| **UPIT (Undiscounted Pit Limit, `RF = 1.00`)** | **$1.415.655.436** (`Hochbaum pseudoflow`) | **$1.415.655.436** (`1.415.655.436,43`, Shell 6, `8.516` blok, `527,15 Mt` rock, `308,86 Mt` ore) | **Cocok hingga 1 USD.** Membuktikan formulasi margin Au+Cu, penanganan blok parsial permukaan, dan graf presedensi 45° (8 tingkat) PitOpt identik dengan UPIT MineLib. |
| **Pemilihan Pit Akhir (`average` NPV)** | Tidak memakai seleksi RF Whittle | Shell 4 (`RF 0.80`): undiscounted **$1.362.535.140**, NPV **$610.232.204** (vs **$583.867.454** pada `RF 1.00`) | Memangkas shell terluar ber-strip-ratio tinggi menaikkan NPV terdiskonto sebesar `+$26,36 jt` sekaligus mengurangi `110,1 Mt` batuan tergali. |
| **CPIT Discounted Schedule NPV** | **$820.726.048** (heuristik LP-gap 5,0%, batas atas LP **$863.916.131**) | **$610.232.204** (`RF 0.80` specified case) / **$687.868.257** (best case) | **Perbedaan formulasi jadwal, bukan error:** MineLib CPIT menyelesaikan *Mixed-Integer Program* per-blok-per-periode (bebas memilih blok kadar tertinggi per tahun tanpa kendala geometri kerja), sedangkan PitOpt menjadwalkan urutan **pushback praktis** (`2` pushback berurutan) agar dapat ditambang secara operasional. |

---

## 11. Verifikasi Otomatis / Automated Replay Verification

Tutorial ini diverifikasi otomatis oleh `tests/test_tutorial_replay.py` (menjalankan `scripts/fetch_tutorial_data.py`, `pitopt validate`, `pitopt run`, pemeriksaan KPI & paritas UPIT MineLib `$1.415.655.436`, integritas ekspor `.xlsx`/`.pdf`/`.html`/`.dxf`, dan `DesignService`):

```bash
pytest -q tests/test_tutorial_replay.py
```
