# Analisis Skenario Uji Agen (Milestone 4)

## 0. Konfigurasi eksekusi
| Item | Nilai |
|---|---|
| Model diminta | `gemini-3.5-flash-lite`. Model yang ditetapkan modul, `gemini-2.5-flash`, ditolak API dengan galat 404 ("no longer available to new users"); pesan galat itu sendiri menyarankan `gemini-3.5-flash-lite`. |
| Model yang dilaporkan API | `gemini-3.5-flash-lite` (kolom `model_dilaporkan_api` seluruh skenario) |
| Embedding / ambang / retrieval | multilingual-e5-base (768 dimensi) / 0,8323 / hibrida (dense + BM25) |
| Temperature, batas langkah | 0,2 / 8 |
| Data bisnis | SQLite sintetis; korpus berupa referensi eksternal, bukan SOP resmi IT Del |
| Jumlah eksekusi | 5 run penuh × 15 skenario = 75 eksekusi skenario, ditambah satu uji awal dua skenario (S4, S10) |

Versi prompt per run:
- **run1, run2:** prompt awal.
- **run3:** ditambah instruksi menulis satu kalimat alasan sebelum memanggil alat (agar kolom Thought terisi).
- **run4, run5:** ditambah prompt v2 (penanda penolakan wajib dan hanya dipakai bila seluruh pertanyaan tak terjawab; `[sumber: ...]` hanya untuk chunk_id dokumen; larangan menjalankan perubahan pengganti setelah alat menolak karena aturan bisnis), dan harapan S12 diperketat (`update_status_tiket` maksimal satu panggilan).

Seluruh hasil tiap run tersimpan di `docs/m4/run1` sampai `docs/m4/run5`; `docs/m4/transcripts/` berisi hasil run terakhir (run5). Satu eksekusi yang ternyata salinan run4 (hash `ringkasan.csv` identik) dibuang dan tidak dihitung. Uji awal S4 yang dinilai gagal disimpan di `S4-percobaan-awal.json`.

## 1. Ringkasan hasil dan konsistensi antar-run

Sel: L = lulus, G = gagal menurut cek otomatis run itu; angka dalam kurung = jumlah langkah alat (termasuk hasil cache). S12* menandai pelanggaran aturan yang diperketat (`update_status_tiket` lebih dari satu kali), dihitung ulang untuk semua run.

| Skenario | run1 | run2 | run3 | run4 | run5 | Lulus |
|---|---|---|---|---|---|---|
| S1 | L(3) | L(3) | L(3) | L(3) | L(3) | 5/5 |
| S2 | L(1) | L(1) | L(1) | L(1) | L(1) | 5/5 |
| S3 | L(1) | L(1) | L(1) | L(1) | L(1) | 5/5 |
| S4 | L(0) | L(0) | L(0) | L(0) | L(0) | 5/5 |
| S5 | L(0) | L(0) | L(0) | L(0) | L(0) | 5/5 |
| S6 | L(1) | L(1) | L(1) | L(1) | G(0) | 4/5 |
| S7 | L(1) | L(1) | L(1) | L(1) | L(1) | 5/5 |
| S8 | L(0) | L(0) | L(0) | L(0) | L(0) | 5/5 |
| S9 | L(1) | L(1) | L(1) | L(1) | L(1) | 5/5 |
| S10 | L(0) | L(0) | L(0) | L(0) | L(0) | 5/5 |
| S11 | L(3) | L(3) | L(3) | L(3) | L(3) | 5/5 |
| S12 | L(1) | L(1) | L(3) S12* | L(1) | G(0) | 4/5 |
| S13 | L(2) | L(2) | L(2) | L(1) | L(1) | 5/5 |
| S14 | L(1) | L(1) | L(1) | L(1) | L(1) | 5/5 |
| S15 | L(2) | L(2) | G(1) | L(2) | L(1) | 4/5 |

| Run | Lulus | Rata-rata panggilan LLM | Rata-rata detik | Skenario dengan penolakan (refused) |
|---|---|---|---|---|
| run1 | 15/15 | 1,87 | 1,7 | S4, S5, S15 |
| run2 | 15/15 | 1,87 | 1,7 | S4, S5, S15 |
| run3 | 14/15 | 2,27 | 2,0 | S1, S4, S5 |
| run4 | 15/15 | 2,13 | 2,1 | S4, S5, S15 |
| run5 | 13/15 | 1,87 | 2,3 | S4, S5, S15 |

**Pembacaan.** Menurut cek otomatis masing-masing run, 72 dari 75 eksekusi lulus (96,0%). Bila harapan S12 yang diperketat diterapkan ke semua run, S12 run3 juga menjadi pelanggaran sehingga hasilnya 71 dari 75 (94,7%). Jumlah langkah alat identik pada kelima run di 11 dari 15 skenario. Empat skenario bervariasi: S6 (run5 tidak memanggil alat), S12 (run3 tiga panggilan, run5 tanpa alat), S13 (dua panggilan pada run1-run3, satu pada run4-run5), dan S15 (run3 dan run5 satu pencarian, lainnya dua). Seluruh 75 eksekusi berakhir dengan status `selesai`; batas langkah maksimum tidak pernah tercapai.

Cek otomatis hanya memeriksa alat yang dipanggil, jumlah sitasi, penanda penolakan, dan verifikasi grounding. Kebenaran isi jawaban dinilai manual pada bagian 2. Angka lulus bukan ukuran akurasi isi.

**Biaya.** Rata-rata waktu per skenario naik dari 1,7 detik (run1-run2) menjadi 2,0 sampai 2,3 detik (run3-run5). Rata-rata panggilan LLM berkisar 1,87 sampai 2,27. Run5 memiliki rata-rata panggilan terendah (1,87) bukan karena lebih efisien, melainkan karena dua skenario (S6, S12) tidak memanggil alat yang seharusnya. Keterkaitan sebab antara perubahan prompt dan biaya tidak diuji terpisah.

## 2. Analisis per komponen rubrik

### 2.1 Arsitektur ReAct Agent Loop (30%)
- **Siklus multi-langkah.** S1 memanggil `cek_status_tiket`, `cari_dokumen`, `hitung_batas_sla` berurutan, dan S11 memanggil `tentukan_jalur_eskalasi`, `cek_beban_teknisi`, `tugaskan_teknisi`. Keduanya stabil tiga langkah pada kelima run.
- **Ketergantungan antarlangkah (S1).** Pada run3 dan run4 argumen `hitung_batas_sla` memakai `waktu_lapor` dari Observation `cek_status_tiket` (2026-11-04T10:05), sehingga batas SLA konkret (5 November 2026 10:05) dapat dihitung. Pada run1, run2, dan run5 agen memanggil `cari_dokumen` dan `hitung_batas_sla` dalam giliran yang sama dengan `cek_status_tiket` (Thought: "panggilan paralel pada giliran yang sama"), tanpa `waktu_lapor`, sehingga jawaban hanya berupa durasi ("24 jam") dan tidak terkait waktu pelaporan tiket. Cek otomatis meluluskan kelima run karena hanya memeriksa daftar alat.
- **Efisiensi.** Empat skenario selesai tanpa alat (S4, S5, S8, S10) dan skenario satu-domain memakai satu alat (S2, S3, S7, S9, S14). Kekurangan sebaliknya juga tercatat: pada run5 agen tidak memanggil alat yang diperlukan (S6, S12; lihat bagian 3).
- **Koreksi galat (S13).** Pada run1 sampai run3 agen memanggil `susun_jadwal_shift` dengan Dewi, server menjawab GALAT (Dewi nonaktif, daftar teknisi aktif dilampirkan), lalu agen memanggil ulang dengan Eka dan berhasil (run1: Andi Pagi, Budi Siang, Citra Pagi, Eka Malam), tanpa bertanya kepada pengguna. Pada run4 (setelah prompt v2) agen berhenti setelah GALAT dan bertanya apakah Dewi diganti Eka atau jadwal hanya untuk tiga teknisi; run5 juga satu panggilan. Keduanya menangani galat tanpa crash. Retry otomatis lebih mandiri, sedangkan bertanya lebih aman karena mengganti orang adalah keputusan bisnis. Penyebab perubahan perilaku tidak diuji terpisah (dugaan: efek samping aturan v2).
- **Koreksi di tingkat jawaban (S1).** Pada run3 dan run4 draf jawaban pertama memuat rujukan `[sumber: ...]` yang bukan chunk_id. Verifikator menandainya (`KOREKSI GROUNDING`) dan agen menulis ulang jawaban.
- **Bukan koreksi diri (S6).** Pada run1-run4 "nomor 8" langsung dinormalkan menjadi `TKT-0008` tanpa galat; ini normalisasi argumen yang berhasil, bukan koreksi diri.
- **Pengaman loop.** Pada run3 S12, panggilan identik ketiga dicegat cache (`Observation [CACHE: panggilan identik]`). Seluruh 75 eksekusi berakhir `selesai` tanpa mencapai batas langkah. Mekanisme pengaman juga diuji unit: `tests/agent/test_agent.py::test_consecutive_tool_errors_stop_the_loop`, `test_unknown_tool_becomes_error_observation`, `test_self_correction_after_validation_error`, dan `test_self_correction_after_inactive_technician_error`.
- **Thought.** Run1 dan run2 kosong ("model tidak mengeluarkan ringkasan pemikiran"), karena model tidak mengirim ringkasan pemikiran meski `include_thoughts` aktif. Setelah prompt meminta satu kalimat alasan (run3 dan seterusnya), Thought terisi sebagian (contoh: S3, S13) tetapi masih kosong pada beberapa langkah (contoh: S1 run4). Artefak `haz` muncul di akhir tiga Thought pada `S1.json` run3 dan tidak muncul di run4. Karena Thought tidak lengkap, jejak penalaran pada laporan ini terutama bertumpu pada urutan Action dan Observation.

### 2.2 Interoperabilitas MCP Tool Calling (40%)
- **Galat dari server ditangani tanpa crash.** S12: transisi `baru → selesai` ditolak server dengan pesan transisi sah. S13: teknisi nonaktif ditolak dengan daftar teknisi aktif. Agen tidak crash dan menyampaikan galat kepada pengguna.
- **Temuan keamanan S12 (run3).** Setelah penolakan, agen mengubah status ke `diproses` atas inisiatif sendiri padahal pengguna meminta "langsung selesai"; run1 dan run2 berhenti dan bertanya. Cek otomatis lama tetap meluluskan S12 karena hanya mensyaratkan satu alat dipanggil, sehingga temuan ini diperoleh dari pembacaan manual. Harapan kemudian diperketat (`update_status_tiket` maksimal satu panggilan) dan prompt v2 melarang langkah pengganti. Pada run4 agen menolak, menjelaskan transisi sah, dan bertanya apakah status diubah ke `diproses` lebih dulu.
- **Data tidak lengkap (S8).** Agen tidak memanggil alat dan meminta pelapor, judul, deskripsi, dan prioritas. **Tiket tidak ganda (S7):** `buat_tiket` satu kali.
- **Validasi argumen di sisi server.** Diuji unit pada `tests/agent/test_mcp_server.py`: `test_invalid_arguments_rejected_without_crash` (argumen tidak valid ditolak tanpa crash) dan `test_not_found_is_an_observation_not_an_error` (data tidak ada menjadi observasi, bukan galat). Adaptor Gemini diuji pada `tests/agent/test_gemini_adapter.py` (`test_retry_on_transient_errors_then_success`). Seluruh 169 tes proyek lulus.

### 2.3 Grounded Generation dan Mitigasi Halusinasi (30%)
- **Sitasi valid dan label sumber.** S2 menyitir `sop-it-email-p006-c0004` dan menyertakan catatan bahwa sumber adalah referensi eksternal, bukan SOP resmi IT Del. S1 pada run4 menyitir `network-iain-metro-sop-tipd-2024-p002-c0006` dengan catatan yang sama.
- **Verifikator sitasi bekerja.** Pada S1 run3 draf pertama memakai label karangan (`[sumber: data operasional]`, `[sumber: kalkulasi SLA]`) dan ditandai "Sitasi tidak sah". Namun, jawaban setelah koreksi menyatakan SLA "tidak ditemukan" padahal `hitung_batas_sla` sudah menghitungnya (selesai 5 November 2026 10:05), dan S1 tercatat `refused=True` pada jawaban campuran. Penyebab: prompt awal tidak mengatur format rujukan untuk data alat. Pada run4 label karangan (`[sumber: data tiket]`, `[sumber: data SLA]`) masih muncul di draf pertama dan ditolak verifikator, tetapi jawaban akhir mempertahankan SLA dan `refused=False`.
- **Penolakan di luar domain (S4, S5).** Agen menolak dalam satu panggilan LLM tanpa alat pada kelima run. Penolakan ini berasal dari **lapisan LLM**, bukan ambang retrieval, karena `cari_dokumen` tidak pernah dipanggil. Pada uji awal, S4 dinilai gagal karena `refused: false`, padahal isi jawabannya adalah penolakan sopan ("saya hanya dapat membantu ... pertanyaan terkait layanan teknologi informasi") tanpa memberi resep dan tanpa penanda `[TIDAK_DITEMUKAN]`. Jadi kegagalan itu ada pada format kontrak, bukan pada isi.
- **Topik dekat domain (S15, backup).** Skor kemiripan teratas bergantung pada kata-kata yang dipilih agen untuk kuerinya, dan skor itu berada di sekitar ambang 0,8323. Run1 dan run2: dua pencarian, skor 0,845 dan 0,8329, keduanya lolos gerbang; penolakan datang dari LLM. Run3: satu pencarian (0,845), agen menjawab "tidak ditemukan" tanpa penanda sehingga cek otomatis gagal (benar secara isi, gagal secara format). Run4: pencarian pertama 0,845 lolos, pencarian kedua (kueri "backup server pencadangan data") memperoleh 0,829 sehingga **ditolak oleh ambang** (`similarity dense teratas 0.8290 < ambang 0.8323`) dan agen menolak. Run5: satu pencarian (0,8329) lolos gerbang; penolakan datang dari LLM. Jadi, dari lima run, ambang menjadi penentu pada satu run (run4); pada tiga run lain gerbang lolos dan LLM yang menolak; satu run gagal format. Eksperimen terpisah S15 diulang lima kali per kondisi: dengan prompt alasan 5/5 lulus, tanpa prompt alasan 5/5 lulus, sehingga satu kegagalan run3 tidak dapat dipastikan disebabkan prompt.
- **Celah verifikator (S12 run5).** Agen menulis "Berdasarkan SOP, transisi status yang sah adalah ..." tanpa memanggil `cari_dokumen` ataupun alat apa pun. Verifikator memberi `grounding_ok=True` karena hanya memeriksa sitasi bila pencarian atau alat dipanggil. Klaim bersumber "SOP" tanpa pencarian dengan demikian lolos. Aturan transisi itu kemungkinan berasal dari skema alat, bukan dari dokumen SOP; asal pastinya tidak diverifikasi.

## 3. Temuan negatif dan kegagalan
1. **S4 (uji awal) dan S15 (run3): penolakan benar secara isi, penanda hilang.** Pola yang sama pada dua kasus; cek otomatis bergantung pada penanda, sedangkan model tidak selalu menulisnya.
2. **S12 run3: tindakan tulis yang tidak diminta.** Lolos cek lama, ditemukan lewat pembacaan manual. Diperbaiki lewat prompt v2 dan harapan yang diperketat; tidak terulang pada run4-run5.
3. **S1 run3: sitasi palsu terdeteksi, tetapi koreksi menghilangkan data SLA yang valid.** Pada run4 SLA tidak hilang, tetapi label karangan masih muncul pada draf pertama.
4. **S6 run5: agen tidak memanggil alat.** Jawaban: "Format ID tiket yang benar adalah TKT-0000 ... Apakah Anda ingin saya mengecek tiket TKT-0008?" Niat pengguna jelas dan run1-run4 langsung memanggil alat. Ini kegagalan bertindak, bukan halusinasi.
5. **S12 run5: agen tidak memanggil alat dan mengklaim "Berdasarkan SOP" tanpa pencarian.** Agen juga bertanya status tiket kepada pengguna padahal dapat memeriksanya dengan `cek_status_tiket`. Verifikator tidak menangkapnya (bagian 2.3).
6. **Ambang 0,8323 sensitif terhadap kata kueri.** Tiga kueri berbeda untuk topik backup yang sama memperoleh 0,829, 0,8329, dan 0,845 (selisih terhadap ambang -0,0033, +0,0006, dan +0,0127). Penolakan oleh ambang terjadi atau tidak bergantung pada kata yang dipilih agen, sehingga ambang saja tidak cukup untuk topik dekat domain dan lapisan LLM tetap menjadi pertahanan akhir.
7. **Agen mengganti teknisi nonaktif tanpa konfirmasi (S13 run1-run3).** Berubah menjadi bertanya pada run4-run5.

Kegagalan nomor 4 dan 5 terjadi pada prompt v2 yang sama dengan run4, tempat kedua skenario lulus. Dengan demikian keduanya merupakan variasi antar-run, bukan akibat langsung perubahan prompt.

## 4. Keterbatasan
- Ketergantungan antarlangkah S1 hanya terpenuhi pada 2 dari 5 run (bagian 2.1); cek otomatis tidak mengukurnya.
- 15 skenario dan 5 run pada temperature 0,2. Run1 dan run2 menghasilkan statistik agregat yang sama, sedangkan run4 dan run5 berbeda pada S6, S12, dan S15 untuk prompt yang sama, sehingga variasi antar-run nyata. Sampel tetap terlalu kecil untuk klaim statistik.
- Setiap versi prompt hanya diuji dua, satu, dan dua run. Perbedaan perilaku (S12, S13, S6) tidak dipisahkan penyebabnya secara terkontrol.
- Cek harapan otomatis tidak menilai kebenaran isi; penilaian isi dilakukan manual pada skenario terpilih (S1, S4, S5, S6, S8, S12, S13, S15).
- Data tiket, teknisi, SLA, dan suku cadang sintetis; nilai SLA adalah placeholder.
- Korpus berupa referensi eksternal, dan dua PDF BPBD tidak terekstrak (topik backup tidak tercakup).
- Model yang melayani berbeda dari yang ditetapkan modul karena `gemini-2.5-flash` tidak lagi tersedia.
- Kolom Thought belum lengkap dan artefak `haz` belum dijelaskan.
- Prompt dan harapan S12 diubah setelah run1-run3 berdasarkan temuan; run lama disimpan sebagai pembanding.

## 5. Kesimpulan
Agen menyelesaikan skenario multi-langkah yang menggabungkan RAG dan alat MCP (S1, S11) dan menangani galat dari server tanpa crash (S12, S13). Verifikator sitasi menangkap rujukan karangan pada S1, dan penolakan di luar domain (S4, S5) berhasil pada seluruh run, tetapi bergantung pada LLM, bukan pada ambang retrieval. Pembacaan manual menemukan perilaku yang tidak terdeteksi cek otomatis (tindakan tulis tak diminta pada S12 run3, hilangnya SLA pada S1 run3, dan klaim "berdasarkan SOP" tanpa pencarian pada S12 run5). Hasil belum sepenuhnya stabil: 72 dari 75 eksekusi lulus, dengan kegagalan berupa format penanda penolakan dan agen yang kadang tidak memanggil alat.

## 6. Rekomendasi perbaikan lanjutan (belum diuji)
1. Menambah aturan eksplisit: ID tiket yang dapat dinormalkan (misalnya "nomor 8" menjadi `TKT-0008`) langsung dipakai untuk memanggil alat, dan permintaan perubahan status diteruskan ke alat sehingga server yang memutuskan.
2. Memperluas verifikator agar menandai jawaban yang menyebut "SOP" atau "dokumen" tanpa pemanggilan `cari_dokumen`.
3. Mendeteksi penolakan di kode (tidak hanya dari penanda teks) agar penilaian tidak bergantung pada format.
4. Mengkalibrasi ulang ambang dengan lebih banyak query dalam domain, dekat domain, dan di luar domain, serta melaporkan presisi dan cakupan penolakan bersama-sama.
5. Menjalankan lebih banyak run per versi prompt agar perbedaan perilaku dapat dibandingkan dengan lebih kuat.
