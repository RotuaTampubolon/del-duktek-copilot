"""Server alat MCP (FastMCP) untuk Del-Duktek Copilot.

Menjalankan:  uv run python -m del_duktek_copilot.agent.mcp_server   (transport stdio, dipakai agent_core)
Prinsip keamanan:
- Semua argumen divalidasi skema JSON (tipe, pola, enum, rentang, panjang) sebelum fungsi berjalan.
- SQL selalu berparameter; tidak ada tool yang menerima SQL mentah.
- Tool baca ditandai readOnlyHint; tool tulis (buat_tiket, update_status_tiket, tugaskan_teknisi) idempoten dan bertransaksi.
- Galat tak terduga disamarkan (mask_error_details) agar detail internal tidak bocor ke model.
"""
import functools
import sqlite3
from datetime import datetime, timedelta
from typing import Annotated, Literal, Optional

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field, StringConstraints

from . import db
from . import integrations

mcp = FastMCP(
    "del-duktek-tools",
    instructions=("Alat operasional dukungan TI Del-Duktek: tiket (cek, cari, buat, ubah status), layanan, SLA, "
                  "jalur eskalasi (M1), penugasan dan jadwal teknisi (M2), serta stok suku cadang."),
    mask_error_details=True,
)

TicketId = Annotated[str, Field(pattern=r"^TKT-\d{4}$", description="ID tiket, format TKT-0000 (empat digit).")]
Kategori = Literal["jaringan", "perangkat", "email", "backup", "helpdesk"]
Prioritas = Literal["rendah", "sedang", "tinggi", "kritis"]
StatusTiket = Literal["baru", "diproses", "menunggu_pengguna", "selesai"]
Layanan = Literal["jaringan_kampus", "email", "intranet", "helpdesk"]
Unit = Literal["jaringan", "hardware_lab", "perangkat_mahasiswa"]
NamaTeknisi = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z ]{1,29}$", description="Nama teknisi persis seperti di basis data.")]
Teks = lambda lo, hi: Annotated[str, StringConstraints(strip_whitespace=True, min_length=lo, max_length=hi)]  # noqa: E731

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}


def _guard(fn):
    """Ubah galat database menjadi pesan aman; ToolError domain diteruskan apa adanya."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except sqlite3.Error as exc:  # detail internal tidak dibocorkan ke model
            raise ToolError("Basis data tiket tidak dapat diakses saat ini. Coba lagi nanti.") from exc
    return wrapper


@mcp.tool(annotations=READ_ONLY)
@_guard
def cek_status_tiket(ticket_id: TicketId) -> dict:
    """Ambil status terkini satu tiket dukungan TI berdasarkan ID (format TKT-0000)."""
    db.ensure_db()
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    if row is None:
        return {"ditemukan": False, "pesan": f"Tiket {ticket_id} tidak ada di basis data."}
    return {"ditemukan": True, **dict(row)}


@mcp.tool(annotations=READ_ONLY)
@_guard
def cari_tiket(
    status: Optional[StatusTiket] = None,
    kategori: Optional[Kategori] = None,
    pelapor: Optional[Teks(3, 60)] = None,
    limit: Annotated[int, Field(ge=1, le=20, description="Maksimum baris (1-20).")] = 5,
) -> dict:
    """Cari tiket berdasarkan status, kategori, dan/atau pelapor (semua filter opsional), terbaru lebih dulu."""
    db.ensure_db()
    clauses, params = [], []
    for col, val in (("status", status), ("kategori", kategori), ("pelapor", pelapor)):
        if val is not None:
            clauses.append(f"lower({col}) = lower(?)")  # nama kolom konstan, nilai berparameter
            params.append(val)
    sql = "SELECT id, judul, kategori, prioritas, status, pelapor, dibuat FROM tickets"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY dibuat DESC, id DESC LIMIT ?"
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, (*params, limit)).fetchall()]
    return {"jumlah": len(rows), "tiket": rows}


@mcp.tool(annotations=READ_ONLY)
@_guard
def cek_status_layanan(layanan: Layanan) -> dict:
    """Cek apakah sebuah layanan TI (jaringan_kampus, email, intranet, helpdesk) sedang normal, terganggu, atau pemeliharaan."""
    db.ensure_db()
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM services WHERE nama = ?", (layanan,)).fetchone()
    return {"ditemukan": row is not None, **(dict(row) if row else {"pesan": "Layanan tidak terdaftar."})}


@mcp.tool(annotations=READ_ONLY)
@_guard
def hitung_batas_sla(
    prioritas: Prioritas,
    kategori: Kategori,
    waktu_lapor: Annotated[Optional[datetime], Field(description="Waktu laporan (ISO 8601). Tanpa zona waktu dianggap WIB. Kosong = sekarang.")] = None,
) -> dict:
    """Hitung batas waktu respons dan penyelesaian berdasarkan kebijakan SLA (jam kalender, bukan jam kerja)."""
    db.ensure_db()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT jam_respons, jam_selesai FROM sla_policy WHERE prioritas = ? AND kategori = ?", (prioritas, kategori)
        ).fetchone()
    if row is None:
        raise ToolError(f"Tidak ada kebijakan SLA untuk prioritas={prioritas}, kategori={kategori}.")
    start = waktu_lapor or db.now_wib()
    if start.tzinfo is None:
        start = start.replace(tzinfo=db.WIB)
    if start.year < 2020:
        raise ToolError("waktu_lapor tidak masuk akal. Pakai format ISO 8601, contoh 2026-12-12T08:00:00+07:00.")    
    return {
        "prioritas": prioritas,
        "kategori": kategori,
        "waktu_lapor": start.isoformat(),
        "respons_sebelum": (start + timedelta(hours=row["jam_respons"])).isoformat(),
        "selesai_sebelum": (start + timedelta(hours=row["jam_selesai"])).isoformat(),
        "jam_respons": row["jam_respons"],
        "jam_selesai": row["jam_selesai"],
        "catatan": "Nilai SLA pada basis data pengembangan ini adalah placeholder, bukan SLA resmi IT Del.",
    }


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
@_guard
def buat_tiket(
    judul: Teks(5, 120),
    deskripsi: Teks(10, 1000),
    kategori: Kategori,
    prioritas: Prioritas,
    pelapor: Teks(3, 60),
) -> dict:
    """Buat tiket baru. Bila tiket aktif dengan pelapor dan judul yang sama sudah ada, tiket lama dikembalikan (tidak dibuat ganda)."""
    db.ensure_db()
    judul = " ".join(judul.split())
    now = db.now_wib().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")  # kunci tulis agar penomoran ID tidak balapan
        dup = conn.execute(
            "SELECT id FROM tickets WHERE lower(pelapor) = lower(?) AND lower(judul) = lower(?) AND status != 'selesai'", (pelapor, judul)        ).fetchone()
        if dup:
            return {"dibuat": False, "duplikat": True, "id": dup["id"], "pesan": "Tiket aktif yang sama sudah ada."}
        last = conn.execute("SELECT COALESCE(MAX(CAST(substr(id, 5) AS INTEGER)), 0) FROM tickets").fetchone()[0]
        new_id = f"TKT-{last + 1:04d}"
        conn.execute(
            "INSERT INTO tickets (id, judul, deskripsi, kategori, prioritas, status, pelapor, dibuat, diperbarui)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (new_id, judul, deskripsi, kategori, prioritas, "baru", pelapor, now, now),
        )
    return {"dibuat": True, "duplikat": False, "id": new_id, "status": "baru", "dibuat_pada": now}


# --- transisi status yang sah (mesin status tiket) -------------------------------------------------
_TRANSISI = {
    "baru": {"diproses"},
    "diproses": {"menunggu_pengguna", "selesai"},
    "menunggu_pengguna": {"diproses", "selesai"},
    "selesai": set(),
}


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
@_guard
def update_status_tiket(ticket_id: TicketId, status_baru: StatusTiket) -> dict:
    """Ubah status tiket. Transisi sah: baru->diproses; diproses->menunggu_pengguna|selesai; menunggu_pengguna->diproses|selesai. Tiket selesai tidak dapat dibuka lagi."""
    db.ensure_db()
    now = db.now_wib().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if row is None:
            raise ToolError(f"Tiket {ticket_id} tidak ada di basis data.")
        lama = row["status"]
        if lama == status_baru:
            return {"diubah": False, "id": ticket_id, "status": lama, "pesan": "Status sudah sama; tidak ada perubahan."}
        if status_baru not in _TRANSISI[lama]:
            sah = sorted(_TRANSISI[lama]) or ["(tidak ada: tiket sudah selesai)"]
            raise ToolError(f"Transisi {lama} -> {status_baru} tidak diizinkan. Transisi sah dari {lama}: {', '.join(sah)}.")
        conn.execute("UPDATE tickets SET status = ?, diperbarui = ? WHERE id = ?", (status_baru, now, ticket_id))
    return {"diubah": True, "id": ticket_id, "status_lama": lama, "status": status_baru, "diperbarui": now}


@mcp.tool(annotations=READ_ONLY)
@_guard
def tentukan_jalur_eskalasi(unit: Unit) -> dict:
    """Hitung jalur eskalasi biaya minimum (menit) dari loket penerimaan hingga penyelesaian pada unit teknisi yang dipilih (Uniform Cost Search, Milestone 1)."""
    try:
        return integrations.jalur_eskalasi(unit)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
@_guard
def cek_beban_teknisi(unit: Optional[Unit] = None) -> dict:
    """Daftar teknisi aktif beserta jumlah tiket aktif (status bukan selesai) yang sedang ditangani; opsional difilter per unit."""
    db.ensure_db()
    sql = ("SELECT t.nama, t.unit, COUNT(k.id) AS tiket_aktif FROM technicians t "
           "LEFT JOIN tickets k ON k.teknisi = t.nama AND k.status != 'selesai' WHERE t.aktif = 1")
    params: list = []
    if unit is not None:
        sql += " AND t.unit = ?"
        params.append(unit)
    sql += " GROUP BY t.nama, t.unit ORDER BY tiket_aktif ASC, t.nama ASC"
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    return {"jumlah": len(rows), "teknisi": rows}


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
@_guard
def tugaskan_teknisi(ticket_id: TicketId, unit: Unit) -> dict:
    """Tugaskan tiket aktif ke teknisi aktif dengan beban terendah pada unit yang dipilih (seri: urut nama). Bila tiket sudah punya teknisi, penugasan lama dikembalikan tanpa perubahan."""
    db.ensure_db()
    now = db.now_wib().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        tiket = conn.execute("SELECT status, unit, teknisi FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if tiket is None:
            raise ToolError(f"Tiket {ticket_id} tidak ada di basis data.")
        if tiket["status"] == "selesai":
            raise ToolError(f"Tiket {ticket_id} sudah selesai dan tidak dapat ditugaskan.")
        if tiket["teknisi"]:
            return {"ditugaskan": False, "id": ticket_id, "teknisi": tiket["teknisi"], "unit": tiket["unit"],
                    "pesan": "Tiket sudah memiliki teknisi; tidak diubah."}
        kandidat = conn.execute(
            "SELECT t.nama, COUNT(k.id) AS beban FROM technicians t "
            "LEFT JOIN tickets k ON k.teknisi = t.nama AND k.status != 'selesai' "
            "WHERE t.aktif = 1 AND t.unit = ? GROUP BY t.nama ORDER BY beban ASC, t.nama ASC LIMIT 1", (unit,)
        ).fetchone()
        if kandidat is None:
            raise ToolError(f"Tidak ada teknisi aktif pada unit {unit}.")
        conn.execute("UPDATE tickets SET teknisi = ?, unit = ?, diperbarui = ? WHERE id = ?", (kandidat["nama"], unit, now, ticket_id))
    return {"ditugaskan": True, "id": ticket_id, "teknisi": kandidat["nama"], "unit": unit,
            "beban_sebelum_penugasan": kandidat["beban"]}


@mcp.tool(annotations=READ_ONLY)
@_guard
def cek_suku_cadang(kata_kunci: Teks(2, 40), unit: Optional[Unit] = None) -> dict:
    """Cari stok suku cadang berdasarkan kata kunci pada nama atau kode (tanpa membedakan huruf besar/kecil); opsional per unit."""
    db.ensure_db()
    sql = "SELECT kode, nama, unit, stok FROM spare_parts WHERE (instr(lower(nama), lower(?)) > 0 OR instr(lower(kode), lower(?)) > 0)"
    params: list = [kata_kunci, kata_kunci]
    if unit is not None:
        sql += " AND unit = ?"
        params.append(unit)
    sql += " ORDER BY kode"
    with db.connect() as conn:
        rows = [dict(r) | {"tersedia": r["stok"] > 0} for r in conn.execute(sql, params).fetchall()]
    return {"jumlah": len(rows), "suku_cadang": rows}


@mcp.tool(annotations=READ_ONLY)
@_guard
def susun_jadwal_shift(
    teknisi: Annotated[list[NamaTeknisi], Field(min_length=1, max_length=8, description="Nama teknisi aktif yang dijadwalkan (maks 8).")],
    tidak_malam: Annotated[list[NamaTeknisi], Field(max_length=8, description="Teknisi yang tidak boleh shift Malam.")] = [],
    beda_shift: Annotated[list[Annotated[list[NamaTeknisi], Field(min_length=2, max_length=2)]], Field(max_length=10, description="Pasangan teknisi yang tidak boleh sama shift.")] = [],
) -> dict:
    """Susun jadwal Pagi/Siang/Malam satu shift per teknisi dengan CSP (AC-3 + backtracking MRV, Milestone 2). Hanya teknisi aktif di basis data yang dapat dijadwalkan; ketiga shift harus terisi (minimal 3 teknisi)."""
    db.ensure_db()
    with db.connect() as conn:
        aktif = {r["nama"] for r in conn.execute("SELECT nama FROM technicians WHERE aktif = 1")}
        semua = {r["nama"] for r in conn.execute("SELECT nama FROM technicians")}
    tak_dikenal = sorted(set(teknisi) - semua)
    nonaktif = sorted((set(teknisi) & semua) - aktif)
    if tak_dikenal or nonaktif:
        raise ToolError(f"Teknisi tidak dapat dijadwalkan. Tidak dikenal: {tak_dikenal or '-'}; tidak aktif: {nonaktif or '-'}. Teknisi aktif: {sorted(aktif)}.")
    try:
        return integrations.susun_jadwal(teknisi, tidak_malam=tidak_malam, beda_shift=[tuple(p) for p in beda_shift])
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    db.ensure_db()
    mcp.run()  # stdio
