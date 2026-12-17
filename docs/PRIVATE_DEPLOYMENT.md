# Private deployment and operations (Phase 12)

ChangeRadar runs entirely inside your network. Nothing is sent outside unless you configure an external LLM, a hosted
Git provider or an MCP server.

## Topologies

| Option | When | Components |
|---|---|---|
| Single node, no Docker (default) | Laptops, office machines without admin rights, small teams | Python 3.11+ (FastAPI/uvicorn), Node.js 20+ (Next.js), SQLite, Chroma on disk, NetworkX graph in SQLite |
| Single server behind TLS | Team server | As above + reverse proxy (IIS, nginx, Caddy) terminating HTTPS; `AUTH_COOKIE_SECURE=true` |
| Multi-user production | Many concurrent users | `DATABASE_URL=postgresql+psycopg://…` (migrations are PostgreSQL-compatible), API behind a load balancer, shared disk or object storage for Chroma |
| Air-gapped | No internet | Ollama for LLMs (`LLM_PROVIDER=ollama`), pre-downloaded MiniLM in the Hugging Face cache (or `EMBEDDING_PROVIDER=hashing`), `RAG_RERANKER_PROVIDER=lexical`, `local_git` provider |

## Start as a service without admin rights

- **Windows:** Task Scheduler → "Run only when user is logged on" → `python -m uvicorn app.main:app --port 8000`
  (start in `backend`) and `npm.cmd run start` (start in `frontend`).
- **Linux:** `systemd --user` units, or cron `@reboot`.

## Security configuration checklist

Settings → *Backup & readiness* computes this from the running configuration.

- `AUTH_ENABLED=true`; first run creates the organization and admin (or set `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`).
- `AUTH_SECRET_KEY` set to a long random value (otherwise one is generated into `AUTH_SECRET_FILE`, readable only by the service user).
- HTTPS in front of the API and UI, then `AUTH_COOKIE_SECURE=true` (adds HSTS).
- `MCP_ALLOW_INSECURE_HTTP=false`, `SOURCE_CONTROL_VERIFY_TLS=true` (use `SOURCE_CONTROL_CA_BUNDLE` for a corporate CA).
- Secrets only in the backend environment (`.env` or the OS secret store); MCP headers as `env:NAME`.
- Rotate API tokens per integration (one token per collector / pipeline); revoke in Settings.

What the API enforces: scrypt password hashes, signed HttpOnly SameSite=Lax session cookie, CSRF header on cookie
writes, account lockout after repeated failures, per-IP login rate limit, role checks (viewer / engineer / admin),
organization isolation on every tenant table (queries are filtered and writes to another organization are refused),
ingestion tokens limited to telemetry/deployment endpoints, security headers, request-size limit, audit log of writes.

## Backup and recovery

```bash
python scripts/backup_restore.py backup nightly      # consistent copy of database, graph, checkpoints, vectors
python scripts/backup_restore.py verify <file>       # checksums + SQLite integrity
python scripts/backup_restore.py restore <file>      # with the API stopped
```

Schedule `backup` daily. Recovery point = last backup; recovery time = restore time plus API start. Restore was
validated by automated test (data changed after the backup is rolled back).

## Performance

`python scripts/load_test.py --api … --token … --application … --concurrency 16 --seconds 30` measures the main read
paths. SQLite is single-writer: for many concurrent writers use PostgreSQL. Telemetry tables grow with traffic; keep the
OpenTelemetry Collector's sampling (e.g. `probabilistic_sampler`) and batch processor on for busy services.

## Enterprise connectors

SAP (Gateway OData catalog + `$metadata`, configurable transport entity set) and Pega (DX API v2 case types,
Deployment Manager deployments) are read-only connectors under Integrations → SAP & Pega. They were validated against
the local simulators in `backend/scripts/enterprise_simulators.py`, **not** against real SAP or Pega systems; validate
against your systems before relying on them.
