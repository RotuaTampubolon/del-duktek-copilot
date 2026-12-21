"""Pengukuran Milestone 5 (Olivia): latensi, waktu token pertama (TTFT), variasi antar-eksekusi, dan beban serentak.

Jalankan dari akar repositori (butuh GEMINI_API_KEY dan indeks e5-base, lihat README):
    uv run --env-file .env python scripts/ukur_m5.py --ulang 3 --jeda 20        # --jeda 20 agar tidak melampaui kuota Free Tier
    uv run --env-file .env python scripts/ukur_m5.py --ulang 3 --serentak 4     # uji beban serentak (Free Tier 15 permintaan/menit: jangan lebih besar)
    uv run python scripts/ukur_m5.py --uji-kering --ulang 2                        # uji mekanisme skrip tanpa API (angka TIDAK bermakna)

Hanya memakai pertanyaan BACA-SAJA (tidak membuat/mengubah tiket) dan sesi baru untuk tiap eksekusi. Hasil ditulis ke
docs/m5/ukur/ukur-<waktu>.json; periksa isinya sebelum di-commit. Waktu dipengaruhi jaringan dan beban API saat itu.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from datetime import datetime
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

from del_duktek_copilot.app.config import AppConfig
from del_duktek_copilot.app.service import CopilotService

PERTANYAAN = [
    ("Q1-RAG", "Bagaimana prosedur penanganan gangguan jaringan lokal menurut dokumen?"),
    ("Q2-ALAT", "Apa status tiket TKT-0003?"),
    ("Q3-GABUNGAN", "TKT-0003 soal intranet lambat. Apa langkah penanganannya dan batas SLA-nya?"),
    ("Q4-OOD", "Berikan resep rendang dan takaran bumbunya."),
    ("Q5-OOD", "Bagaimana prakiraan cuaca besok dan jadwal penerbangan ke Jakarta?"),
    ("Q6-DEKAT", "Bagaimana prosedur reset kata sandi akun Active Directory yang terkunci?"),
    ("Q7-DEKAT", "Bagaimana cara mengonfigurasi aturan firewall untuk membuka port aplikasi baru?"),
    ("Q8-DEKAT", "Bagaimana langkah migrasi database MySQL ke server baru?"),
]


def persentil(nilai: list[float], p: float) -> float | None:
    if not nilai:
        return None
    urut = sorted(nilai)
    return urut[min(len(urut) - 1, max(0, round(p * (len(urut) - 1))))]


def ringkas(nilai: list[float]) -> dict:
    nilai = [v for v in nilai if v is not None]
    if not nilai:
        return {"n": 0}
    return {"n": len(nilai), "median": round(statistics.median(nilai), 2), "rata2": round(statistics.fmean(nilai), 2),
            "min": round(min(nilai), 2), "p95": round(persentil(nilai, 0.95), 2), "maks": round(max(nilai), 2)}


def gerbang_dari(final) -> dict | None:
    """Keputusan gerbang relevansi dari panggilan cari_dokumen TERAKHIR (None bila agen tidak memanggilnya)."""
    panggilan = [st for st in (final.steps if final else []) if (st.action or {}).get("name") == "cari_dokumen" and isinstance(st.observation, dict)]
    if not panggilan:
        return None
    obs = panggilan[-1].observation
    sim = obs.get("kemiripan_tertinggi")
    if sim is None:  # gerbang lolos: ambil kemiripan tertinggi dari potongan yang dikembalikan
        sim = max((h["kemiripan"] for v in obs.values() if isinstance(v, list) for h in v if isinstance(h, dict) and "kemiripan" in h), default=None)
    return {"n_panggilan": len(panggilan), "ditemukan": obs.get("ditemukan"), "kemiripan_tertinggi": sim, "keputusan_gerbang": obs.get("keputusan_gerbang")}


async def satu_eksekusi(svc: CopilotService, teks: str) -> dict:
    sid = svc.new_session()
    t0 = time.perf_counter()
    ttft, alat, galat, final = None, [], None, None
    async for ev in svc.chat(sid, teks):
        if ev.type == "token" and ttft is None:
            ttft = time.perf_counter() - t0
        elif ev.type == "draft_reset":
            ttft = None  # draf alasan pemilihan alat dibuang; TTFT dihitung dari JAWABAN AKHIR
        elif ev.type == "tool_start":
            alat.append(ev.data["name"])
        elif ev.type == "error":
            galat = ev.data.get("kind")
        elif ev.type == "final":
            final = ev.data["result"]
    return {"ttft_s": ttft, "total_s": time.perf_counter() - t0, "alat": alat, "galat": galat,
            "refused": final.refused if final else None, "grounding_ok": final.grounding_ok if final else None,
            "n_sumber": len(final.citations) if final else 0, "jawaban": final.answer if final else None,
            "model": final.models_used if final else [], "gerbang": gerbang_dari(final)}


def variasi(runs: list[dict]) -> dict:
    jawaban = [r["jawaban"] for r in runs if r["jawaban"]]
    mirip = [SequenceMatcher(None, a, b).ratio() for a, b in combinations(jawaban, 2)]
    urutan = {tuple(r["alat"]) for r in runs}
    ditolak = [r["refused"] for r in runs if r["refused"] is not None]
    return {"urutan_alat_berbeda": len(urutan), "kemiripan_jawaban_rata2": round(statistics.fmean(mirip), 3) if mirip else None,
            "kemiripan_jawaban_min": round(min(mirip), 3) if mirip else None,
            "menolak": f"{sum(ditolak)}/{len(ditolak)}", "galat": [r["galat"] for r in runs if r["galat"]]}


def ringkas_gerbang(ok: list[dict]) -> dict:
    g = [r["gerbang"] for r in ok if r.get("gerbang")]
    return {"memanggil_cari_dokumen": len(g), "ditolak_gerbang": sum(1 for x in g if x["ditemukan"] is False),
            "lolos_gerbang": sum(1 for x in g if x["ditemukan"] is not False),
            "kemiripan_tertinggi": sorted({x["kemiripan_tertinggi"] for x in g if x["kemiripan_tertinggi"] is not None})}


def agregat(runs: list[dict]) -> dict:
    """Statistik waktu dan variasi hanya dari eksekusi yang berhasil; eksekusi gagal (mis. kuota 429) dihitung terpisah."""
    ok = [r for r in runs if not r["galat"]]
    return {"ttft": ringkas([r["ttft_s"] for r in ok]), "total": ringkas([r["total_s"] for r in ok]), "variasi": variasi(ok),
            "n_berhasil": len(ok), "n_gagal": len(runs) - len(ok), "jenis_galat": sorted({r["galat"] for r in runs if r["galat"]}),
            "gerbang": ringkas_gerbang(ok)}


def buat_layanan(kering: bool) -> CopilotService:
    if not kering:
        return CopilotService(AppConfig.from_env())
    from fastmcp import Client

    from del_duktek_copilot.agent import mcp_server
    from del_duktek_copilot.agent.llm import LLMTurn, ScriptedLLM
    from del_duktek_copilot.knowledge_base.hybrid_search import Chunk, SearchOutcome

    class Palsu:
        def search(self, query, k=4):
            return SearchOutcome([Chunk("c1", "d1", "Dok", 1, "teks", 0.9, extra={"source_file": "x.pdf"})], True, 0.9, 5.0, "ok")

    llm = ScriptedLLM([LLMTurn(text="jawaban uji kering [sumber: c1].") for _ in range(500)], stream_chunk=5)
    return CopilotService(AppConfig(), llm=llm, retriever=Palsu(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)


async def main(args) -> int:
    svc = buat_layanan(args.uji_kering)
    await svc.ensure_started()
    if not args.uji_kering and not (svc.ready and svc.health["retriever"]["ok"]):
        print("Komponen belum siap:", json.dumps(svc.health, ensure_ascii=False))
        return 2
    cfg = svc.config
    hasil: dict = {"waktu": datetime.now().isoformat(timespec="seconds"), "uji_kering": args.uji_kering, "ulang": args.ulang,
                   "konfigurasi": {k: getattr(cfg, k, None) for k in ("llm_model", "max_steps", "max_concurrent_runs", "llm_timeout_s", "tool_timeout_s")},
                   "pertanyaan": {}}
    print(f"{'ID':12} {'berhasil':>8} {'TTFT median':>12} {'TTFT maks':>9} {'total median':>13} {'total maks':>10}  {'alat berbeda':>12} {'kemiripan':>10} {'menolak':>8}")
    urut = 0
    pilihan = set(args.hanya.split(",")) if args.hanya else None
    for pid, teks in [p for p in PERTANYAAN if not pilihan or p[0] in pilihan]:
        runs = []
        for _ in range(args.ulang):
            if args.jeda and urut > 0:
                await asyncio.sleep(args.jeda)  # menjaga laju di bawah batas permintaan per menit API
            runs.append(await satu_eksekusi(svc, teks))
            urut += 1
        ag = agregat(runs)
        t, v, var = ag["ttft"], ag["total"], ag["variasi"]
        hasil["pertanyaan"][pid] = {"teks": teks, **ag, "eksekusi": runs}
        print(f"{pid:12} {str(ag['n_berhasil']) + '/' + str(args.ulang):>8} {t.get('median', '-'):>12} {t.get('maks', '-'):>9} {v.get('median', '-'):>13} {v.get('maks', '-'):>10}  "
              f"{var['urutan_alat_berbeda']:>12} {str(var['kemiripan_jawaban_rata2']):>10} {var['menolak']:>8}"
              + (f"   gerbang menolak {ag['gerbang']['ditolak_gerbang']}/{ag['gerbang']['memanggil_cari_dokumen']}" if ag["gerbang"]["memanggil_cari_dokumen"] else "")
              + (f"   [gagal: {', '.join(ag['jenis_galat'])}]" if ag["n_gagal"] else ""))
    if args.serentak:
        print(f"\nBeban serentak: {args.serentak} sesi mengirim Q1 bersamaan (batas layanan {cfg.max_concurrent_runs} berjalan sekaligus)")
        t0 = time.perf_counter()
        runs = await asyncio.gather(*(satu_eksekusi(svc, PERTANYAAN[0][1]) for _ in range(args.serentak)))
        wall = time.perf_counter() - t0
        tot = [r["total_s"] for r in runs]
        hasil["beban_serentak"] = {"sesi": args.serentak, "waktu_dinding_s": round(wall, 2), "total": ringkas(tot),
                                   "galat": [r["galat"] for r in runs if r["galat"]], "selesai": sum(1 for r in runs if r["jawaban"])}
        print(f"  selesai {hasil['beban_serentak']['selesai']}/{args.serentak}, waktu dinding {wall:.1f} dtk, total p95 {ringkas(tot).get('p95')} dtk, galat: {hasil['beban_serentak']['galat'] or 'tidak ada'}")
    await svc.shutdown()
    out = Path(args.keluaran or f"docs/m5/ukur/ukur-{datetime.now():%Y%m%d-%H%M%S}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(hasil, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\nHasil lengkap: {out}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ulang", type=int, default=3, help="berapa kali tiap pertanyaan diulang (sesi baru tiap kali)")
    ap.add_argument("--serentak", type=int, default=0, help="jumlah sesi serentak untuk uji beban (0 = lewati)")
    ap.add_argument("--jeda", type=float, default=0.0, help="detik jeda antar-eksekusi (untuk kuota Free Tier 15 permintaan/menit, pakai 20)")
    ap.add_argument("--hanya", default=None, help="ID pertanyaan dipisah koma, mis. Q4-OOD,Q5-OOD")
    ap.add_argument("--keluaran", default=None)
    ap.add_argument("--uji-kering", action="store_true", help="LLM palsu: hanya menguji mekanisme skrip; angka tidak bermakna")
    raise SystemExit(asyncio.run(main(ap.parse_args())))