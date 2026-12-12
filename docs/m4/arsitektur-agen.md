# Arsitektur Agen Milestone 4

## Keterlacakan lintas milestone (menjawab komentar "problem framing dan formula tidak sinkron")

| Pain point (Tugas 1) | Aktuator/sensor PEAS | Komponen | Alat agen (MCP) | Milestone |
|---|---|---|---|---|
| Klasifikasi laporan tidak konsisten | Aktuator: klasifikasi dan rekomendasi SOP | Retrieval dokumen ber-sitasi | `cari_dokumen` (RAG) | M3 |
| Tiket prioritas tinggi terlambat | Sensor: status tiket, SLA | Basis data tiket dan kebijakan SLA | `cek_status_tiket`, `cari_tiket`, `hitung_batas_sla`, `buat_tiket`, `update_status_tiket` | M4 |
| Jalur eskalasi tidak optimal | Aktuator: pemilihan jalur eskalasi | UCS pada graf eskalasi | `tentukan_jalur_eskalasi` | M1 |
| Distribusi pekerjaan teknisi tidak seimbang | Aktuator: penugasan teknisi, jadwal shift | Beban teknisi dan CSP | `cek_beban_teknisi`, `tugaskan_teknisi`, `susun_jadwal_shift` | M2, M4 |
| Ketersediaan suku cadang | Sensor: stok | Tabel stok | `cek_suku_cadang` | M4 |
| Status layanan | Sensor: status layanan | Tabel layanan | `cek_status_layanan` | M4 |

Tiga tindakan yang dijanjikan Tugas 1 §1.3 butir 4 (memperbarui status tiket, menugaskan teknisi, mengecek suku cadang)
masing-masing memiliki alat dan tes.

## Alur ReAct

```
pengguna -> LLM (Thought) -> Action: alat MCP atau cari_dokumen -> Observation -> LLM ... -> jawaban
                                                  |                                   |
                         galat validasi -> pesan galat memuat petunjuk                |
                         (koreksi diri), pemutus loop, batas langkah       verifikasi sitasi + penolakan
```

Pengaman: `max_steps=8`, `max_tool_errors=3`, `max_repeats=2` (panggilan identik di-cache, bukan dieksekusi ulang),
`tool_timeout_s=20`, finalisasi paksa tanpa alat.

## Keputusan teknis dan alasan

| Keputusan | Alasan | Bukti |
|---|---|---|
| FastMCP, skema JSON ketat (`additionalProperties: false`, pola ID `^TKT-\d{4}$`, enum, batas panjang) | Rubrik MCP 100 menuntut validasi argumen ketat dan galat yang kokoh | `tests/agent/test_mcp_server.py` (argumen buruk tidak menimbulkan efek samping) |
| Mesin status tiket (baru -> diproses -> menunggu_pengguna/selesai) | Transisi ilegal ditolak dengan petunjuk transisi sah, sehingga agen dapat mengoreksi diri | `test_update_status_*`, `test_self_correction_after_illegal_status_transition` |
| Alat tulis idempoten dan bertransaksi (`BEGIN IMMEDIATE`) | Pengulangan panggilan oleh LLM tidak boleh menduplikasi data | `test_buat_tiket_*`, `test_tugaskan_picks_least_loaded_and_is_idempotent` |
| Kueri SQL berparameter dan `instr()` untuk pencarian | Tahan injeksi dan wildcard | kasus `DROP TABLE` pada tes |
| Retrieval hibrida dense + BM25 + RRF | Menutup kegagalan q02 M3 (lihat `temuan-audit.md` bagian C) | `tests/unit/test_hybrid_search.py`; evaluasi nyata menunggu `hybrid_eval` |
| Sitasi diverifikasi terhadap chunk yang benar-benar diambil | Sitasi fiktif ditolak dan diminta ulang; bila tetap salah, jawaban diberi peringatan dan tidak disembunyikan | `test_fabricated_citation_*` |
| Penolakan aman berlapis | Ambang dense, penilaian LLM, verifikasi sitasi; gerbang leksikal hanya pelengkap | skenario S4, S5, S15 (menunggu eksekusi) |
| Model Gemini dicatat per panggilan | `gemini-2.5-flash` dijadwalkan shutdown 1 Des 2026 dan dialihkan otomatis | kolom `model_dilaporkan_api` pada `ringkasan.csv` |

## Batas pembuktian

- Terbukti oleh tes otomatis (169 tes): validasi alat, perilaku alat PEAS, mekanika agen dengan LLM skrip, persistensi dan
  pemeriksaan dimensi pada ChromaDB nyata (termasuk proses Python baru), logika fusi dan gerbang.
- Belum terbukti (perlu dijalankan di mesin dengan indeks, model embedding, dan kunci API): kualitas penalaran Gemini,
  recall dan penolakan OOD dengan embedding e5 nyata, serta 15 skenario pada `data/m4/scenarios.json`.
- Data tiket, teknisi, SLA, dan stok bersifat sintetis. Korpus berupa SOP institusi lain, bukan SOP resmi IT Del.

## Tinjauan 11 Alat MCP

### Diperbaiki
| Temuan | Perbaikan |
|---|---|
| Beda kapital pelapor atau spasi ganda membuat tiket ganda | Normalisasi judul, perbandingan tidak peka kapital |
| Pencarian pelapor peka huruf besar | Perbandingan dengan lower() |
| waktu_lapor=0 diterima sebagai tahun 1970 | Waktu sebelum 2020 ditolak dengan petunjuk format |
| Unit Andi dan Budi tidak sesuai Milestone 2 | Dipindah ke hardware_lab; ditambah Fajar, Gita, Hana |

### Keterbatasan
- tugaskan_teknisi tidak memeriksa kecocokan kategori tiket dengan unit, dan tidak mengubah status.
- update_status_tiket mengizinkan "diproses" tanpa teknisi.
- susun_jadwal_shift tidak menyimpan jadwal; aturan M2 harus dikirim sebagai argumen.
- Belum ada alat untuk mengubah prioritas/kategori tiket atau mengirim notifikasi, padahal keduanya tercantum pada aktuator PEAS Tugas 1.
- Data tiket, teknisi, SLA, dan stok bersifat sintetis.
