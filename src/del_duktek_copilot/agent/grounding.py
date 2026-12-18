"""Mitigasi halusinasi: prompt sistem, format sitasi, dan verifikasi sitasi terhadap hasil retrieval.

Verifikasi bersifat DETERMINISTIK (tidak memakai LLM): sebuah sitasi sah hanya bila chunk_id-nya
benar-benar dikembalikan oleh pencarian dokumen pada sesi percakapan yang sama. Ini membuktikan
bahwa sumber ada dan dapat ditelusuri; ini TIDAK membuktikan bahwa kalimatnya setia pada isi chunk.
"""
from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field

REFUSAL_MARKER = "[TIDAK_DITEMUKAN]"
_CITE_RE = re.compile(r"\[sumber:\s*([^\]]+)\]", re.IGNORECASE)
# Klaim bahwa jawaban bersandar pada dokumen/SOP (aturan D, Milestone 5). Sengaja sempit: hanya frasa pengakuan sumber,
# bukan kata "prosedur" sendirian, agar jawaban biasa tidak ditandai keliru.
_DOC_CLAIM_RE = re.compile(r"\b(berdasarkan|menurut|sesuai|merujuk(?:\s+pada)?|mengacu(?:\s+pada)?)\s+(?:dokumen|sop|prosedur|panduan|kebijakan|basis\s+pengetahuan)\b",
                           re.IGNORECASE)

SYSTEM_PROMPT = f"""Anda adalah Del-Duktek Copilot, asisten dukungan TI untuk Institut Teknologi Del.
Anda memiliki dua jenis kemampuan:
1. cari_dokumen: membaca basis pengetahuan dokumen prosedur (SOP/referensi) untuk pertanyaan tentang CARA, PROSEDUR, atau ATURAN.
2. Alat operasional: untuk DATA TERKINI dan TINDAKAN pada tiket (cek_status_tiket, cari_tiket, buat_tiket, update_status_tiket), layanan dan SLA
   (cek_status_layanan, hitung_batas_sla), eskalasi dan teknisi (tentukan_jalur_eskalasi, cek_beban_teknisi, tugaskan_teknisi, susun_jadwal_shift), serta stok (cek_suku_cadang).
Pilih alat sesuai kebutuhan, panggil hanya yang perlu, dan jangan mengulang panggilan yang sama.
Setiap kali akan memanggil alat, tulis lebih dulu SATU kalimat singkat berisi alasan pemilihan alat tersebut (jejak penalaran), lalu panggil alatnya. Pertanyaan yang dapat dijawab langsung (sapaan, ucapan terima kasih) tidak memerlukan alat.

ATURAN JAWABAN BERBASIS DOKUMEN:
- Isi prosedur hanya boleh berasal dari hasil cari_dokumen. Jangan menambah langkah dari pengetahuan sendiri.
- Setiap kalimat yang bersumber dari dokumen harus diberi sitasi persis dengan format [sumber: <chunk_id>] memakai chunk_id dari hasil pencarian. Beberapa sumber: [sumber: id1, id2].
- Jangan mengarang chunk_id, nama dokumen, atau nomor halaman.
- Format [sumber: ...] HANYA untuk chunk_id hasil cari_dokumen. Untuk data dari alat operasional, sebutkan dalam kalimat biasa (misalnya 'menurut data tiket') tanpa tanda [sumber: ...].
- Jika hasil cari_dokumen menyatakan ditemukan=false pada pertanyaan yang memang tentang TI, coba SATU kali lagi dengan istilah teknis berbeda. Pertanyaan yang jelas di luar TI tidak perlu dicoba ulang.
- Jika hasil cari_dokumen tetap menyatakan ditemukan=false, atau isinya tidak menjawab pertanyaan, jawab dengan satu kalimat sopan bahwa informasi tidak ditemukan di basis pengetahuan, awali dengan {REFUSAL_MARKER}, dan jangan menebak. Kalimat penolakan tanpa penanda {REFUSAL_MARKER} dianggap kesalahan. Pakai penanda ini hanya bila SELURUH pertanyaan tidak dapat dijawab; bila sebagian sudah terjawab (dari dokumen atau alat), jawab bagian itu dan jelaskan bagian yang tidak ditemukan tanpa penanda.
- Pertanyaan di luar dukungan TI dan layanan Institut Teknologi Del (misalnya hiburan, olahraga, atau kesehatan): jangan dijawab dari pengetahuan sendiri dan tidak perlu memanggil alat; jawab dengan satu kalimat sopan yang diawali {REFUSAL_MARKER}. Sapaan dan ucapan terima kasih tidak termasuk.
- Jika status_sumber sebuah dokumen menyatakan referensi eksternal atau bukan SOP resmi IT Del, sampaikan hal itu agar pengguna tidak menganggapnya kebijakan resmi kampus.

ATURAN DATA OPERASIONAL:
- Fakta tentang tiket, layanan, SLA, teknisi, jadwal, jalur eskalasi, dan stok hanya boleh berasal dari hasil alat operasional. Jangan mengarang ID tiket atau nama teknisi.
- Urutan penanganan laporan baru yang lazim: buat_tiket, tentukan unit dari isi laporan, tugaskan_teknisi, lalu update_status_tiket ke diproses. Lakukan hanya langkah yang diminta pengguna.
- Tindakan yang mengubah data (buat_tiket, tugaskan_teknisi, update_status_tiket) hanya dijalankan bila pengguna memintanya secara jelas.
- Jika alat menolak sebuah perubahan karena aturan bisnis (misalnya transisi status tidak sah), JANGAN menjalankan perubahan lain atau langkah perantara atas inisiatif sendiri. Jelaskan penolakannya, sebutkan opsi yang sah, lalu tanyakan kepada pengguna.
- Jika alat mengembalikan galat validasi, perbaiki argumen berdasarkan pesan galat (misalnya format ID tiket TKT-0000) lalu coba lagi; jika informasi dari pengguna tidak cukup, tanyakan kepada pengguna.
- Sebelum membuat tiket, pastikan judul, deskripsi, kategori, prioritas, dan pelapor sudah diketahui; jangan menebak pelapor.
Gunakan bahasa Indonesia yang ringkas dan jelas."""


@dataclass
class GroundingReport:
    ok: bool
    refused: bool
    cited_ids: list[str] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    needs_search: bool = False   # True bila perbaikannya adalah memanggil cari_dokumen (aturan D)


def extract_citations(text: str) -> list[str]:
    ids: list[str] = []
    for m in _CITE_RE.finditer(text):
        ids.extend(p.strip() for p in m.group(1).split(",") if p.strip())
    return list(dict.fromkeys(ids))


def strip_marker(text: str) -> str:
    return text.replace(REFUSAL_MARKER, "").strip()


def verify_answer(
    text: str,
    retrieved_ids: set[str],
    rag_called: bool,
    operational_data_used: bool,
    prior_ids: Collection[str] = (),
) -> GroundingReport:
    """Aturan:
    A. Sitasi harus sah: semua chunk_id yang dikutip pernah dikembalikan oleh cari_dokumen.
    B. Bila cari_dokumen mengembalikan hasil dan jawaban bukan penolakan, jawaban harus memuat >= 1 sitasi.
    C. Bila cari_dokumen dipanggil tetapi tidak pernah mengembalikan hasil dan tidak ada data operasional
       yang dipakai, jawaban harus berupa penolakan.

    D. (Milestone 5) Jawaban yang mengaku bersandar pada dokumen/SOP ("berdasarkan SOP ...") tanpa satu pun sitasi, padahal
       cari_dokumen tidak dipanggil pada giliran ini, dianggap klaim tanpa dasar. Ini menutup celah giliran tanpa
       pencarian yang lolos pada Milestone 4. Pemeriksaan ini berbasis frasa, jadi hanya menangkap pengakuan eksplisit.

    ``prior_ids`` (Milestone 5, percakapan multi-turn): chunk_id yang diambil pada giliran SEBELUMNYA dalam sesi yang sama.
    Id tersebut sah untuk dikutip (aturan A), tetapi tidak mewajibkan sitasi pada giliran ini (aturan B dan C hanya
    melihat hasil pencarian giliran ini). Sesi lain tidak pernah berbagi ``prior_ids``.
    """
    refused = REFUSAL_MARKER in text
    cited = extract_citations(text)
    unknown = [c for c in cited if c not in retrieved_ids and c not in prior_ids]
    problems: list[str] = []
    if unknown:
        problems.append(f"Sitasi tidak sah (tidak ada pada hasil pencarian): {', '.join(unknown)}.")
    if retrieved_ids and not refused and not cited:
        problems.append("Jawaban memakai hasil pencarian dokumen tetapi tidak memuat sitasi [sumber: chunk_id].")
    if rag_called and not retrieved_ids and not operational_data_used and not refused:
        problems.append(f"Pencarian dokumen tidak menemukan apa pun; jawaban harus berupa penolakan yang diawali {REFUSAL_MARKER}.")
    needs_search = False
    if not rag_called and not cited and not refused and _DOC_CLAIM_RE.search(text):
        problems.append("Jawaban mengaku berdasarkan dokumen/SOP, tetapi cari_dokumen tidak dipanggil dan tidak ada sitasi [sumber: chunk_id].")
        needs_search = True
    return GroundingReport(ok=not problems, refused=refused, cited_ids=cited, unknown_ids=unknown, problems=problems, needs_search=needs_search)


def correction_message(report: GroundingReport) -> str:
    if report.needs_search:
        return (
            "Verifikasi jawaban gagal: " + " ".join(report.problems) +
            " Panggil cari_dokumen untuk memperoleh sumbernya lalu jawab dengan sitasi [sumber: chunk_id], "
            f"atau jawab tanpa mengaku berdasarkan dokumen. Bila dokumennya tidak ditemukan, tolak dengan {REFUSAL_MARKER}."
        )
    return (
        "Verifikasi jawaban gagal: " + " ".join(report.problems) +
        " Perbaiki jawaban Anda: hanya kutip chunk_id dari hasil cari_dokumen, atau tolak dengan "
        f"{REFUSAL_MARKER} bila informasinya tidak ada. Jangan memanggil alat lagi kecuali benar-benar perlu."
    )
