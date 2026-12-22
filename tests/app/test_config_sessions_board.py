"""Milestone 5, Tahap 2: konfigurasi, penyimpanan sesi, dan papan status alat."""
import asyncio
from types import SimpleNamespace

import pytest

from del_duktek_copilot.agent.agent_core import AgentEvent
from del_duktek_copilot.app.config import AppConfig, ConfigError
from del_duktek_copilot.app.sessions import SessionStore, TurnRecord
from del_duktek_copilot.app.tool_status import ERROR, IDLE, OK, REJECTED, RUNNING, WAITING, ToolStatusBoard


# ---------------------------------------------------------------- konfigurasi
def test_defaults_follow_the_m4_decisions_not_the_old_m3_defaults():
    c = AppConfig.from_env({})
    assert c.embed_model == "intfloat/multilingual-e5-base" and c.threshold == 0.8323 and str(c.persist_dir).endswith("chroma-e5-base")
    assert c.require_approval is True


def test_env_overrides_are_typed():
    c = AppConfig.from_env({"DUKTEK_THRESHOLD": "0.85", "DUKTEK_MAX_SESSIONS": "5", "DUKTEK_REQUIRE_APPROVAL": "tidak", "DUKTEK_LLM_MODEL": "m-x",
                            "DUKTEK_PERSIST_DIR": "x/y"})
    assert (c.threshold, c.max_sessions, c.require_approval, c.llm_model, str(c.persist_dir).replace("\\", "/")) == (0.85, 5, False, "m-x", "x/y")


@pytest.mark.parametrize("env", [{"DUKTEK_THRESHOLD": "abc"}, {"DUKTEK_THRESHOLD": "1.5"}, {"DUKTEK_MAX_SESSIONS": "0"},
                                 {"DUKTEK_REQUIRE_APPROVAL": "mungkin"}, {"DUKTEK_LLM_TIMEOUT_S": "-1"}])
def test_invalid_config_is_rejected_with_a_clear_message(env):
    with pytest.raises(ConfigError) as e:
        AppConfig.from_env(env)
    assert "DUKTEK_" in str(e.value) or "harus" in str(e.value)


# ---------------------------------------------------------------- sesi
def test_sessions_are_isolated_and_ids_are_unique():
    st = SessionStore()
    a, b = st.create(), st.create()
    assert a.id != b.id and a is not b
    a.commit_turn(TurnRecord("pertanyaan A", "jawaban A", "jawaban A", sources=[{"chunk_id": "c1", "teks": "x"}]))
    assert b.turns == [] and b.known_sources == {} and b.history_messages(10) == []
    assert [m.text for m in a.history_messages(10)] == ["pertanyaan A", "jawaban A"] and "c1" in a.known_sources


def test_unknown_session_id_returns_none_and_history_is_trimmed():
    st = SessionStore()
    assert st.get("tidak-ada") is None and st.get(None) is None and st.get("") is None
    s = st.create()
    for i in range(5):
        s.commit_turn(TurnRecord(f"q{i}", f"a{i}", f"a{i}"))
    assert [m.text for m in s.history_messages(2)] == ["q3", "a3", "q4", "a4"]


def test_ttl_and_lru_eviction():
    now = [0.0]
    st = SessionStore(max_sessions=2, ttl_s=100, clock=lambda: now[0])
    a = st.create("a"); now[0] = 10
    b = st.create("b"); now[0] = 20
    assert st.get("a") is a            # a baru dipakai, jadi b yang paling lama tak terpakai
    st.create("c")
    assert st.get("b") is None and st.get("a") is a and len(st) == 2
    now[0] = 500
    assert st.get("a") is None and len(st) == 0   # kedaluwarsa


def test_session_with_running_turn_is_not_evicted():
    async def go():
        st = SessionStore(max_sessions=1)
        a = st.create("a")
        async with a.lock:
            st.create("b")           # tidak boleh membuang sesi yang sedang berjalan
            return st.get("a") is a
    assert asyncio.run(go())


def test_drop_last_turn_recomputes_known_sources():
    s = SessionStore().create()
    s.commit_turn(TurnRecord("q1", "a1", "a1", sources=[{"chunk_id": "c1"}]))
    s.commit_turn(TurnRecord("q2", "a2", "a2", sources=[{"chunk_id": "c2"}]))
    s.drop_last_turn()
    assert set(s.known_sources) == {"c1"} and len(s.turns) == 1


# ---------------------------------------------------------------- papan status
def specs():
    return [SimpleNamespace(name="cari_dokumen", read_only=True, description="Cari dokumen.\nbaris dua"),
            SimpleNamespace(name="cek_status_tiket", read_only=True, description="Cek tiket"),
            SimpleNamespace(name="buat_tiket", read_only=False, description="Buat tiket")]


def ev(t, **d):
    return AgentEvent(t, d)


def tool(board, name):
    return next(t for t in board.snapshot()["tools"] if t["name"] == name)


def test_board_tracks_lifecycle_latency_and_errors():
    b = ToolStatusBoard()
    b.register(specs()); b.set_server(True)
    assert tool(b, "cek_status_tiket")["status"] == IDLE and tool(b, "cari_dokumen")["group"] == "rag" and tool(b, "cari_dokumen")["description"] == "Cari dokumen."
    b.apply(ev("tool_start", name="cek_status_tiket", step=1))
    assert tool(b, "cek_status_tiket")["status"] == RUNNING
    b.apply(ev("tool_end", name="cek_status_tiket", outcome="ok", latency_s=0.2))
    t = tool(b, "cek_status_tiket")
    assert t["status"] == OK and t["calls"] == 1 and t["avg_latency_s"] == 0.2
    b.apply(ev("tool_start", name="cek_status_tiket")); b.apply(ev("tool_end", name="cek_status_tiket", outcome="galat", latency_s=0.4))
    t = tool(b, "cek_status_tiket")
    assert t["status"] == ERROR and t["errors"] == 1 and t["calls"] == 2 and t["avg_latency_s"] == pytest.approx(0.3)


def test_board_cache_hits_are_not_counted_and_approval_states():
    b = ToolStatusBoard(); b.register(specs())
    b.apply(ev("approval_required", name="buat_tiket"))
    assert tool(b, "buat_tiket")["status"] == WAITING
    b.apply(ev("tool_start", name="buat_tiket")); b.apply(ev("tool_end", name="buat_tiket", outcome="ditolak_pengguna", latency_s=0.0))
    assert tool(b, "buat_tiket")["status"] == REJECTED
    b.apply(ev("tool_start", name="cek_status_tiket")); b.apply(ev("tool_end", name="cek_status_tiket", outcome="cache", latency_s=0.0))
    assert tool(b, "cek_status_tiket")["calls"] == 0


def test_board_never_stores_arguments_or_results_from_users():
    b = ToolStatusBoard(); b.register(specs())
    b.apply(ev("tool_start", name="cek_status_tiket", args={"ticket_id": "TKT-0003"}, rationale="rahasia sesi A"))
    b.apply(ev("tool_end", name="cek_status_tiket", outcome="galat", latency_s=0.1, observation={"error": "TKT-0003 milik Budi"}))
    dump = repr(b.snapshot())
    assert "TKT-0003" not in dump and "Budi" not in dump and "rahasia" not in dump


def test_board_abort_and_server_state():
    b = ToolStatusBoard(); b.register(specs())
    b.apply(ev("tool_start", name="cek_status_tiket"))
    b.abort_running("cek_status_tiket")
    assert tool(b, "cek_status_tiket")["status"] == ERROR
    b.set_server(False, "terputus")
    assert b.snapshot()["server"]["connected"] is False and b.snapshot()["server"]["detail"] == "terputus"


def test_first_connection_is_not_counted_as_a_reconnect():
    from del_duktek_copilot.app.tool_status import ToolStatusBoard
    b = ToolStatusBoard()
    b.set_server(True, "terhubung")
    assert b.snapshot()["server"]["reconnects"] == 0
    b.set_server(False, "terputus")
    b.set_server(True, "terhubung lagi")
    assert b.snapshot()["server"]["reconnects"] == 1


def test_fallback_model_is_off_by_default_and_read_from_env():
    assert AppConfig.from_env({}).llm_fallback_model == ""
    assert AppConfig.from_env({"DUKTEK_LLM_FALLBACK_MODEL": "model-cadangan"}).llm_fallback_model == "model-cadangan"
