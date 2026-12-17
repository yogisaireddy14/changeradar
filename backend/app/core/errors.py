"""Turn unexpected failures into messages people can act on.

Every unhandled exception is logged with its traceback under an error id (``data/logs/errors.log`` and the app log)
and returned as ``{"detail": "...", "error_id": "..."}`` so the screen shows what went wrong instead of a bare
"Request failed (500)". Failures of an outside service (GitHub, GitLab, a model provider) return 502/503 with the
service's own reason, e.g. a rate limit and when it resets.
"""
from __future__ import annotations

import logging
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

log = logging.getLogger("changeradar.errors")
LOG_FILE = Path(__file__).resolve().parents[2] / "data" / "logs" / "errors.log"


class UpstreamError(RuntimeError):
    """An outside service refused or failed a request; the message says which and why."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


_SERVICES = (("github", "GitHub"), ("gitlab", "GitLab"), ("bitbucket", "Bitbucket"), ("azure", "Azure DevOps"),
             ("openrouter", "OpenRouter"), ("openai", "OpenAI"), ("anthropic", "Anthropic"))


def service_name(host: str, default: str = "The outside service") -> str:
    return next((name for key, name in _SERVICES if key in (host or "")), default)


def upstream_message(exc: httpx.HTTPStatusError, service: str) -> UpstreamError:
    r = exc.response
    host = r.request.url.host if r.request is not None else ""
    if service.lower().startswith(("the ", "outside")) or not service:
        service = service_name(host, service or "The outside service")
    remaining, reset = r.headers.get("x-ratelimit-remaining"), r.headers.get("x-ratelimit-reset")
    if r.status_code in (403, 429) and (remaining == "0" or "rate limit" in r.text.lower()):
        when = ""
        if reset and reset.isdigit():
            when = " It resets at " + datetime.fromtimestamp(int(reset), timezone.utc).astimezone().strftime("%H:%M") + "."
        return UpstreamError(f"{service} API rate limit reached.{when} Retry after the reset; ChangeRadar already reads each branch with a single download to save requests.", 503)
    if r.status_code == 401:
        return UpstreamError(f"{service} rejected the access token (401). Check or renew the token on Integrations.", 502)
    if r.status_code == 404:
        return UpstreamError(f"{service} returned 404 for {r.request.url.path}: the repository, branch, PR or file does not exist or the token cannot see it.", 502)
    return UpstreamError(f"{service} returned HTTP {r.status_code} for {r.request.url.path}: {r.text[:200]}", 502)


def _record(request: Request, exc: BaseException) -> str:
    error_id = uuid.uuid4().hex[:10]
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log.error("error %s on %s %s\n%s", error_id, request.method, request.url.path, text)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"=== {datetime.now(timezone.utc).isoformat()} error {error_id} {request.method} {request.url.path}\n{text}\n")
    except OSError:
        pass
    return error_id


async def upstream_error_handler(request: Request, exc: UpstreamError):
    error_id = _record(request, exc)
    return JSONResponse({"detail": str(exc), "error_id": error_id}, status_code=exc.status_code)


async def unhandled_error_handler(request: Request, exc: Exception):
    error_id = _record(request, exc)
    if isinstance(exc, httpx.HTTPStatusError):
        up = upstream_message(exc, service_name(exc.request.url.host or "", exc.request.url.host or "The outside service"))
        return JSONResponse({"detail": str(up), "error_id": error_id}, status_code=up.status_code)
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException)):
        return JSONResponse({"detail": f"Could not reach an outside service: {exc}", "error_id": error_id}, status_code=502)
    msg = str(exc).strip() or type(exc).__name__
    if "database is locked" in msg:
        msg = "The database was busy with another write for too long; retry in a moment"
    return JSONResponse({"detail": f"Unexpected error ({type(exc).__name__}): {msg[:300]}. Logged as error {error_id}.", "error_id": error_id}, status_code=500)


class CatchErrorsMiddleware:
    """Pure ASGI middleware placed inside CORS, so error responses still carry CORS headers and reach the page."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def _send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as exc:  # noqa: BLE001 — last line of defence
            if started:
                raise
            request = Request(scope)
            handler = upstream_error_handler if isinstance(exc, UpstreamError) else unhandled_error_handler
            response = await handler(request, exc)
            await response(scope, receive, send)
