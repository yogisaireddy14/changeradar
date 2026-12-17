"""Model-made operational judgements: deployment verdicts, incident root cause, observability briefings.

Same contract as the PR investigator:
  * ChangeRadar's checks gather the facts (telemetry numbers, error messages, trace paths, deployments, PR analysis)
    into one compact pack; the model reads it and decides, in one call (no repeated runs for confidence)
  * the answer is structured and point-wise, with limits on lengths and list sizes; one cheap fix-up call if the
    format is wrong
  * every claim must quote the facts it rests on: a quote not found in the pack makes the claim "not proven",
    and unproven claims never drive a decision
  * a few hard safety limits stay with the checks, and the checks decide alone when no model is available
  * answers are cached per fact pack, so looking at the same thing again costs nothing
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

PROMPT_VERSION = "ops-v1"
ROLE = "reasoning"
POINT_WORDS, TITLE_WORDS = 30, 14

POINT_RULES = (
    "Write for an on-call engineer. Every point: one sentence, at most 30 words, concrete (service names, numbers, versions), "
    "no filler, no repetition of the headline, no markdown. Quote facts exactly when asked for evidence: copy a short exact "
    "substring (5-15 words) of the FACTS, otherwise the claim is discarded as unproven. Never invent services, numbers or versions. "
    "Answer with ONE JSON object only."
)
FIX_SYSTEM = "Your previous answer was not valid JSON for the required schema. Return ONLY the corrected JSON object, nothing else."

_cache: dict[str, dict] = {}
_lock = threading.Lock()


def compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower().strip(".,;:\"'`")


def proven(quote: str | None, facts_text: str) -> bool:
    """A quote proves a claim only when it is really in the facts (a few words at least)."""
    q = _norm(quote)
    return len(q) >= 6 and q in _norm(facts_text)


def clip_words(text, n: int) -> str:
    words = str(text or "").replace("\n", " ").split()
    return " ".join(words[:n]) + ("…" if len(words) > n else "")


def bullets(points, limit: int = 6) -> list[str]:
    out = []
    for p in (points or [])[:limit]:
        t = clip_words(str(p).lstrip("-•* ").strip(), POINT_WORDS)
        if t:
            out.append(t)
    return out


def as_text(points: list[str]) -> str:
    return "\n".join(f"- {p}" for p in points)


def cache_key(purpose: str, facts: dict, model: str | None) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}|{purpose}|{model}|{compact(facts)}".encode()).hexdigest()[:24]


def _parse(text: str | None) -> dict | None:
    from app.ai.investigator import _json
    return _json(text)


def ask(system: str, facts: dict, *, purpose: str, schema: str, required: tuple[str, ...],
        complete=None, cache: bool = True, role: str = ROLE) -> tuple[dict | None, dict]:
    """One model judgement over a fact pack. Returns (answer or None, meta)."""
    from app.ai.llm_gateway import llm_status
    real = complete is None
    if complete is None:
        from app.ai.llm_gateway import complete
    status = llm_status(role) if real else {"available": True, "model": "test"}
    model = status.get("model")
    key = cache_key(purpose, facts, model)
    if cache:
        with _lock:
            hit = _cache.get(key)
        if hit:
            return hit["answer"], {**hit["meta"], "reused": True, "cache_key": key}
    meta = {"purpose": purpose, "model": model, "calls": 0, "prompt_chars": 0, "answer_chars": 0, "fixups": 0, "cache_key": key}
    if not status.get("available"):
        meta["reason"] = "no model available (check LLM settings)" if not status.get("error") else f"model unavailable: {status['error']}"
        return None, meta
    sys_prompt = f"{system}\n\n{POINT_RULES}\n\nJSON schema:\n{schema}"
    user = "FACTS:\n" + compact(facts)
    text, used = complete(sys_prompt, user, role=role, purpose=purpose)
    meta["calls"] += 1; meta["prompt_chars"] += len(sys_prompt) + len(user); meta["answer_chars"] += len(text or "")
    answer = _parse(text)
    if text and (answer is None or any(k not in answer for k in required)):
        fix_user = f"Schema:\n{schema}\n\nRequired keys: {', '.join(required)}\n\nPrevious answer:\n{text[:4000]}"
        text2, used2 = complete(FIX_SYSTEM, fix_user, role=role, purpose=f"{purpose} (format fix)")
        meta["calls"] += 1; meta["fixups"] += 1
        meta["prompt_chars"] += len(FIX_SYSTEM) + len(fix_user); meta["answer_chars"] += len(text2 or "")
        answer, used = _parse(text2), used2 or used
    if answer is None or any(k not in answer for k in required):
        if text is None and real:
            from app.ai.llm_gateway import last_call_error
            err = last_call_error()
            meta["reason"] = f"model call failed: {err}" if err else "model call failed"
        else:
            meta["reason"] = "the model did not answer in the required format"
        return None, meta
    meta["model"] = used or model
    meta["est_tokens"] = round((meta["prompt_chars"] + meta["answer_chars"]) / 4)
    meta["at"] = time.time()
    if cache:
        with _lock:
            if len(_cache) > 500:
                _cache.clear()
            _cache[key] = {"answer": answer, "meta": meta}
    return answer, meta


def reset_cache() -> None:
    with _lock:
        _cache.clear()
