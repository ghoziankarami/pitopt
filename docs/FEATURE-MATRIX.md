# PitOpt Feature Matrix: Web Demo vs Local Install (ID / EN)

**Dokumen kanonis (`WP-22` / `DMO-01`)** — Satu sumber kebenaran mengenai batas fitur antara **Demo Web Publik** (`PITOPT_DEMO=1`, `https://pitopt.orebit.id/demo`) dan **Instalasi Lokal** (`pitopt ui` / desktop), serta penjelasan bahasa awam untuk setiap peringatan pada dataset demo (`porphyry_synthetic`, `example_tin`).

**Canonical document (`WP-22` / `DMO-01`)** — Single source of truth for feature boundaries between the **Public Web Demo** (`PITOPT_DEMO=1`, `https://pitopt.orebit.id/demo`) and **Local Install** (`pitopt ui` / desktop), plus plain-language explanations for every warning on the demo datasets (`porphyry_synthetic`, `example_tin`).

> Dipakai sebagai acuan oleh `WP-23` (gating UI mode demo) dan `WP-27` (tabel perbandingan di landing page).
> Used as the canonical reference by `WP-23` (demo-mode UI gating) and `WP-27` (landing-page comparison table).

---

## 1. Legenda Klasifikasi / Classification Legend

| Kode / Code | Arti (ID) | Meaning (EN) | Perilaku Teknis / Technical Behaviour |
|---|---|---|---|
| `WEB ✅` | Jalan penuh di web demo | Works fully on web demo | Endpoint `GET` atau komputasi klien berjalan penuh (`200 OK`) pada proyek studi kasus. |
| `WEB ◐` | Jalan di memori (tidak tersimpan) | In-memory only (not saved) | Berjalan di memori server sesi demo (`DEMO_ALLOWED_POSTS`), tidak ditulis ke YAML/disk; hilang bila sesi berakhir atau server restart. |
| `WEB 🔒` | Lokal saja (diblokir di web demo) | Local install only (blocked on web demo) | Endpoint mengembalikan HTTP `403` pada mode demo (`pitopt/ui/server.py`); membutuhkan instalasi lokal. |
| `LOKAL ✅` | Jalan penuh di instalasi lokal | Works fully on local install | Tersedia penuh pada `pitopt ui` (non-demo) dengan data dan berkas proyek di mesin pengguna. |

---

## 2. Ringkasan Penegakan Server (`pitopt/ui/server.py`)

### Mode Demo (`App.demo_mode = True` / `PITOPT_DEMO=1`)

- **Proyek yang diizinkan (`App.demo_projects`):** hanya `porphyry_synthetic` dan `example_tin` (`server.py:127`). Permintaan ke proyek lain mengembalikan `404` (`server.py:819–820`).
- **Rute halaman:** `GET /` menyajikan `landing.html` (halaman produk); `GET /demo` dan `GET /index.html` menyajikan workspace interaktif `index.html` (`server.py:898–902`). Pada instalasi lokal, `GET /` langsung membuka workspace `index.html`.
- **Endpoint `POST` yang diizinkan (`DEMO_ALLOWED_POSTS`, `server.py:79`):**
  - `POST /api/design/state` — menghitung status, sektor, ukuran ramp, dan validasi parameter desain detail di memori (dibatasi: maks 64 field, list maks 16 item, angka absolut `<= 100000`, sudut `5°–85°`, string `<= 256` karakter; `server.py:774–796`).
  - `POST /api/design/run` — menjalankan generator desain bench & ramp (`DesignService`) di memori; tidak menulis ke YAML atau disk (dibatasi 1 job demo berjalan sekaligus; `server.py:774–801`, `design_service.py:192–196`).
  - `POST /api/design/cancel` — membatalkan job generate desain yang sedang berjalan (`server.py:802–804`).
- **Endpoint `POST` yang diblokir (`403`, `server.py:929–930`):**
  - `/api/run`, `/api/cancel` (solver optimasi pit & jadwal)
  - `/api/save`, `/api/validate`, `/api/derive` (edit/validasi/simpan skenario YAML)
  - `/api/rename`, `/api/delete` (ubah nama / hapus proyek & skenario)
  - `/api/upload`, `/api/reblock`, `/api/create-project`, `/api/quick/ram`, `/api/quick/sample` (unggah data & buat proyek)
  - `/api/design/export` (menulis DXF/CSV/XLSX/JSON desain detail ke folder output disk)
- **Endpoint `GET` yang diblokir (`403`, `server.py:821–822`):**
  - `/api/package` (unduh paket `.zip` gabungan)
  - `/api/delete-preview` (pratinjau penghapusan berkas)
  - `/api/inspect` (inspeksi berkas data unggahan)
  - `/api/uniques` (nilai unik kolom domain/kelas pada CSV unggahan)
- **Endpoint `GET` yang diizinkan (`200 OK` untuk proyek demo):**
  - `/api/meta`, `/api/projects`, `/api/results` (tanpa `grids3d`), `/api/grids3d` (lazy-load 3D), `/api/config`, `/api/job`, `/api/current-job`, `/api/blockmeta`, `/api/blockslice`, `/api/blocks3d` (atribut blok untuk 3D Studio), `/api/section`, `/api/runlog`, `/api/download` (unduh satu per satu berkas output yang sudah ada), `/api/design/blocks`, `/api/design/job`, `/api/design/result`, `/api/design/plan`, `/api/design/section`, `/static/*`, `/static/vendor/plotly.min.js`, `/static/vendor/three.min.js`.
- **Perilaku klien saat ini (baseline sebelum `WP-23`):** `util.js:26` mencegat setiap respons `403` saat `body.demo`, menghapus modal aktif, lalu mengalihkan halaman diam-diam ke `#/unggah`. `manage.js:14` langsung mengalihkan klik `Kelola` ke `#/unggah`.

---

## 3. Matriks Kontrol Global (Header & Sidebar)

| Fitur / Kontrol (`ID` / `EN`) | Lokasi UI (`file`) | Endpoint & Status Demo | Demo Web | Instal Lokal | Catatan / Target `WP-23` |
|---|---|---|---|---|---|
| Tautan merek `PitOpt` | Header (`app.js:104`) | `GET /` (`200`) | `WEB ✅` | `WEB/LOKAL ✅` | Kembali ke landing `/` di demo; muat ulang workspace di lokal. |
| Pemilih `Proyek` / `Project` (`#proyek`) | Header (`app.js:106`) | `GET /api/config`, `/api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Demo terbatas pada `porphyry_synthetic` & `example_tin`. |
| Pemilih `Skenario` / `Scenario` (`#skenario`) | Header (`app.js:107`) | `GET /api/config`, `/api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Memilih skenario yang tersedia pada proyek terpilih. |
| Tombol `Kelola` / `Manage` (`data-act="manage"`) | Header (`app.js:110`, `manage.js:13–61`) | Di demo redirect `#/unggah`; lokal `/api/rename`, `/api/delete-preview`, `/api/delete` | `WEB 🔒` | `LOKAL ✅` | Di lokal, proyek bawaan `example_tin` & `porphyry_synthetic` tetap dilindungi dari rename/hapus (`server.py:400,436`). `WP-23`: beri badge `🔒` & disable di demo. |
| Pengalih bahasa `ID` / `EN` (`data-act="lang"`) | Header (`app.js:111`, `i18n.js`) | Klien lokal + `en.json` (`200`) | `WEB ✅` | `LOKAL ✅` | Berfungsi penuh di kedua mode. |
| Pengalih tema `☀` / `☾` (`data-act="theme"`) | Header (`app.js:112`) | Klien (`localStorage`) | `WEB ✅` | `LOKAL ✅` | Mode terang/gelap bekerja penuh. |
| Tombol kanan header: `Pakai data Anda →` (demo) / `Ekspor .zip` (lokal) | Header (`app.js:113`) | Demo `#/unggah`; Lokal `GET /api/package` | `WEB ✅` (navigasi) / `WEB 🔒` (zip) | `LOKAL ✅` | `app.js:113` memakai string hardcoded `Pakai data Anda →` tanpa `t()` (perlu dipindah ke `t()` di `WP-23`). |
| Banner atas mode demo (`#demo-banner`) | Atas halaman (`app.js:38–42`) | `GET /api/meta` (`200`) | `WEB ✅` | — | Menampilkan pengingat dataset studi kasus + tautan `/` dan `#/unggah`. |
| Status pill sidebar (`00`–`04`, `06`) | Sidebar (`app.js:62–89`) | Klien dari `S.results` & `D.state` | `WEB ✅` | `LOKAL ✅` | Temuan: sebelum `/api/results` selesai dimuat, pill menampilkan `belum` / `not yet`; `WP-23` akan menggantinya ke status memuat `…`. |
| Ringkasan `PIT FINAL AKTIF` | Footer sidebar (`app.js:128`) | Klien dari `S.results` | `WEB ✅` | `LOKAL ✅` | Menampilkan RF, shell, dan alasan pemilihan engine. |

---

## 4. Matriks Fitur Kanonis — Seluruh 23 Tampilan (`VIEWS`)

Daftar 23 tampilan mengikuti `VIEWS` di `pitopt/ui/static/js/app.js:27–32` dan `tests/test_app_screens.py:200–204`.

| # | Tampilan / View (`hash`) | Kontrol & Fitur Interaktif (`ID` / `EN`) | Endpoint / Aksi | Demo Web | Instal Lokal | Catatan |
|---|---|---|---|---|---|---|
| 1 | **00 Estimasi Cepat** (`#/unggah`, alias `#/quick`) | Halaman panduan instalasi lokal (`WEB WORKSPACE`) + tautan `Panduan instalasi lokal →`, `Star di GitHub`, `Buka Desain Detail →` (`upload.js:230–239`) | Klien / tautan eksternal | `WEB ✅` | — | Di mode demo, form unggah diganti kartu penjelasan instalasi lokal. |
| 1a | *idem* — Mode Estimasi Cepat (`wMode=quick`) | Input nama proyek, pilih `Dataset contoh` + `Muat sampel` (`qUseSample`), unggah CSV model blok & DXF/CSV topografi (`wfile`), estimasi RAM instan, parameter kunci, `Jalankan Optimasi Cepat` (`qRun`), pratinjau KPI & 3D (`upload.js:117–228`) | `POST /api/quick/sample`, `/api/upload`, `/api/quick/ram`, `/api/create-project`, `/api/run` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | Tidak dirender di mode demo; seluruh endpoint mutasi diblok `403`. |
| 1b | *idem* — Mode Pengaturan Lengkap (`wMode=full`) | Pemetaan kolom X/Y/Z/densitas/domain/kelas, nilai unik domain/kelas, reblock sub-cell (`rbRun`), produk & ekonomi multi-komoditas, geoteknik & jadwal, `Buat proyek` (`wCreate`) (`upload.js:248–305`) | `POST /api/upload`, `GET /api/uniques`, `POST /api/reblock`, `POST /api/create-project` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | Hanya tersedia di instalasi lokal. |
| 2 | **01 Data** (`#/data`) | Ringkasan tabel model blok & daftar berkas sumber relatif (`misc.js:42–50`) | `GET /api/results`, `/api/config` (`200`) | `WEB ✅` | `LOKAL ✅` | Baca-saja di kedua mode. |
| 3 | **02 QA Data** (`#/qa`) | Daftar pemeriksaan pra-optimasi (`Grid reguler`, `Topografi`, `Model menutupi topografi`, `Pit tertutup`, `Reblock`) + tabel ringkasan `Domain × Kelas` (`misc.js:53–61`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Baca-saja di kedua mode. |
| 4 | **03 Parameter** (`#/parameter`) | Melihat seluruh parameter teresolusi & badge provenance (`DOKUMEN` / `ASUMSI` / `INPUT` / `DEFAULT`) + panel `Turunan langsung` (`params.js:116–133`) | `GET /api/config` (`200`) | `WEB ✅` | `LOKAL ✅` | Penayangan & inspeksi provenance berjalan penuh. |
| 4a | *idem* — Edit field & aksi skenario | Ubah input field (`A.pset` → `derive()`), `Kembalikan perubahan` (`pReset`), `Duplikat sebagai skenario baru` (`pDup`), `Simpan skenario` (`pSave`), `Jalankan optimasi` (`pRun`) (`params.js:136–178`) | `POST /api/derive`, `POST /api/save`, `POST /api/run` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | **Temuan audit:** Di demo saat ini, mengubah angka apa pun di field memicu `POST /api/derive` (250 ms) → `403` → redirect diam-diam ke `#/unggah`. `WP-23` mengunci input/tombol ini di demo. |
| 5 | **04 Jalankan** (`#/jalankan`) | Tombol `Log run` / `Lihat log run terakhir` (`showLog`) (`misc.js:66–68`) | `GET /api/runlog` (`200`) | `WEB ✅` | `LOKAL ✅` | Menampilkan log eksekusi solver terakhir dalam modal. |
| 5a | *idem* — Jalankan optimasi | Tombol `Jalankan <skenario>` (`runCurrent` → modal `confirmRun`) & stepper progres (`misc.js:64–78`, `run.js`) | `POST /api/run`, `/api/cancel` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | **Temuan audit:** Tombol tampil aktif di demo; klik → modal konfirmasi → klik `Jalankan` → `403` → redirect diam-diam ke `#/unggah`. `WP-23` menggantinya dengan kartu info. |
| 6 | **05 Hasil › Ringkasan** (`#/ringkasan`) | Kartu KPI, kotak peringatan aktif (`banners`), grafik ringkas `Pit by pit` & `Sensitivitas harga`, tautan `Buka layar penuh →` / `Buka →` (`summary.js`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Halaman awal `/demo`. |
| 6a | *idem* — Unduh cepat laporan (`Excel`, `DXF`, `PDF`, `HTML 3D`) | Tombol `Excel`, `DXF`, `PDF`, `HTML 3D` (`A.exportKind` → `A.download`) (`summary.js:38,52–57`) | `GET /api/download` (`200`) | `WEB ✅` | `LOKAL ✅` | Mengunduh berkas pre-computed yang sudah tersedia pada skenario. |
| 7 | **05 Hasil › Pit by Pit** (`#/pit-by-pit`) | Kartu penjelasan `RAF` vs `SENSITIVITAS`, grafik interaktif klik-batang, kartu perbandingan puncak, tombol `Lanjut ke Pushback →`, tabel shell (`pitbypit.js`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Penayangan grafik & tabel jalan penuh. |
| 7a | *idem* — Pilih RF pit final sementara (`Pilih` / klik batang) | Menandai RF kandidat di memori browser (`A.pickFinal`, `A.cancelPick`) dan mempratinjau perbandingan (`pitbypit.js:27–28,51–58`) | State klien (`S.pendingFinal`) | `WEB ◐` | `LOKAL ✅` | Hanya menandai di memori browser untuk inspeksi; tidak menghitung ulang pit. |
| 7b | *idem* — Hitung ulang dengan RF baru (`Jalankan ulang dengan RF …`) | Tombol `Jalankan ulang dengan RF X` (`A.rerunFinal` → `startRun`) (`pitbypit.js:28,59–62`) | `POST /api/run` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | Membutuhkan eksekusi solver baru di instalasi lokal. |
| 8 | **05 Hasil › Pit Final** (`#/pit-final`) | Sama dengan `Pit by Pit` dengan judul `Pit Final` (`pitbypit.js:14–62`) | `GET /api/results` (`200`) + `POST /api/run` (`403` untuk rerun) | `WEB ✅` / `WEB ◐` / `WEB 🔒` | `LOKAL ✅` | Inspeksi (`✅`), pilih preview (`◐`), rerun RF (`🔒`). |
| 9 | **05 Hasil › Pushback** (`#/pushback`) | Tab varian (`Rencana`, `Best case`, `Worst case` via `planVariant`), tab mode plan view (`Per pushback`, `Per periode`, `Kedalaman` via `planMode`), grafik Gantt, tabel pushback, grafik & tabel jadwal, tautan ke Parameter & Bandingkan (`plan.js:69–113`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Semua tab dan visualisasi berjalan di klien. |
| 10 | **05 Hasil › Rencana Periode** (`#/rencana`) | Sama dengan `Pushback`, menggulir otomatis ke tabel `#rencana` + verifikasi kontiguitas & rekonsiliasi tag periode (`plan.js:97–110`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Baca-saja & interaktif penuh via tab varian/mode. |
| 11 | **05 Hasil › Desain** (`#/desain`) | Parameter desain bench seragam, diagram dinding, rekonsiliasi vs shell, 3 pemeriksaan verifikasi independen (`walls`, `cone`, `schedule`), tautan ke `#/3d` (`plan.js:116–140`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Baca-saja di kedua mode. |
| 12 | **05 Hasil › Model Blok** (`#/blok`) | Tab irisan (`Plan per bench`, `Penampang E–W`, `Penampang N–S` via `bAxis`), dropdown `Warnai dengan` (`bAttr`), slider & tombol langkah `◀`/`▶` (`bIndex`, `bStep`), animasi `Putar`/`Berhenti` (`bPlay`), skala vertikal `1×–5×` (`ve`), readout koordinat hover (`blocks.js`) | `GET /api/blockmeta`, `GET /api/blockslice` (`200`) | `WEB ✅` | `LOKAL ✅` | Seluruh navigasi irisan model blok berjalan penuh di demo. |
| 13 | **05 Hasil › Sensitivitas** (`#/sensitivitas`) | Tab filter produk (`Semua harga` + per produk via `sensProd`), grafik & tabel sensitivitas NPV terhadap faktor harga (`misc.js:26–39`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Berjalan penuh pada hasil skenario. |
| 14 | **06 Desain Detail › Sumber shell** (`#/d-sumber`) | Banner run + `Lihat log run →`, tabel surface & parameter awal, ringkasan block model, pratinjau plan view dengan kontrol layer/warna/slice (`planControls`), pemeriksaan cepat (`design_sumber.js`) | `POST /api/design/state` (`200`), `GET /api/design/blocks`, `GET /api/design/plan` (`200`) | `WEB ✅` | `LOKAL ✅` | Jika suatu skenario lokal belum punya hasil, tombol gate `Jalankan optimasi` butuh lokal (`POST /api/run`). |
| 15 | **06 Desain Detail › Crest & Sektor** (`#/d-sektor`) | Pilih kartu/busur sektor (`dSel`), `+ Sektor` (`dAddSector`), `Bagi menjadi 4 sektor` (`dSplit4`), `Hapus` (`dDelSector`), edit azimut/sudut muka/berm/IRA/OSA (`dSecField`), pilih kriteria berm `Ritchie`/`Ryan`/`Slope` (`dBerm`), `Batalkan perubahan` (`dResetDraft`), `Generate desain` / `Terapkan sektor` (`dGenerate`), kontrol plan view (`design_sektor.js`) | `POST /api/design/state`, `POST /api/design/run` (`200` dalam batas parameter demo) | `WEB ◐` | `LOKAL ✅` | Perubahan & hasil generate hanya disimpan di memori sesi demo (`DesignService.sessions`); hilang saat server restart/overwrite. |
| 15a | *idem* — `Simpan sebagai skenario…` (`dSaveAs`) | Modal simpan perubahan `design.detail.*` sebagai skenario YAML baru (`design/ui.js:154–173`) | `POST /api/save` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | Penulisan berkas skenario baru ke disk hanya tersedia di instalasi lokal. |
| 16 | **06 Desain Detail › Ramp** (`#/d-ramp`) | Toggle pola `Spiral`/`Switchback` (`dPattern`), input lebar truk/jalur/berm/drainase/grade/arah/azimut masuk/switchback (`dParam`), plan view & profil memanjang, diagnostik OSA/kontinuitas/lebar dasar, `Batalkan perubahan`, `Generate desain` (`design_ramp.js`) | `POST /api/design/state`, `POST /api/design/run` (`200`) | `WEB ◐` | `LOKAL ✅` | Simulasi desain ramp di memori sesi demo (`WEB ◐`); `Simpan sebagai skenario…` (`POST /api/save`) tetap `WEB 🔒`. |
| 17 | **06 Desain Detail › Generate & Tinjau** (`#/d-generate`) | `Generate desain` / `Generate ulang` (`dGenerate`), `Batalkan generate` (`dCancel`), chip sektor (`dSel`), toggle layer 3D (`dLayer`), VE `1×/2×/5×` (`dVe`), tab `Parameter`/`Validasi` (`dTab`), viewer 3D Studio Three.js streaming per bench: permukaan bench padat, ramp selebar desain, topografi opsional, preset kamera, `PNG`, layar penuh (`design_generate.js`, `design/three.js`) | `POST /api/design/run`, `POST /api/design/cancel`, `GET /api/design/job`, `GET /api/design/result` (`200`) | `WEB ◐` | `LOKAL ✅` | Fitur interaktif unggulan demo (`DEMO_ALLOWED_POSTS`): berjalan < 1 detik di memori, tidak persisten ke disk. |
| 18 | **06 Desain Detail › Validasi** (`#/d-validasi`) | Banner temuan validasi, tabel rekonsiliasi 3 tingkat, bilah atribusi dilusi, gauge IRA & tabel OSA per sektor, peta blok per bench + tombol slice `▼`/`▲` (`dSlice`), navigasi ke Generate/Ekspor (`design_validasi.js`) | `GET /api/design/result`, `GET /api/design/plan` (`200`) | `WEB ✅` | `LOKAL ✅` | Membutuhkan `Generate desain` dijalankan dulu pada sesi aktif. |
| 19 | **06 Desain Detail › Penampang 1:1** (`#/d-penampang`) | Seret garis penampang `A–A′` di plan view, `Reset garis` (`dResetLine`), penampang `1:1` berdampingan dengan `VE` (`2×/3×/5×` via `dVe`) (`design_penampang.js`) | `GET /api/design/section`, `GET /api/section` (`200`) | `WEB ✅` | `LOKAL ✅` | Membutuhkan `Generate desain` dijalankan dulu pada sesi aktif. |
| 20 | **06 Desain Detail › Ekspor** (`#/d-ekspor`) | Pratinjau daftar output, struktur layer DXF (`PD_CREST_*`, `PD_TOE_*`, `PD_RAMP_*`, `PD_SECTOR`, `PD_SHELL_REF`), dan pratinjau blok JSON provenance (`design_ekspor.js:35–62`) | Dari `D.result` di sesi | `WEB ✅` | `LOKAL ✅` | Pratinjau struktur layer dan provenance tampil penuh. |
| 20a | *idem* — Tulis & unduh file desain baru (`Ekspor terpilih`) | Checkbox jenis output (`dPick`) + tombol `Ekspor terpilih (N jenis)` (`A.dExport`) + daftar `Unduh` hasil tulis baru (`design_ekspor.js:43–47,64–66`) | `POST /api/design/export` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | `/api/design/export` menulis berkas baru ke folder output disk sehingga tidak termasuk `DEMO_ALLOWED_POSTS` (`403` di demo). |
| 21 | **07 3D & Penampang** (`#/3d`) | 3D Studio Three.js: pohon layer (`Topografi`, `Pit final`, `Pushback`, `Akhir periode`, `Model blok`) dengan nyala/mati, urutan, keluarkan/pulihkan, warna, palet, dan opasitas (`s3on`, `s3move`, `s3gone`, `s3set`), panel `Penampang` (azimut, geser, koridor, `Plan`), panel `Iris` X/Y/Z, preset `Iso`/`Atas`/`Utara`/`Timur`/`Muat`, `Label`, `PNG`, layar penuh, putar periode (`s3play`), tab VE `1×–10×` (`ve`), klik-2-titik garis penampang → `Penampang 1:1` & `VE` (`view3d.js`, `studio3d.js`) | `GET /api/grids3d`, `GET /api/blockmeta`, `GET /api/blocks3d`, `GET /api/section` (`200`) | `WEB ✅` | `LOKAL ✅` | Berjalan penuh di web demo dan lokal. |
| 22 | **08 Bandingkan** (`#/bandingkan`) | Checkbox pilih skenario (`cmpPick`), tabel perbandingan KPI side-by-side (`misc.js:81–93`) | `GET /api/results` (`200`) | `WEB ✅` | `LOKAL ✅` | Di demo membandingkan proyek/skenario contoh yang tersedia. |
| 23 | **09 Ekspor** (`#/ekspor`) | Tautan `Unduh` per berkas individual (`A.download`) (`misc.js:99`) | `GET /api/download` (`200`) | `WEB ✅` | `LOKAL ✅` | Mengunduh Excel, PDF, DXF, CSV, HTML 3D, atau JSON hasil run secara satuan. |
| 23a | *idem* — Paket arsip ZIP | Checkbox pilih berkas (`filePick`), `Paket terpilih (N)` (`packageSel`), `Paket lengkap (zip)` (`package`) (`misc.js:100,104–105`) | `GET /api/package` (`403` di demo) | `WEB 🔒` | `LOKAL ✅` | `/api/package` diblokir di mode demo (`server.py:821`). |

---

## 5. Penjelasan Awam Peringatan Dataset Demo (ID & EN)

Bagian ini menjelaskan **setiap peringatan** yang muncul pada dataset demo (`porphyry_synthetic` dan `example_tin`) — beserta peringatan mesin lain yang dapat muncul — dalam bahasa yang mudah dipahami pengguna non-spesialis.

### 5.1 Peringatan Aktif di `05 Hasil › Ringkasan` (`pitopt/io/results.py:_warnings`)

Pada muatan pertama `/demo` (`porphyry_synthetic`), kotak peringatan di atas kartu KPI langsung menampilkan peringatan aktif. **Ini adalah sifat dataset studi kasus sintetis, bukan error aplikasi.**

#### 1. `DESAIN BELUM DIREKONSILIASI` / `DESIGN NOT RECONCILED` (`peringatan` / `warning` · link: `Desain`)
- **Teks di layar (ID):** *"Jadwal dan NPV berbasis shell optimasi. Material desain bench belum dijadwalkan dan dihitung biayanya secara penuh."*
- **Screen text (EN):** *"Schedule and NPV are based on the optimisation shell; bench-design material has not been fully scheduled/costed."*
- **Bahasa Indonesia:**
  - **Kenapa muncul:** PitOpt menghitung NPV dan jadwal tahunan dari blok-blok di dalam *shell* hasil optimasi. Saat permukaan bench dibuat menerus (memperhalus tangga blok dan menambah lebar berm/ramp), volume batuan dan bijih bisa sedikit berbeda dari shell mentah.
  - **Normal untuk dataset sintetis?** **Ya, normal.** Muncul saat desain bench aktif (`design.enabled: true`) tetapi jadwal desain belum dihitung. Bila jadwal desain sudah dihitung, yang muncul adalah `BASIS DESAIN RASTER` / `RASTER DESIGN BASIS`: layar menampilkan selisih NPV terhadap shell, sedangkan biaya ramp dan desain detail tetap belum dibuktikan.
  - **Yang dilakukan di data sendiri:** Buka layar `05 Hasil › Desain` dan `06 Desain Detail › Validasi` untuk memeriksa selisih persen batuan, bijih, dan nilai antara shell optimasi dan desain bench sebelum memakai angka NPV untuk laporan resmi atau *sign-off* Competent Person.
- **English:**
  - **Why it appears:** PitOpt computes the headline production schedule and NPV from blocks inside the mathematical pit shell. Turning blocky shell steps into continuous benches, berms, and haul ramps adds or trims small wedges of material.
  - **Normal for synthetic demo?** **Yes, normal.** Shown when bench design is enabled (`design.enabled: true`) but the design schedule has not been computed. Once it has, `BASIS DESAIN RASTER` / `RASTER DESIGN BASIS` appears instead: it gives the NPV difference from the shell, while ramp and detailed-design costs remain unproved.
  - **What to do on your own data:** Open `05 Results › Design` and `06 Detailed Design › Validation` to check the percentage variance in rock, ore, and value between the shell and practical bench design before using NPV figures for formal reporting.

#### 2. `SUDUT DOMAIN` / `DOMAIN SLOPES` (`peringatan` / `warning` · link: `Desain`)
- **Teks di layar (ID):** *"Desain bench seragam belum menerapkan batas sudut per domain. Review geoteknik diperlukan."*
- **Screen text (EN):** *"Uniform bench design does not enforce per-domain slope limits; geotechnical domain acceptance is required."*
- **Bahasa Indonesia:**
  - **Kenapa muncul:** `porphyry_synthetic` mendefinisikan tiga zona pelapukan dengan sudut lereng berbeda (`OXIDE: 35°`, `TRANS: 40°`, `FRESH: 45°` di `slope.domain_angles`). Solver optimasi sudah memakai sudut per domain tersebut, tetapi permukaan bench seragam bawaan di layar `05 Hasil › Desain` masih memakai satu sudut rata-rata (`42°`).
  - **Normal untuk dataset sintetis?** **Ya, normal.** Sengaja disertakan pada studi kasus Porphyry untuk mencontohkan batuan teroksidasi yang lebih landai di dekat permukaan vs batuan segar yang lebih curam di kedalaman.
  - **Yang dilakukan di data sendiri:** Jika model Anda memakai `slope.domain_angles`, gunakan alur `06 Desain Detail › Crest & Sektor` untuk mengatur sudut dinding per sektor azimut serta memeriksa batas IRA dan OSA terhadap rekomendasi geoteknik.
- **English:**
  - **Why it appears:** `porphyry_synthetic` defines three weathering zones with distinct slope angles (`OXIDE: 35°`, `TRANS: 40°`, `FRESH: 45°` in `slope.domain_angles`). The max-closure solver honours those domain angles, whereas the quick uniform bench surface under `05 Results › Design` uses the single global angle (`42°`).
  - **Normal for synthetic demo?** **Yes, normal.** Intentionally configured in the synthetic Porphyry deposit to demonstrate layered geotechnical zones.
  - **What to do on your own data:** When your model defines per-domain slopes, use `06 Detailed Design › Crest & Sectors` to configure wall geometry by azimuth sector and verify IRA/OSA compliance against your geotechnical study.

#### 3. `PIT TIDAK TERTUTUP` / `PIT NOT CLOSED` (`peringatan` / `warning` · link: `Pushback / Plan`)
- **Teks di layar (ID):** *"Pit menyentuh batas model di X blok (Y lateral, Z dasar). Optimum sebenarnya bisa lebih besar dari yang ditampilkan."*
- **Screen text (EN):** *"Pit touches the model boundary at X blocks (Y lateral, Z bottom). The true optimum may be larger than shown."*
- **Bahasa Indonesia:**
  - **Kenapa muncul:** Dinding atau lantai pit menabrak tepi terluar atau bench terbawah berkas model blok CSV (contoh pada `example_tin`: 141 blok — 84 di sisi samping, 57 di dasar). Artinya, perluasan pit terhenti karena kehabisan blok di file input, bukan karena tidak ekonomis lagi.
  - **Normal untuk dataset sintetis?** **Ya, normal.** Dataset contoh dibuat kompak agar cepat dihitung di web/CI.
  - **Yang dilakukan di data sendiri:** Perluas domain model blok ke samping dan ke bawah (tambahkan blok *waste* / kadar rendah di sekeliling endapan) sampai pit berhenti sendiri secara ekonomis sebelum menyentuh batas model.
- **English:**
  - **Why it appears:** The pit wall or floor hits the outer boundary or bottom bench of the input CSV block model (e.g., `example_tin`: 141 blocks — 84 lateral, 57 bottom). The shell stopped because the grid ran out of blocks, not because economics turned negative.
  - **Normal for synthetic demo?** **Yes, normal.** Teaching/demo models are kept compact so they solve quickly.
  - **What to do on your own data:** Extend your block model laterally and at depth (pad surrounding waste/low-grade blocks) until the pit closes naturally within the grid.

#### 4. `ASUMSI` / `ASSUMPTION` (`asumsi` / `assumption` · link: `Parameter`)
- **Teks di layar (ID):** *"3 parameter belum dikonfirmasi pemilik studi — ira_max_deg, osa_max_deg, grade_pct."* (pada `porphyry_synthetic`)
- **Screen text (EN):** *"3 parameters not yet confirmed by the study owner — ira_max_deg, osa_max_deg, grade_pct."*
- **Bahasa Indonesia:**
  - **Kenapa muncul:** PitOpt mencatat asal-usul (*provenance*) setiap parameter (`DOKUMEN`, `INPUT`, `ASUMSI`, `DEFAULT`). Pada `porphyry_synthetic`, batas `ira_max_deg` sektor Timur, `osa_max_deg` sektor Barat, dan `grade_pct` (9% grade ramp) sengaja ditandai `asumsi` sebagai nilai ilustratif.
  - **Normal untuk dataset sintetis?** **Ya, normal.** Ini menunjukkan fitur audit transparansi PitOpt agar angka sementara tidak tertukar dengan angka resmi studi.
  - **Yang dilakukan di data sendiri:** Buka `03 Parameter` dan `06 Desain Detail`, lalu ganti semua parameter bertanda `ASUMSI` dengan angka terverifikasi dari tim geoteknik, tambang, dan ekonomi sebelum menerbitkan laporan.
- **English:**
  - **Why it appears:** PitOpt tracks provenance for every parameter (`DOKUMEN`, `INPUT`, `ASUMSI`, `DEFAULT`). In `porphyry_synthetic`, East `ira_max_deg`, West `osa_max_deg`, and `ramp.grade_pct` (9%) are explicitly tagged as illustrative assumptions.
  - **Normal for synthetic demo?** **Yes, normal.** It showcases PitOpt's audit trail so placeholder assumptions are never mistaken for signed-off study inputs.
  - **What to do on your own data:** Review `03 Parameters` and `06 Detailed Design` and replace every parameter tagged `ASSUMPTION` with documented values from your engineering/geotechnical/cost studies.

#### 5. Peringatan Mesin Tambahan (`pitopt/io/results.py:238–251`, muncul bila kondisi terpenuhi)
- **`RISIKO HARGA` / `PRICE RISK`** (`peringatan` / `warning` · link: `Sensitivitas`):
  - **ID:** Muncul jika titik impas harga (*break-even*) berada di atas `85%` harga rencana, menandakan margin tipis terhadap penurunan harga komoditas. Di data sendiri, uji sensitivitas harga/biaya dan periksa ketahanan pit pada RF lebih kecil.
  - **EN:** Appears when the price break-even factor exceeds `85%` of plan price, indicating thin margin against price drops. On your own data, stress-test smaller revenue-factor shells and cost assumptions.
- **`PUSHBACK TIDAK PRAKTIS` / `IMPRACTICAL PUSHBACKS`** (`peringatan` / `warning` · link: `Pushback`):
  - **ID:** Muncul bila pembagian pushback berbasis shell tidak memenuhi lebar kerja minimum (`min_width`) atau tonase minimum; PitOpt tetap memilih pembagian yang paling mendekati. Di data sendiri, sesuaikan jumlah pushback, `min_width`, atau gunakan metode `strips` untuk endapan dangkal memanjang.
  - **EN:** Appears when no shell-based pushback split satisfies `min_width` and minimum tonnage; PitOpt uses the least-narrow candidate. On your own data, adjust pushback count, `min_width`, or switch to `strips` for shallow tabular deposits.
- **`SHELL TIDAK BERSARANG` / `NON-NESTED SHELLS`** (`blokir` / `blocker` · link: `Pit by Pit`):
  - **ID:** Peringatan keras (`blokir`) jika blok pada shell RF lebih kecil keluar dari shell RF lebih besar akibat masalah numerik. Di data sendiri, periksa unit kadar/biaya dan kepadatan RF sebelum melanjutkan.
  - **EN:** Blocking numerical alert if blocks in a lower-RF shell fall outside a higher-RF shell. On your own data, verify grade/cost units and RF spacing before proceeding.

---

### 5.2 Pemeriksaan `02 QA Data` (`pitopt/io/results.py:_qa`)

| Pemeriksaan (`ID` / `EN`) | Penjelasan Awam (ID) | Plain-Language Explanation (EN) |
|---|---|---|
| `Grid reguler` / `Regular grid` | Memastikan seluruh blok memiliki ukuran `dx × dy × dz` seragam agar kerucut lereng solver akurat. | Verifies uniform `dx × dy × dz` block dimensions so the solver's slope cone is exact. |
| `Topografi` / `Topography` | Mengonfirmasi file permukaan topografi (DXF/CSV) terbaca. Bila kosong, puncak block model dipakai sebagai permukaan. | Confirms the topography surface (DXF/CSV) was loaded; otherwise the top of the block model is used. |
| `Model menutupi topografi di dalam pit` / `Block model covers topography inside the pit` | Memeriksa apakah ada rongga galian di antara permukaan topografi dan puncak blok (peringatan bila selisih volume `> 2%`). Jika muncul di data sendiri, pastikan model blok naik hingga topografi atau gunakan file topografi yang cocok. | Checks for unmodelled volume between topography and top-of-blocks (warns if `> 2%`). On your own data, verify vertical datum/CRS alignment and that waste/overburden blocks reach the surface. |
| `Pit tertutup di dalam model` / `Pit closed inside the model` | Memeriksa apakah pit selesai sebelum menyentuh tepi atau dasar model (lihat penjelasan `PIT TIDAK TERTUTUP` di atas). | Checks whether the pit closes inside the block model without hitting sides/bottom (see `PIT NOT CLOSED` above). |
| `Reblock dari sub-cell` & `Blok terisi sebagian di tepi` | Muncul saat model sub-cell di-reblock secara lokal: melaporkan konservasi volume (`selisih volume ≈ 0`) dan persentase blok tepi yang terisi parsial. | Shown when a sub-cell model was reblocked locally: reports exact volume conservation and partial-fill edge blocks. |

---

### 5.3 Temuan Validasi Desain Detail (`06 Desain Detail` · `porphyry_synthetic`)

Pada dataset demo `porphyry_synthetic`, konfigurasi di `projects/porphyry_synthetic/project.yaml:57–58` sengaja menyertakan dua pelanggaran ilustratif agar alur validasi geoteknik (`06 Desain Detail › Generate & Validasi`) terlihat nyata:

- **Sektor `Timur` melampaui batas `IRA` (`ira_max_deg: 41.0°`, sudut muka `68°`):**
  - **ID:** Batas IRA sektor Timur dipasang `41.0°` sedangkan desain menghasilkan IRA `42.0°` (`BLOKIR`). Ini disengaja di dataset demo untuk mendemonstrasikan cara validasi menangkap sektor yang terlalu curam. Di data sendiri, lebarkan berm, landaikan sudut muka bench (`face_angle_deg`), atau konfirmasi ulang batas geoteknik sektor tersebut.
  - **EN:** East sector's `ira_max_deg` limit is set to `41.0°` while the generated bench stack sits at `42.0°` (`BLOCKED`). This is intentional in the demo dataset to show how validation catches an over-steep wall. On your own data, widen the berm, flatten the bench face angle, or verify the geotechnical limit.
- **Sektor `Barat` melampaui batas `OSA` (`osa_max_deg: 40.0°`):**
  - **ID:** Batas OSA sektor Barat dipasang `40.0°` sedangkan sudut overall dengan/tanpa ramp berada di atas `40°` (`BLOKIR`). Di `Validasi`, Anda dapat melihat perbedaan `IRA` (bench + berm saja) vs `OSA` (sudut overall termasuk jalan angkut/ramp).
  - **EN:** West sector's `osa_max_deg` limit is set to `40.0°` while the resulting overall angle exceeds `40°` (`BLOCKED`). On the `Validation` screen, compare `IRA` (benches + berms only) vs `OSA` (overall slope including haul-road crossings).
- **Temuan lain yang mungkin muncul di data sendiri (`validate.py`):**
  - `BENTUK SHELL` (`shape_fit`): muncul bila endapan sangat tipis/datar atau berlekuk di tengah sehingga offset dari satu kontur lantai tidak mengikuti lebar shell.
  - `DILUSI` (`reconciliation`): muncul bila tonase/nilai desain praktis berubah `> 5%` (peringatan) atau `> 10%` (blokir) terhadap shell optimasi.
  - `LEBAR DASAR` (`min_width`): memastikan dasar pit memenuhi lebar putar alat (`min_mining_width_m`).

---

## 6. Ringkasan Temuan Audit untuk `WP-23` (Gating UI Mode Demo)

Audit kode (`pitopt/ui/server.py` + `pitopt/ui/static/js/*.js`) mengidentifikasi celah UI berikut pada mode demo sebelum `WP-23`:
1. **Kontrol lokal-saja tampil aktif lalu memicu `403` dan redirect diam-diam ke `#/unggah` (`util.js:26`):**
   - `03 Parameter`: setiap ketikan/ubah field memicu `POST /api/derive` (`403`); tombol `Duplikat`, `Simpan skenario`, `Jalankan optimasi` memicu `POST /api/save` / `/api/run` (`403`).
   - `04 Jalankan`: tombol `Jalankan <skenario>` membuka modal konfirmasi lalu `POST /api/run` (`403`).
   - `05 Pit by Pit / Pit Final`: tombol `Jalankan ulang dengan RF …` memicu `POST /api/run` (`403`).
   - `06 Desain Detail › Crest & Sektor` & `Ramp`: tombol `Simpan sebagai skenario…` memicu `POST /api/save` (`403`).
   - `06 Desain Detail › Ekspor`: tombol `Ekspor terpilih` memicu `POST /api/design/export` (`403`).
   - `09 Ekspor`: tombol `Paket terpilih` dan `Paket lengkap (zip)` memicu `GET /api/package` (`403`).
2. **Header `Kelola` (`app.js:110`, `manage.js:14`):** tampil seperti tombol aktif tanpa penanda `🔒`, lalu langsung melempar ke `#/unggah`.
3. **Status sidebar saat loading (`app.js:63`):** menampilkan `belum` / `not yet` sebelum `/api/results` selesai dimuat, padahal proyek demo sudah memiliki hasil.
4. **Kotak peringatan awal (`views/common.js:23–30`):** menampilkan `⚠ 4 active warning(s)` tanpa konteks bahwa peringatan tersebut normal pada dataset studi kasus sintetis.
5. **String hardcoded di luar `t()` (`app.js:113`):** `Pakai data Anda →` pada tombol header kanan mode demo belum dibungkus `t()`.
