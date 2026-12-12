"""Pengujian server FastMCP: klien MCP asli (in-memory dan stdio), validasi argumen, keamanan, galat."""
import asyncio
import os
import sqlite3
import sys

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from del_duktek_copilot.agent import mcp_server
from del_duktek_copilot.agent import db

run = asyncio.run

WRITE_TOOLS = {"buat_tiket", "update_status_tiket", "tugaskan_teknisi"}
ALL_TOOLS = {
    "cek_status_tiket", "cari_tiket", "cek_status_layanan", "hitung_batas_sla", "buat_tiket",
    "update_status_tiket", "tentukan_jalur_eskalasi", "cek_beban_teknisi", "tugaskan_teknisi",
    "cek_suku_cadang", "susun_jadwal_shift",
}


async def call(name, args, expect_error=None):
    async with Client(mcp_server.mcp) as c:
        r = await c.call_tool(name, args, raise_on_error=False)
        if expect_error is not None:
            assert r.is_error is expect_error, (name, args, [getattr(x, "text", "") for x in r.content])
        return r


def count_tickets():
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]


def test_tool_inventory_and_schema_strictness(tmp_db):
    async def go():
        async with Client(mcp_server.mcp) as c:
            return await c.list_tools()
    tools = {t.name: t for t in run(go())}
    assert set(tools) == ALL_TOOLS
    for t in tools.values():
        assert t.input_schema["additionalProperties"] is False
    assert tools["cek_status_tiket"].input_schema["properties"]["ticket_id"]["pattern"] == r"^TKT-\d{4}$"
    assert tools["buat_tiket"].input_schema["properties"]["kategori"]["enum"] == ["jaringan", "perangkat", "email", "backup", "helpdesk"]
    def is_ro(t):
        a = t.annotations
        v = getattr(a, "read_only_hint", None) if a else None
        return bool(v if v is not None else getattr(a, "readOnlyHint", False))
    read_only = {n for n, t in tools.items() if is_ro(t)}
    assert read_only == ALL_TOOLS - WRITE_TOOLS


def test_valid_calls(tmp_db):
    r = run(call("cek_status_tiket", {"ticket_id": "TKT-0003"}, expect_error=False))
    assert r.structured_content["status"] == "diproses" and r.structured_content["kategori"] == "jaringan"
    r = run(call("cek_status_layanan", {"layanan": "email"}, expect_error=False))
    assert r.structured_content["status"] == "normal"
    r = run(call("cari_tiket", {"kategori": "jaringan"}, expect_error=False))
    assert {t["id"] for t in r.structured_content["tiket"]} == {"TKT-0001", "TKT-0003", "TKT-0008"}
    r = run(call("cari_tiket", {"kategori": "jaringan", "status": "diproses", "limit": 2}, expect_error=False))
    assert r.structured_content["jumlah"] == 2


def test_not_found_is_an_observation_not_an_error(tmp_db):
    r = run(call("cek_status_tiket", {"ticket_id": "TKT-9999"}, expect_error=False))
    assert r.structured_content["ditemukan"] is False


BAD_CALLS = [
    ("cek_status_tiket", {"ticket_id": "tkt-0001"}),
    ("cek_status_tiket", {"ticket_id": "12"}),
    ("cek_status_tiket", {"ticket_id": "TKT-0001'; DROP TABLE tickets;--"}),
    ("cek_status_tiket", {}),
    ("cek_status_tiket", {"ticket_id": 123}),
    ("cek_status_tiket", {"ticket_id": "TKT-0001", "tambahan": 1}),
    ("cek_status_layanan", {"layanan": "wifi"}),
    ("cari_tiket", {"limit": 0}),
    ("cari_tiket", {"limit": 21}),
    ("cari_tiket", {"limit": "banyak"}),
    ("cari_tiket", {"status": "hilang"}),
    ("hitung_batas_sla", {"prioritas": "urgent", "kategori": "jaringan"}),
    ("hitung_batas_sla", {"prioritas": "tinggi", "kategori": "jaringan", "waktu_lapor": "kemarin"}),
    ("buat_tiket", {"judul": "abc", "deskripsi": "deskripsi cukup panjang", "kategori": "jaringan", "prioritas": "tinggi", "pelapor": "pelapor-09"}),
    ("buat_tiket", {"judul": "Judul valid", "deskripsi": "x" * 1001, "kategori": "jaringan", "prioritas": "tinggi", "pelapor": "pelapor-09"}),
    ("buat_tiket", {"judul": "Judul valid", "deskripsi": "deskripsi cukup panjang", "kategori": "listrik", "prioritas": "tinggi", "pelapor": "pelapor-09"}),
    ("buat_tiket", {"judul": "Judul valid", "deskripsi": "deskripsi cukup panjang", "kategori": "jaringan", "prioritas": "tinggi"}),
    ("update_status_tiket", {"ticket_id": "TKT-0001", "status_baru": "dibatalkan"}),
    ("update_status_tiket", {"ticket_id": "1", "status_baru": "selesai"}),
    ("tentukan_jalur_eskalasi", {"unit": "vendor"}),
    ("tentukan_jalur_eskalasi", {}),
    ("cek_beban_teknisi", {"unit": "dapur"}),
    ("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": "dapur"}),
    ("tugaskan_teknisi", {"ticket_id": "TKT-0002"}),
    ("cek_suku_cadang", {"kata_kunci": "a"}),
    ("cek_suku_cadang", {"kata_kunci": "ssd'; DROP TABLE spare_parts;--" + "x" * 40}),
    ("susun_jadwal_shift", {"teknisi": []}),
    ("susun_jadwal_shift", {"teknisi": ["Andi"] * 9}),
    ("susun_jadwal_shift", {"teknisi": ["Andi; DROP TABLE technicians"]}),
    ("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Citra"], "beda_shift": [["Andi"]]}),
]


@pytest.mark.parametrize("name,args", BAD_CALLS)
def test_invalid_arguments_rejected_without_crash(tmp_db, name, args):
    before = None
    run(call("cek_status_tiket", {"ticket_id": "TKT-0001"}))  # memastikan DB terinisialisasi
    before = count_tickets()
    r = run(call(name, args, expect_error=True))
    assert r.is_error
    assert count_tickets() == before            # tidak ada efek samping
    assert "Traceback" not in " ".join(getattr(x, "text", "") for x in r.content)


def test_unknown_tool_raises_cleanly(tmp_db):
    async def go():
        async with Client(mcp_server.mcp) as c:
            await c.call_tool("hapus_semua_tiket", {})
    with pytest.raises(Exception, match="Unknown tool"):
        run(go())


def test_sla_is_deterministic_and_wib(tmp_db):
    r = run(call("hitung_batas_sla", {"prioritas": "tinggi", "kategori": "jaringan", "waktu_lapor": "2026-11-10T08:00:00+07:00"}, expect_error=False))
    sc = r.structured_content
    assert sc["respons_sebelum"] == "2026-11-10T10:00:00+07:00" and sc["selesai_sebelum"] == "2026-11-10T16:00:00+07:00"
    r = run(call("hitung_batas_sla", {"prioritas": "kritis", "kategori": "email", "waktu_lapor": "2026-11-10T08:00:00"}, expect_error=False))
    assert r.structured_content["waktu_lapor"].endswith("+07:00")          # tanpa zona dianggap WIB
    assert r.structured_content["selesai_sebelum"] == "2026-11-10T12:00:00+07:00"
    assert "placeholder" in r.structured_content["catatan"]


def test_buat_tiket_creates_dedupes_and_is_injection_safe(tmp_db):
    run(call("cek_status_tiket", {"ticket_id": "TKT-0001"}))
    n0 = count_tickets()
    args = {"judul": "Wi-Fi gedung 7 mati", "deskripsi": "Sinyal hilang total sejak pagi.", "kategori": "jaringan", "prioritas": "tinggi", "pelapor": "pelapor-09"}
    a = run(call("buat_tiket", args, expect_error=False)).structured_content
    assert a["dibuat"] is True and a["id"] == f"TKT-{n0 + 1:04d}"
    b = run(call("buat_tiket", {**args, "judul": "wi-fi GEDUNG 7 mati"}, expect_error=False)).structured_content
    assert b["duplikat"] is True and b["id"] == a["id"] and count_tickets() == n0 + 1
    evil = {**args, "judul": "x'); DROP TABLE tickets;-- ok", "pelapor": "pelapor-10"}
    c = run(call("buat_tiket", evil, expect_error=False)).structured_content
    assert c["dibuat"] is True
    with db.connect() as conn:
        assert conn.execute("SELECT judul FROM tickets WHERE id = ?", (c["id"],)).fetchone()["judul"] == evil["judul"]
    assert count_tickets() == n0 + 2


def test_database_failure_is_masked(tmp_db, monkeypatch):
    def boom():
        raise sqlite3.OperationalError("disk I/O error: /rahasia/path.db")
    monkeypatch.setattr(db, "ensure_db", boom)
    r = run(call("cek_status_tiket", {"ticket_id": "TKT-0001"}, expect_error=True))
    text = " ".join(getattr(x, "text", "") for x in r.content)
    assert "rahasia" not in text and "tidak dapat diakses" in text


def test_stdio_transport_end_to_end(tmp_path):
    """Server dijalankan sebagai proses terpisah (cara agent_core memakainya)."""
    env = {"DUKTEK_DB": str(tmp_path / "stdio.db"), "PYTHONPATH": os.pathsep.join(sys.path)}
    async def go():
        t = StdioTransport(sys.executable, ["-m", "del_duktek_copilot.agent.mcp_server"], env=env, cwd=str(tmp_path))
        async with Client(t) as c:
            names = sorted(x.name for x in await c.list_tools())
            ok = await c.call_tool("cek_status_tiket", {"ticket_id": "TKT-0008"})
            bad = await c.call_tool("cek_status_tiket", {"ticket_id": "salah"}, raise_on_error=False)
            return names, ok.structured_content, bad.is_error
    names, ok, bad = run(go())
    assert len(names) == len(ALL_TOOLS) and ok["prioritas"] == "kritis" and bad is True



# ---------------------------------------------------------------- alat PEAS: perilaku (bukan hanya validasi)
def status_of(tid):
    return run(call("cek_status_tiket", {"ticket_id": tid}, expect_error=False)).structured_content["status"]


def test_update_status_follows_state_machine(tmp_db):
    r = run(call("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "diproses"}, expect_error=False)).structured_content
    assert r["diubah"] is True and r["status_lama"] == "baru" and status_of("TKT-0007") == "diproses"
    again = run(call("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "diproses"}, expect_error=False)).structured_content
    assert again["diubah"] is False                                      # idempoten
    run(call("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "selesai"}, expect_error=False))
    r = run(call("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "diproses"}, expect_error=True))
    assert "tidak diizinkan" in r.content[0].text and status_of("TKT-0007") == "selesai"   # tiket selesai final


def test_update_status_rejects_skipping_states_with_actionable_message(tmp_db):
    r = run(call("update_status_tiket", {"ticket_id": "TKT-0002", "status_baru": "selesai"}, expect_error=True))
    assert "baru -> selesai" in r.content[0].text and "diproses" in r.content[0].text
    assert status_of("TKT-0002") == "baru"
    r = run(call("update_status_tiket", {"ticket_id": "TKT-9999", "status_baru": "diproses"}, expect_error=True))
    assert "tidak ada" in r.content[0].text


def test_jalur_eskalasi_matches_milestone1_results(tmp_db):
    hw = run(call("tentukan_jalur_eskalasi", {"unit": "hardware_lab"}, expect_error=False)).structured_content
    assert hw["jalur"] == ["Loket_Penerimaan", "Triase_Otomatis", "Tim_Hardware_Lab", "Selesai_Hardware"] and hw["total_menit"] == 47
    mhs = run(call("tentukan_jalur_eskalasi", {"unit": "perangkat_mahasiswa"}, expect_error=False)).structured_content
    assert mhs["total_menit"] == 30 and mhs["jalur"][-1] == "Selesai_Mahasiswa"


def test_beban_teknisi_only_lists_active_technicians_with_active_tickets(tmp_db):
    r = run(call("cek_beban_teknisi", {}, expect_error=False)).structured_content
    beban = {t["nama"]: t["tiket_aktif"] for t in r["teknisi"]}
    assert "Dewi" not in beban                                           # nonaktif
    assert beban == {"Andi": 2, "Budi": 1, "Citra": 0, "Eka": 0}        # TKT-0006 (Citra) sudah selesai
    r = run(call("cek_beban_teknisi", {"unit": "jaringan"}, expect_error=False)).structured_content
    assert [t["nama"] for t in r["teknisi"]] == ["Budi", "Andi"]         # beban terendah lebih dulu


def test_tugaskan_picks_least_loaded_and_is_idempotent(tmp_db):
    a = run(call("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": "jaringan"}, expect_error=False)).structured_content
    assert a["ditugaskan"] is True and a["teknisi"] == "Budi" and a["beban_sebelum_penugasan"] == 1   # Budi 1 < Andi 2
    b = run(call("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": "hardware_lab"}, expect_error=False)).structured_content
    assert b["ditugaskan"] is False and b["teknisi"] == "Budi"          # penugasan lama dipertahankan
    nxt = run(call("tugaskan_teknisi", {"ticket_id": "TKT-0007", "unit": "jaringan"}, expect_error=False)).structured_content
    assert nxt["teknisi"] == "Andi"                                      # Budi 2 = Andi 2: seri diputus urut nama


def test_tugaskan_rejects_finished_ticket_and_empty_unit(tmp_db):
    r = run(call("tugaskan_teknisi", {"ticket_id": "TKT-0004", "unit": "jaringan"}, expect_error=True))
    assert "sudah selesai" in r.content[0].text
    with db.connect() as conn:
        conn.execute("UPDATE technicians SET aktif = 0 WHERE unit = 'perangkat_mahasiswa'")
    r = run(call("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": "perangkat_mahasiswa"}, expect_error=True))
    assert "Tidak ada teknisi aktif" in r.content[0].text


def test_suku_cadang_search_is_case_insensitive_and_reports_availability(tmp_db):
    r = run(call("cek_suku_cadang", {"kata_kunci": "POWER supply"}, expect_error=False)).structured_content
    assert r["suku_cadang"][0]["kode"] == "PSU-ATX-500" and r["suku_cadang"][0]["tersedia"] is True
    r = run(call("cek_suku_cadang", {"kata_kunci": "ram"}, expect_error=False)).structured_content
    assert r["suku_cadang"][0]["stok"] == 0 and r["suku_cadang"][0]["tersedia"] is False
    assert run(call("cek_suku_cadang", {"kata_kunci": "tidak-ada-barang"}, expect_error=False)).structured_content["jumlah"] == 0
    # karakter wildcard SQL diperlakukan sebagai teks biasa
    assert run(call("cek_suku_cadang", {"kata_kunci": "%%"}, expect_error=False)).structured_content["jumlah"] == 0


def test_jadwal_shift_satisfies_csp_constraints(tmp_db):
    args = {"teknisi": ["Andi", "Budi", "Citra"], "tidak_malam": ["Citra"], "beda_shift": [["Andi", "Budi"]]}
    r = run(call("susun_jadwal_shift", args, expect_error=False)).structured_content
    j = r["jadwal"]
    assert r["ada_solusi"] and set(j.values()) == {"Pagi", "Siang", "Malam"}
    assert j["Andi"] != j["Budi"] and j["Citra"] != "Malam"


def test_jadwal_shift_reports_infeasible_instead_of_crashing(tmp_db):
    r = run(call("susun_jadwal_shift", {"teknisi": ["Andi", "Budi"]}, expect_error=False)).structured_content
    assert r["ada_solusi"] is False and "minimal 3" in r["alasan"]


def test_jadwal_shift_rejects_inactive_or_unknown_technicians_with_guidance(tmp_db):
    r = run(call("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Citra", "Dewi"]}, expect_error=True))
    text = r.content[0].text
    assert "tidak aktif: ['Dewi']" in text and "Teknisi aktif" in text    # petunjuk untuk koreksi diri agen
    r = run(call("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Zaki"]}, expect_error=True))
    assert "Tidak dikenal: ['Zaki']" in r.content[0].text


def test_jadwal_shift_constraint_referencing_outside_names_is_rejected(tmp_db):
    r = run(call("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Citra"], "tidak_malam": ["Eka"]}, expect_error=True))
    assert "di luar daftar" in r.content[0].text
