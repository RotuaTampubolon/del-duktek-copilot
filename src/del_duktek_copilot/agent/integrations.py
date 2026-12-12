"""Jembatan antara alat agen (Milestone 4) dan algoritma Milestone 1 dan 2.

Tujuan: setiap alat agen berakar pada komponen yang sudah dibangun dan diuji pada milestone sebelumnya,
sehingga PEAS (Tugas 1), pencarian eskalasi (M1), penjadwalan CSP (M2), basis pengetahuan (M3), dan
agen (M4) membentuk satu sistem yang sinkron.

- ``jalur_eskalasi``  : UCS pada graf eskalasi M1 (``bangun_graf_studi_kasus``).
- ``susun_jadwal``    : AC-3 + backtracking MRV dari M2 dengan constraint yang diparametrikan.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..search.baseline_search import bangun_graf_studi_kasus, uniform_cost_search
from ..solver.solver import ac3, backtracking_search, constraint_semua_shift_terisi

SHIFT = ("Pagi", "Siang", "Malam")
START_ESKALASI = "Loket_Penerimaan"
TUJUAN_ESKALASI = {
    "jaringan": "Selesai_Jaringan",
    "hardware_lab": "Selesai_Hardware",
    "perangkat_mahasiswa": "Selesai_Mahasiswa",
}


def jalur_eskalasi(unit: str) -> dict:
    """Jalur eskalasi biaya minimum (menit) dari loket penerimaan ke penyelesaian pada unit terkait."""
    if unit not in TUJUAN_ESKALASI:
        raise ValueError(f"unit tidak dikenal: {unit!r}; pilihan: {sorted(TUJUAN_ESKALASI)}")
    hasil = uniform_cost_search(bangun_graf_studi_kasus(), START_ESKALASI, TUJUAN_ESKALASI[unit])
    if hasil is None:  # tidak terjadi pada graf studi kasus; dijaga bila graf diubah
        raise ValueError(f"tidak ada jalur eskalasi ke unit {unit}")
    jalur, biaya = hasil
    return {
        "unit": unit,
        "algoritma": "Uniform Cost Search (Milestone 1)",
        "jalur": jalur,
        "total_menit": biaya,
        "catatan": "Bobot edge adalah estimasi rata-rata waktu penanganan pada graf studi kasus, bukan data historis resmi.",
    }


def susun_jadwal(
    teknisi: Sequence[str],
    *,
    tidak_malam: Sequence[str] = (),
    beda_shift: Sequence[tuple[str, str]] = (),
) -> dict:
    """Susun jadwal satu shift per teknisi dengan CSP Milestone 2.

    Constraint (generalisasi C1-C3 di ``solver.py``):
    C1 setiap shift (Pagi, Siang, Malam) terisi minimal satu teknisi;
    C2 pasangan pada ``beda_shift`` tidak boleh mendapat shift yang sama;
    C3 teknisi pada ``tidak_malam`` tidak boleh mendapat shift Malam.
    """
    variables = list(teknisi)
    if len(set(variables)) != len(variables):
        raise ValueError("nama teknisi tidak boleh duplikat")
    unknown = (set(tidak_malam) | {n for p in beda_shift for n in p}) - set(variables)
    if unknown:
        raise ValueError(f"constraint merujuk teknisi di luar daftar: {sorted(unknown)}")
    if any(a == b for a, b in beda_shift):
        raise ValueError("pasangan beda_shift harus dua teknisi berbeda")

    pairs = [tuple(p) for p in beda_shift]

    def pair_ok(a: dict[str, str]) -> bool:
        return all(a[x] != a[y] for x, y in pairs if x in a and y in a)

    def malam_ok(a: dict[str, str]) -> bool:
        return all(a[n] != "Malam" for n in tidak_malam if n in a)

    # node consistency untuk constraint unary C3, lalu AC-3 untuk constraint biner C2
    domains = {v: [s for s in SHIFT if not (v in tidak_malam and s == "Malam")] for v in variables}
    arcs = [(x, y) for x, y in pairs] + [(y, x) for x, y in pairs]
    if arcs:
        domains = ac3(domains, arcs, lambda a: pair_ok(a) and malam_ok(a))
    if domains is None or any(not d for d in domains.values()):
        return {"ada_solusi": False, "alasan": "domain shift ada yang kosong setelah propagasi AC-3.", "jadwal": None}

    constraints = [pair_ok, malam_ok, lambda a: constraint_semua_shift_terisi(a, variables)]
    hasil = backtracking_search(domains, variables, constraints)
    if hasil is None:
        return {
            "ada_solusi": False,
            "alasan": "tidak ada penugasan yang memenuhi semua constraint (periksa jumlah teknisi: minimal 3 agar ketiga shift terisi).",
            "jadwal": None,
        }
    return {"ada_solusi": True, "jadwal": {v: hasil[v] for v in variables}, "algoritma": "AC-3 + Backtracking MRV (Milestone 2)"}
