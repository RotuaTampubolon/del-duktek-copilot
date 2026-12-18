"""Milestone 5, Tahap 2: CopilotService dengan server MCP ASLI (in-memory), LLM skrip, dan retriever palsu.

Membuktikan: isolasi sesi, gerbang persetujuan lewat layanan, penerjemahan galat, pemulihan koneksi MCP, dan kebersihan
papan status. TIDAK membuktikan kualitas Gemini atau retrieval e5 (itu diuji dengan scripts/m5_smoke.py di mesin pengguna).
"""
import asyncio

import pytest
from fastmcp import Client

from del_duktek_copilot.agent import db, mcp_server
from del_duktek_copilot.agent.agent_core import ApprovalDecision
from del_duktek_copilot.agent.llm import LLMTurn, ScriptedLLM, ToolCall
from del_duktek_copilot.app.config import AppConfig
from del_duktek_copilot.app.service import CopilotService, UnavailableRetriever, friendly_error
from del_duktek_copilot.knowledge_base.hybrid_search import Chunk, SearchOutcome

run = asyncio.run
CID = "sop-net-p001-c0001"
TICKET = dict(judul="Wi-Fi gedung 7 mati", deskripsi="Tidak ada sinyal sejak pagi di gedung 7.", kategori="jaringan", prioritas="tinggi", pelapor="Budi")


class FakeRetriever:
    def search(self, query, k=4):
        return SearchOutcome([Chunk(CID, "sop-net", "SOP Jaringan", 1, "Periksa kabel dan switch.", 0.9, extra={"source_file": "net.pdf"})], True, 0.9, 5.0, "ok")


def T(*calls, text=""):
    return LLMTurn(text=text, tool_calls=[ToolCall(n, a) for n, a in calls])


def cfg(**kw):
    return AppConfig(**{"approval_timeout_s": 5.0, "llm_timeout_s": 5.0, **kw})


def make(turns=None, llm=None, **kw):
    return CopilotService(cfg(**kw), llm=llm or ScriptedLLM(turns or [], stream_chunk=6), retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp),
                          log=lambda m: None)


async def drain(svc, sid, text):
    return [ev async for ev in svc.chat(sid, text)]


def kinds(events):
    return [e.type for e in events]


def ticket_count():
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]


# ---------------------------------------------------------------- jalur normal
def test_chat_streams_commits_the_turn_and_updates_health_and_board(tmp_db):
    async def go():
        svc = make([T(("cari_dokumen", {"kueri": "gangguan jaringan"}), text="Saya cari dokumennya."), LLMTurn(text=f"Periksa kabel [sumber: {CID}].")])
        sid = svc.new_session()
        ev = await drain(svc, sid, "jaringan mati?")
        return svc, sid, ev
    svc, sid, ev = run(go())
    assert kinds(ev)[-1] == "final" and "token" in kinds(ev) and "draft_reset" in kinds(ev)
    s = svc.sessions.get(sid)
    assert len(s.turns) == 1 and s.turns[0].sources[0]["chunk_id"] == CID and s.turns[0].sources[0]["teks"].startswith("Periksa kabel")
    assert any(x["type"] == "tool_end" for x in s.turns[0].trace)
    st = svc.status()
    assert svc.ready and all(v["ok"] for v in st["health"].values()) and st["tools"]["server"]["connected"]
    rag = next(t for t in st["tools"]["tools"] if t["name"] == "cari_dokumen")
    assert rag["calls"] == 1 and rag["status"] == "berhasil"
    assert len([t for t in st["tools"]["tools"] if t["group"] == "mcp"]) == 11


def test_two_sessions_do_not_leak_history_or_sources(tmp_db):
    async def go():
        llm = ScriptedLLM([T(("cari_dokumen", {"kueri": "gangguan jaringan"})), LLMTurn(text=f"A: kabel [sumber: {CID}]."),
                           LLMTurn(text=f"B memalsukan sumber A [sumber: {CID}]."), LLMTurn(text="Maaf. [TIDAK_DITEMUKAN] tidak ada.")])
        svc = CopilotService(cfg(max_history_turns=10), llm=llm, retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        a, b = svc.new_session(), svc.new_session()
        await drain(svc, a, "pertanyaan rahasia A")
        evb = await drain(svc, b, "pertanyaan B")
        return svc, a, b, evb, llm
    svc, a, b, evb, llm = run(go())
    assert llm.calls[2]["n_history"] == 1            # sesi B hanya melihat pertanyaannya sendiri, tanpa riwayat A
    assert "rahasia A" not in repr(llm.calls[2])
    res = next(e for e in evb if e.type == "final").data["result"]
    assert any("Sitasi tidak sah" in p for p in res.problems) is False  # setelah koreksi, jawaban B berupa penolakan yang sah
    assert svc.sessions.get(b).known_sources == {} and CID in svc.sessions.get(a).known_sources


def test_history_is_carried_within_a_session_and_trimmed(tmp_db):
    async def go():
        llm = ScriptedLLM([LLMTurn(text=f"jawab {i}") for i in range(4)])
        svc = CopilotService(cfg(max_history_turns=2), llm=llm, retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        sid = svc.new_session()
        for i in range(4):
            await drain(svc, sid, f"tanya {i}")
        return [c["n_history"] for c in llm.calls]
    assert run(go()) == [1, 3, 5, 5]


def test_concurrent_sessions_keep_their_own_context(tmp_db):
    class EchoLLM:
        async def generate(self, history, tools, system, allow_tools=True):
            await asyncio.sleep(0.05)
            texts = [m.text for m in history if m.role == "user"]
            return LLMTurn(text="gema: " + " | ".join(texts))

    async def go():
        svc = CopilotService(cfg(), llm=EchoLLM(), retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        ids = [svc.new_session() for _ in range(6)]
        async def talk(i, sid):
            outs = []
            for turn in range(2):
                ev = await drain(svc, sid, f"s{i}-t{turn}")
                outs.append(next(e for e in ev if e.type == "final").data["result"].answer)
            return outs
        return await asyncio.gather(*(talk(i, s) for i, s in enumerate(ids)))
    outs = run(go())
    for i, (o1, o2) in enumerate(outs):
        assert o1 == f"gema: s{i}-t0" and o2 == f"gema: s{i}-t0 | s{i}-t1"


# ---------------------------------------------------------------- masukan dan galat
def test_empty_and_oversized_input_become_error_events_without_calling_the_llm(tmp_db):
    async def go():
        llm = ScriptedLLM([])
        svc = CopilotService(cfg(max_input_chars=10), llm=llm, retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        sid = svc.new_session()
        return [e.data["kind"] for e in await drain(svc, sid, "   ")] + [e.data["kind"] for e in await drain(svc, sid, "x" * 11)], llm.calls
    k, calls = run(go())
    assert k == ["input_kosong", "input_terlalu_panjang"] and calls == []


@pytest.mark.parametrize("code,kind", [(429, "llm_quota"), (503, "llm_unavailable"), (401, "llm_auth"), (404, "llm_model")])
def test_llm_failures_are_translated_and_do_not_corrupt_the_session(tmp_db, code, kind):
    class CodeErr(Exception):
        def __init__(self, c):
            self.code = c

    class Failing:
        async def generate(self, *a, **k):
            raise CodeErr(code)

    async def go():
        svc = make(llm=Failing())
        sid = svc.new_session()
        ev = await drain(svc, sid, "halo")
        return svc, sid, ev
    svc, sid, ev = run(go())
    assert kinds(ev)[-1] == "error" and ev[-1].data["kind"] == kind
    assert svc.sessions.get(sid).turns == [] and not svc.sessions.get(sid).lock.locked()
    assert all(t["status"] != "berjalan" for t in svc.status()["tools"]["tools"])


def test_llm_timeout_is_reported(tmp_db):
    class Hanging:
        async def generate(self, *a, **k):
            await asyncio.sleep(5)
    ev = run((lambda: drain_new(make(llm=Hanging(), llm_timeout_s=0.1), "halo"))())
    assert ev[-1].data["kind"] == "llm_timeout"


async def drain_new(svc, text):
    return await drain(svc, svc.new_session(), text)


def test_friendly_error_never_leaks_internal_details():
    kind, msg = friendly_error(ValueError("sqlite3 path C:\\rahasia\\duktek.db"))
    assert kind == "tak_terduga" and "rahasia" not in msg and "sqlite" not in msg


def test_missing_api_key_is_reported_but_app_still_starts(tmp_db, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    async def go():
        svc = CopilotService(cfg(), retriever=FakeRetriever(), client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        return svc, await drain_new(svc, "halo")
    svc, ev = run(go())
    assert ev[-1].type == "error" and "GEMINI_API_KEY" in ev[-1].data["message"]
    assert svc.health["llm"]["ok"] is False and svc.health["mcp"]["ok"] is True and not svc.ready


def test_missing_index_degrades_gracefully_and_operational_tools_still_work(tmp_db, monkeypatch):
    import del_duktek_copilot.agent.factory as factory

    def boom(*a, **k):
        raise FileNotFoundError("indeks tidak ada")
    monkeypatch.setattr(factory, "build_retriever", boom)

    async def go():
        llm = ScriptedLLM([T(("cari_dokumen", {"kueri": "prosedur backup"})), T(("cek_status_tiket", {"ticket_id": "TKT-0003"})),
                           LLMTurn(text="[TIDAK_DITEMUKAN] Basis pengetahuan tidak tersedia. Tiket TKT-0003 berstatus diproses.")])
        svc = CopilotService(cfg(), llm=llm, client_factory=lambda: Client(mcp_server.mcp), log=lambda m: None)
        return svc, await drain_new(svc, "prosedur backup dan status TKT-0003")
    svc, ev = run(go())
    ends = [e.data for e in ev if e.type == "tool_end"]
    assert svc.health["retriever"]["ok"] is False and ev[-1].type == "final"
    assert ends[0]["name"] == "cari_dokumen" and ends[0]["outcome"] == "galat" and "tidak tersedia" in ends[0]["observation"]["error"]
    assert ends[1]["name"] == "cek_status_tiket" and ends[1]["outcome"] == "ok"
    assert isinstance(UnavailableRetriever("x"), UnavailableRetriever)


def test_same_session_cannot_run_two_messages_at_once(tmp_db):
    class Slow:
        async def generate(self, *a, **k):
            await asyncio.sleep(0.2)
            return LLMTurn(text="selesai")

    async def go():
        svc = make(llm=Slow())
        sid = svc.new_session()
        first = asyncio.create_task(drain(svc, sid, "satu"))
        await asyncio.sleep(0.05)
        second = await drain(svc, sid, "dua")
        return second, await first
    second, first = run(go())
    assert second[0].data["kind"] == "sesi_sibuk" and first[-1].type == "final"


# ---------------------------------------------------------------- persetujuan manusia lewat layanan
async def chat_with_decision(svc, sid, text, decision):
    out = []
    async for ev in svc.chat(sid, text):
        out.append(ev)
        if ev.type == "approval_required":
            assert svc.board.snapshot()["tools"]  # papan punya status menunggu
            assert svc.resolve_approval(sid, decision) is True
    return out


def test_approval_flow_approve_reject_and_stale_resolution(tmp_db):
    async def go():
        db.ensure_db(); before = ticket_count()
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Dibuat."), T(("buat_tiket", {**TICKET, "judul": "Wi-Fi gedung 8 mati"})), LLMTurn(text="Dibatalkan.")])
        sid = svc.new_session()
        ok = await chat_with_decision(svc, sid, "buat tiket", ApprovalDecision("approve"))
        after_ok = ticket_count()
        no = await chat_with_decision(svc, sid, "buat tiket lagi", ApprovalDecision("reject", reason="salah gedung"))
        return svc, sid, before, after_ok, ticket_count(), ok, no
    svc, sid, before, after_ok, after_no, ok, no = run(go())
    assert after_ok == before + 1 and after_no == after_ok
    assert [e.data["outcome"] for e in ok if e.type == "tool_end"] == ["ok"] and [e.data["outcome"] for e in no if e.type == "tool_end"] == ["ditolak_pengguna"]
    assert svc.resolve_approval(sid, ApprovalDecision("approve")) is False          # tidak ada yang menunggu
    assert svc.resolve_approval("sesi-lain", ApprovalDecision("approve")) is False


def test_approval_timeout_rejects_automatically(tmp_db):
    async def go():
        db.ensure_db(); before = ticket_count()
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Tidak dibuat.")], approval_timeout_s=0.1)
        ev = await drain_new(svc, "buat tiket")
        return before, ticket_count(), ev, svc
    before, after, ev, svc = run(go())
    assert after == before and next(e for e in ev if e.type == "tool_end").data["outcome"] == "ditolak_pengguna"
    assert tool_status(svc, "buat_tiket") != "menunggu_persetujuan"


def tool_status(svc, name):
    return next(t for t in svc.status()["tools"]["tools"] if t["name"] == name)["status"]


def test_cancelling_while_waiting_for_approval_releases_lock_and_board(tmp_db):
    async def go():
        db.ensure_db(); before = ticket_count()
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="x")])
        sid = svc.new_session()
        reached = asyncio.Event()

        async def consume():
            async for ev in svc.chat(sid, "buat tiket"):
                if ev.type == "approval_required":
                    reached.set()
        task = asyncio.create_task(consume())
        await asyncio.wait_for(reached.wait(), 5)
        assert tool_status(svc, "buat_tiket") == "menunggu_persetujuan" and svc.sessions.get(sid).pending is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return svc, sid, before
    svc, sid, before = run(go())
    s = svc.sessions.get(sid)
    assert not s.lock.locked() and s.pending is None and s.turns == [] and ticket_count() == before
    assert tool_status(svc, "buat_tiket") != "menunggu_persetujuan"


def test_require_approval_false_runs_writes_directly(tmp_db):
    async def go():
        db.ensure_db(); before = ticket_count()
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Dibuat.")], require_approval=False)
        ev = await drain_new(svc, "buat tiket")
        return before, ticket_count(), ev
    before, after, ev = run(go())
    assert after == before + 1 and "approval_required" in kinds(ev)   # peristiwa tetap ada; hanya tidak menunggu manusia


# ---------------------------------------------------------------- koneksi MCP
def test_mcp_connection_loss_is_recovered_before_the_next_message(tmp_db):
    async def go():
        svc = make([LLMTurn(text="satu"), T(("cek_status_tiket", {"ticket_id": "TKT-0003"})), LLMTurn(text="Tiket diproses.")])
        sid = svc.new_session()
        await drain(svc, sid, "pertama")
        await svc._client.__aexit__(None, None, None)       # simulasi koneksi putus
        assert not svc._client.is_connected()
        ev = await drain(svc, sid, "kedua")
        return svc, ev
    svc, ev = run(go())
    assert ev[-1].type == "final" and next(e for e in ev if e.type == "tool_end").data["outcome"] == "ok"
    assert svc.board.snapshot()["server"]["connected"] is True and svc.board.snapshot()["server"]["reconnects"] >= 1


def test_board_is_clean_of_user_content_after_chat(tmp_db):
    async def go():
        svc = make([T(("cek_status_tiket", {"ticket_id": "TKT-0003"}), text="alasan rahasia"), LLMTurn(text="selesai")])
        await drain_new(svc, "cek TKT-0003 milik budi")
        return repr(svc.status())
    dump = run(go())
    assert "TKT-0003" not in dump and "budi" not in dump and "rahasia" not in dump
