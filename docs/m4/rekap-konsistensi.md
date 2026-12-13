# Rekap konsistensi antar-run

Sel: L = lulus, G = gagal menurut cek otomatis run itu; angka dalam kurung = jumlah langkah alat (termasuk hasil cache).
Kolom S12*: pelanggaran aturan yang diperketat (update_status_tiket muncul lebih dari 1 kali), dihitung ulang untuk semua run.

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

| Run | Lulus | Rata-rata panggilan LLM | Rata-rata detik | Skenario refused |
|---|---|---|---|---|
| run1 | 15/15 | 1.87 | 1.7 | S4, S5, S15 |
| run2 | 15/15 | 1.87 | 1.7 | S4, S5, S15 |
| run3 | 14/15 | 2.27 | 2.0 | S1, S4, S5 |
| run4 | 15/15 | 2.13 | 2.1 | S4, S5, S15 |
| run5 | 13/15 | 1.87 | 2.3 | S4, S5, S15 |

Model yang dilaporkan API: gemini-3.5-flash-lite
