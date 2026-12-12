# Del-Duktek Copilot

Del-Duktek Copilot adalah purwarupa asisten cerdas untuk membantu unit
Dukungan Teknis (Duktek) IT Institut Teknologi Del dalam melakukan triase
laporan, menentukan prioritas, memilih jalur eskalasi, dan memberikan
rekomendasi penyelesaian gangguan teknologi informasi.

Proyek ini dikembangkan untuk mata kuliah **10S3001 - Artificial Intelligence**
di Program Studi Sarjana Sistem Informasi, Institut Teknologi Del, Semester
Gasal 2026/2027.

> **Status:** Milestone 1 sampai 3 sudah berada di `main`. Milestone 4 (agen
> ReAct, server MCP, jawaban ber-sumber) dikembangkan pada branch
> `feature/m4-agent-pipeline` dan ditandai `v0.4-milestone4` setelah digabung.
> Seluruh hasil eksperimen yang dilaporkan harus berasal dari eksekusi nyata
> (lihat [`docs/m4/`](docs/m4/)).

## Daftar Isi

- [Latar Belakang](#latar-belakang)
- [Tujuan Sistem](#tujuan-sistem)
- [Fitur yang Tersedia](#fitur-yang-tersedia)
- [Struktur Repository](#struktur-repository)
- [Teknologi](#teknologi)
- [Persyaratan](#persyaratan)
- [Instalasi](#instalasi)
- [Menjalankan Program](#menjalankan-program)
- [Semantic Retrieval (Milestone 3)](#semantic-retrieval-milestone-3)
- [Agen ReAct dan Server MCP (Milestone 4)](#agen-react-dan-server-mcp-milestone-4)
- [Pengujian](#pengujian)
- [Penjelasan Modul](#penjelasan-modul)
- [Status Milestone](#status-milestone)
- [Rencana Pengembangan](#rencana-pengembangan)
- [Dokumentasi](#dokumentasi)
- [Kontribusi](#kontribusi)
- [Lisensi](#lisensi)

## Latar Belakang

Unit Duktek menangani berbagai laporan, antara lain:

- Gangguan jaringan.
- Kerusakan komputer atau perangkat keras.
- Masalah perangkat mahasiswa.
- Permintaan bantuan helpdesk.
- Eskalasi kepada unit internal atau vendor.

Jika proses triase dan eskalasi dilakukan sepenuhnya secara manual, beberapa
masalah dapat muncul:

1. Klasifikasi laporan tidak konsisten.
2. Tiket prioritas tinggi terlambat ditangani.
3. Jalur eskalasi tidak selalu menggunakan biaya waktu minimum.
4. Distribusi pekerjaan teknisi kurang seimbang.

Del-Duktek Copilot menjadi purwarupa untuk mengeksplorasi penerapan algoritma
Artificial Intelligence pada permasalahan tersebut.

## Tujuan Sistem

Sistem dirancang untuk:

1. Merepresentasikan alur eskalasi tiket sebagai graf berbobot.
2. Menentukan jalur eskalasi dengan biaya penanganan minimum.
3. Menyusun jadwal shift teknisi berdasarkan constraint operasional.
4. Menjadi dasar pengembangan knowledge base dan retrieval berbasis dokumen.
5. Menyediakan struktur yang dapat dikembangkan menjadi pipeline RAG pada
   milestone berikutnya.

## Fitur yang Tersedia

### Milestone 1: Baseline Search

Modul baseline search menyediakan:

- Uniform Cost Search (UCS).
- A* Search.
- Graf eskalasi berarah dengan bobot estimasi waktu penanganan.
- Perhitungan jalur dan total biaya eskalasi.

### Milestone 2: Business Constraint Solver

Modul solver menyediakan:

- Constraint Satisfaction Problem (CSP).
- Propagasi constraint dengan AC-3.
- Backtracking search.
- Heuristik Minimum Remaining Values (MRV).
- Constraint teknisi dan pembagian shift.
- Analisis sensitivitas performa solver beserta visualisasi.

### Milestone 3: Knowledge Base

- Preprocessing dan chunking dokumen referensi (114 chunk pada korpus M3).
- Evaluasi model embedding multibahasa.
- Semantic retrieval dengan ChromaDB persisten (cosine).
- Benchmark Recall@k, MRR, nDCG, dan kalibrasi ambang OOD.

### Milestone 4: Agen Enterprise

- Agen ReAct (Thought, Action, Observation) dengan koreksi diri dan pemutus loop.
- Server FastMCP dengan 11 alat bervalidasi ketat, selaras dengan aktuator
  dan sensor PEAS Tugas 1 (tiket, teknisi, eskalasi M1, jadwal M2, suku cadang).
- Retrieval hibrida (dense + BM25) dengan gerbang penolakan.
- Jawaban dengan sitasi yang diverifikasi terhadap chunk yang benar-benar diambil.

## Struktur Repository

Struktur branch `main` saat ini:

```text
del-duktek-copilot/
├── pyproject.toml, uv.lock, .python-version, LICENSE, README.md
├── data/
│   ├── processed/corpus_chunks.jsonl        # korpus M3
│   ├── evaluation/                          # query ground truth M3 (+ draf v2)
│   └── m4/scenarios.json                    # 15 skenario uji agen
├── docs/
│   ├── analisis-sensitivitas.png
│   ├── semantic-retrieval-benchmark.md
│   └── m4/                                  # arsitektur, temuan audit, transkrip
├── scripts/                                 # verify_index, run_scenarios, chat
├── src/del_duktek_copilot/
│   ├── search/                              # M1: UCS dan A*
│   ├── solver/                              # M2: CSP (AC-3, backtracking, MRV)
│   ├── embedding/, knowledge_base/          # M3: embedding, ChromaDB, retrieval, hibrida
│   └── agent/                               # M4: agent_core, mcp_server, grounding, llm, db
└── tests/                                   # unit/, agent/, M1 dan M2
```

## Teknologi

- Python 3.11 atau lebih baru.
- `uv` sebagai package manager dan environment manager.
- Standard library Python untuk implementasi graf dan algoritma pencarian.
- `matplotlib` untuk visualisasi analisis sensitivitas.
- `pytest` untuk pengujian.

Dependency runtime dan development didefinisikan di
[pyproject.toml](pyproject.toml). `uv.lock` digunakan untuk menjaga resolusi
dependency tetap reproducible.

## Persyaratan

Sebelum instalasi, pastikan tersedia:

- Python sesuai versi pada [.python-version](.python-version).
- `uv` versi terbaru yang didukung oleh sistem.
- Git.
- Terminal yang memiliki izin menjalankan Python dan `uv`.

Verifikasi instalasi:

```bash
python --version
uv --version
git --version
```

## Instalasi

### 1. Clone repository

```bash
git clone https://github.com/RotuaTampubolon/del-duktek-copilot.git
cd del-duktek-copilot
```

### 2. Pastikan berada di branch `main`

```bash
git switch main
```

### 3. Sinkronkan dependency

```bash
uv sync
```

Perintah tersebut membuat atau memperbarui environment yang dikelola `uv`
berdasarkan `pyproject.toml` dan `uv.lock`.

Jika muncul error `Access is denied` pada Windows:

1. Pastikan `uv.exe` dapat dijalankan dari terminal.
2. Pastikan folder repository dan cache `uv` dapat ditulis oleh pengguna.
3. Pastikan tidak ada proses Python atau `uv` lain yang mengunci file.
4. Jalankan kembali dari terminal yang memiliki izin workspace.
5. Jangan menganggap instalasi berhasil sebelum `uv sync` selesai tanpa error.

## Menjalankan Program

### Menjalankan baseline search

```bash
uv run python -m del_duktek_copilot.search.baseline_search
```

Contoh ini membangun graf studi kasus eskalasi dan menampilkan:

- Jalur hasil UCS.
- Estimasi waktu penanganan UCS.
- Jalur hasil A*.
- Estimasi waktu penanganan A*.

### Menjalankan business constraint solver

```bash
uv run python -m del_duktek_copilot.solver.solver
```

Program tersebut menjalankan contoh penjadwalan teknisi dengan constraint:

- Andi dan Budi tidak boleh mendapat shift yang sama.
- Citra tidak dapat mengambil shift malam.
- Setiap shift harus terisi.

### Menjalankan analisis sensitivitas

```bash
uv run python -m del_duktek_copilot.solver.analisis_sensitivitas
```

Output analisis dapat berupa data atau visualisasi performa solver sesuai
konfigurasi pada modul tersebut.

## Semantic Retrieval (Milestone 3)

Modul retrieval berada di
[`src/del_duktek_copilot/knowledge_base/semantic_search.py`](src/del_duktek_copilot/knowledge_base/semantic_search.py).
Modul ini menerima vector store ChromaDB dan fungsi encoder dari pipeline
embedding yang telah disediakan, sehingga tidak membuat model atau collection
baru. `SemanticRetriever.search(query, top_k=5)` mengembalikan teks chunk,
seluruh metadata, sumber dokumen, nomor halaman, cosine distance, dan cosine
similarity.

ChromaDB dikonfigurasi dengan cosine space. Karena ChromaDB mengembalikan
`distance`, nilai similarity dihitung konsisten sebagai
`cosine_similarity = 1 - cosine_distance`; keduanya ditampilkan agar tidak
tertukar.

Ground truth query yang ditetapkan sebelum benchmark tersedia di
[`data/evaluation/retrieval_queries.jsonl`](data/evaluation/retrieval_queries.jsonl).
Dataset tersebut mencakup query domain, sinonim, ambigu, dan out-of-domain.
Metrik recall@k, MRR, nDCG, serta kalibrasi threshold OOD tersedia di
[`src/del_duktek_copilot/knowledge_base/evaluation.py`](src/del_duktek_copilot/knowledge_base/evaluation.py).

Jalankan validasi modul:

```bash
uv sync
uv run pytest tests/unit/test_semantic_search.py tests/unit/test_evaluation.py
```

Benchmark aktual telah dijalankan pada 114 chunk menggunakan index ChromaDB
persisten dan `intfloat/multilingual-e5-large` di CPU. Ringkasannya tersedia di
[`docs/semantic-retrieval-benchmark.md`](docs/semantic-retrieval-benchmark.md)
dan artefak JSON di
[`results/retrieval-benchmark-e5-large.json`](results/retrieval-benchmark-e5-large.json).
Jangan mengisi hasil benchmark secara manual; ulangi indexing dan evaluasi
untuk mengganti model, corpus, atau query.

## Agen ReAct dan Server MCP (Milestone 4)

Rancangan, keputusan teknis, dan pemetaan rubrik ada di
[`docs/m4/arsitektur-agen.md`](docs/m4/arsitektur-agen.md). Temuan audit M1 sampai M3
yang memengaruhi M4 ada di [`docs/m4/temuan-audit.md`](docs/m4/temuan-audit.md).

Prasyarat: indeks ChromaDB M3 pada `results/chroma-e5-large/` (koleksi `duktek-corpus`)
dan kunci API Gemini pada variabel lingkungan (jangan di-commit):

```bash
export GEMINI_API_KEY=...
# 1. Bukti persistensi indeks (jalankan dua kali: sebelum dan sesudah restart terminal/komputer)
uv run python scripts/verify_index.py --persist-dir results/chroma-e5-large \
    --collection duktek-corpus --expected-count 114 --embed-model intfloat/multilingual-e5-large \
    | tee docs/m4/transcripts/verifikasi_indeks.txt
# 2. Ablasi retrieval: dense saja vs hibrida
uv run python -m del_duktek_copilot.knowledge_base.hybrid_eval --storage results/chroma-e5-large \
    --queries data/evaluation/retrieval_queries.jsonl --output results/hybrid-eval.json
# 3. Skenario uji agen dengan Gemini asli (transkrip tersimpan di docs/m4/transcripts/)
uv run python scripts/run_scenarios.py --persist-dir results/chroma-e5-large --collection duktek-corpus
# 4. Demo interaktif
uv run python scripts/chat.py --persist-dir results/chroma-e5-large --collection duktek-corpus
```

Model embedding untuk query HARUS sama dengan model saat indexing. Aplikasi menolak
berjalan bila koleksi kosong atau dimensi vektor berbeda (768 untuk e5-base, 1024 untuk e5-large).
Data tiket, teknisi, SLA, dan suku cadang pada demo bersifat SINTETIS (placeholder), bukan data resmi IT Del.

## Pengujian

Jalankan seluruh test:

```bash
uv run pytest
```

Jalankan test solver secara terfokus:

```bash
uv run pytest tests/test_solver.py tests/test_baseline_search.py -v
```

Sebelum membuat commit, periksa whitespace pada perubahan:

```bash
git diff --check
```

Jika test atau `uv` gagal karena permission Windows, catat error yang muncul
dan perbaiki environment terlebih dahulu. Jangan mengganti hasil test dengan
klaim berhasil.

## Penjelasan Modul

### `src/del_duktek_copilot/search/baseline_search.py`

Berisi:

- `DuktekEscalationGraph` untuk merepresentasikan graf.
- `uniform_cost_search()` untuk mencari jalur dengan biaya minimum.
- `a_star_search()` untuk pencarian berbasis biaya aktual dan heuristik.
- `bangun_graf_studi_kasus()` untuk membuat graf contoh.

Bobot edge pada graf merepresentasikan estimasi waktu penanganan dalam menit.

### `src/del_duktek_copilot/solver/solver.py`

Berisi:

- Representasi variabel dan domain teknisi.
- Constraint validasi assignment.
- Fungsi `ac3()` dan `revise()`.
- Fungsi `backtracking_search()`.
- Heuristik `pilih_variabel_mrv()`.

### `src/del_duktek_copilot/solver/analisis_sensitivitas.py`

Berisi analisis perubahan performa solver berdasarkan ukuran atau konfigurasi
masalah dan menghasilkan visualisasi yang disimpan di folder `docs/`.

## Status Milestone

| Milestone | Status | Keterangan |
|---|---|---|
| Milestone 1 | Selesai | Problem framing, PEAS, UCS, dan A* |
| Milestone 2 | Selesai | CSP, AC-3, backtracking, dan analisis sensitivitas |
| Milestone 3 | Selesai (digabung via PR #1) | Knowledge base, embedding, dan vector search |
| Milestone 4 | Kode dan tes selesai; bukti eksekusi Gemini menunggu dijalankan | Agen ReAct, server MCP, jawaban ber-sumber |
| Milestone 5 | Belum dimulai | Prototype web interaktif |

## Rencana Pengembangan

1. Menjalankan skenario M4 dengan Gemini asli dan melampirkan transkrip.
2. Memperluas dan meninjau manusia query evaluasi (draf v2 tersedia), memisahkan set kalibrasi dan set uji.
3. Mengekstrak ulang dokumen korpus yang teksnya kosong (SOP backup dan SOP jaringan BPBD DIY) dengan OCR.
4. Milestone 5: prototype web interaktif.

## Dokumentasi

- [Analisis sensitivitas solver](docs/analisis-sensitivitas.png)
- [Benchmark semantic retrieval M3](docs/semantic-retrieval-benchmark.md)
- [Arsitektur agen M4](docs/m4/arsitektur-agen.md)
- [Temuan audit](docs/m4/temuan-audit.md)
- [LICENSE](LICENSE) dan [pyproject.toml](pyproject.toml)

## Kontribusi

Alur kontribusi yang disarankan:

1. Buat branch fitur dari `main`.
2. Buat perubahan yang terfokus pada satu milestone.
3. Jalankan test yang relevan.
4. Jalankan `git diff --check`.
5. Dokumentasikan perubahan dan kendala.
6. Buat pull request dengan deskripsi yang jelas.

Perubahan pada M1 dan M2 harus mempertahankan perilaku yang sudah diuji,
kecuali perubahan tersebut memang menjadi bagian dari requirement baru.

## Lisensi

Proyek ini menggunakan lisensi MIT. Lihat [LICENSE](LICENSE) untuk informasi
selengkapnya.
