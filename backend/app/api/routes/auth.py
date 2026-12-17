"""Sign-in, first-run setup, users, API tokens and audit log (Phase 12)."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (COOKIE, ROLES, check_login_rate, hash_password, issue_session, new_api_token,
                               password_problems, register_failed_login, verify_password)
from app.core.tenancy import TenantScoped, current_user, system_context
from app.db.base import Base
from app.db.session import get_db
from app.models.organization import Organization
from app.models.phase10_12 import ApiToken, AuditLog, User

router = APIRouter(tags=["authentication and administration"])
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SetupIn(BaseModel):
    organization: str = Field(min_length=2, max_length=160)
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(pattern=EMAIL, max_length=254)
    password: str = Field(min_length=12, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class UserIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(pattern=EMAIL, max_length=254)
    role: str = Field(pattern="^(admin|engineer|viewer)$")
    password: str = Field(min_length=12, max_length=200)


class UserPatch(BaseModel):
    role: str | None = Field(default=None, pattern="^(admin|engineer|viewer)$")
    active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=200)


class TokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    scope: str = Field(default="ingest", pattern="^(ingest|api)$")
    role: str = Field(default="viewer", pattern="^(admin|engineer|viewer)$")


def _user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active,
            "organization_id": u.organization_id, "last_login_at": u.last_login_at, "created_at": u.created_at}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:160] or "org"


def adopt_unowned_records(db: Session, org_id: str) -> int:
    """Rows created before authentication was enabled belong to the first organization."""
    total = 0
    with system_context():
        for table in Base.metadata.sorted_tables:
            if "organization_id" in table.c and table.name not in ("users",):
                total += db.execute(update(table).where(table.c.organization_id.is_(None)).values(organization_id=org_id)).rowcount or 0
    return total


def create_first_admin(db: Session, organization: str, name: str, email: str, password: str) -> User:
    with system_context():
        if db.scalar(select(func.count()).select_from(User)):
            raise HTTPException(409, "Setup has already been completed.")
        problems = password_problems(password)
        if problems:
            raise HTTPException(422, "Password needs " + ", ".join(problems) + ".")
        org = Organization(name=organization, slug=_slug(organization))
        db.add(org); db.flush()
        user = User(organization_id=org.id, email=email.lower(), name=name, role="admin", password_hash=hash_password(password))
        db.add(user); db.flush()
        adopt_unowned_records(db, org.id)
        db.commit(); db.refresh(user)
        return user


def bootstrap_admin_from_env(db: Session) -> None:
    if settings.auth_enabled and settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        with system_context():
            if not db.scalar(select(func.count()).select_from(User)):
                create_first_admin(db, "Default organization", "Administrator", settings.bootstrap_admin_email, settings.bootstrap_admin_password)


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=settings.auth_cookie_secure,
                        max_age=settings.auth_session_hours * 3600, path="/")


@router.get("/auth/status")
def auth_status(db: Session = Depends(get_db)):
    with system_context():
        users = db.scalar(select(func.count()).select_from(User)) or 0
    return {"auth_enabled": settings.auth_enabled, "needs_setup": settings.auth_enabled and users == 0}


@router.post("/auth/setup", status_code=201)
def setup(payload: SetupIn, response: Response, db: Session = Depends(get_db)):
    if not settings.auth_enabled:
        raise HTTPException(400, "Authentication is disabled (AUTH_ENABLED=false).")
    user = create_first_admin(db, payload.organization, payload.name, payload.email, payload.password)
    token = issue_session(user)
    _set_cookie(response, token)
    return {"user": _user_out(user), "token": token}


@router.post("/auth/login")
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    check_login_rate(request.client.host if request.client else "unknown")
    with system_context():
        user = db.scalar(select(User).where(User.email == payload.email.lower()))
        now = datetime.now(timezone.utc)
        if user and user.locked_until and user.locked_until.replace(tzinfo=user.locked_until.tzinfo or timezone.utc) > now:
            raise HTTPException(423, "Account temporarily locked after repeated failed sign-ins.")
        if not user or not user.active or not verify_password(payload.password, user.password_hash):
            if user:
                register_failed_login(user); db.commit()
            raise HTTPException(401, "Email or password is incorrect.")
        user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
        db.add(AuditLog(organization_id=user.organization_id, actor=user.email, action="auth.login", resource="/auth/login"))
        db.commit(); db.refresh(user)
        token = issue_session(user)
    _set_cookie(response, token)
    return {"user": _user_out(user), "token": token}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"signed_out": True}


@router.get("/auth/me")
def me(db: Session = Depends(get_db)):
    principal = current_user.get()
    if principal is None:
        return {"auth_enabled": False, "user": {"name": "Local user", "email": "local", "role": "admin"}, "organization": None}
    org = db.get(Organization, principal["org"]) if principal.get("org") else None
    return {"auth_enabled": True, "user": principal, "organization": {"id": org.id, "name": org.name} if org else None}


@router.get("/auth/users")
def list_users(db: Session = Depends(get_db)):
    return [_user_out(u) for u in db.scalars(select(User).order_by(User.created_at))]


@router.post("/auth/users", status_code=201)
def create_user(payload: UserIn, db: Session = Depends(get_db)):
    problems = password_problems(payload.password)
    if problems:
        raise HTTPException(422, "Password needs " + ", ".join(problems) + ".")
    with system_context():
        if db.scalar(select(User).where(User.email == payload.email.lower())):
            raise HTTPException(409, "A user with this email already exists.")
    user = User(email=payload.email.lower(), name=payload.name, role=payload.role, password_hash=hash_password(payload.password))
    db.add(user); db.commit(); db.refresh(user)
    return _user_out(user)


@router.patch("/auth/users/{user_id}")
def update_user(user_id: str, payload: UserPatch, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")
    principal = current_user.get()
    if principal and principal["id"] == user.id and (payload.active is False or (payload.role and payload.role != "admin")):
        raise HTTPException(409, "You cannot demote or disable your own account.")
    if payload.role:
        user.role = payload.role
    if payload.active is not None:
        user.active = payload.active
    if payload.password:
        problems = password_problems(payload.password)
        if problems:
            raise HTTPException(422, "Password needs " + ", ".join(problems) + ".")
        user.password_hash = hash_password(payload.password)
    db.commit(); db.refresh(user)
    return _user_out(user)


@router.get("/auth/tokens")
def list_tokens(db: Session = Depends(get_db)):
    return [{"id": t.id, "name": t.name, "scope": t.scope, "role": t.role, "prefix": t.token_prefix, "revoked": t.revoked,
             "last_used_at": t.last_used_at, "created_at": t.created_at} for t in db.scalars(select(ApiToken).order_by(desc(ApiToken.created_at)))]


@router.post("/auth/tokens", status_code=201)
def create_token(payload: TokenIn, db: Session = Depends(get_db)):
    raw, prefix, digest = new_api_token()
    principal = current_user.get()
    row = ApiToken(name=payload.name, scope=payload.scope, role=payload.role if payload.scope == "api" else "engineer",
                   token_prefix=prefix, token_hash=digest, created_by=principal["id"] if principal else None)
    db.add(row); db.commit()
    return {"id": row.id, "name": row.name, "scope": row.scope, "role": row.role, "token": raw,
            "note": "Copy this token now; it is stored only as a hash and cannot be shown again."}


@router.delete("/auth/tokens/{token_id}")
def revoke_token(token_id: str, db: Session = Depends(get_db)):
    row = db.get(ApiToken, token_id)
    if not row:
        raise HTTPException(404, "Token not found.")
    row.revoked = True; db.commit()
    return {"id": row.id, "revoked": True}


@router.get("/audit")
def audit_log(limit: int = 100, db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(desc(AuditLog.created_at)).limit(max(1, min(limit, 500))))
    return [{"id": r.id, "actor": r.actor, "action": r.action, "resource": r.resource, "status_code": r.status_code,
             "details": r.details, "created_at": r.created_at} for r in rows]


def roles() -> tuple[str, ...]:
    return ROLES
