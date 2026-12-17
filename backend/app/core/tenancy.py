"""Tenant (organization) isolation.

Every tenant-owned table carries ``organization_id`` (``TenantScoped`` mixin). The authenticated request sets
``current_org`` (see ``app.core.security.authenticate``); two SQLAlchemy session events then

* add ``organization_id == current_org`` to every ORM SELECT (``with_loader_criteria``), including ``Session.get``;
* stamp ``organization_id`` on new tenant rows at flush time and refuse writes to rows of another organization.

With authentication disabled (local single-user mode) ``current_org`` is unset and no filter is applied. Background
tasks that must see every tenant (startup recovery, migrations) use ``system_context()``.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import String, event
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, with_loader_criteria

current_org: ContextVar[str | None] = ContextVar("changeradar_current_org", default=None)
current_user: ContextVar[dict | None] = ContextVar("changeradar_current_user", default=None)
_system: ContextVar[bool] = ContextVar("changeradar_system_context", default=False)


class TenantIsolationError(PermissionError):
    pass


class TenantScoped:
    @declared_attr
    def organization_id(cls) -> Mapped[str | None]:  # noqa: N805
        return mapped_column(String(36), index=True, nullable=True)


@contextmanager
def system_context():
    token = _system.set(True)
    try:
        yield
    finally:
        _system.reset(token)


@contextmanager
def org_context(org_id: str | None):
    token = current_org.set(org_id)
    try:
        yield
    finally:
        current_org.reset(token)


def active_org() -> str | None:
    return None if _system.get() else current_org.get()


@event.listens_for(Session, "do_orm_execute")
def _filter_by_tenant(state):
    org = active_org()
    if org is None or not (state.is_select or state.is_update or state.is_delete):
        return
    state.statement = state.statement.options(
        with_loader_criteria(TenantScoped, lambda cls: cls.organization_id == org, include_aliases=True))


@event.listens_for(Session, "before_flush")
def _stamp_tenant(session, flush_context, instances):
    org = active_org()
    if org is None:
        return
    for obj in session.new:
        if isinstance(obj, TenantScoped):
            if obj.organization_id is None:
                obj.organization_id = org
            elif obj.organization_id != org:
                raise TenantIsolationError("Cannot create a record for another organization.")
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, TenantScoped) and obj.organization_id not in (None, org):
            raise TenantIsolationError("Cannot modify a record of another organization.")
