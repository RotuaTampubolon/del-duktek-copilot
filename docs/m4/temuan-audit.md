# Temuan audit repositori (diverifikasi saat persiapan Milestone 4)

Setiap temuan di bawah diperiksa langsung pada isi repositori dan, bila perlu, pada hasil eksekusi di lingkungan
uji. Kolom "Status" menyatakan apa yang sudah diubah pada branch M4 dan apa yang masih menjadi keputusan tim.

## A. Defek yang ditemukan dan sudah diperbaiki di branch M4

| # | Temuan | Bukti | Perbaikan |
|---|---|---|---|
| A1 | `tests/test_solver.py` terpotong (24 baris, `IndentationError`); `uv run pytest` gagal pada tahap collection sejak commit 02-Okt. | `python -m pytest` pada commit HEAD sebelum perubahan | Ditulis ulang menjadi 11 tes CSP nyata (solusi valid, tanpa solusi, domain kosong, AC-3, MRV, constraint). |
| A2 | Demo M1 (`baseline_search.py` baris 164) memuat sisa `[[8]]` sehingga `TypeError: 'NoneType' object is not subscriptable`. Ini galat yang tampak pada tangkapan layar Tugas 1. | Menjalankan modul pada HEAD | Dihapus; ditambah tes regresi yang menjalankan demo. |
| A3 | `src/search` dan `src/solver` berada di luar paket `del_duktek_copilot` (tidak ikut terpasang oleh `uv sync`); `src/__init__.py` nyasar; `main()` hanya mencetak "Hello". | Struktur berkas dan `pyproject.toml` | Dipindah ke dalam paket, impor diperbaiki, `main()` menampilkan perintah yang tersedia. |
| A4 | Tidak ada tes untuk M1. | Daftar `tests/` | Ditambah 7 tes UCS/A*, termasuk jalur 47 menit sesuai laporan Tugas 1 dan regresi demo (A2). |
| A5 | `PersistentVectorStore` memakai `get_or_create_collection`: path atau nama koleksi salah menghasilkan koleksi KOSONG tanpa galat, sehingga indexing tampak "tidak tersimpan". | Kode `vector_store.py` | `build_retriever` gagal keras bila koleksi kosong atau dimensi vektor tidak cocok; ada properti `dimension` dan tes pada ChromaDB nyata, termasuk pembacaan dari proses Python baru. |
| A6 | README basi: menyatakan M3 belum di `main`, M4 "belum dimulai", heading kosong "Dokumen Laporan", perintah menjalankan modul usang. | README sebelum perubahan | README ditulis ulang sesuai isi repositori. |

## B. Temuan yang membutuhkan keputusan atau tindakan tim (tidak diubah sepihak)

| # | Temuan | Bukti | Dampak ke M4 | Usulan |
|---|---|---|---|---|
| B1 | Model embedding tidak konsisten: `index_corpus.py` hanya menerima model di `MODEL_NAMES` (e5-base dan MiniLM), sedangkan benchmark M3 memakai e5-large; tidak ada perintah yang membangun indeks e5-large. | `MODEL_NAMES`, `choices=` pada argparse, `docs/semantic-retrieval-benchmark.md` | Indeks e5-base (768-d) tidak dapat dikueri dengan e5-large (1024-d); ambang 0,8171 hanya valid untuk e5-large. | Pilih satu model, dokumentasikan perintah indexing yang tepat, kalibrasi ulang ambang. |
| B2 | Dua dokumen korpus (`backup-bpbd-diy-sop-35-2026`, `network-bpbd-diy-sop-36-2026`) hanya berisi teks footer ("1 / 2", "Powered by TCPDF"); 4 dari 114 chunk tidak bermuatan. Kata "backup" dan "cadangan" tidak muncul di satu chunk pun. | Pemeriksaan `corpus_chunks.jsonl` | Pertanyaan tentang backup tidak dapat dijawab dari korpus. Skenario S15 menguji penolakan untuk kasus ini. | OCR ulang kedua PDF atau keluarkan dari korpus dan catat di laporan. |
| B3 | Provenance tidak dapat ditelusuri dari repositori: 8 dari 13 `document_id` merujuk `source_file` yang tidak ada di `data/` (`SOP-IT.pdf` untuk 4 dokumen, `1.-Layanan-Helpdesk-...pdf`, dua PDF BPBD, dan PDF BSIP), sedangkan 10 dari 15 PDF di `data/` tidak masuk korpus. | Pencocokan `source_file` dengan isi `data/` | Sitasi M4 merujuk dokumen yang tidak dapat dibuka dari repositori. | Sertakan PDF sumber atau dokumentasikan asal setiap dokumen. |
| B4 | Dokumentasi menyebut 10 PDF dan 43 halaman, sedangkan korpus berisi 13 `document_id` (empat di antaranya dari satu berkas `SOP-IT.pdf`) dan `data/` berisi 15 PDF. | `corpus_chunks.jsonl` vs laporan M3 | Angka pada laporan M4 harus mengikuti data nyata. | Samakan angka laporan dengan data. |
| B5 | Aturan prefix e5 tidak seragam: `evaluate._prefix` hanya memberi prefix `query:`/`passage:` pada e5-base, sedangkan `semantic_search` dan benchmark memberinya pada semua model e5. | Kode kedua modul | Indeks dan query dapat memakai prefix berbeda secara diam-diam. | Satukan satu fungsi prefix. |
| B6 | Riwayat commit: pesan "try", "1", "2", typo "prooyek"; file `embedding/`, benchmark, dan tes M3 hanya memiliki commit satu penulis. | `git log` | Tugas 1 diberi komentar mengenai kualitas repositori; pembagian tugas M4 harus cocok dengan riwayat git. | Kerjakan M4 pada branch fitur, commit konvensional per perubahan, PR, dan tag. |
| B7 | Query evaluasi M3 hanya 7 (5 in-domain, 2 OOD); ambang 0,8171 dikalibrasi pada set yang sama dengan evaluasinya. Query q02 gagal pada top-5 dense. | `retrieval_queries.jsonl`, `results/retrieval-benchmark-e5-large.json` | Klaim penolakan OOD tidak dapat digeneralisasi. | Perluas ke minimal 30 query, pisahkan set kalibrasi dan uji, tinjau label secara manual (draf v2 tersedia). |

## C. Bukti awal untuk retrieval hibrida (hanya komponen leksikal, tanpa model embedding)

Dihitung dengan BM25 pada `corpus_chunks.jsonl`. Komponen dense TIDAK dapat dijalankan di lingkungan penyusun
(tidak ada akses ke model); karena itu belum ada angka gabungan dense + BM25.

- Query q02 ("PC tidak menyala"): BM25 menempatkan `sop-it-perbaikan-pc` pada peringkat teratas, sedangkan
  dense e5-large tidak memunculkannya pada top-5 (hasil M3). Ini yang diperbaiki fusi.
- Pada 5 query in-domain M3 dan 8 query in-domain draf v2: BM25 menemukan dokumen yang diharapkan pada top-5 untuk 13 dari 13 query.
  PERINGATAN: label draf v2 ditulis setelah membaca korpus, jadi angka ini bukan evaluasi independen.
- Gerbang leksikal `skor BM25 > 0`: menolak "resep rendang" (skor 0), tetapi TIDAK menolak satu pun dari 6 query OOD tambahan
  (skor 2,5 sampai 7,7, karena kata umum seperti "cara" dan "prosedur"). Kesimpulan: gerbang ini hanya melengkapi, bukan
  pertahanan OOD utama. Pertahanan berlapis: ambang dense, penilaian relevansi oleh LLM, verifikasi sitasi.

Jalankan `python -m del_duktek_copilot.knowledge_base.hybrid_eval` pada mesin yang memiliki indeks dan model untuk
memperoleh recall@5, MRR, penerimaan in-domain, false rejection, dan penolakan OOD dari kedua sistem.
