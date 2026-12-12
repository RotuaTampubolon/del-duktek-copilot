"""Pengujian UCS dan A* Milestone 1 pada graf eskalasi studi kasus."""

import pytest

from del_duktek_copilot.search.baseline_search import (
    DuktekEscalationGraph,
    a_star_search,
    bangun_graf_studi_kasus,
    uniform_cost_search,
)

HEURISTIK = {
    "Loket_Penerimaan": 40, "Triase_Otomatis": 35, "Tim_Jaringan": 100,
    "Tim_Hardware_Lab": 20, "Tim_Perangkat_Mahasiswa": 100, "Vendor_Eksternal": 55,
    "Selesai_Hardware": 0, "Selesai_Jaringan": 0, "Selesai_Mahasiswa": 0,
}


def test_ucs_jalur_hardware_sesuai_laporan_tugas_1():
    jalur, biaya = uniform_cost_search(bangun_graf_studi_kasus(), "Loket_Penerimaan", "Selesai_Hardware")
    assert jalur == ["Loket_Penerimaan", "Triase_Otomatis", "Tim_Hardware_Lab", "Selesai_Hardware"]
    assert biaya == 47


def test_astar_sama_dengan_ucs_pada_studi_kasus():
    g = bangun_graf_studi_kasus()
    assert a_star_search(g, "Loket_Penerimaan", "Selesai_Hardware", HEURISTIK) == \
        uniform_cost_search(g, "Loket_Penerimaan", "Selesai_Hardware")


@pytest.mark.parametrize("tujuan,biaya", [("Selesai_Jaringan", 47), ("Selesai_Mahasiswa", 30)])
def test_ucs_tujuan_lain(tujuan, biaya):
    _, total = uniform_cost_search(bangun_graf_studi_kasus(), "Loket_Penerimaan", tujuan)
    assert total == biaya


def test_ucs_memilih_jalur_lebih_murah_bukan_yang_lebih_sedikit_simpul():
    g = DuktekEscalationGraph()
    g.add_edge("A", "B", 1)
    g.add_edge("B", "C", 1)
    g.add_edge("A", "C", 10)
    assert uniform_cost_search(g, "A", "C") == (["A", "B", "C"], 2)


def test_tujuan_tidak_terjangkau_mengembalikan_none():
    g = bangun_graf_studi_kasus()
    assert uniform_cost_search(g, "Tim_Jaringan", "Selesai_Hardware") is None


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_demo_main_berjalan_tanpa_galat(capsys):
    """Regresi: baris cetak A* pernah memuat sisa `[[8]]` sehingga demo berhenti dengan TypeError."""
    import runpy

    runpy.run_module("del_duktek_copilot.search.baseline_search", run_name="__main__")
    keluaran = capsys.readouterr().out
    assert "[UCS]" in keluaran and "[A*]" in keluaran and "47.0 menit" in keluaran
