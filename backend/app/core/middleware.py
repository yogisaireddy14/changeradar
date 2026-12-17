"""Security headers, request-size limit and audit logging of writes (Phase 12)."""
from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.config import settings

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}
SKIP_AUDIT = ("/api/v1/operations/otlp/", "/api/v1/operations/telemetry/ingest", "/api/v1/auth/login", "/api/v1/assistant/ask")


class HardeningMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_request_bytes:
            return JSONResponse({"detail": "Request body too large."}, status_code=413)
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            if key == "Content-Security-Policy" and request.url.path.startswith(("/docs", "/redoc")):
                continue
            response.headers.setdefault(key, value)
        if settings.auth_cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/v1/") \
                and not request.url.path.startswith(SKIP_AUDIT):
            principal = getattr(request.state, "principal", None)
            try:
                from app.db.session import get_db
                from app.models.phase10_12 import AuditLog
                from app.core.tenancy import system_context
                provider = request.app.dependency_overrides.get(get_db, get_db)()  # same database as the request
                db = next(provider)
                with system_context():
                    db.add(AuditLog(organization_id=principal["org"] if principal else None,
                                    actor=principal["email"] if principal else "anonymous",
                                    action=f"{request.method} {request.scope.get('route').path if request.scope.get('route') else request.url.path}",
                                    resource=request.url.path, status_code=response.status_code))
                    db.commit()
                provider.close()
            except Exception:
                pass  # auditing must never break the request
        return response
