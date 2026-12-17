import types

import app.ai.llm_gateway as gw
from app.ai.investigator import _json


class RateLimitError(Exception):
    def __init__(self):
        super().__init__("429 Too Many Requests")
        self.status_code = 429
        self.response = types.SimpleNamespace(status_code=429, headers={"retry-after": "0"})


class BadRequestError(Exception):
    status_code = 400


def _setup(monkeypatch, answers):
    gw.reset()
    monkeypatch.setattr(gw, "llm_status", lambda role="general": {"available": True, "model": "azure_responses:gpt-4.1-mini"})
    monkeypatch.setattr(gw.time, "sleep", lambda s: None)
    import app.services.ai_runs as runs
    monkeypatch.setattr(runs, "note_inference", lambda *a, **k: None)
    seq = iter(answers)

    class M:
        def invoke(self, msgs):
            a = next(seq)
            if isinstance(a, Exception):
                raise a
            return types.SimpleNamespace(content=a)
    import app.ai.models.model_factory as mf
    monkeypatch.setattr(mf, "get_chat_model", lambda role="general": M())


def test_rate_limit_is_retried_inside_the_call(monkeypatch):
    _setup(monkeypatch, [RateLimitError(), '{"verdict": {}}'])
    assert gw.complete("s", "u", role="coding")[0] == '{"verdict": {}}'
    assert gw._states["coding"]["retry_at"] == 0.0


def test_bad_request_does_not_block_other_calls(monkeypatch):
    _setup(monkeypatch, [BadRequestError("context length exceeded")])
    assert gw.complete("s", "u", role="coding") == (None, None)
    assert gw._states["coding"]["retry_at"] == 0.0 and "context length" in gw.last_call_error()


def test_json_from_real_model_answers():
    assert _json('<think>maybe {a}</think>Sure:\n```json\n{"tool": "read_file", "args": {"path": "a.py"},}\n```')["tool"] == "read_file"
    assert "verdict" in _json('Notes {not json}. {"verdict": {"decision": "blocked"}} done')
