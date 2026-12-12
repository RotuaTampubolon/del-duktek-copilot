"""Tes tambahan alat MCP (Anggota 2): kasus tepi temuan tinjauan 11 alat."""
import asyncio

import pytest
from fastmcp import Client

from del_duktek_copilot.agent import db, mcp_server

TIKET = {"judul": "Wifi gedung 7 mati", "deskripsi": "Sinyal hilang sejak pagi.",
         "kategori": "jaringan", "prioritas": "tinggi", "pelapor": "pelapor-09"}


def call(name, args):
    async def go():
        async with Client(mcp_server.mcp) as c:
            return await c.call_tool(name, args, raise_on_error=False)
    return asyncio.run(go())


def ok(name, args):
    r = call(name, args)
    assert not r.is_error, r.content[0].text
    return r.structured_content


@pytest.mark.parametrize("ubah", [{"pelapor": "Pelapor-09"}, {"judul": "Wifi   gedung 7  mati"}])
def test_buat_tiket_tidak_ganda_karena_kapital_atau_spasi(tmp_db, ubah):
    pertama = ok("buat_tiket", TIKET)
    kedua = ok("buat_tiket", {**TIKET, **ubah})
    assert kedua["duplikat"] is True and kedua["id"] == pertama["id"]


def test_cari_tiket_pelapor_tidak_peka_kapital(tmp_db):
    assert ok("cari_tiket", {"pelapor": "PELAPOR-01"})["jumlah"] == 2


@pytest.mark.parametrize("waktu", [0, "0", "1999-01-01T00:00:00+07:00"])
def test_sla_menolak_waktu_tidak_masuk_akal(tmp_db, waktu):
    r = call("hitung_batas_sla", {"prioritas": "tinggi", "kategori": "jaringan", "waktu_lapor": waktu})
    assert r.is_error and "waktu_lapor" in r.content[0].text


@pytest.mark.parametrize("prioritas", db.PRIORITAS)
@pytest.mark.parametrize("kategori", db.KATEGORI)
def test_sla_tersedia_untuk_semua_kombinasi(tmp_db, prioritas, kategori):
    hasil = ok("hitung_batas_sla", {"prioritas": prioritas, "kategori": kategori})
    assert 0 < hasil["jam_respons"] <= hasil["jam_selesai"]


def test_seed_selaras_dengan_milestone_2(tmp_db):
    """M2: Andi, Budi, Citra, Dewi adalah teknisi Hardware dan Lab."""
    ok("cek_beban_teknisi", {})
    with db.connect() as conn:
        unit = dict(conn.execute("SELECT nama, unit FROM technicians").fetchall())
        salah_unit = conn.execute(
            "SELECT k.id FROM tickets k JOIN technicians t ON t.nama = k.teknisi WHERE k.unit != t.unit").fetchall()
    assert {unit[n] for n in ("Andi", "Budi", "Citra", "Dewi")} == {"hardware_lab"}
    assert set(unit.values()) == set(db.UNIT)
    assert salah_unit == []


@pytest.mark.parametrize("unit", db.UNIT)
def test_setiap_unit_bisa_menerima_penugasan(tmp_db, unit):
    assert ok("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": unit})["ditugaskan"] is True