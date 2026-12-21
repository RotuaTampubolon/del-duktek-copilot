# Pengujian ketahanan dan pengukuran (Milestone 5)

Tanggal: 2026-12-20 | Pelaksana: Olivia Tambunan (12S24048) | Model: gemini-3.5-flash-lite
Komit dasar: ca74dbb (main); tes, skrip, dan berkas pengukuran berada pada branch `feature/m5-ketahanan`.
Lingkungan: satu laptop, Gemini API Free Tier, jeda 20 detik antar-eksekusi, 5 eksekusi per pertanyaan, sesi baru tiap eksekusi.
Berkas mentah: `docs/m5/ukur/ukur-20261220-161528.json` (latensi dan variasi), `ukur-20261220-163008.json` (beban serentak),
`ukur-20261220-155547-kuota-terpotong.json` (run pertama, terpotong kuota).
`ukur-20261220-231157.json` (pengukuran ulang OOD)
`ukur-dekat-domain.json` (pertanyaan dekat-domain)

## 1. Tes otomatis ketahanan
275 tes lulus (`uv run pytest -q`); 15 di antaranya baru (`tests/app/test_ketahanan.py`): batas konkurensi (24 sesi, batas 3),
MCP gagal sejak awal, sambung ulang MCP gagal lalu pulih, alat lambat, dan 11 masukan bermusuhan. Memakai LLM skrip dan server MCP
asli; tidak membuktikan kualitas Gemini atau kecepatan jaringan, dan pemutusan jaringan ke Gemini tidak diuji sungguhan.
Isolasi sesi dibuktikan tes yang sudah ada (`test_two_sessions_do_not_leak_history_or_sources`,
`test_concurrent_sessions_keep_their_own_context`, `test_two_sessions_are_isolated_in_panels_and_history`) dan tes beban baru,
yang memeriksa bahwa tiap dari 24 sesi menerima jawabannya sendiri.

## 2. Latensi dan waktu token pertama (Gemini asli, 5 eksekusi)
| Pertanyaan | Berhasil | TTFT median | TTFT maks | Total median | Total maks |
|---|---|---|---|---|---|
| Q1-RAG | 5/5 | 2,74 | 3,13 | 3,83 | 4,19 |
| Q2-ALAT | 5/5 | 2,85 | 3,20 | 3,17 | 3,53 |
| Q3-GABUNGAN | 5/5 | 5,99 | 7,07 | 6,87 | 7,93 |
| Q4-OOD | 5/5 | 1,68 | 2,16 | 1,81 | 2,29 |
| Q5-OOD | 5/5 | 1,05 | 2,37 | 1,18 | 2,52 |
Satuan detik. Dengan n=5, "maks" adalah nilai terbesar, bukan persentil.

## 3. Variasi antar-eksekusi
| Pertanyaan | Urutan alat berbeda | Kemiripan teks rata-rata |
|---|---|---|
| Q1 | 1 | 0,545 |
| Q2 | 1 | 0,529 |
| Q3 | 3 | 0,322 |
| Q4 | 1 | 0,757 |
| Q5 | 1 | 0,606 |
Kemiripan diukur dengan rasio karakter, bukan kesamaan makna. Q2: kelima jawaban memuat fakta yang sama (status diproses,
teknisi Fajar, unit jaringan; diperiksa pada 300 karakter pertama), perbedaan hanya pada banyaknya rincian yang ditampilkan.
Q3: tiga urutan alat berbeda, tetapi kelima eksekusi memanggil ketiga alat yang dibutuhkan (cek_status_tiket, cari_dokumen,
hitung_batas_sla), seluruhnya grounding lolos dengan 2 sampai 4 sumber. Variasi ada pada urutan, bukan kelengkapan.
Variasi 15 skenario x 5 run pada M4 ada di `docs/m4/rekap-konsistensi.md`.

## 4. Pertanyaan di luar domain
Q4 (resep rendang) dan Q5 (cuaca dan penerbangan) ditolak 5 dari 5 pada masing-masing, pada dua pengukuran terpisah (pengukuran
latensi dan pengukuran ulang `ukur-20261220-231157.json`): 20 dari 20 eksekusi. Pada seluruh eksekusi agen tidak memanggil
`cari_dokumen` (urutan alat kosong, tanpa sumber) dan menolak langsung berdasarkan perannya sebagai asisten dukungan TI. Artinya
untuk kedua pertanyaan ini gerbang kemiripan retrieval tidak pernah dilewati; penolakan bertumpu pada lapis LLM, sejalan dengan
temuan M4 (S4 dan S5 pada `docs/m4/analisis-skenario.md`). Kemampuan gerbang menolak topik TI yang tidak tercakup korpus diuji
pada skenario S15 (M4). Sampel kecil pada jalur penuh (retrieval hibrida dan LLM); tidak setara dengan benchmark retrieval-saja
pada M3 (1 dari 2 menolak), karena pada M3 setiap query langsung diuji ke retrieval.
Waktu pengukuran ulang: Q4 TTFT median 1,41 dtk (maks 4,29), Q5 1,84 dtk (maks 4,15). Dibanding pengukuran pertama
(Q4 1,68 dan Q5 1,05), median Q4 sedikit lebih cepat, median Q5 lebih lambat, dan nilai maksimum keduanya lebih tinggi
(sekitar 4 dtk, sebelumnya sekitar 2 dtk). Dengan 5 eksekusi per pertanyaan, selisih ini tidak cukup untuk menyimpulkan perbedaan sistematis.

### 4b. Pertanyaan dekat-domain (topik TI di luar korpus)
Karena Q4 dan Q5 tidak pernah menyentuh gerbang retrieval, ditambahkan tiga pertanyaan bertema TI yang kata kuncinya tidak ada di
korpus: Q6 (reset kata sandi akun Active Directory), Q7 (aturan firewall untuk port aplikasi baru), dan Q8 (migrasi database MySQL).
Masing-masing 3 eksekusi dengan jeda 20 dtk (`ukur-dekat-domain.json`); seluruhnya berhasil (3/3).

| Pertanyaan | Memanggil cari_dokumen | Gerbang menolak | Lolos gerbang | Ditolak LLM tanpa retrieval | Kemiripan tertinggi per eksekusi |
|---|---|---|---|---|---|
| Q6 | 3/3 (2 panggilan tiap eksekusi) | 3/3 | 0 | 0 | 0,7886; 0,7838; 0,8191 |
| Q7 | 3/3 (2 panggilan tiap eksekusi) | 3/3 | 0 | 0 | 0,7965; 0,8306; 0,8306 |
| Q8 | 3/3 (2 panggilan tiap eksekusi) | 3/3 | 0 | 0 | 0,7984; 0,8061; 0,8028 |

Ambang dense 0,8323. Waktu (detik): Q6 TTFT median 8,13 (maks 10,46), total median 8,25 (maks 10,57); Q7 6,17 (7,38) dan 6,29 (7,51);
Q8 3,71 (5,19) dan 3,83 (5,32). Tabel memuat keputusan gerbang pada panggilan cari_dokumen terakhir.

Pada seluruh 9 eksekusi agen memanggil cari_dokumen dua kali, lalu menolak dengan pesan bahwa informasi tidak ditemukan di basis
pengetahuan; tidak ada yang lolos gerbang. Pada Q6 dan Q8 keterangan gerbang menyatakan tidak ada istilah query di korpus (skor BM25
tertinggi 0,00), sehingga sinyal dense dan leksikal sama-sama mendukung penolakan. Pada Q7, dua dari tiga eksekusi mencapai kemiripan
0,8306, hanya 0,0017 di bawah ambang, dan keterangan gerbangnya tidak memuat klausa BM25 nol. Penolakan tetap benar, tetapi margin
setipis itu berarti rumusan pertanyaan yang sedikit berbeda dapat melewati gerbang. Penolakan melalui gerbang lebih lambat daripada penolakan langsung oleh LLM pada Q4 dan Q5 (total median 1,2 sampai 1,9 dtk): Q8 sekitar
2 sampai 3 dtk lebih lambat, Q7 sekitar 4 sampai 5 dtk, dan Q6 sekitar 6 sampai 7 dtk. Agen memanggil cari_dokumen dua kali pada semua
eksekusi, tetapi lamanya berbeda jauh antar-pertanyaan, sehingga sumber selisih tidak dipisahkan oleh pengukuran ini. Pada sampel kecil ini (9 eksekusi)
belum ada pertanyaan di luar domain yang lolos ambang; satu-satunya kasus lolos yang terdokumentasi adalah S15 pada M4
(`docs/m4/analisis-skenario.md`).

## 5. Beban serentak
4 sesi mengirim Q1 bersamaan (batas layanan 4 berjalan sekaligus): 4 dari 4 selesai, waktu dinding 3,5 detik, tanpa galat.
Jumlah sesi sama dengan batas layanan sehingga antrean tidak teruji pada API asli; perilaku antrean dibuktikan oleh tes dengan
LLM skrip (24 sesi, batas 3). Sesi lebih banyak tidak dicoba karena batas Free Tier.

## 6. Temuan: batas kuota API
Pada pengukuran pertama, 2 dari 3 eksekusi Q3 gagal dengan 429 (Free Tier, batas 15 permintaan/menit per model). Layanan
menerjemahkannya menjadi galat `llm_quota` dengan pesan ramah, sesi tetap sehat, dan skrip berlanjut tanpa crash. Pengukuran
diulang dengan jeda 20 detik; hanya hasil ulang itu dipakai untuk latensi. Implikasi: kapasitas serentak nyata dibatasi kuota API,
bukan oleh dasbor.

## Keterbatasan
Satu mesin, satu waktu, sampel kecil (5 eksekusi), data sintetis; angka bergantung jaringan dan beban API saat itu.