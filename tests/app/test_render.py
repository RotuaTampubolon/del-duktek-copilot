"""Milestone 5, Tahap 3: fungsi penyaji dasbor (murni, tanpa Gradio)."""
from del_duktek_copilot.app import render as r

IDS = {"a-p001-c0001": 1, "b-p002-c0003": 2}
NUMBER = lambda cid: IDS[cid]  # noqa: E731
CITE = {"chunk_id": "a-p001-c0001", "dokumen": "SOP Jaringan", "halaman": 1, "status_sumber": "Layak", "kemiripan": 0.8612, "skor_leksikal": 3.2,
        "teks": "Periksa kabel dan switch.", "meta": {"source_file": "net.pdf"}}


def test_citations_become_stable_numbers_and_unknown_ids_are_flagged():
    out = r.render_answer("Cek kabel [sumber: a-p001-c0001, b-p002-c0003]. Lalu reboot [sumber: ghaib-p9-c9].", NUMBER, IDS)
    assert "[1] [2]" in out and "[?]" in out and "sumber:" not in out


def test_refusal_marker_is_hidden_and_system_warning_becomes_a_quote():
    out = r.render_answer("[TIDAK_DITEMUKAN] Maaf, di luar cakupan.\n\n[Peringatan sistem: jawaban ini gagal verifikasi sitasi — x]", NUMBER, IDS)
    assert "TIDAK_DITEMUKAN" not in out and out.startswith("Maaf") and "> **Peringatan sistem:** jawaban ini gagal verifikasi sitasi — x" in out


def test_streaming_hides_an_unfinished_citation_or_marker_tail():
    for tail in ("[", "[sum", "[sumber:", "[sumber: a-p001-c0", "[TIDAK_DITE"):
        assert r.render_answer("Cek kabel " + tail, NUMBER, IDS, streaming=True) == "Cek kabel", tail
    assert r.render_answer("Daftar [1] dan [x", NUMBER, IDS, streaming=True).endswith("[x")      # kurung lain tidak dipotong


def test_footer_reports_verification_honestly():
    ok = r.answer_footer(elapsed_s=5.49, n_sources=3, refused=False, grounding_ok=True, stopped_reason="selesai", models=["gemini-x"])
    assert "5,5 dtk" in ok and "3 sumber" in ok and "sitasi terverifikasi" in ok
    bad = r.answer_footer(elapsed_s=1, n_sources=1, refused=False, grounding_ok=False, stopped_reason="max_steps", models=[])
    assert "verifikasi sitasi gagal" in bad and "max_steps" in bad
    assert "ditolak" in r.answer_footer(elapsed_s=1, n_sources=0, refused=True, grounding_ok=True, stopped_reason="selesai", models=[])


def test_sources_panel_shows_document_metadata_quote_and_similarity_against_threshold():
    html = r.render_sources([CITE], NUMBER, threshold=0.8323, title="Sumber")
    for needle in ("[1]", "SOP Jaringan", "hal. 1", "sumber: Layak", "0,8612", "skor leksikal 3,20", "Periksa kabel dan switch.", "a-p001-c0001", "source_file"):
        assert needle in html, needle
    assert "Dekat ambang" not in html
    near = r.render_sources([{**CITE, "kemiripan": 0.8400}], NUMBER, threshold=0.8323)
    assert "Dekat ambang" in near
    external = r.render_sources([{**CITE, "status_sumber": "Referensi eksternal"}], NUMBER, threshold=0.8323)
    assert 'dd-badge warn">sumber: Referensi eksternal' in external


def test_sources_panel_empty_states_are_distinct():
    assert "Belum ada jawaban" in r.render_sources([], NUMBER, threshold=0.8, answered=False)
    assert "ditolak" in r.render_sources([], NUMBER, threshold=0.8, refused=True)
    assert "tidak mengutip dokumen" in r.render_sources([], NUMBER, threshold=0.8)


def test_untrusted_text_is_escaped_everywhere():
    evil = '<script>alert(1)</script><img src=x onerror=alert(2)>'
    src = r.render_sources([{**CITE, "teks": evil, "dokumen": evil, "meta": {"k": evil}}], NUMBER, threshold=0.8)
    trace = r.render_trace([], live={"user": evil, "live": True, "trace": [
        {"type": "tool_start", "step": 1, "name": "cari_dokumen", "args": {"kueri": evil}, "rationale": evil, "via": "rag", "read_only": True},
        {"type": "tool_end", "step": 1, "name": "cari_dokumen", "outcome": "ok", "latency_s": 0.2, "via": "rag", "preview": evil}]})
    for html in (src, trace):
        assert "<script>" not in html and "<img src=x" not in html and "&lt;script&gt;" in html


def test_trace_groups_events_into_steps_with_approval_outcome_and_never_mentions_thoughts_field():
    entries = [
        {"type": "approval_required", "step": 1, "name": "buat_tiket", "args": {"judul": "x"}},
        {"type": "tool_start", "step": 1, "name": "buat_tiket", "args": {"judul": "x"}, "rationale": "Pengguna minta tiket.", "via": "mcp", "read_only": False},
        {"type": "tool_end", "step": 1, "name": "buat_tiket", "outcome": "ok", "latency_s": 0.07, "via": "mcp", "preview": "{\"dibuat\": true}"},
        {"type": "grounding_correction", "problems": ["klaim dokumen tanpa pencarian"]},
    ]
    html = r.render_trace([{"user": "buat tiket", "trace": entries, "elapsed_s": 4.2}])
    for needle in ("Giliran 1", "buat_tiket", "Pengguna minta tiket.", "Persetujuan manusia:</b> disetujui", "tulis", "0,07 dtk", "koreksi", "klaim dokumen tanpa pencarian"):
        assert needle in html, needle
    rejected = r.render_trace([{"user": "u", "elapsed_s": 1, "trace": [entries[0], {**entries[1]}, {**entries[2], "outcome": "ditolak_pengguna"}]}])
    assert "Persetujuan manusia:</b> ditolak" in rejected and "ditolak pengguna" in rejected
    assert "tanpa memanggil alat" in r.render_trace([{"user": "halo", "trace": [], "elapsed_s": 1}])


def test_status_panel_lists_tools_and_flags_failing_components():
    status = {"health": {"llm": {"ok": False, "detail": "GEMINI_API_KEY belum diatur"}, "retriever": {"ok": True, "detail": "e5"}, "mcp": {"ok": True, "detail": "terhubung"}},
              "tools": {"server": {"connected": True, "detail": "11 alat terdaftar", "since": 1, "reconnects": 0},
                        "tools": [{"name": "buat_tiket", "group": "mcp", "read_only": False, "description": "Buat tiket", "status": "menunggu_persetujuan",
                                   "calls": 2, "errors": 1, "last_latency_s": 0.1, "avg_latency_s": 0.123}]}, "sessions": 3}
    html = r.render_status(status)
    for needle in ("Komponen bermasalah", "GEMINI_API_KEY belum diatur", "buat_tiket", "tulis", "menunggu persetujuan", "0,12", "sesi aktif: 3", "terhubung"):
        assert needle in html, needle


def test_source_entries_carry_anchor_ids_that_the_citation_chips_jump_to():
    html = r.render_sources([CITE, {**CITE, "chunk_id": "b-p002-c0003"}], NUMBER, threshold=0.8)
    assert 'id="dd-src-1"' in html and 'id="dd-src-2"' in html
    assert "dd-src-" in r.JS and "dd-cite" in r.JS and "dd-cite" in r.CSS          # skrip pembungkus sitasi dan gayanya saling cocok


def test_approval_card_has_a_live_countdown_hook_with_absolute_deadline_and_static_fallback_text():
    html_ = r.render_approval("buat_tiket", "Buat tiket baru", 120.0, now_s=1000.0)
    assert 'data-deadline="1120000"' in html_ and 'role="timer"' in html_ and "Sisa waktu: 120 dtk" in html_
    assert "dibatalkan otomatis bila tidak dijawab dalam 120 detik" in html_
    assert "countdown" in r.JS and ".dd-count[data-deadline]" in r.JS


def test_stop_turns_the_running_badge_in_the_trace_into_stopped_and_leaves_other_html_alone():
    live = r.render_trace([], live={"user": "pertanyaan", "trace": [], "live": True})
    assert "berjalan" in live
    marked = r.mark_trace_stopped(live)
    assert marked is not None and "berjalan" not in marked and 'class="dd-badge warn">dihentikan</span>' in marked
    done = r.render_trace([{"user": "pertanyaan", "trace": [], "elapsed_s": 1.0}])
    assert r.mark_trace_stopped(done) is None and r.mark_trace_stopped("") is None and r.mark_trace_stopped(None) is None
