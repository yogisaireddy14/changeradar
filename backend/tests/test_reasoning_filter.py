"""Model reasoning should not leak into the final user-facing answer."""
from types import SimpleNamespace

import pytest

from app.ai import llm_gateway


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("<think>private steps</think>Final answer", "Final answer"),
        ("<THINK>steps\non several lines</THINK>Answer", "Answer"),
        ("Before <think>hidden</think>after", "Before after"),
        ("<think>one</think>A<think>two</think>B", "AB"),
        ("Answer<think>unfinished private steps", "Answer"),
        ("private steps</think>Final answer", "Final answer"),
        ("Ordinary explanation remains visible.", "Ordinary explanation remains visible."),
        ([{"type": "reasoning", "text": "private"}, {"type": "text", "text": "answer"}], "answer"),
        ([{"type": "text", "text": "<think>private</think>answer"}], "answer"),
        ([{"type": "reasoning", "text": "private"}], ""),
    ],
)
def test_message_text_excludes_reasoning(content, expected):
    assert llm_gateway.message_text(content) == expected


def test_reasoning_only_is_not_returned_as_an_answer(monkeypatch):
    from app.ai.models import model_factory
    from app.services import ai_runs

    class Model:
        def invoke(self, messages):
            return SimpleNamespace(content="<think>unfinished private steps")

    monkeypatch.setattr(model_factory, "get_chat_model", lambda role: Model())
    monkeypatch.setattr(llm_gateway, "llm_status", lambda role: {"available": True, "model": "test"})
    monkeypatch.setattr(ai_runs, "note_inference", lambda *args: None)
    llm_gateway.reset()
    answer, _ = llm_gateway.complete("system", "question", role="reasoning")
    assert answer is None
    assert llm_gateway.last_call_error() == "the model returned an empty answer"
    llm_gateway.reset()
