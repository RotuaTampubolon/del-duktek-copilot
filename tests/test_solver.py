"""Pengujian CSP solver Milestone 2 (AC-3 + backtracking dengan MRV)."""

import pytest

from del_duktek_copilot.solver.solver import (
    ac3,
    backtracking_search,
    constraint_andi_budi_beda_shift,
    constraint_check_untuk_ac3,
    constraint_citra_tidak_malam,
    constraint_semua_shift_terisi,
    pilih_variabel_mrv,
)

VARIABLES = ["Andi", "Budi", "Citra", "Dewi"]
SHIFTS = ["Pagi", "Siang", "Malam"]


def _constraints():
    return [
        constraint_andi_budi_beda_shift,
        constraint_citra_tidak_malam,
        lambda a: constraint_semua_shift_terisi(a, VARIABLES),
    ]


def _domains():
    return {v: list(SHIFTS) for v in VARIABLES}


def test_solusi_valid_memenuhi_semua_constraint():
    hasil = backtracking_search(_domains(), VARIABLES, _constraints())
    assert hasil is not None
    assert set(hasil) == set(VARIABLES)
    assert hasil["Andi"] != hasil["Budi"]
    assert hasil["Citra"] != "Malam"
    assert set(hasil.values()) == set(SHIFTS)


def test_tidak_ada_solusi_bila_andi_dan_budi_dipaksa_sama():
    domains = {"Andi": ["Pagi"], "Budi": ["Pagi"], "Citra": ["Siang"], "Dewi": ["Malam"]}
    assert backtracking_search(domains, VARIABLES, _constraints()) is None


def test_tidak_ada_solusi_bila_shift_tidak_semuanya_terisi():
    domains = {v: ["Pagi", "Siang"] for v in VARIABLES}
    assert backtracking_search(domains, VARIABLES, _constraints()) is None


def test_domain_kosong_tidak_menghasilkan_jadwal():
    domains = _domains()
    domains["Dewi"] = []
    assert backtracking_search(domains, VARIABLES, _constraints()) is None


def test_ac3_mempersempit_domain_citra_tidak_dilakukan_tanpa_arc():
    # AC-3 hanya memangkas domain pada arc yang diberikan (C2: Andi-Budi).
    domains = {"Andi": ["Pagi"], "Budi": ["Pagi", "Siang"]}
    hasil = ac3(domains, [("Andi", "Budi"), ("Budi", "Andi")], constraint_check_untuk_ac3)
    assert hasil == {"Andi": ["Pagi"], "Budi": ["Siang"]}


def test_ac3_mengembalikan_none_bila_domain_menjadi_kosong():
    domains = {"Andi": ["Pagi"], "Budi": ["Pagi"]}
    assert ac3(domains, [("Andi", "Budi"), ("Budi", "Andi")], constraint_check_untuk_ac3) is None


def test_ac3_tidak_mengubah_domain_masukan():
    domains = {"Andi": ["Pagi"], "Budi": ["Pagi", "Siang"]}
    ac3(domains, [("Andi", "Budi"), ("Budi", "Andi")], constraint_check_untuk_ac3)
    assert domains["Budi"] == ["Pagi", "Siang"]


def test_mrv_memilih_variabel_dengan_domain_terkecil():
    domains = {"Andi": ["Pagi", "Siang"], "Budi": ["Pagi"], "Citra": SHIFTS}
    assert pilih_variabel_mrv({}, domains, ["Andi", "Budi", "Citra"]) == "Budi"


@pytest.mark.parametrize("shift,valid", [("Pagi", True), ("Siang", True), ("Malam", False)])
def test_constraint_citra_tidak_malam(shift, valid):
    assert constraint_citra_tidak_malam({"Citra": shift}) is valid
