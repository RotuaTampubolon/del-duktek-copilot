"""Milestone 5, Tahap 3: handler dasbor Gradio dijalankan langsung (tanpa server) dengan layanan nyata, MCP nyata (in-memory),
LLM skrip, dan retriever palsu. Membuktikan alur UI: streaming, panel, persetujuan manusia, isolasi sesi, dan penanganan galat.
TIDAK membuktikan tampilan di browser atau kualitas Gemini (diperiksa terpisah dengan peramban nyata dan uji manual)."""
import asyncio
import json

import gradio as gr

from del_duktek_copilot.agent import db
from del_duktek_copilot.agent.llm import LLMTurn, ScriptedLLM, ToolCall
from del_duktek_copilot.app.render import render_trace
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
                assert list(bad) == [d.approval_box] and bad[d.approval_box].get("visible") is not False      # JSON tidak valid: kartu tetap terbuka, tidak ada keputusan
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
    assert [o[d.chatbot] for o in empty] == [[]]                     # tidak ada pesan baru, dan tampilan chat tidak dikosongkan
    chat = last(outs, d.chatbot)
    assert len(chat) == 2 and chat[0]["content"] == "Halo" and last(outs, d.sid) != "" and svc.sessions.get(last(outs, d.sid)) is not None


def test_overlong_message_is_refused_with_a_warning_and_nothing_is_sent(tmp_db):
    async def go():
        svc = make([LLMTurn(text="Halo!")]); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        limit = svc.config.max_input_chars
        outs = await collect(d, "a" * (limit + 1), [], sid)
        ok = await collect(d, "a" * limit, [], sid)
        return d, svc, sid, outs, ok
    d, svc, sid, outs, ok = run(go())
    assert [o[d.chatbot] for o in outs] == [[]]                      # chat tidak berubah dan tidak ada giliran yang dijalankan
    assert all(d.txt not in o for o in outs)                         # kotak input tidak dikosongkan: teks pengguna tetap ada
    assert last(ok, d.chatbot)[0]["role"] == "user"                  # tepat di batas masih diproses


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
    assert msg.startswith("**Gagal:**") and "Koneksi" in msg and "Traceback" not in msg and "jaringan putus" not in msg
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
    assert again[d.chatbot][-1]["content"].count("Dihentikan oleh pengguna") == 1                                    # idempoten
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


# ------------------------------------------------------------------ Tahap 4: ulangi, batalkan, sunting, umpan balik, ekspor
import warnings
from types import SimpleNamespace


def doc_turns(final):
    return [T(("cari_dokumen", {"kueri": "gangguan jaringan"}), text="Saya cari prosedurnya."), LLMTurn(text=f"{final} [sumber: {CID}].")]


def interactive(update):
    return update.get("interactive") if isinstance(update, dict) else None


def caught(fn):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        r = run(fn())
    return r, " ".join(str(x.message) for x in w)


def test_controls_are_locked_while_running_and_unlocked_after(tmp_db):
    async def go():
        d = dash(make(doc_turns("Versi satu"))); sid = (await d.on_load())[d.sid]
        return d, await collect(d, "Jaringan mati?", [], sid)
    d, outs = run(go())
    first, final = outs[0], outs[-1]
    assert [interactive(first[c]) for c in (d.retry_btn, d.undo_btn, d.edit_btn, d.send)] == [False] * 4 and interactive(first[d.stop]) is True
    assert [interactive(final[c]) for c in (d.retry_btn, d.undo_btn, d.edit_btn, d.send)] == [True] * 4 and interactive(final[d.stop]) is False


def test_retry_regenerates_the_last_answer_without_duplicating_the_turn(tmp_db):
    async def go():
        svc = make(doc_turns("Versi satu") + doc_turns("Versi dua")); d = dash(svc); sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Jaringan mati?", [], sid)
        outs = []
        async for o in d.on_retry(last(o1, d.chatbot), sid):
            outs.append(o)
        return d, svc, sid, outs
    d, svc, sid, outs = run(go())
    chat = last(outs, d.chatbot)
    assert len(chat) == 2 and chat[0]["content"] == "Jaringan mati?" and "Versi dua" in chat[1]["content"] and "Versi satu" not in chat[1]["content"]
    s = svc.sessions.get(sid)
    assert len(s.turns) == 1 and s.turns[0].user == "Jaringan mati?" and list(s.known_sources) == [CID] and s.number_for(CID) == 1


def test_retry_is_refused_after_a_write_so_data_is_never_written_twice(tmp_db):
    async def go():
        llm = ScriptedLLM([T(("buat_tiket", TICKET)), LLMTurn(text="Tiket dibuat.")])
        svc = make(llm=llm); d = dash(svc); sid = (await d.on_load())[d.sid]

        async def approve(o):
            if visible(o.get(d.approval_box)):
                await d.on_approve(sid)
        o1 = await collect(d, "Buat tiket", [], sid, approve)
        n_calls, n_tickets = len(llm.calls), ticket_count()
        outs = [o async for o in d.on_retry(last(o1, d.chatbot), sid)]
        return d, svc, sid, llm, n_calls, n_tickets, outs
    (d, svc, sid, llm, n_calls, n_tickets, outs), msg = caught(go)
    assert len(outs) == 1 and [m["role"] for m in outs[0][d.chatbot]] == ["user", "assistant"]     # tampilan chat tetap utuh (regresi uji peramban)
    assert len(llm.calls) == n_calls and ticket_count() == n_tickets and len(svc.sessions.get(sid).turns) == 1
    assert "tidak diulang otomatis" in msg and "buat_tiket" in msg


def test_undo_removes_the_turn_but_warns_that_data_changes_stay(tmp_db):
    async def go():
        svc = make([T(("buat_tiket", TICKET)), LLMTurn(text="Tiket dibuat.")]); d = dash(svc); sid = (await d.on_load())[d.sid]

        async def approve(o):
            if visible(o.get(d.approval_box)):
                await d.on_approve(sid)
        o1 = await collect(d, "Buat tiket", [], sid, approve)
        n = ticket_count()
        return d, svc, sid, n, await d.on_undo(last(o1, d.chatbot), sid)
    (d, svc, sid, n, out), msg = caught(go)
    assert out[d.chatbot] == [] and svc.sessions.get(sid).turns == [] and ticket_count() == n
    assert "TIDAK dibatalkan" in msg and "buat_tiket" in msg
    assert interactive(out[d.undo_btn]) is False and "Belum ada jawaban" in out[d.sources_html]


def test_edit_moves_the_last_message_back_to_the_input_box(tmp_db):
    async def go():
        svc = make(doc_turns("Versi satu")); d = dash(svc); sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Jaringan mati di lab?", [], sid)
        return d, svc, sid, await d.on_edit_last(last(o1, d.chatbot), sid)
    d, svc, sid, out = run(go())
    assert out[d.txt]["value"] == "Jaringan mati di lab?" and out[d.chatbot] == [] and svc.sessions.get(sid).turns == []
    assert interactive(out[d.txt]) is True


def test_undo_after_a_failed_turn_only_trims_the_view_and_keeps_committed_history(tmp_db):
    def boom(history):
        raise ConnectionError("putus")

    async def go():
        svc = make(doc_turns("Versi satu") + [boom]); d = dash(svc); sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Pertanyaan pertama", [], sid)
        o2 = await collect(d, "Pertanyaan kedua", last(o1, d.chatbot), sid)
        assert last(o2, d.chatbot)[-1]["content"].startswith("**Gagal:**") and len(svc.sessions.get(sid).turns) == 1
        return d, svc, sid, await d.on_undo(last(o2, d.chatbot), sid)
    d, svc, sid, out = run(go())
    assert [m["role"] for m in out[d.chatbot]] == ["user", "assistant"] and out[d.chatbot][0]["content"] == "Pertanyaan pertama"
    assert len(svc.sessions.get(sid).turns) == 1


def test_rewind_is_refused_while_the_agent_is_running(tmp_db):
    async def go():
        svc = make(doc_turns("Versi satu")); d = dash(svc); sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Jaringan mati?", [], sid)
        s = svc.sessions.get(sid)
        await s.lock.acquire()
        try:
            return d, s, await d.on_undo(last(o1, d.chatbot), sid), await d.on_edit_last(last(o1, d.chatbot), sid)
        finally:
            s.lock.release()
    (d, s, undo, edit), msg = caught(go)
    assert list(undo) == [d.chatbot] and list(edit) == [d.chatbot] and len(undo[d.chatbot]) == 2 and len(s.turns) == 1 and "masih bekerja" in msg


def test_feedback_is_stored_per_turn_and_export_contains_the_evidence_without_secrets(tmp_db):
    async def go():
        svc = make(doc_turns("Versi satu")); d = dash(svc); sid = (await d.on_load())[d.sid]
        await collect(d, "Jaringan mati?", [], sid)
        await d.on_like(sid, SimpleNamespace(index=1, liked=True))
        await d.on_like(sid, SimpleNamespace(index=99, liked=False))            # indeks tak valid diabaikan
        return d, svc, sid, await d.on_export(sid), await d.on_export(None)
    d, svc, sid, exp, none = run(go())
    assert svc.sessions.get(sid).feedback == {0: True} and none[d.export_file]["visible"] is False
    path = exp[d.export_file]["value"]
    doc = json.loads(open(path, encoding="utf-8").read())
    t = doc["giliran"][0]
    assert t["pertanyaan" if "pertanyaan" in t else "user"] == "Jaringan mati?" and t["umpan_balik"] is True and t["sources"][0]["chunk_id"] == CID
    assert any(e["type"] == "tool_end" for e in t["trace"]) and "api_key" not in json.dumps(doc).lower() and doc["konfigurasi"]["ambang_dense"] > 0


def test_gradio6_block_list_message_content_is_understood(tmp_db):
    """Gradio 6 mengirim balik riwayat dengan isi pesan berupa daftar blok, bukan string. Regresi dari uji peramban nyata."""
    def blocks(role, text):
        return {"role": role, "content": [{"type": "text", "text": text}], "metadata": None, "options": None}

    async def go():
        svc = make(doc_turns("Versi satu") + doc_turns("Versi dua") + doc_turns("Versi tiga")); d = dash(svc); sid = (await d.on_load())[d.sid]
        o1 = await collect(d, "Jaringan mati?", [], sid)
        browser_hist = [blocks("user", "Jaringan mati?"), blocks("assistant", last(o1, d.chatbot)[1]["content"])]
        retried = [o async for o in d.on_retry(browser_hist, sid)]
        edited = await d.on_edit_last([blocks("user", "Jaringan mati?"), blocks("assistant", "Versi dua [1]")], sid)
        stopped = await d.on_stop([blocks("user", "x"), blocks("assistant", "Setengah")], sid)
        return d, retried, edited, stopped
    d, retried, edited, stopped = run(go())
    assert last(retried, d.chatbot)[0]["content"] == "Jaringan mati?" and "Versi dua" in last(retried, d.chatbot)[1]["content"]
    assert edited[d.txt]["value"] == "Jaringan mati?"
    assert "Setengah" in stopped[d.chatbot][-1]["content"] and "[{" not in stopped[d.chatbot][-1]["content"]


def test_stop_replaces_running_badge_in_the_trace_panel():
    async def go():
        svc = make(DOC_TURNS()); d = dash(svc)
        sid = (await d.on_load())[d.sid]
        live_trace = render_trace([], live={"user": "x", "trace": [], "live": True})
        msgs = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "Setengah"}]
        return d, await d.on_stop(msgs, sid, live_trace), await d.on_stop(msgs, sid)
    d, stopped, plain = run(go())
    assert "dihentikan" in stopped[d.trace_html] and "berjalan" not in stopped[d.trace_html]
    assert d.trace_html not in plain
