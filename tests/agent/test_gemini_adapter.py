"""Adapter Gemini diuji terhadap objek tipe SDK google-genai ASLI, tanpa panggilan jaringan."""
import asyncio

import pytest
from google.genai import types

from del_duktek_copilot.agent.llm import DEFAULT_MODEL, GeminiLLM, Message, ToolCall, ToolSpec

run = asyncio.run
SPEC = ToolSpec("cek_status_tiket", "Cek tiket", {"type": "object", "properties": {"ticket_id": {"type": "string", "pattern": "^TKT-\\d{4}$"}}, "required": ["ticket_id"], "additionalProperties": False})


def response(*parts):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)), finish_reason="STOP")])


def test_parse_separates_thoughts_text_and_calls():
    resp = response(types.Part(text="Saya perlu cek tiket.", thought=True), types.Part(text="Mengecek."),
                    types.Part.from_function_call(name="cek_status_tiket", args={"ticket_id": "TKT-0001"}))
    t = GeminiLLM.parse_response(resp)
    assert t.thoughts == "Saya perlu cek tiket." and t.text == "Mengecek."
    assert t.tool_calls == [ToolCall("cek_status_tiket", {"ticket_id": "TKT-0001"}, None)]
    assert t.raw is resp.candidates[0].content            # konten asli dipertahankan (thought signature)


def test_parse_records_serving_model_version():
    resp = response(types.Part(text="ok"))
    resp.model_version = "gemini-3.5-flash-lite"
    assert GeminiLLM.parse_response(resp).model_version == "gemini-3.5-flash-lite"


def test_parse_empty_or_blocked_response():
    assert GeminiLLM.parse_response(types.GenerateContentResponse(candidates=[])).finish_reason == "tanpa_kandidat"


def test_history_conversion_groups_tool_results_and_reuses_raw():
    raw = types.Content(role="model", parts=[types.Part.from_function_call(name="cek_status_tiket", args={"ticket_id": "TKT-0001"}),
                                             types.Part.from_function_call(name="cek_status_layanan", args={"layanan": "email"})])
    hist = [Message("user", text="halo"),
            Message("model", tool_calls=[ToolCall("cek_status_tiket", {"ticket_id": "TKT-0001"})], raw=raw),
            Message("tool", name="cek_status_tiket", response={"output": {"status": "diproses"}}),
            Message("tool", name="cek_status_layanan", response={"error": "x"}),
            Message("model", text="Selesai."),
            Message("user", text="lanjut")]
    c = GeminiLLM.to_contents(hist)
    assert [x.role for x in c] == ["user", "model", "user", "model", "user"]
    assert c[1] is raw
    assert len(c[2].parts) == 2                                           # dua hasil alat dalam satu giliran user
    assert c[2].parts[0].function_response.response == {"output": {"status": "diproses"}}
    assert c[2].parts[1].function_response.response == {"error": "x"}


class FakeAPIError(Exception):
    def __init__(self, code):
        super().__init__(f"API {code}")
        self.code = code


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes, self.calls, self.last_config = list(outcomes), 0, None
        outer = self

        class Models:
            async def generate_content(self, model, contents, config):
                outer.calls += 1
                outer.last_config, outer.last_model = config, model
                o = outer.outcomes.pop(0)
                if isinstance(o, Exception):
                    raise o
                return o
        self.aio = type("Aio", (), {"models": Models()})()


def test_retry_on_transient_errors_then_success():
    ok = response(types.Part(text="halo"))
    fc = FakeClient([FakeAPIError(503), FakeAPIError(429), ok])
    t = run(GeminiLLM(client=fc, backoff_s=0).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert t.text == "halo" and fc.calls == 3


def test_no_retry_on_client_error_and_gives_up_after_max():
    fc = FakeClient([FakeAPIError(400)])
    with pytest.raises(FakeAPIError):
        run(GeminiLLM(client=fc, backoff_s=0).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert fc.calls == 1
    fc = FakeClient([FakeAPIError(503)] * 4)
    with pytest.raises(FakeAPIError):
        run(GeminiLLM(client=fc, backoff_s=0, max_retries=3).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert fc.calls == 4


def test_config_disables_auto_function_calling_and_enables_thoughts():
    fc = FakeClient([response(types.Part(text="a")), response(types.Part(text="b"))])
    llm = GeminiLLM(client=fc, backoff_s=0)
    run(llm.generate([Message("user", text="hi")], [SPEC], "sistem"))
    cfg = fc.last_config
    assert fc.last_model == DEFAULT_MODEL
    assert cfg.automatic_function_calling.disable is True and cfg.thinking_config.include_thoughts is True
    assert cfg.system_instruction == "sistem" and cfg.tool_config is None
    decl = cfg.tools[0].function_declarations[0]
    assert decl.name == "cek_status_tiket" and decl.parameters_json_schema["properties"]["ticket_id"]["pattern"] == "^TKT-\\d{4}$"
    run(llm.generate([Message("user", text="hi")], [SPEC], "sistem", allow_tools=False))
    assert str(fc.last_config.tool_config.function_calling_config.mode).endswith("NONE")


def test_fallback_model_is_used_only_after_primary_retries_are_exhausted():
    ok = response(types.Part(text="dari cadangan"))
    fc = FakeClient([FakeAPIError(503)] * 4 + [ok])
    llm = GeminiLLM(client=fc, model="utama", fallback_model="cadangan", backoff_s=0, max_retries=3)
    t = run(llm.generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert t.text == "dari cadangan" and fc.calls == 5 and fc.last_model == "cadangan"


def test_primary_success_never_touches_the_fallback_and_client_errors_do_not_switch_model():
    fc = FakeClient([response(types.Part(text="utama"))])
    run(GeminiLLM(client=fc, model="utama", fallback_model="cadangan", backoff_s=0).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert fc.calls == 1 and fc.last_model == "utama"
    fc = FakeClient([FakeAPIError(400)])
    with pytest.raises(FakeAPIError):
        run(GeminiLLM(client=fc, model="utama", fallback_model="cadangan", backoff_s=0).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert fc.calls == 1 and fc.last_model == "utama"


def test_error_is_raised_when_fallback_also_fails_and_no_fallback_means_old_behaviour():
    fc = FakeClient([FakeAPIError(503)] * 8)
    with pytest.raises(FakeAPIError):
        run(GeminiLLM(client=fc, model="utama", fallback_model="cadangan", backoff_s=0, max_retries=3).generate([Message("user", text="hi")], [SPEC], "sistem"))
    assert fc.calls == 8
    assert GeminiLLM(client=FakeClient([]), model="utama", fallback_model="utama").fallback_model is None
