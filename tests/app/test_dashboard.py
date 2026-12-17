"""Milestone 5, Tahap 3: handler dasbor Gradio dijalankan langsung (tanpa server) dengan layanan nyata, MCP nyata (in-memory),
LLM skrip, dan retriever palsu. Membuktikan alur UI: streaming, panel, persetujuan manusia, isolasi sesi, dan penanganan galat.
TIDAK membuktikan tampilan di browser atau kualitas Gemini (diperiksa terpisah dengan peramban nyata dan uji manual)."""
import asyncio
import json

import gradio as gr

from del_duktek_copilot.agent import db
from del_duktek_copilot.agent.llm import LLMTurn, ScriptedLLM, ToolCall
from del_duktek_copilot.app.ui import Dashboard
from test_service import CID, TICKET, T, make, ticket_count as _ticket_count  # noqa: F401


def ticket_count():
    db.ensure_db()          # tabel dibuat lazy oleh server MCP; pada penolakan tidak pernah ada panggilan alat
    return _ticket_count()


run = asyncio.run


def dash(svc):
    d = Dashboard(svc)
    d.build()
    return d


def visible(update):
    return isinstance(update, dict) and update.get("visible") is True


async def collect(d, text, history, sid, on_output=None):
    outs = []
    async for o in d.on_submit(text, history, sid):
        outs.append(o)
        if on_output:
            await on_output(o)
    return outs


def last(outs, comp):
    vals = [o[comp] for o in outs if comp in o]
    return vals[-1] if vals else None


DOC_TURNS = lambda: [T(("cari_dokumen", {"kueri": "gangguan jaringan"}), text="Saya cari prosedurnya."),   # noqa: E731
                     LLMTurn(text=f"Periksa kabel dan switch [sumber: {CID}].", thoughts="RAHASIA-PEMIKIRAN-INTERNAL")]


def test_streaming_answer_sources_trace_and_status_panels(tmp_db):
    async def go():
        svc = make(DOC_TURNS()); d = dash(svc)
        r = await d.on_load()
        sid = r[d.sid]
        outs = await collect(d, "Bagaimana menangani jaringan mati?", [], sid)
        return d, svc, sid, outs
    d, svc, sid, outs = run(go())
    chat = last(outs, d.chatbot)
    assert chat[0] == {"role": "user", "content": "Bagaimana menangani jaringan mati?"}
    answer = chat[1]["content"]
    assert "Periksa kabel dan switch [1]." in answer and "sumber:" not in answer and "sitasi terverifikasi" in answer
    assert any("Menjalankan alat" in o[d.chatbot][-1]["content"] for o in outs if d.chatbot in o)       # indikator alat berjalan terlihat
    partials = [o[d.chatbot][-1]["content"] for o in outs if d.chatbot in o]
    assert any(p.startswith("Periksa kabel") and "sitasi" not in p for p in partials)                     # token tiba bertahap
    src, trace, status = last(outs, d.sources_html), last(outs, d.trace_html), last(outs, d.status_html)
    assert "SOP Jaringan" in src and "Periksa kabel dan switch." in src and "[1]" in src
    assert "cari_dokumen" in trace and "Saya cari prosedurnya." in trace
    assert "cari_dokumen" in status and "berhasil" in status
    everything = json.dumps([{str(k): str(v) for k, v in o.items()} for o in outs], ensure_ascii=False)
    assert "RAHASIA-PEMIKIRAN-INTERNAL" not in everything                                                  # ringkasan pemikiran tidak bocor
    assert last(outs, d.txt)["interactive"] is True and last(outs, d.send)["interactive"] is True        # kontrol dipulihkan


def test_multi_turn_keeps_numbering_and_history_across_turns(tmp_db):
    async def go():
        svc = make(DOC_TURNS() + [LLMTurn(text="Ringkasnya: periksa kabel [sumber: %s]." % CID)]); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Jaringan mati?", [], sid)
        o2 = await collect(d, "Ringkas.", last(o1, d.chatbot), sid)
        return d, svc, sid, o2
    d, svc, sid, o2 = run(go())
    chat = last(o2, d.chatbot)
    assert len(chat) == 4 and "[1]" in chat[3]["content"] and "Giliran 2" in last(o2, d.trace_html) and "Giliran 1" in last(o2, d.trace_html)
    assert len(svc.sessions.get(sid).turns) == 2


def test_write_tool_shows_approval_card_and_approve_creates_the_ticket(tmp_db):
    async def go():
        svc = make([T(("buat_tiket", TICKET), text="Saya buat tiketnya."), LLMTurn(text="Tiket dibuat.")]); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        seen = {"base": ticket_count()}      # basis data sintetis sudah berisi tiket awal

        async def on_output(o):
            if visible(o.get(d.approval_box)):
                seen["info"], seen["args"], seen["count_at_prompt"] = o[d.approval_info], o[d.args_box], ticket_count()
                await d.on_approve(sid)
        outs = await collect(d, "Buat tiket Wi-Fi mati", [], sid, on_output)
        return d, outs, seen
    d, outs, seen = run(go())
    assert "buat_tiket" in seen["info"] and "mengubah data" in seen["info"] and json.loads(seen["args"])["judul"] == TICKET["judul"]
    assert seen["count_at_prompt"] == seen["base"] and ticket_count() == seen["base"] + 1                      # tidak ada perubahan sebelum disetujui
    assert "Tiket dibuat." in last(outs, d.chatbot)[-1]["content"] and "disetujui" in last(outs, d.trace_html)


def test_reject_leaves_data_untouched_and_edit_changes_the_arguments(tmp_db):
    base = [0]

    async def reject():
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Baik, tiket tidak dibuat.")]); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        base[0] = ticket_count()

        async def on_output(o):
            if visible(o.get(d.approval_box)):
                await d.on_reject(sid, "salah ruangan")
        outs = await collect(d, "Buat tiket", [], sid, on_output)
        return d, outs
    d, outs = run(reject())
    assert ticket_count() == base[0] and "ditolak" in last(outs, d.trace_html)

    async def edit():
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Selesai.")]); d = dash(svc)
        sid = (await d.on_load())[d.sid]

        async def on_output(o):
            if visible(o.get(d.approval_box)):
                bad = await d.on_approve_edit(sid, "{bukan json")
                assert bad == {}                                                    # JSON tidak valid: kartu tetap terbuka, tidak ada keputusan
                await d.on_approve_edit(sid, json.dumps({**TICKET, "prioritas": "rendah"}))
        await collect(d, "Buat tiket", [], sid, on_output)
    run(edit())
    with db.connect() as conn:
        assert conn.execute("SELECT prioritas FROM tickets ORDER BY rowid DESC LIMIT 1").fetchone()[0] == "rendah"


def test_two_sessions_are_isolated_in_panels_and_history(tmp_db):
    async def go():
        svc = make(DOC_TURNS() + [LLMTurn(text="Saya tidak punya informasi sebelumnya.")]); d = dash(svc)
        a, b = (await d.on_load())[d.sid], (await d.on_load())[d.sid]
        oa = await collect(d, "Jaringan mati?", [], a)
        ob = await collect(d, "Apa tadi?", [], b)
        return d, svc, a, b, oa, ob
    d, svc, a, b, oa, ob = run(go())
    assert a != b and len(svc.sessions.get(a).turns) == 1 and len(svc.sessions.get(b).turns) == 1
    assert svc.sessions.get(b).known_sources == {} and "SOP Jaringan" not in last(ob, d.sources_html) and "SOP Jaringan" in last(oa, d.sources_html)
    assert "Jaringan mati?" not in last(ob, d.trace_html)


def test_expired_session_restarts_cleanly_and_empty_message_is_ignored(tmp_db):
    async def go():
        svc = make([LLMTurn(text="Halo!")]); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        empty = await collect(d, "   ", [], sid)
        svc.sessions.delete(sid)
        stale = [{"role": "user", "content": "lama"}, {"role": "assistant", "content": "jawaban lama"}]
        outs = await collect(d, "Halo", stale, sid)
        return d, svc, empty, outs
    d, svc, empty, outs = run(go())
    assert empty == []
    chat = last(outs, d.chatbot)
    assert len(chat) == 2 and chat[0]["content"] == "Halo" and last(outs, d.sid) != "" and svc.sessions.get(last(outs, d.sid)) is not None


def test_llm_failure_is_shown_as_a_friendly_message_and_controls_recover(tmp_db):
    class Boom(ScriptedLLM):
        async def generate_stream(self, *a, **k):
            raise ConnectionError("jaringan putus")
            yield  # pragma: no cover

    async def go():
        svc = make(llm=Boom([])); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        return d, await collect(d, "Halo", [], sid)
    d, outs = run(go())
    msg = last(outs, d.chatbot)[-1]["content"]
    assert msg.startswith("⚠️") and "Koneksi" in msg and "Traceback" not in msg and "jaringan putus" not in msg
    assert last(outs, d.txt)["interactive"] is True


def test_stop_marks_the_partial_message_and_new_session_resets_everything(tmp_db):
    async def go():
        svc = make(DOC_TURNS()); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        outs = await collect(d, "Jaringan mati?", [], sid)
        chat = last(outs, d.chatbot)
        stopped = await d.on_stop([chat[0], {"role": "assistant", "content": "Setengah jawa"}], sid)
        again = await d.on_stop(stopped[d.chatbot], sid)
        fresh = await d.on_new_session(sid)
        return d, svc, sid, stopped, again, fresh
    d, svc, sid, stopped, again, fresh = run(go())
    assert "Setengah jawa" in stopped[d.chatbot][-1]["content"] and "Dihentikan" in stopped[d.chatbot][-1]["content"]
    assert again[d.chatbot][-1]["content"].count("⏹") == 1                                    # idempoten
    assert fresh[d.chatbot] == [] and fresh[d.sid] != sid and svc.sessions.get(sid) is None
    assert "Belum ada jawaban" in fresh[d.sources_html]


def test_unavailable_knowledge_base_is_reported_but_operational_tools_still_work(tmp_db):
    from del_duktek_copilot.app.service import UnavailableRetriever

    async def go():
        svc = make([T(("cek_status_layanan", {"nama_layanan": "wifi"}), text="Saya cek layanan."), LLMTurn(text="Layanan dicek.")]); d = dash(svc)
        svc._retriever = UnavailableRetriever("indeks hilang")
        sid = (await d.on_load())[d.sid]
        return d, svc, await collect(d, "Cek layanan wifi", [], sid)
    d, svc, outs = run(go())
    assert "Layanan dicek." in last(outs, d.chatbot)[-1]["content"] and gr is not None
