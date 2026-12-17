"""Backup/restore and production-readiness checks (Phase 12)."""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings


def _sqlite_path(url: str) -> Path | None:
    return Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite:///") else None


def _stores() -> dict[str, Path]:
    stores = {"chroma": Path(settings.chroma_persist_directory)}
    for name, value in (("database", _sqlite_path(settings.database_url)), ("graph", Path(settings.graph_database_path)),
                        ("checkpoints", Path(settings.langgraph_checkpoint_path))):
        if value:
            stores[name] = value
    return stores


def create_backup(label: str = "manual") -> dict:
    """Consistent online copy of every SQLite store (sqlite3 backup API) + the Chroma directory, as one .tar.gz."""
    out_dir = Path(settings.backup_directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = out_dir / f"changeradar-{stamp}-{label}.tar.gz"
    manifest = {"created_at": stamp, "label": label, "files": {}}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name, path in _stores().items():
            if not path.exists():
                continue
            if path.is_dir():
                shutil.copytree(path, tmp / name)
            else:
                src = sqlite3.connect(str(path))
                dst = sqlite3.connect(str(tmp / f"{name}.sqlite"))
                with dst:
                    src.backup(dst)
                src.close(); dst.close()
                manifest["files"][name] = hashlib.sha256((tmp / f"{name}.sqlite").read_bytes()).hexdigest()
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        with tarfile.open(target, "w:gz") as tar:
            for item in tmp.iterdir():
                tar.add(item, arcname=item.name)
    return {"file": str(target), "bytes": target.stat().st_size, "manifest": manifest}


def list_backups() -> list[dict]:
    out_dir = Path(settings.backup_directory)
    return [{"file": p.name, "bytes": p.stat().st_size, "created_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc)}
            for p in sorted(out_dir.glob("changeradar-*.tar.gz"), reverse=True)] if out_dir.exists() else []


def verify_backup(file_name: str) -> dict:
    path = (Path(settings.backup_directory) / file_name).resolve()
    if Path(settings.backup_directory).resolve() not in path.parents or not path.exists():
        raise FileNotFoundError("Backup not found.")
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(path) as tar:
        tar.extractall(tmp, filter="data")
        manifest = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
        checks = {}
        for name, digest in manifest["files"].items():
            f = Path(tmp) / f"{name}.sqlite"
            ok_hash = hashlib.sha256(f.read_bytes()).hexdigest() == digest
            con = sqlite3.connect(str(f))
            ok_integrity = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = con.execute("select count(*) from sqlite_master where type='table'").fetchone()[0]
            con.close()
            checks[name] = {"hash_ok": ok_hash, "integrity": ok_integrity, "tables": tables}
    return {"file": file_name, "valid": all(c["hash_ok"] and c["integrity"] for c in checks.values()), "checks": checks}


def restore_backup(file_name: str) -> dict:
    """Restores into the configured locations. Run with the API stopped (scripts/backup_restore.py restore)."""
    verification = verify_backup(file_name)
    if not verification["valid"]:
        raise ValueError("Backup failed verification; not restoring.")
    path = Path(settings.backup_directory) / file_name
    stores = _stores()
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(path) as tar:
        tar.extractall(tmp, filter="data")
        for name, dest in stores.items():
            src = Path(tmp) / (name if name == "chroma" else f"{name}.sqlite")
            if not src.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(src, dest)
            else:
                shutil.copy2(src, dest)
    return {"restored": file_name, "stores": list(stores)}


def readiness(db) -> dict:
    """Production-readiness checklist computed from the running configuration."""
    from sqlalchemy import func, select
    from app.db.migrations import upgrade_database  # noqa: F401  (import check)
    from app.models.phase10_12 import User
    from app.core.tenancy import system_context
    checks = []

    def add(name, ok, detail, severity="required"):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "severity": severity})

    add("Authentication enabled", settings.auth_enabled, "AUTH_ENABLED=true")
    with system_context():
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True))) or 0
    add("At least one active admin", admins >= 1 or not settings.auth_enabled, f"{admins} admin(s)")
    add("Session secret configured", bool(settings.auth_secret_key) or Path(settings.auth_secret_file).exists(),
        "AUTH_SECRET_KEY set or generated secret file present")
    add("Secure cookies (HTTPS)", settings.auth_cookie_secure, "AUTH_COOKIE_SECURE=true behind HTTPS", "recommended")
    add("TLS verification for source control", settings.source_control_verify_tls, "SOURCE_CONTROL_VERIFY_TLS=true")
    add("MCP over HTTPS only", not settings.mcp_allow_insecure_http, "MCP_ALLOW_INSECURE_HTTP=false", "recommended")
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from app.db.migrations import alembic_config
    with db.get_bind().connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    add("Database schema at latest migration", current == head, f"current {current}, head {head}")
    backups = list_backups()
    recent = backups and (datetime.now(timezone.utc) - backups[0]["created_at"]).days < 1
    add("Backup in the last 24 hours", recent, backups[0]["file"] if backups else "no backups", "recommended")
    add("Database is not SQLite (multi-user production)", not settings.database_url.startswith("sqlite"),
        "SQLite is fine for a single node; use PostgreSQL for concurrent multi-user production", "recommended")
    from app.ai.llm_gateway import llm_status
    st = llm_status()
    if not st.get("configured"):
        add("Language model reachable", False, "not configured — deterministic, evidence-based fallbacks in use", "recommended")
    else:
        ok_at, fail_at = st.get("last_success_at") or 0, st.get("last_failure_at") or 0
        if ok_at and ok_at >= fail_at:
            detail, ok = f"{st['model']}: last call succeeded", True
        elif fail_at:
            detail, ok = f"{st['model']}: last call failed ({st.get('last_error')}) — deterministic fallbacks in use", False
        else:
            detail, ok = f"{st['model']}: configured, not called since start (reachability unknown)", False
        add("Language model reachable", ok, detail, "recommended")
    required_ok = all(c["ok"] for c in checks if c["severity"] == "required")
    return {"ready": required_ok, "checks": checks}
