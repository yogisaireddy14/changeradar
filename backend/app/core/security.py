"""Authentication, role-based access control and request hardening (Phase 12).

* Users sign in with email + password (scrypt hashes). The session is an HMAC-SHA256 signed token sent as an
  HttpOnly cookie (browser) or ``Authorization: Bearer`` (API clients).
* API tokens (``crk_…``) are stored as SHA-256 hashes; scope ``ingest`` may only post telemetry/deployment events,
  scope ``api`` acts with the token's role (used by the ChangeRadar MCP server and CI).
* Roles: viewer (read only), engineer (read + write), admin (+ users, tokens, integrations, MCP servers, backup).
* Cookie-authenticated writes must carry ``X-Requested-With`` (CSRF defence together with SameSite=Lax).
* Repeated failed logins lock the account; every write is recorded in the audit log.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tenancy import current_org, current_user, system_context
from app.db.session import get_db

ROLES = ("viewer", "engineer", "admin")
COOKIE = "changeradar_session"
PUBLIC_PATHS = {"/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/status", "/api/v1/auth/setup"}
SIGNED_WEBHOOK_PREFIXES = ("/api/v1/webhooks/",)  # verified by provider signatures in their routes
INGEST_PATHS = ("/api/v1/operations/otlp/", "/api/v1/operations/telemetry/ingest", "/api/v1/operations/webhooks/deployment",
                "/api/v1/operations/deployments")
ADMIN_WRITE_PREFIXES = ("/api/v1/auth/users", "/api/v1/auth/tokens", "/api/v1/integrations", "/api/v1/mcp/servers",
                        "/api/v1/mcp/bindings", "/api/v1/admin", "/api/v1/organizations", "/api/v1/enterprise/connectors")
ADMIN_READ_PREFIXES = ("/api/v1/auth/users", "/api/v1/auth/tokens", "/api/v1/admin", "/api/v1/audit")


# ---------- passwords ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_b64, digest_b64 = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except Exception:
        return False


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 12:
        problems.append("at least 12 characters")
    if password.lower() == password or password.upper() == password:
        problems.append("upper- and lower-case letters")
    if not any(c.isdigit() for c in password):
        problems.append("a digit")
    return problems


# ---------- signed session tokens ----------
_secret_cache: bytes | None = None


def _secret() -> bytes:
    global _secret_cache
    if settings.auth_secret_key:
        return settings.auth_secret_key.encode()
    if _secret_cache is None:
        path = Path(settings.auth_secret_file)
        if path.exists():
            _secret_cache = path.read_bytes().strip()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _secret_cache = secrets.token_hex(32).encode()
            path.write_bytes(_secret_cache)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    return _secret_cache


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def issue_session(user) -> str:
    payload = {"sub": user.id, "org": user.organization_id, "role": user.role, "exp": int(time.time()) + settings.auth_session_hours * 3600}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_session(token: str) -> dict | None:
    try:
        body, sig = token.split(".")
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(body))
        return payload if payload.get("exp", 0) > time.time() else None
    except Exception:
        return None


# ---------- API tokens ----------
def new_api_token() -> tuple[str, str, str]:
    raw = "crk_" + secrets.token_urlsafe(32)
    return raw, raw[:10], hashlib.sha256(raw.encode()).hexdigest()


def _lookup_api_token(db: Session, raw: str):
    from app.models.phase10_12 import ApiToken
    with system_context():
        token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hashlib.sha256(raw.encode()).hexdigest(),
                                                 ApiToken.revoked.is_(False)))
        if token:
            now = datetime.now(timezone.utc)
            last = token.last_used_at.replace(tzinfo=timezone.utc) if token.last_used_at and token.last_used_at.tzinfo is None else token.last_used_at
            if last is None or (now - last).total_seconds() > 60:  # at most one write per token per minute
                token.last_used_at = now
                db.commit()
        return token


# ---------- request authentication ----------
def _role_allows(role: str, method: str, path: str) -> bool:
    write = method not in ("GET", "HEAD", "OPTIONS")
    if path.startswith(ADMIN_READ_PREFIXES) or (write and path.startswith(ADMIN_WRITE_PREFIXES)):
        return role == "admin"
    if write:
        return role in ("engineer", "admin")
    return role in ROLES


async def authenticate(request: Request, db: Session = Depends(get_db)) -> dict | None:
    """Router-level dependency. Sets the tenant context for the rest of the request."""
    if not settings.auth_enabled:
        return None
    path, method = request.url.path, request.method
    if path in PUBLIC_PATHS or path.startswith(SIGNED_WEBHOOK_PREFIXES) or method == "OPTIONS":
        return None
    principal = None
    header = request.headers.get("authorization", "")
    bearer = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if bearer.startswith("crk_"):
        token = _lookup_api_token(db, bearer)
        if token is None:
            raise HTTPException(401, "Invalid or revoked API token.")
        if token.scope == "ingest" and not path.startswith(INGEST_PATHS):
            raise HTTPException(403, "This ingestion token may only send telemetry and deployment events.")
        principal = {"id": token.id, "email": f"token:{token.name}", "org": token.organization_id,
                     "role": "engineer" if token.scope == "ingest" else token.role, "kind": "token"}
    else:
        cookie = request.cookies.get(COOKIE)
        session = read_session(bearer or cookie or "")
        if session is None:
            raise HTTPException(401, "Sign in required.")
        if cookie and not bearer and method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "ChangeRadar":
            raise HTTPException(403, "Missing X-Requested-With header.")
        from app.models.phase10_12 import User
        with system_context():
            user = db.get(User, session["sub"])
        if user is None or not user.active:
            raise HTTPException(401, "Account disabled.")
        principal = {"id": user.id, "email": user.email, "name": user.name, "org": user.organization_id, "role": user.role, "kind": "user"}
    if not _role_allows(principal["role"], method, path):
        raise HTTPException(403, f"Role '{principal['role']}' may not {method} {path}.")
    current_org.set(principal["org"])
    current_user.set(principal)
    request.state.principal = principal
    return principal


def actor_name(default: str = "system") -> str:
    principal = current_user.get()
    return principal["email"] if principal else default


# ---------- login rate limiting (per client IP, in memory) ----------
_attempts: dict[str, list[float]] = {}


def check_login_rate(client: str, limit: int = 10, window: int = 300) -> None:
    now = time.time()
    hits = [t for t in _attempts.get(client, []) if now - t < window]
    if len(hits) >= limit:
        raise HTTPException(429, "Too many sign-in attempts. Try again in a few minutes.")
    hits.append(now)
    _attempts[client] = hits


def register_failed_login(user) -> None:
    user.failed_logins += 1
    if user.failed_logins >= settings.auth_max_failed_logins:
        user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=settings.auth_lockout_minutes)
        user.failed_logins = 0
