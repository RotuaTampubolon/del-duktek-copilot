"""Basis data operasional Del-Duktek Copilot (SQLite) untuk server alat MCP.

Catatan penting (jujur soal data):
- SQLite adalah database sungguhan (transaksi, constraint, file persisten), tetapi ISI seed
  di bawah adalah DATA SINTETIS untuk pengembangan dan pengujian. Isi ini bukan data tiket
  resmi IT Del. Nilai kebijakan SLA juga bersifat placeholder, bukan SLA resmi IT Del.
- Arahkan DUKTEK_DB ke database lain bila kelompok memiliki data nyata. Default: data/runtime/duktek.db (diabaikan git).
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

WIB = timezone(timedelta(hours=7))
KATEGORI = ("jaringan", "perangkat", "email", "backup", "helpdesk")
PRIORITAS = ("rendah", "sedang", "tinggi", "kritis")
STATUS_TIKET = ("baru", "diproses", "menunggu_pengguna", "selesai")
LAYANAN = ("jaringan_kampus", "email", "intranet", "helpdesk")
UNIT = ("jaringan", "hardware_lab", "perangkat_mahasiswa")  # selaras graf eskalasi M1 dan PEAS Tugas 1
STATUS_LAYANAN = ("normal", "terganggu", "pemeliharaan")

_q = lambda values: ",".join(f"'{v}'" for v in values)  # noqa: E731  (konstanta internal, bukan input user)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS technicians (
    nama TEXT PRIMARY KEY,
    unit TEXT NOT NULL CHECK (unit IN ({_q(UNIT)})),
    aktif INTEGER NOT NULL DEFAULT 1 CHECK (aktif IN (0, 1))
);
CREATE TABLE IF NOT EXISTS spare_parts (
    kode TEXT PRIMARY KEY,
    nama TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ({_q(UNIT)})),
    stok INTEGER NOT NULL CHECK (stok >= 0)
);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY CHECK (id GLOB 'TKT-[0-9][0-9][0-9][0-9]'),
    judul TEXT NOT NULL,
    deskripsi TEXT NOT NULL,
    kategori TEXT NOT NULL CHECK (kategori IN ({_q(KATEGORI)})),
    prioritas TEXT NOT NULL CHECK (prioritas IN ({_q(PRIORITAS)})),
    status TEXT NOT NULL CHECK (status IN ({_q(STATUS_TIKET)})),
    pelapor TEXT NOT NULL,
    dibuat TEXT NOT NULL,
    diperbarui TEXT NOT NULL,
    unit TEXT CHECK (unit IS NULL OR unit IN ({_q(UNIT)})),
    teknisi TEXT REFERENCES technicians(nama)
);
CREATE TABLE IF NOT EXISTS services (
    nama TEXT PRIMARY KEY CHECK (nama IN ({_q(LAYANAN)})),
    status TEXT NOT NULL CHECK (status IN ({_q(STATUS_LAYANAN)})),
    keterangan TEXT NOT NULL,
    diperbarui TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sla_policy (
    prioritas TEXT NOT NULL CHECK (prioritas IN ({_q(PRIORITAS)})),
    kategori TEXT NOT NULL CHECK (kategori IN ({_q(KATEGORI)})),
    jam_respons INTEGER NOT NULL CHECK (jam_respons > 0),
    jam_selesai INTEGER NOT NULL CHECK (jam_selesai >= jam_respons),
    PRIMARY KEY (prioritas, kategori)
);
"""

# Placeholder SLA (jam). BUKAN kebijakan resmi IT Del.
_SLA_PLACEHOLDER = {"kritis": (1, 4), "tinggi": (2, 8), "sedang": (4, 24), "rendah": (8, 72)}

_SEED_TICKETS = [
    # (id, judul, deskripsi, kategori, prioritas, status, pelapor, dibuat, unit, teknisi)
    ("TKT-0001", "Internet asrama putus-putus", "Koneksi Wi-Fi asrama putus tiap beberapa menit sejak pagi.", "jaringan", "tinggi", "diproses", "pelapor-01", "2026-11-02T08:15:00+07:00", "jaringan", "Fajar"),
    ("TKT-0002", "Komputer lab tidak menyala", "PC lab 3 nomor 12 tidak menyala setelah mati listrik.", "perangkat", "sedang", "baru", "pelapor-02", "2026-11-03T09:40:00+07:00", None, None),
    ("TKT-0003", "Intranet sangat lambat", "Akses portal intranet lambat sekali pada jam kerja.", "jaringan", "sedang", "diproses", "pelapor-03", "2026-11-04T10:05:00+07:00", "jaringan", "Fajar"),
    ("TKT-0004", "Permintaan pembuatan email dosen baru", "Mohon dibuatkan akun email untuk dosen baru.", "email", "rendah", "selesai", "pelapor-04", "2026-11-04T13:20:00+07:00", None, None),
    ("TKT-0005", "Backup data server prodi gagal", "Job backup mingguan server prodi berhenti dengan galat kapasitas.", "backup", "tinggi", "menunggu_pengguna", "pelapor-05", "2026-11-05T07:50:00+07:00", None, None),
    ("TKT-0006", "Printer ruang dosen tidak terdeteksi", "Printer tidak muncul di daftar perangkat.", "perangkat", "rendah", "selesai", "pelapor-01", "2026-11-05T14:10:00+07:00", "hardware_lab", "Citra"),
    ("TKT-0007", "Laporan helpdesk tidak tercatat", "Formulir helpdesk terkirim tetapi tidak muncul di daftar laporan.", "helpdesk", "sedang", "baru", "pelapor-06", "2026-11-06T11:30:00+07:00", None, None),
    ("TKT-0008", "Jaringan gedung 9 mati total", "Seluruh titik jaringan di gedung 9 tidak ada sinyal.", "jaringan", "kritis", "diproses", "pelapor-07", "2026-11-06T15:45:00+07:00", "jaringan", "Gita"),
]
# Teknisi memakai nama yang sama dengan variabel CSP Milestone 2 (Andi, Budi, Citra, Dewi). DATA SINTETIS.
_SEED_TECHNICIANS = [
    ("Andi", "hardware_lab", 1), ("Budi", "hardware_lab", 1),
    ("Citra", "hardware_lab", 1), ("Dewi", "hardware_lab", 0),
    ("Eka", "perangkat_mahasiswa", 1), ("Hana", "perangkat_mahasiswa", 1),
    ("Fajar", "jaringan", 1), ("Gita", "jaringan", 1),
]
# Stok suku cadang sintetis (bukan inventaris resmi).
_SEED_PARTS = [
    ("PSU-ATX-500", "Power supply ATX 500W", "hardware_lab", 3),
    ("RAM-DDR4-8", "RAM DDR4 8GB", "hardware_lab", 0),
    ("SSD-SATA-256", "SSD SATA 256GB", "hardware_lab", 5),
    ("SFP-1G-LX", "Modul SFP 1G LX", "jaringan", 2),
    ("KBL-UTP-CAT6", "Kabel UTP Cat6 (roll)", "jaringan", 4),
    ("CHG-LPT-65", "Charger laptop universal 65W", "perangkat_mahasiswa", 6),
]
_SEED_SERVICES = [
    ("jaringan_kampus", "terganggu", "Gangguan di gedung 9 sedang ditangani.", "2026-11-06T16:00:00+07:00"),
    ("email", "normal", "Layanan berjalan normal.", "2026-11-06T08:00:00+07:00"),
    ("intranet", "terganggu", "Respons lambat pada jam sibuk.", "2026-11-06T10:30:00+07:00"),
    ("helpdesk", "normal", "Layanan berjalan normal.", "2026-11-06T08:00:00+07:00"),
]


def db_path() -> Path:
    """Dibaca saat dipanggil (bukan saat import) agar mudah dialihkan di pengujian."""
    return Path(os.environ.get("DUKTEK_DB", Path.cwd() / "data" / "runtime" / "duktek.db"))


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_db() -> None:
    """Buat skema dan isi seed bila tabel tiket masih kosong (idempoten)."""
    with connect() as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
            conn.executemany("INSERT INTO technicians VALUES (?,?,?)", _SEED_TECHNICIANS)
            conn.executemany("INSERT INTO spare_parts VALUES (?,?,?,?)", _SEED_PARTS)
            conn.executemany(
                "INSERT INTO tickets (id, judul, deskripsi, kategori, prioritas, status, pelapor, dibuat, diperbarui, unit, teknisi)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(*t[:8], t[7], t[8], t[9]) for t in _SEED_TICKETS],
            )
            conn.executemany("INSERT INTO services VALUES (?,?,?,?)", _SEED_SERVICES)
            conn.executemany(
                "INSERT INTO sla_policy VALUES (?,?,?,?)",
                [(p, k, r, s) for p, (r, s) in _SLA_PLACEHOLDER.items() for k in KATEGORI],
            )


def now_wib() -> datetime:
    return datetime.now(WIB)
