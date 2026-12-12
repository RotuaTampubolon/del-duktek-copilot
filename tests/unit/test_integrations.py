"""Pengujian jembatan M1/M2 -> alat agen (tanpa server MCP)."""

import pytest

from del_duktek_copilot.agent.integrations import jalur_eskalasi, susun_jadwal


@pytest.mark.parametrize("unit,menit", [("jaringan", 47), ("hardware_lab", 47), ("perangkat_mahasiswa", 30)])
def test_jalur_eskalasi_semua_unit(unit, menit):
    hasil = jalur_eskalasi(unit)
    assert hasil["total_menit"] == menit and hasil["jalur"][0] == "Loket_Penerimaan"


def test_jalur_eskalasi_unit_tidak_dikenal():
    with pytest.raises(ValueError, match="unit tidak dikenal"):
        jalur_eskalasi("vendor")


def test_jadwal_memenuhi_semua_constraint_dan_setara_dengan_kasus_m2():
    # Kasus M2 (Tugas 2): Andi != Budi, Citra tidak malam, 4 teknisi, tiga shift terisi.
    r = susun_jadwal(["Andi", "Budi", "Citra", "Dewi"], tidak_malam=["Citra"], beda_shift=[("Andi", "Budi")])
    j = r["jadwal"]
    assert r["ada_solusi"] and set(j.values()) == {"Pagi", "Siang", "Malam"}
    assert j["Andi"] != j["Budi"] and j["Citra"] != "Malam"


def test_jadwal_tanpa_solusi_karena_kurang_teknisi():
    assert susun_jadwal(["Andi", "Budi"])["ada_solusi"] is False


def test_jadwal_tanpa_solusi_karena_constraint_bertabrakan():
    # Tiga teknisi, ketiganya dilarang malam: shift Malam tidak mungkin terisi.
    r = susun_jadwal(["Andi", "Budi", "Citra"], tidak_malam=["Andi", "Budi", "Citra"])
    assert r["ada_solusi"] is False


def test_jadwal_ac3_mendeteksi_domain_kosong_lebih_awal():
    # Dua teknisi hanya boleh Pagi/Siang dan wajib beda shift, ditambah satu lagi: tetap feasible untuk AC-3
    # tetapi C1 (Malam terisi) hanya mungkin lewat teknisi ketiga.
    r = susun_jadwal(["Andi", "Budi", "Citra"], tidak_malam=["Andi", "Budi"], beda_shift=[("Andi", "Budi")])
    assert r["ada_solusi"] and r["jadwal"]["Citra"] == "Malam"


@pytest.mark.parametrize("kwargs,pesan", [
    ({"teknisi": ["Andi", "Andi"]}, "duplikat"),
    ({"teknisi": ["Andi", "Budi"], "tidak_malam": ["Citra"]}, "di luar daftar"),
    ({"teknisi": ["Andi", "Budi"], "beda_shift": [("Andi", "Andi")]}, "dua teknisi berbeda"),
])
def test_jadwal_validasi_masukan(kwargs, pesan):
    teknisi = kwargs.pop("teknisi")
    with pytest.raises(ValueError, match=pesan):
        susun_jadwal(teknisi, **kwargs)
