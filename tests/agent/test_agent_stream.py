"""Milestone 5, Tahap 1: aliran peristiwa, streaming token, multi-turn, panel sumber, dan gerbang persetujuan manusia.

Seperti test_agent.py: server MCP ASLI (in-memory) dan LLM skrip deterministik. Ini membuktikan mekanika orkestrasi,
BUKAN kualitas Gemini (itu diuji dengan kunci API asli di mesin pengguna).
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastmcp import Client

from del_duktek_copilot.agent import db, mcp_server
from del_duktek_copilot.agent.agent_core import (
    ApprovalDecision, ApprovalRequest, LLMTimeoutError, ReActAgent, turn_messages,
)
from del_duktek_copilot.agent.llm import GeminiLLM, LLMTurn, Message, ScriptedLLM, ToolCall
from del_duktek_copilot.knowledge_base.hybrid_search import Chunk, SearchOutcome

run = asyncio.run


def chunk(cid="sop-net-p001-c0001", sim=0.9):
    return Chunk(cid, "sop-net", "SOP Jaringan", 3, "Periksa kabel, switch, dan access point.", sim,
                 status_sumber="referensi eksternal, bukan SOP resmi IT Del", extra={"source_file": "net.pdf", "category": "jaringan"})


class FakeRetriever:
    def __init__(self, hits=None):
        self.hits = hits if hits is not None else [chunk()]

    def search(self, query, k=4):
        return SearchOutcome(self.hits[:k], True, 0.9, 5.0, "lolos gerbang")


def T(*calls, text="", thoughts=""):
    return LLMTurn(text=text, thoughts=thoughts, tool_calls=[ToolCall(n, a) for n, a in calls])


async def collect(agent, q, **kw):
    return [ev async for ev in agent.run_stream(q, **kw)]


def with_agent(turns, scenario, stream_chunk=0, retriever=None, **kw):
    async def go():
        async with Client(mcp_server.mcp) as c:
            llm = ScriptedLLM(turns, stream_chunk=stream_chunk)
            agent = ReActAgent(llm, c, retriever or FakeRetriever(), **kw)
            return await scenario(agent, llm)
    return run(go())


def types_of(events):
    return [e.type for e in events]


# ---------------------------------------------------------------- streaming dan urutan peristiwa
def test_streaming_emits_incremental_tokens_then_final(tmp_db):
    events = with_agent([LLMTurn(text="Halo, ada yang bisa dibantu?")], lambda a, l: collect(a, "hai"), stream_chunk=5)
    toks = [e.data["text"] for e in events if e.type == "token"]
    assert len(toks) > 1 and "".join(toks) == "Halo, ada yang bisa dibantu?"
    assert types_of(events)[0] == "llm_start" and types_of(events)[-1] == "final"
    assert events[-1].data["result"].answer == "Halo, ada yang bisa dibantu?"


def test_non_streaming_llm_falls_back_to_single_token(tmp_db):
    events = with_agent([LLMTurn(text="Sama-sama!")], lambda a, l: collect(a, "terima kasih"))
    assert [e.data["text"] for e in events if e.type == "token"] == ["Sama-sama!"]


def test_tool_turn_resets_draft_and_reports_rationale_without_private_thoughts(tmp_db):
    turns = [T(("cek_status_tiket", {"ticket_id": "TKT-0003"}), text="Saya cek status tiketnya dulu.", thoughts="RAHASIA-PEMIKIRAN-INTERNAL"),
             LLMTurn(text="Tiket TKT-0003 berstatus diproses.")]
    events = with_agent(turns, lambda a, l: collect(a, "status TKT-0003?"), stream_chunk=6)
    seq = types_of(events)
    assert seq.index("draft_reset") < seq.index("tool_start") < seq.index("tool_end") < seq.index("final")
    start = next(e for e in events if e.type == "tool_start")
    assert start.data["rationale"] == "Saya cek status tiketnya dulu." and start.data["read_only"] is True
    end = next(e for e in events if e.type == "tool_end")
    assert end.data["outcome"] == "ok" and end.data["observation"]["status"] == "diproses" and end.data["latency_s"] >= 0
    # ringkasan pemikiran internal tidak boleh bocor ke peristiwa mana pun yang menuju UI
    assert "RAHASIA" not in repr([e.data for e in events if e.type != "final"])


def test_tool_error_is_reported_as_galat_outcome(tmp_db):
    turns = [T(("cek_status_tiket", {"ticket_id": "salah"})), LLMTurn(text="Format ID salah.")]
    events = with_agent(turns, lambda a, l: collect(a, "cek"))
    end = next(e for e in events if e.type == "tool_end")
    assert end.data["outcome"] == "galat" and end.data["ok"] is False and "error" in end.data["observation"]


def test_grounding_correction_event_then_corrected_final(tmp_db):
    turns = [T(("cari_dokumen", {"kueri": "gangguan jaringan"})),
             LLMTurn(text="Periksa kabel. [sumber: id-karangan]"),
             LLMTurn(text="Periksa kabel [sumber: sop-net-p001-c0001].")]
    events = with_agent(turns, lambda a, l: collect(a, "jaringan mati?"), stream_chunk=8)
    corr = [e for e in events if e.type == "grounding_correction"]
    assert len(corr) == 1 and "id-karangan" in corr[0].data["problems"][0]
    assert events[-1].data["result"].grounding_ok is True


# ---------------------------------------------------------------- panel sumber
def test_citations_carry_text_and_metadata_for_the_sources_panel(tmp_db):
    turns = [T(("cari_dokumen", {"kueri": "gangguan jaringan"})), LLMTurn(text="Periksa kabel [sumber: sop-net-p001-c0001].")]
    res = with_agent(turns, lambda a, l: a.run("jaringan mati?"))
    c = res.citations[0]
    assert c["teks"].startswith("Periksa kabel") and c["halaman"] == 3 and c["meta"]["source_file"] == "net.pdf"
    import json
    assert "clean_answer" not in res.to_json() and json.dumps(res.to_json(), ensure_ascii=False)  # tetap dapat diserialisasi


# ---------------------------------------------------------------- multi-turn
def test_history_is_sent_to_the_llm_and_prior_citations_stay_valid(tmp_db):
    async def scenario(agent, llm):
        r1 = await agent.run("Bagaimana menangani jaringan mati?")
        hist = turn_messages("Bagaimana menangani jaringan mati?", r1)
        known = {c["chunk_id"]: c for c in r1.citations}
        r2 = await agent.run("Ulangi ringkas, sebutkan sumbernya.", history=hist, known_sources=known)
        return r1, r2, llm
    turns = [T(("cari_dokumen", {"kueri": "jaringan mati"})), LLMTurn(text="Periksa kabel [sumber: sop-net-p001-c0001]."),
             LLMTurn(text="Cek kabel saja [sumber: sop-net-p001-c0001].")]
    r1, r2, llm = with_agent(turns, scenario)
    assert r2.grounding_ok and r2.stopped_reason == "selesai" and r2.n_llm_calls == 1
    # giliran 2 membawa 2 pesan riwayat + pertanyaan baru
    assert llm.calls[-1]["n_history"] == 3
    assert r2.citations[0]["chunk_id"] == "sop-net-p001-c0001"


def test_without_history_a_prior_citation_is_rejected(tmp_db):
    """Isolasi sesi pada tingkat agen: sesi baru tidak mewarisi sumber sesi lain."""
    turns = [LLMTurn(text="Cek kabel [sumber: sop-net-p001-c0001]."), LLMTurn(text="Maaf. [TIDAK_DITEMUKAN] tidak ada sumber.")]
    res = with_agent(turns, lambda a, l: a.run("ulangi"), max_grounding_retries=0)
    assert not res.grounding_ok and "sop-net-p001-c0001" in res.problems[0]


def test_smalltalk_after_rag_turn_needs_no_citation(tmp_db):
    async def scenario(agent, llm):
        r1 = await agent.run("prosedur jaringan?")
        known = {c["chunk_id"]: c for c in r1.citations}
        return await agent.run("terima kasih!", history=turn_messages("prosedur jaringan?", r1), known_sources=known)
    turns = [T(("cari_dokumen", {"kueri": "prosedur jaringan"})), LLMTurn(text="Periksa kabel [sumber: sop-net-p001-c0001]."), LLMTurn(text="Sama-sama!")]
    res = with_agent(turns, scenario)
    assert res.grounding_ok and res.citations == []


def test_turn_messages_store_answer_without_system_warning(tmp_db):
    turns = [LLMTurn(text="Cek kabel [sumber: tidak-ada]."), LLMTurn(text="Cek kabel [sumber: tidak-ada].")]
    res = with_agent(turns, lambda a, l: a.run("x"), max_grounding_retries=1)
    assert "Peringatan sistem" in res.answer and not res.grounding_ok
    msgs = turn_messages("x", res)
    assert [m.role for m in msgs] == ["user", "model"] and "Peringatan sistem" not in msgs[1].text


# ---------------------------------------------------------------- human-in-the-loop
NEW_TICKET = dict(judul="Wi-Fi gedung 7 mati", deskripsi="Tidak ada sinyal sejak pagi di gedung 7.", kategori="jaringan",
                  prioritas="tinggi", pelapor="Budi")


def ticket_count():
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]


def approver_of(decision, log):
    async def approver(req: ApprovalRequest):
        log.append(req)
        return decision
    return approver


def test_write_tool_waits_for_approval_and_executes_when_approved(tmp_db):
    log: list = []
    turns = [T(("buat_tiket", NEW_TICKET), text="Saya buatkan tiketnya."), LLMTurn(text="Tiket sudah dibuat.")]
    before = (db.ensure_db(), ticket_count())[1]
    events = with_agent(turns, lambda a, l: collect(a, "buat tiket", approver=approver_of(ApprovalDecision("approve"), log)))
    seq = types_of(events)
    assert seq.index("approval_required") < seq.index("tool_start") < seq.index("tool_end")
    assert [r.name for r in log] == ["buat_tiket"] and ticket_count() == before + 1
    assert next(e for e in events if e.type == "tool_end").data["outcome"] == "ok"


def test_rejected_write_changes_nothing_and_tells_the_model(tmp_db):
    log: list = []
    turns = [T(("buat_tiket", NEW_TICKET)), LLMTurn(text="Baik, tiket tidak dibuat. Apa yang ingin diubah?")]
    before = (db.ensure_db(), ticket_count())[1]
    events = with_agent(turns, lambda a, l: collect(a, "buat tiket", approver=approver_of(ApprovalDecision("reject", reason="prioritas salah"), log)))
    end = next(e for e in events if e.type == "tool_end")
    assert ticket_count() == before and end.data["outcome"] == "ditolak_pengguna" and end.data["ok"] is True
    assert end.data["observation"]["alasan_pengguna"] == "prioritas salah"
    pesan = end.data["observation"]["pesan"]
    assert "PENGGUNA sendiri yang menolak" in pesan and "bukan sistem" in pesan and "tidak ada data yang diubah" in pesan
    assert events[-1].data["result"].stopped_reason == "selesai"


def test_edited_arguments_are_what_actually_runs(tmp_db):
    edited = {**NEW_TICKET, "prioritas": "kritis"}
    turns = [T(("buat_tiket", NEW_TICKET)), LLMTurn(text="Selesai.")]
    events = with_agent(turns, lambda a, l: collect(a, "buat", approver=approver_of(ApprovalDecision("edit", args=edited), [])))
    end = next(e for e in events if e.type == "tool_end")
    assert end.data["outcome"] == "ok" and end.data["observation"]["dibuat"] is True
    with db.connect() as conn:   # bukti bahwa argumen hasil suntingan manusia yang tersimpan, bukan argumen asli model
        assert conn.execute("SELECT prioritas FROM tickets WHERE id = ?", (end.data["observation"]["id"],)).fetchone()[0] == "kritis"
    assert next(e for e in events if e.type == "tool_start").data["args"]["prioritas"] == "kritis"


def test_model_is_told_which_arguments_ran_when_the_user_edited_them(tmp_db):
    edited = {**NEW_TICKET, "judul": "Judul hasil sunting pengguna"}
    seen: list = []

    def final(history):
        seen.append(history[-1])
        return LLMTurn(text="Selesai.")
    turns = [T(("buat_tiket", NEW_TICKET)), final]
    with_agent(turns, lambda a, l: collect(a, "buat", approver=approver_of(ApprovalDecision("edit", args=edited), [])))
    resp = seen[0].response
    assert resp["disunting_pengguna"] is True and resp["argumen_yang_dijalankan"]["judul"] == "Judul hasil sunting pengguna"
    assert resp["output"]["dibuat"] is True

    seen.clear()                                             # disetujui apa adanya: tidak ada catatan sunting
    with_agent([T(("buat_tiket", NEW_TICKET)), final], lambda a, l: collect(a, "buat", approver=approver_of(ApprovalDecision("approve"), [])))
    assert "disunting_pengguna" not in seen[0].response


def test_read_only_tools_never_ask_for_approval(tmp_db):
    log: list = []
    turns = [T(("cek_status_tiket", {"ticket_id": "TKT-0003"}), ("cari_dokumen", {"kueri": "gangguan jaringan"})),
             LLMTurn(text="Tiket diproses. Periksa kabel [sumber: sop-net-p001-c0001].")]
    events = with_agent(turns, lambda a, l: collect(a, "q", approver=approver_of(ApprovalDecision("reject"), log)))
    assert log == [] and "approval_required" not in types_of(events)


def test_without_approver_behaviour_is_unchanged_from_milestone4(tmp_db):
    turns = [T(("buat_tiket", NEW_TICKET)), LLMTurn(text="Dibuat.")]
    before = (db.ensure_db(), ticket_count())[1]
    events = with_agent(turns, lambda a, l: collect(a, "buat"))
    assert "approval_required" not in types_of(events) and ticket_count() == before + 1


def test_tool_specs_expose_read_only_flag_from_mcp_annotations(tmp_db):
    async def scenario(agent, llm):
        return {t.name: t.read_only for t in await agent.tool_specs()}
    flags = with_agent([], scenario)
    assert flags["cari_dokumen"] and flags["cek_status_tiket"] and flags["susun_jadwal_shift"]
    assert not any(flags[n] for n in ("buat_tiket", "update_status_tiket", "tugaskan_teknisi"))


# ---------------------------------------------------------------- ketahanan
def test_llm_timeout_raises_a_clear_error(tmp_db):
    class Hanging:
        async def generate(self, *a, **k):
            await asyncio.sleep(5)

    async def go():
        async with Client(mcp_server.mcp) as c:
            await ReActAgent(Hanging(), c, FakeRetriever(), llm_timeout_s=0.1).run("hai")
    with pytest.raises(LLMTimeoutError):
        run(go())


def test_concurrent_runs_do_not_share_state(tmp_db):
    async def go():
        async with Client(mcp_server.mcp) as c:
            a1 = ReActAgent(ScriptedLLM([T(("cari_dokumen", {"kueri": "gangguan jaringan"})), LLMTurn(text="A [sumber: sop-net-p001-c0001].")], stream_chunk=3), c, FakeRetriever())
            a2 = ReActAgent(ScriptedLLM([LLMTurn(text="B tanpa alat.")], stream_chunk=3), c, FakeRetriever())
            return await asyncio.gather(a1.run("satu"), a2.run("dua"))
    r1, r2 = run(go())
    assert r1.citations and not r2.citations and r2.answer == "B tanpa alat." and r2.steps == []


# ---------------------------------------------------------------- adapter Gemini streaming (klien palsu, bukan API asli)
def _resp(parts, model="gemini-test", finish=None):
    return SimpleNamespace(model_version=model, candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts), finish_reason=finish)])


def _text(t, thought=False):
    return SimpleNamespace(text=t, thought=thought, function_call=None, thought_signature=None)


def _fcall(name, args):
    return SimpleNamespace(text=None, thought=False, function_call=SimpleNamespace(name=name, args=args, id=None), thought_signature="sig")


class FakeClient:
    def __init__(self, scripts):
        self.scripts, self.n = list(scripts), 0
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._gen))

    async def _gen(self, **kw):
        self.n += 1
        item = self.scripts.pop(0)

        async def aiter():
            for x in item:
                if isinstance(x, Exception):
                    raise x
                yield x
        return aiter()


class CodeErr(Exception):
    def __init__(self, code):
        self.code = code


async def drain(llm):
    out = [x async for x in llm.generate_stream([Message("user", text="hai")], [], "sys")]
    return [p for k, p in out if k == "delta"], next(p for k, p in out if k == "turn")


def test_gemini_stream_yields_text_deltas_hides_thoughts_and_merges_text():
    llm = GeminiLLM(client=FakeClient([[_resp([_text("rahasia", thought=True)]), _resp([_text("Halo ")]), _resp([_text("dunia")], finish="STOP")]]))
    deltas, turn = run(drain(llm))
    assert deltas == ["Halo ", "dunia"] and turn.text == "Halo dunia" and turn.thoughts == "rahasia" and turn.model_version == "gemini-test"
    assert [p.text for p in turn.raw.parts if not p.thought] == ["Halo dunia"]


def test_gemini_stream_collects_function_calls():
    llm = GeminiLLM(client=FakeClient([[_resp([_text("Saya cek dulu.")]), _resp([_fcall("cek_status_tiket", {"ticket_id": "TKT-0003"})])]]))
    deltas, turn = run(drain(llm))
    assert deltas == ["Saya cek dulu."] and turn.text == "Saya cek dulu."
    assert [(c.name, c.args) for c in turn.tool_calls] == [("cek_status_tiket", {"ticket_id": "TKT-0003"})]


def test_gemini_stream_retries_only_before_any_text_was_streamed():
    ok = [_resp([_text("Berhasil")])]
    llm = GeminiLLM(client=FakeClient([[CodeErr(503)], ok]), backoff_s=0)
    deltas, turn = run(drain(llm))
    assert deltas == ["Berhasil"] and llm.client.n == 2

    broken = GeminiLLM(client=FakeClient([[_resp([_text("Sebagian ")]), CodeErr(503)], ok]), backoff_s=0)
    with pytest.raises(CodeErr):
        run(drain(broken))
    assert broken.client.n == 1   # tidak diulang: pengguna sudah melihat teks parsial


# ---------------------------------------------------------------- aturan D: klaim berbasis dokumen tanpa pencarian
S12_RUN5_ASLI = ("Untuk mengubah status tiket TKT-0007 menjadi selesai, kita perlu memeriksa aturan transisi status tiket yang sah terlebih dahulu "
                 "melalui basis pengetahuan. Bagaimana status tiket saat ini? Berdasarkan SOP, transisi status yang sah adalah dari 'baru' ke 'diproses', "
                 "lalu dari 'diproses' ke 'menunggu_pengguna' atau 'selesai'.")


def test_rule_d_flags_the_real_s12_run5_answer_from_milestone4():
    """Teks ini diambil apa adanya dari docs/m4/run5/S12.json: pada M4 ia lolos (grounding_ok=True) padahal tanpa pencarian."""
    from del_duktek_copilot.agent import grounding as g
    rep = g.verify_answer(S12_RUN5_ASLI, set(), rag_called=False, operational_data_used=False)
    assert not rep.ok and rep.needs_search and "cari_dokumen tidak dipanggil" in rep.problems[0]
    assert "cari_dokumen" in g.correction_message(rep) and "Jangan memanggil alat lagi" not in g.correction_message(rep)


@pytest.mark.parametrize("text,rag,cited", [
    ("Menurut data tiket, statusnya diproses.", False, False),         # data operasional, bukan klaim dokumen
    ("Prosedurnya sederhana: cek kabel.", False, False),                 # kata prosedur saja tidak cukup
    ("Berdasarkan SOP, periksa kabel [sumber: a-p001-c0001].", True, True),   # ada sitasi sah
    ("[TIDAK_DITEMUKAN] Tidak ada dokumen yang memuat prosedur itu.", False, False),
])
def test_rule_d_has_no_false_positive_on_legitimate_answers(text, rag, cited):
    from del_duktek_copilot.agent import grounding as g
    rep = g.verify_answer(text, {"a-p001-c0001"} if cited else set(), rag_called=rag, operational_data_used=not rag)
    assert rep.ok and not rep.needs_search


def test_rule_d_makes_the_agent_search_then_answer_with_citation(tmp_db):
    turns = [LLMTurn(text=S12_RUN5_ASLI),
             T(("cari_dokumen", {"kueri": "aturan transisi status tiket"})),
             LLMTurn(text="Berdasarkan SOP, periksa kabel [sumber: sop-net-p001-c0001].")]
    events = with_agent(turns, lambda a, l: collect(a, "ubah status TKT-0007 ke selesai"))
    res = events[-1].data["result"]
    assert "grounding_correction" in types_of(events) and res.grounding_ok and res.citations[0]["chunk_id"] == "sop-net-p001-c0001"
    assert [s.action["name"] for s in res.steps if s.action] == ["cari_dokumen"]


class ModelRecordingClient(FakeClient):
    def __init__(self, scripts):
        super().__init__(scripts)
        self.models: list = []

    async def _gen(self, **kw):
        self.models.append(kw.get("model"))
        return await super()._gen(**kw)


def test_gemini_stream_switches_to_fallback_model_before_any_text_is_shown():
    ok = [_resp([_text("Dari cadangan")])]
    llm = GeminiLLM(client=ModelRecordingClient([[CodeErr(503)]] * 4 + [ok]), model="utama", fallback_model="cadangan", backoff_s=0, max_retries=3)
    deltas, turn = run(drain(llm))
    assert deltas == ["Dari cadangan"] and llm.client.models == ["utama"] * 4 + ["cadangan"]

    broken = GeminiLLM(client=ModelRecordingClient([[_resp([_text("Sebagian ")]), CodeErr(503)], ok]), model="utama", fallback_model="cadangan", backoff_s=0)
    with pytest.raises(CodeErr):
        run(drain(broken))
    assert broken.client.models == ["utama"]   # teks parsial sudah tampil: tidak beralih model
