"""Pengujian alur kontrol agen ReAct: server MCP ASLI (in-memory), LLM skrip deterministik.

Yang dibuktikan di sini: mekanika orkestrasi (urutan Thought-Action-Observation, koreksi diri, pemutus loop,
sitasi, penolakan). Yang TIDAK dibuktikan: kualitas penalaran Gemini (lihat scripts/run_scenarios.py).
"""
import asyncio

import pytest
from fastmcp import Client

from del_duktek_copilot.agent import grounding as g
from del_duktek_copilot.agent import mcp_server
from del_duktek_copilot.agent import db
from del_duktek_copilot.agent.agent_core import ReActAgent, format_trace
from del_duktek_copilot.knowledge_base.hybrid_search import Chunk, SearchOutcome
from del_duktek_copilot.agent.llm import LLMTurn, ScriptedLLM, ToolCall

run = asyncio.run


def chunk(cid="sop-net-p001-c0001", sim=0.9, title="SOP Jaringan"):
    return Chunk(cid, "sop-net", title, 1, "Periksa kabel, switch, dan access point.", sim, status_sumber="referensi eksternal, bukan SOP resmi IT Del")


class FakeRetriever:
    """Meniru gerbang dense M3: query ditolak bila similarity teratas < ambang."""

    min_similarity = 0.8171

    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query, k=4):
        self.queries.append(query)
        top = max((h.similarity for h in self.hits), default=0.0)
        if top < self.min_similarity:
            return SearchOutcome([], False, top, None, f"similarity dense teratas {top:.4f} < ambang {self.min_similarity}")
        return SearchOutcome(self.hits[:k], True, top, 5.0, "lolos gerbang")


def T(*calls, text="", thoughts=""):
    return LLMTurn(text=text, thoughts=thoughts, tool_calls=[ToolCall(n, a) for n, a in calls])


def solve(turns, hits=None, **kw):
    async def go():
        async with Client(mcp_server.mcp) as c:
            llm, ret = ScriptedLLM(turns), FakeRetriever(hits if hits is not None else [chunk()])
            res = await ReActAgent(llm, c, ret, **kw).run("pertanyaan uji")
            return res, llm, ret
    return run(go())


def ticket_count():
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]


def test_multistep_mcp_then_rag_then_cited_answer(tmp_db):
    res, llm, ret = solve([
        T(("cek_status_tiket", {"ticket_id": "TKT-0003"}), thoughts="Perlu status tiket dulu."),
        T(("cari_dokumen", {"kueri": "penanganan gangguan jaringan intranet lambat"}), ("hitung_batas_sla", {"prioritas": "sedang", "kategori": "jaringan", "waktu_lapor": "2026-11-04T10:05:00+07:00"})),
        LLMTurn(text="Tiket TKT-0003 berstatus diproses. Periksa kabel dan switch [sumber: sop-net-p001-c0001]. Batas selesai 05 Nov 10:05."),
    ])
    assert res.stopped_reason == "selesai" and res.grounding_ok and not res.refused
    assert [s.action["name"] for s in res.steps] == ["cek_status_tiket", "cari_dokumen", "hitung_batas_sla"]
    assert [s.action["via"] for s in res.steps] == ["mcp", "rag", "mcp"]
    assert res.steps[0].thought == "Perlu status tiket dulu." and res.steps[0].observation["status"] == "diproses"
    assert res.steps[2].observation["selesai_sebelum"] == "2026-11-05T10:05:00+07:00"
    assert res.n_llm_calls == 3 and ret.queries == ["penanganan gangguan jaringan intranet lambat"]
    assert res.citations[0]["chunk_id"] == "sop-net-p001-c0001" and res.citations[0]["dokumen"] == "SOP Jaringan"
    assert "[Langkah 1] Thought" in format_trace(res)
    # alat yang ditawarkan ke model = 1 alat RAG + seluruh alat MCP
    mcp_tools = ["cek_status_tiket", "cari_tiket", "cek_status_layanan", "hitung_batas_sla", "buat_tiket", "update_status_tiket",
                 "tentukan_jalur_eskalasi", "cek_beban_teknisi", "tugaskan_teknisi", "cek_suku_cadang", "susun_jadwal_shift"]
    assert sorted(llm.calls[0]["tools"]) == sorted(["cari_dokumen", *mcp_tools])


def test_no_tool_for_smalltalk(tmp_db):
    res, llm, ret = solve([LLMTurn(text="Sama-sama!")])
    assert res.steps == [] and res.n_llm_calls == 1 and ret.queries == [] and res.grounding_ok


def test_self_correction_after_validation_error(tmp_db):
    def fix(history):
        err = history[-1].response["error"]
        assert "TKT-" in err and "pattern" in err.lower() or "match" in err.lower()   # galat memuat petunjuk format
        assert "errors.pydantic.dev" not in err                                      # URL noise dibuang
        return T(("cek_status_tiket", {"ticket_id": "TKT-0012"}))
    res, *_ = solve([T(("cek_status_tiket", {"ticket_id": "12"})), fix, LLMTurn(text="Tiket TKT-0012 tidak ditemukan.")])
    assert res.steps[0].is_error and not res.steps[1].is_error
    assert res.steps[1].observation["ditemukan"] is False and res.stopped_reason == "selesai"


def test_unknown_tool_becomes_error_observation(tmp_db):
    res, *_ = solve([T(("hapus_semua_tiket", {})), LLMTurn(text="Maaf, alat itu tidak ada.")])
    assert res.steps[0].is_error and "Unknown tool" in res.steps[0].observation["error"]


def test_loop_guard_blocks_duplicate_writes_and_forces_final(tmp_db):
    args = {"judul": "Wi-Fi gedung 7 mati", "deskripsi": "Sinyal hilang total sejak pagi.", "kategori": "jaringan", "prioritas": "tinggi", "pelapor": "pelapor-09"}
    db.ensure_db()
    n0 = ticket_count()
    res, llm, _ = solve([T(("buat_tiket", args)), T(("buat_tiket", args)), T(("buat_tiket", args)), LLMTurn(text="Tiket sudah dibuat.")])
    assert res.stopped_reason == "loop_berulang"
    assert ticket_count() == n0 + 1                                   # hanya satu tiket tercipta
    assert [s.cached for s in res.steps] == [False, True, True]
    assert llm.calls[-1]["allow_tools"] is False                      # finalisasi tanpa alat


def test_max_steps_forces_final(tmp_db):
    turns = [T(("cek_status_tiket", {"ticket_id": f"TKT-000{i}"})) for i in range(1, 6)] + [LLMTurn(text="Ringkasan sementara.")]
    res, llm, _ = solve(turns, max_steps=3)
    assert res.stopped_reason == "max_steps" and len(res.steps) == 3 and llm.calls[-1]["allow_tools"] is False


def test_consecutive_tool_errors_stop_the_loop(tmp_db):
    turns = [T(("cek_status_tiket", {"ticket_id": f"x{i}"})) for i in range(1, 6)] + [LLMTurn(text="Tidak bisa memperbaiki argumen.")]
    res, *_ = solve(turns, max_tool_errors=2)
    assert res.stopped_reason == "galat_alat_beruntun" and len(res.steps) == 3


def test_fabricated_citation_is_caught_and_corrected(tmp_db):
    res, llm, _ = solve([
        T(("cari_dokumen", {"kueri": "gangguan jaringan"})),
        LLMTurn(text="Periksa kabel [sumber: DOKUMEN-PALSU-p001-c0001]."),
        LLMTurn(text="Periksa kabel dan switch [sumber: sop-net-p001-c0001]."),
    ])
    assert res.grounding_ok and [s.kind for s in res.steps] == ["tool", "koreksi"]
    assert "Sitasi tidak sah" in res.steps[1].observation[0]
    assert [c["chunk_id"] for c in res.citations] == ["sop-net-p001-c0001"]


def test_uncorrected_fabrication_is_flagged_not_hidden(tmp_db):
    res, *_ = solve([
        T(("cari_dokumen", {"kueri": "gangguan jaringan"})),
        LLMTurn(text="Isi karangan [sumber: PALSU-p001-c0001]."),
        LLMTurn(text="Tetap karangan [sumber: PALSU-p001-c0001]."),
    ])
    assert res.grounding_ok is False and "Peringatan sistem" in res.answer and res.citations == []


def test_missing_citation_triggers_correction(tmp_db):
    res, *_ = solve([T(("cari_dokumen", {"kueri": "gangguan jaringan"})), LLMTurn(text="Periksa kabel."), LLMTurn(text="Periksa kabel [sumber: sop-net-p001-c0001].")])
    assert res.grounding_ok and res.steps[1].kind == "koreksi"


def test_safe_refusal_when_nothing_relevant(tmp_db):
    res, *_ = solve([
        T(("cari_dokumen", {"kueri": "resep rendang dan takaran bumbu"})),
        LLMTurn(text=f"{g.REFUSAL_MARKER} Informasi tersebut tidak ditemukan di basis pengetahuan Duktek."),
    ], hits=[chunk(sim=0.80)])
    obs = res.steps[0].observation
    assert obs["ditemukan"] is False and obs["kemiripan_tertinggi"] == 0.8
    assert res.refused and res.grounding_ok and g.REFUSAL_MARKER not in res.answer and res.citations == []


def test_answering_instead_of_refusing_is_corrected(tmp_db):
    res, *_ = solve([
        T(("cari_dokumen", {"kueri": "resep rendang"})),
        LLMTurn(text="Rendang dibuat dari daging sapi dan santan."),
        LLMTurn(text=f"{g.REFUSAL_MARKER} Tidak ditemukan di basis pengetahuan."),
    ], hits=[chunk(sim=0.5)])
    assert res.refused and res.grounding_ok and res.steps[1].kind == "koreksi"


def test_gate_decision_is_exposed_to_the_model_and_low_similarity_is_rejected(tmp_db):
    res, *_ = solve([T(("cari_dokumen", {"kueri": "gangguan jaringan"})), LLMTurn(text=f"{g.REFUSAL_MARKER} Tidak ditemukan.")],
                    hits=[chunk("a-p001-c0001", 0.70)])
    obs = res.steps[0].observation
    assert obs["ditemukan"] is False and "ambang" in obs["keputusan_gerbang"] and "SATU kali" in obs["saran"]


def test_reformulated_query_after_rejection_succeeds(tmp_db):
    """Koreksi diri pada retrieval: kueri pertama ditolak gerbang, kueri kedua (istilah teknis) berhasil."""
    class Flaky(FakeRetriever):
        def search(self, query, k=4):
            self.queries.append(query)
            if "troubleshooting" not in query:
                return SearchOutcome([], False, 0.80, 0.0, "similarity dense teratas 0.8000 < ambang 0.8171")
            return SearchOutcome([chunk("pc-p001-c0001", 0.86)], True, 0.86, 3.7, "lolos gerbang")

    async def go():
        async with Client(mcp_server.mcp) as c:
            llm = ScriptedLLM([T(("cari_dokumen", {"kueri": "pc mati total"})),
                               T(("cari_dokumen", {"kueri": "troubleshooting komputer tidak menyala"})),
                               LLMTurn(text="Periksa kabel daya [sumber: pc-p001-c0001].")])
            return await ReActAgent(llm, c, Flaky([])).run("PC saya tidak menyala")
    res = run(go())
    assert [s.observation["ditemukan"] for s in res.steps] == [False, True]
    assert res.grounding_ok and not res.refused and res.citations[0]["chunk_id"] == "pc-p001-c0001"


@pytest.mark.parametrize("args", [{"kueri": "ab"}, {"kueri": "gangguan jaringan", "jumlah": 99}, {"kueri": "gangguan jaringan", "jumlah": "2"}, {"kueri": 5}, {"kueri": "gangguan jaringan", "x": 1}, {}])
def test_cari_dokumen_validates_its_own_arguments(tmp_db, args):
    res, _, ret = solve([T(("cari_dokumen", args)), LLMTurn(text=f"{g.REFUSAL_MARKER} Tidak bisa mencari.")])
    assert res.steps[0].is_error and ret.queries == []


def test_empty_llm_output_is_reported(tmp_db):
    res, *_ = solve([LLMTurn(text="")])
    assert res.stopped_reason == "llm_kosong"


def test_serving_model_is_recorded(tmp_db):
    res, *_ = solve([LLMTurn(text="Halo", model_version="gemini-3.5-flash-lite")])
    assert res.models_used == ["gemini-3.5-flash-lite"]


def test_triage_flow_uses_peas_tools_in_sequence(tmp_db):
    """Alur PEAS: jalur eskalasi (M1) -> beban teknisi -> penugasan -> update status, semua lewat server MCP asli."""
    res, *_ = solve([
        T(("tentukan_jalur_eskalasi", {"unit": "hardware_lab"}), ("cek_beban_teknisi", {"unit": "hardware_lab"})),
        T(("tugaskan_teknisi", {"ticket_id": "TKT-0002", "unit": "hardware_lab"})),
        T(("update_status_tiket", {"ticket_id": "TKT-0002", "status_baru": "diproses"})),
        LLMTurn(text="TKT-0002 ditugaskan ke Citra (hardware lab) dan kini diproses; estimasi eskalasi 47 menit."),
    ])
    names = [s.action["name"] for s in res.steps]
    assert names == ["tentukan_jalur_eskalasi", "cek_beban_teknisi", "tugaskan_teknisi", "update_status_tiket"]
    assert res.steps[0].observation["total_menit"] == 47
    assert res.steps[2].observation["teknisi"] == "Citra" and res.steps[3].observation["status"] == "diproses"
    assert not any(s.is_error for s in res.steps) and res.grounding_ok


def test_self_correction_after_inactive_technician_error(tmp_db):
    def fix(history):
        err = history[-1].response["error"]
        assert "tidak aktif" in err and "Dewi" in err                    # galat memberi petunjuk perbaikan
        return T(("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Citra"], "tidak_malam": ["Citra"], "beda_shift": [["Andi", "Budi"]]}))
    res, *_ = solve([
        T(("susun_jadwal_shift", {"teknisi": ["Andi", "Budi", "Citra", "Dewi"], "tidak_malam": ["Citra"], "beda_shift": [["Andi", "Budi"]]})),
        fix,
        LLMTurn(text="Dewi sedang tidak aktif; jadwal untuk Andi, Budi, dan Citra sudah disusun."),
    ])
    assert res.steps[0].is_error and not res.steps[1].is_error and res.steps[1].observation["ada_solusi"] is True


def test_self_correction_after_illegal_status_transition(tmp_db):
    def fix(history):
        assert "Transisi sah dari baru: diproses" in history[-1].response["error"]
        return T(("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "diproses"}))
    res, *_ = solve([T(("update_status_tiket", {"ticket_id": "TKT-0007", "status_baru": "selesai"})), fix,
                     LLMTurn(text="Tiket belum bisa langsung selesai; sekarang berstatus diproses.")])
    assert res.steps[0].is_error and res.steps[1].observation["status"] == "diproses"
