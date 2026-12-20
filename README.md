# Del-Duktek Copilot
 
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Gradio](https://img.shields.io/badge/UI-Gradio%206-orange)
![License](https://img.shields.io/badge/license-MIT-green)
 
Asisten cerdas untuk membantu unit **Dukungan Teknis (Duktek) IT Institut Teknologi Del** melakukan triase laporan,
mencari prosedur pada dokumen rujukan, mengelola tiket, menentukan jalur eskalasi berbiaya minimum, dan menyusun
jadwal shift teknisi. Pengguna berinteraksi melalui dasbor web yang memperlihatkan sumber dokumen, jejak penalaran
agen, dan status setiap alat.
 
Proyek ini dikerjakan untuk mata kuliah **10S3001 Kecerdasan Buatan (+P)**, Program Studi Sarjana Sistem Informasi,
Institut Teknologi Del, Semester Gasal 2026/2027 (Kelompok Grup02).
 
> **Catatan data.** Tiket, teknisi, SLA, dan stok suku cadang adalah data **sintetis** untuk demonstrasi. Korpus
> dokumen berupa referensi eksternal, **bukan** SOP resmi IT Del.
 
## Daftar Isi
 
- [Ringkasan Milestone](#ringkasan-milestone)
- [Arsitektur](#arsitektur)
- [Mulai Cepat](#mulai-cepat)
- [Dasbor Web](#dasbor-web)
- [Agen dan Alat](#agen-dan-alat)
- [Pengujian dan Hasil Ukur](#pengujian-dan-hasil-ukur)
- [Menjalankan Komponen Lain](#menjalankan-komponen-lain)
- [Struktur Repositori](#struktur-repositori)
- [Dokumentasi](#dokumentasi)
- [Keterbatasan yang Diketahui](#keterbatasan-yang-diketahui)
- [Tim](#tim)
- [Kontribusi dan Lisensi](#kontribusi-dan-lisensi)
 
## Ringkasan Milestone
 
| Milestone | Fokus | Hasil utama | Status |
|---|---|---|---|
| **M1** | Pencarian | Graf eskalasi berbobot menit; UCS dan A* | Selesai |
| **M2** | Constraint solver | CSP untuk jadwal shift; AC-3, backtracking, heuristik MRV; analisis sensitivitas | Selesai |
| **M3** | Basis pengetahuan | Preprocessing dan 114 chunk; evaluasi embedding; ChromaDB persisten; benchmark Recall@k, MRR, nDCG, kalibrasi ambang | Selesai (PR #1) |
| **M4** | Agen enterprise | Agen ReAct, server FastMCP dengan 11 alat, retrieval hibrida, sitasi terverifikasi; 15 skenario × 5 run pada Gemini asli | Selesai |
| **M5** | Dasbor web | Antarmuka Gradio: streaming, sumber, jejak agen, status MCP, persetujuan manusia; pengujian ketahanan dan pengukuran | Dasbor dan pengujian selesai; bukti skenario manual dan video demo menyusul |
 
## Arsitektur
 
```text
 Pengguna ──► Dasbor Gradio (app/) ──► CopilotService ──► Agen ReAct (agent/)
                tab: Sumber                │                   │  ▲
                     Jejak agen            │                   ▼  │ Observation
                     Status sistem         │           ┌───────────────────────┐
                                           │           │ cari_dokumen (RAG)    │──► Retrieval hibrida
                                           │           │ 11 alat MCP (FastMCP) │      dense + BM25 + gerbang
                                           │           └───────────────────────┘      ChromaDB (e5-base)
                                           ▼                       │
                              Sesi, persetujuan manusia            ├─ tiket, teknisi, SLA, suku cadang (SQLite)
                              batas waktu, galat ramah             ├─ jalur eskalasi (M1: UCS, A*)
                                                                    └─ jadwal shift (M2: CSP)
```
 
| Lapisan | Teknologi | Lokasi kode |
|---|---|---|
| Pencarian (M1) | Python murni | `src/del_duktek_copilot/search/` |
| Solver (M2) | CSP, AC-3, MRV | `src/del_duktek_copilot/solver/` |
| Basis pengetahuan (M3) | ChromaDB, `intfloat/multilingual-e5-base` | `embedding/`, `knowledge_base/` |
| Agen dan alat (M4) | Gemini (`google-genai`), FastMCP | `agent/` |
| Dasbor (M5) | Gradio | `app/`, `app.py` |
 
Model embedding saat query harus sama dengan saat indexing. Penolakan pertanyaan di luar domain memakai ambang
kemiripan **0,8323** (e5-base). Benchmark M3 memakai e5-large dengan ambang 0,8171.
 
## Mulai Cepat
 
**Prasyarat:** Python 3.11, [uv](https://docs.astral.sh/uv/), Git, kunci API Gemini, dan ruang disk beberapa GB
(PyTorch dan model embedding sekitar 1 GB).
 
```bash
# 1. Ambil kode dan pasang dependensi
git clone https://github.com/RotuaTampubolon/del-duktek-copilot.git
cd del-duktek-copilot
uv sync
```
 
```text
# 2. Buat berkas .env di akar repo (sudah di-.gitignore; jangan di-commit)
GEMINI_API_KEY=isi_kunci_anda
DUKTEK_LLM_MODEL=gemini-3.5-flash-lite      # opsional, ini nilai bawaan
```
 
```bash
# 3. Bangun indeks (indeks tidak ikut Git; unduhan model sekitar 1 GB pada pemakaian pertama)
uv run --env-file .env python -m del_duktek_copilot.embedding.index_corpus \
    --chunks data/processed/corpus_chunks.jsonl --storage results/chroma-e5-base \
    --model intfloat/multilingual-e5-base --collection duktek-corpus --batch-size 16
 
# 4. Jalankan dasbor, lalu buka http://127.0.0.1:7860
uv run --env-file .env python app.py
```
 
Aplikasi tetap menyala bila kunci API atau indeks belum tersedia; kondisi itu ditampilkan pada tab **Status sistem**.
Opsi `--port 7861` mengganti port, dan alamat bawaan hanya `127.0.0.1` (gunakan `--host 0.0.0.0` hanya bila sengaja
dibuka ke jaringan).
 
**Pengguna Windows:** jangan menaruh repositori di folder yang disinkronkan OneDrive atau Dropbox, karena
sinkronisasi mengunci berkas di `.venv` dan membuat `uv sync` serta `git switch` gagal. Jika muncul
`Access is denied`, pastikan `uv.exe` dapat dijalankan, folder dapat ditulis, dan tidak ada proses Python atau `uv`
lain yang mengunci berkas.
 
## Dasbor Web
 
Dasbor membungkus agen M4 menjadi aplikasi web dengan transparansi penuh dan kendali di tangan pengguna.
 
| Area | Fungsi |
|---|---|
| **Percakapan** | Jawaban dialirkan bertahap (streaming) dengan sitasi `[n]`; memori multi-turn per sesi |
| **Tab Sumber** | Dokumen rujukan dengan kutipan chunk yang dapat dibuka, skor kemiripan, dan penanda sumber eksternal |
| **Tab Jejak agen** | Accordion langkah agen: alasan, alat, argumen, dan hasil per giliran |
| **Tab Status sistem** | Indikator Model bahasa, Basis pengetahuan, Server MCP, dan tabel semua alat (jalur, jenis, status, jumlah panggilan, galat, rata-rata waktu) |
| **Persetujuan manusia** | Alat yang mengubah data meminta izin: setujui, setujui dengan argumen yang disunting, atau tolak |
| **Kendali percakapan** | Hentikan, Ulangi jawaban, Batalkan giliran, Sunting pesan terakhir, Sesi baru, Ekspor sesi (JSON), dan umpan balik suka/tidak suka |
 
*Ulangi jawaban* ditolak jika giliran itu sudah mengubah data, agar tidak menulis dua kali. Sesi terisolasi antar-pengguna,
riwayat dibatasi, dan sesi kedaluwarsa otomatis.
 
**Konfigurasi.** Variabel lingkungan berawalan `DUKTEK_` (nilai bawaan di
[`src/del_duktek_copilot/app/config.py`](src/del_duktek_copilot/app/config.py)):
 
| Variabel | Bawaan | Keterangan |
|---|---|---|
| `DUKTEK_PERSIST_DIR` | `results/chroma-e5-base` | Lokasi indeks ChromaDB |
| `DUKTEK_COLLECTION` | `duktek-corpus` | Nama koleksi |
| `DUKTEK_EMBED_MODEL` | `intfloat/multilingual-e5-base` | Harus sama dengan model saat indexing |
| `DUKTEK_THRESHOLD` | `0.8323` | Ambang penolakan (e5-base) |
| `DUKTEK_LLM_MODEL` | `gemini-3.5-flash-lite` | Model Gemini |
| `DUKTEK_REQUIRE_APPROVAL` | `true` | Persetujuan manusia untuk alat tulis |
| `DUKTEK_MAX_STEPS` | `8` | Batas langkah ReAct |
| `DUKTEK_MAX_CONCURRENT_RUNS` | `4` | Eksekusi agen bersamaan |
| `DUKTEK_SESSION_TTL_S` | `7200` | Masa berlaku sesi (detik) |
 
> Modul tugas menyebut `gemini-2.5-flash`, tetapi API menolaknya (galat 404). Aplikasi memakai `gemini-3.5-flash-lite`.
 
## Agen dan Alat
 
Agen ReAct (Thought, Action, Observation) dilengkapi koreksi diri, pemutus loop, dan verifikasi bahwa setiap sitasi
merujuk chunk yang benar-benar diambil. Alat yang tersedia:
 
| Alat | Jenis | Fungsi |
|---|---|---|
| `cari_dokumen` | Baca (RAG) | Mencari potongan prosedur pada basis pengetahuan |
| `cari_tiket`, `cek_status_tiket` | Baca | Mencari tiket dan memeriksa statusnya |
| `cek_beban_teknisi` | Baca | Beban kerja tiket aktif per teknisi |
| `cek_status_layanan` | Baca | Kondisi layanan TI (jaringan, email, intranet, helpdesk) |
| `cek_suku_cadang` | Baca | Stok suku cadang |
| `hitung_batas_sla` | Baca | Batas respons dan penyelesaian berdasarkan kebijakan SLA |
| `tentukan_jalur_eskalasi` | Baca | Jalur eskalasi biaya minimum (M1) |
| `susun_jadwal_shift` | Baca | Jadwal Pagi/Siang/Malam dengan CSP (M2) |
| `buat_tiket`, `tugaskan_teknisi`, `update_status_tiket` | **Tulis** | Mengubah data; **memerlukan persetujuan** pada dasbor |
 
Alat tulis bersifat idempoten dan bertransaksi, sehingga pengulangan panggilan oleh model tidak menggandakan data.
Rancangan dan pemetaan rubrik: [`docs/m4/arsitektur-agen.md`](docs/m4/arsitektur-agen.md).
 
## Pengujian dan Hasil Ukur
 
```bash
uv run pytest -q                 # 275 tes
uv run pytest tests/app -q       # hanya dasbor
```
 
Tes agen dan dasbor memakai LLM palsu sehingga tidak memerlukan kunci API. Tes tidak membuktikan kualitas Gemini atau
kecepatan jaringan; itu ditunjukkan oleh skrip di bawah.
 
| Skrip | Fungsi |
|---|---|
| `scripts/m5_smoke.py` | Uji asap dengan Gemini, ChromaDB, dan server MCP asli (membuat satu tiket uji pada data lokal) |
| `scripts/ukur_m5.py` | Latensi, waktu token pertama (TTFT), variasi antar-eksekusi, penolakan, dan beban serentak |
| `scripts/run_scenarios.py` | 15 skenario uji agen M4 dengan Gemini asli |
| `scripts/verify_index.py` | Bukti persistensi indeks ChromaDB |
| `scripts/chat.py` | Demo interaktif di terminal |
 
Ringkasan hasil Milestone 5 (Gemini asli, Free Tier, satu laptop; rincian dan keterbatasan di
[`docs/m5/ketahanan-dan-ukur.md`](docs/m5/ketahanan-dan-ukur.md)):
 
| Pengukuran | Hasil |
|---|---|
| Verifikasi manual dasbor | 13 dari 13 langkah berkriteria lulus ([`verifikasi-tahap4.md`](docs/m5/verifikasi-tahap4.md)) |
| Latensi total (median) | Prosedur dokumen 3,8 dtk; status tiket 3,2 dtk; gabungan 3 alat 6,9 dtk (5 eksekusi per pertanyaan) |
| Pertanyaan di luar domain | 20 dari 20 eksekusi ditolak (ditolak langsung oleh LLM, tanpa memanggil alat) |
| Pertanyaan TI di luar korpus | 9 dari 9 eksekusi ditolak oleh gerbang retrieval; satu pertanyaan hanya 0,0017 di bawah ambang |
| Beban serentak | 4 dari 4 sesi selesai dalam 3,5 dtk tanpa galat |
| Galat kuota API (429) | Diterjemahkan menjadi pesan ramah; sesi tetap sehat |
| Skenario agen M4 | 15 skenario × 5 run: lulus 15, 15, 14, 15, 13 per run ([`rekap-konsistensi.md`](docs/m4/rekap-konsistensi.md)) |
 
## Menjalankan Komponen Lain
 
```bash
# M1: baseline search (UCS dan A*)
uv run python -m del_duktek_copilot.search.baseline_search
 
# M2: solver penjadwalan dan analisis sensitivitas
uv run python -m del_duktek_copilot.solver.solver
uv run python -m del_duktek_copilot.solver.analisis_sensitivitas
 
# M3/M4: evaluasi retrieval dense vs hibrida
uv run --env-file .env python -m del_duktek_copilot.knowledge_base.hybrid_eval \
    --storage results/chroma-e5-base \
    --queries data/evaluation/retrieval_queries_v2_draft.jsonl --output results/hybrid-eval-e5-base.json
 
# M4: skenario uji agen dan demo terminal
uv run --env-file .env python scripts/run_scenarios.py --persist-dir results/chroma-e5-base --collection duktek-corpus --sleep 10
uv run --env-file .env python scripts/chat.py --persist-dir results/chroma-e5-base --collection duktek-corpus
 
# M5: pengukuran latensi (jeda 20 dtk menjaga laju di bawah batas Free Tier)
uv run --env-file .env python scripts/ukur_m5.py --ulang 5 --jeda 20
```
 
Contoh constraint pada solver M2: Andi dan Budi tidak boleh mendapat shift yang sama, Citra tidak mengambil shift
malam, dan setiap shift harus terisi.
 
## Struktur Repositori
 
```text
del-duktek-copilot/
├── app.py                              # titik masuk dasbor web (M5)
├── pyproject.toml, uv.lock, .python-version, LICENSE
├── data/
│   ├── *.pdf                           # dokumen sumber korpus
│   ├── processed/corpus_chunks.jsonl   # 114 chunk (M3)
│   ├── evaluation/                     # query ground truth M3 dan draf v2
│   └── m4/scenarios.json               # 15 skenario uji agen
├── docs/
│   ├── modul/                          # modul tugas T01 sampai T03
│   ├── embedding/, semantic-retrieval-benchmark.md, analisis-sensitivitas.png
│   ├── m4/                             # arsitektur, audit, analisis skenario, transkrip 5 run
│   └── m5/                             # verifikasi, hasil ukur, tangkapan layar
├── results/                            # artefak benchmark (indeks Chroma dibuat lokal)
├── scripts/                            # verify_index, run_scenarios, chat, m5_smoke, ukur_m5
├── src/del_duktek_copilot/
│   ├── search/                         # M1: UCS dan A*
│   ├── solver/                         # M2: CSP, AC-3, backtracking, MRV
│   ├── embedding/, knowledge_base/     # M3: embedding, ChromaDB, retrieval hibrida
│   ├── agent/                          # M4: agent_core, mcp_server, grounding, llm, db
│   └── app/                            # M5: config, sessions, service, render, ui
└── tests/                              # unit/, agent/, app/, serta tes M1 dan M2
```
 
## Dokumentasi
 
| Topik | Dokumen |
|---|---|
| Arsitektur dan keputusan agen (M4) | [`docs/m4/arsitektur-agen.md`](docs/m4/arsitektur-agen.md) |
| Temuan audit M1 sampai M3 | [`docs/m4/temuan-audit.md`](docs/m4/temuan-audit.md) |
| Analisis skenario dan konsistensi antar-run (M4) | [`analisis-skenario.md`](docs/m4/analisis-skenario.md), [`rekap-konsistensi.md`](docs/m4/rekap-konsistensi.md) |
| Benchmark semantic retrieval (M3) | [`docs/semantic-retrieval-benchmark.md`](docs/semantic-retrieval-benchmark.md) |
| Evaluasi model embedding | [`docs/embedding/`](docs/embedding/) |
| Analisis sensitivitas solver (M2) | [`docs/analisis-sensitivitas.png`](docs/analisis-sensitivitas.png) |
| Verifikasi dasbor (M5) | [`docs/m5/verifikasi-tahap4.md`](docs/m5/verifikasi-tahap4.md) |
| Ketahanan dan pengukuran (M5) | [`docs/m5/ketahanan-dan-ukur.md`](docs/m5/ketahanan-dan-ukur.md) |
 
## Keterbatasan yang Diketahui
 
- **Data dan korpus.** Data operasional sintetis; korpus berupa referensi eksternal, dan dua dokumen (SOP backup dan SOP
  jaringan BPBD DIY) belum terekstrak teksnya sehingga memerlukan OCR.
- **Sitasi.** Penanda `[n]` pada jawaban belum dapat diklik untuk melompat ke panel Sumber.
- **Responsivitas.** Belum ada aturan CSS khusus untuk layar sempit atau ponsel.
- **Keamanan masukan.** Penolakan injeksi prompt bergantung pada perilaku model; belum ada pelindung di kode.
- **Alat.** `tugaskan_teknisi` belum memeriksa kecocokan kategori tiket dengan unit teknisi, dan `susun_jadwal_shift`
  belum menyimpan jadwal.
- **Evaluasi retrieval.** Query evaluasi terbatas dan label draf v2 ditulis setelah membaca korpus, sehingga belum
  independen. Ambang 0,8323 belum diuji pada banyak pertanyaan dekat-domain.
- **Pengukuran.** Dilakukan pada satu mesin dengan Free Tier dan sampel kecil; angka tidak boleh digeneralisasi ke
  banyak pengguna atau tingkat berbayar.
 
Rencana lanjutan: sitasi interaktif, CSS responsif, pelindung injeksi prompt, peninjauan manusia atas query evaluasi
(memisahkan set kalibrasi dan uji), OCR dokumen kosong, dan evaluasi LLM-as-a-Judge.
 
## Tim
 
| Anggota | Fokus Milestone 5 |
|---|---|
| Rotua Immanuela Tampubolon | Integrasi dan antarmuka (`app/`), kendali percakapan, review dan integrasi |
| Olivia Tambunan | Pengujian ketahanan, pengukuran latensi dan TTFT, analisis di luar domain |
| Adryan Julianto Panjaitan | Reproduksi bersih, skenario manual, catatan kegunaan, video demo |
 
## Kontribusi dan Lisensi
 
Alur kontribusi: buat branch fitur dari `main`, kerjakan satu milestone secara terfokus, jalankan tes yang relevan dan
`git diff --check`, dokumentasikan perubahan, lalu buat pull request dengan deskripsi yang jelas dan minta review
anggota lain. Perubahan pada M1 dan M2 harus mempertahankan perilaku yang sudah diuji. Jika tes atau `uv` gagal karena
izin Windows, perbaiki lingkungan terlebih dahulu dan jangan menggantinya dengan klaim berhasil.
 
Proyek ini berlisensi MIT. Lihat [LICENSE](LICENSE).
 