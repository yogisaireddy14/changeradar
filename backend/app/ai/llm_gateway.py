"""Single entry point for optional LLM calls with a circuit breaker.

If the configured provider is unreachable, callers get ``None`` quickly and use their deterministic,
evidence-based path instead. Rate limits honor ``Retry-After`` when supplied; other failures use ``COOLDOWN``.
Callers always label which path produced the output.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timezone
from email.utils import parsedate_to_datetime
import re
import time

COOLDOWN = 300
RATE_LIMIT_COOLDOWN = 30
_states = defaultdict(lambda: {"failed_at": 0.0, "retry_at": 0.0, "error": "", "ok_at": 0.0})
_last_call = {"error": ""}
CALL_RETRIES = 2          # extra attempts for a rate limit / timeout / 5xx inside one call
MAX_RETRY_WAIT = 20.0     # never wait longer than this inside a request; longer waits open the breaker instead


def _status_code(exc: Exception):
    return getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)


def _transient(exc: Exception) -> bool:
    name, code = type(exc).__name__, _status_code(exc)
    return name in {"RateLimitError", "APITimeoutError", "APIConnectionError", "InternalServerError", "ReadTimeout", "ConnectTimeout"} \
        or code in {408, 409, 429, 500, 502, 503, 504}


def last_call_error() -> str:
    """Why the most recent model call failed (shown to people instead of a vague 'no model')."""
    return _last_call.get("error") or ""


def llm_status(role: str = "general") -> dict:
    from app.ai.models.model_factory import get_model_config
    try:
        cfg = get_model_config(role)
        configured = bool(cfg.provider and cfg.model) and (cfg.provider == "ollama" or bool(cfg.api_key))
        name = f"{cfg.provider}:{cfg.model}"
    except Exception as exc:  # misconfiguration
        return {"configured": False, "available": False, "model": None, "error": type(exc).__name__}
    state = _states[role]
    open_breaker = time.time() < state["retry_at"]
    return {"configured": configured, "available": configured and not open_breaker, "model": name,
            "error": state["error"] if open_breaker else None,
            "last_success_at": state["ok_at"] or None, "last_failure_at": state["failed_at"] or None, "last_error": state["error"] or None}


def _retry_after_seconds(exc: Exception, now: float) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", {}) or {}
    retry_after = next((value for key, value in headers.items() if key.lower() == "retry-after"), None)
    if retry_after is not None:
        try:
            return max(0.0, float(retry_after))
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(str(retry_after))
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, retry_at.timestamp() - now)
            except (TypeError, ValueError, OverflowError):
                pass
    return RATE_LIMIT_COOLDOWN if type(exc).__name__ == "RateLimitError" else COOLDOWN


def record_success(role: str = "general") -> None:
    _states[role] = {"ok_at": time.time(), "failed_at": 0.0, "retry_at": 0.0, "error": ""}


def record_failure(exc: Exception, role: str = "general") -> None:
    from langchain_core.exceptions import OutputParserException
    from pydantic import ValidationError

    failed_at = time.time()
    state = _states[role]
    request_rejected = getattr(exc, "status_code", None) in (400, 413, 422)
    invalid_output = isinstance(exc, (OutputParserException, ValidationError))
    # A failed prompt or schema validation leaves the model available for other requests.
    retry_at = state["retry_at"]
    if not (request_rejected or invalid_output):
        retry_at = failed_at + _retry_after_seconds(exc, failed_at)
    _states[role] = {
        "ok_at": state["ok_at"],
        "failed_at": failed_at,
        "retry_at": retry_at,
        "error": f"{type(exc).__name__}: {str(exc)[:160]}",
    }


_THINK_OPEN = re.compile(r"<think\s*>", re.IGNORECASE)
_THINK_CLOSE = re.compile(r"</think\s*>", re.IGNORECASE)


def _without_think_sections(text: str) -> str:
    """Exclude tagged model reasoning, including an incomplete final section."""
    visible = []
    pos = 0
    while True:
        opening = _THINK_OPEN.search(text, pos)
        closing = _THINK_CLOSE.search(text, pos)
        if closing and (not opening or closing.start() < opening.start()):
            # Some providers prefill the opening tag and only emit the close.
            pos = closing.end()
            continue
        if not opening:
            visible.append(text[pos:])
            break
        visible.append(text[pos:opening.start()])
        closing = _THINK_CLOSE.search(text, opening.end())
        if not closing:
            break  # Never expose a truncated, unclosed reasoning section.
        pos = closing.end()
    return "".join(visible)


def message_text(content) -> str:
    """Extract final text, excluding structured or tagged reasoning."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(
            block if isinstance(block, str) else block.get("text", "")
            for block in content
            if isinstance(block, str) or (isinstance(block, dict) and block.get("type") in {"text", "output_text"} and isinstance(block.get("text"), str))
        )
    else:
        return ""
    return _without_think_sections(text)

def complete(system: str, user: str, role: str = "general", purpose: str | None = None) -> tuple[str | None, str | None]:
    """Returns (text, model_name) or (None, None) when no model is usable. Recorded on the current AI run, if any."""
    from app.services.ai_runs import note_inference
    status = llm_status(role)
    label = purpose or role
    if not status["available"]:
        note_inference(status.get("model"), False, 0, label)
        return None, None
    started = time.perf_counter()
    _last_call["error"] = ""
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.ai.models.model_factory import get_chat_model
    for attempt in range(CALL_RETRIES + 1):
        try:
            result = get_chat_model(role).invoke([SystemMessage(content=system), HumanMessage(content=user)])
            text = message_text(result.content)
            record_success(role)
            note_inference(status["model"], bool(text.strip()), int((time.perf_counter() - started) * 1000), label)
            if not text.strip():
                _last_call["error"] = "the model returned an empty answer"
            return (text.strip() or None), status["model"]
        except Exception as exc:
            _last_call["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            wait = _retry_after_seconds(exc, time.time()) if _transient(exc) else None
            if wait is not None and attempt < CALL_RETRIES and wait <= MAX_RETRY_WAIT:
                time.sleep(max(1.0, wait if wait < COOLDOWN else 2.0 * (attempt + 1)))
                continue
            record_failure(exc, role)
            note_inference(status["model"], False, int((time.perf_counter() - started) * 1000), label)
            return None, None
    return None, None


def reset() -> None:
    for role, state in list(_states.items()):
        _states[role] = {"ok_at": state["ok_at"], "failed_at": 0.0, "retry_at": 0.0, "error": ""}
