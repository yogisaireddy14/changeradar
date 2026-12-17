"""Generate the OmniCommerce knowledge base (8 categories) from the world model.

    python gen_kb.py --repo /path/to/omnicommerce --out ../../data/omnicommerce/knowledge

Each document's file stem is its document id (used by the golden dataset's relevant_document_ids).
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import omni_world as w

SYNTH = "> Synthetic OmniCommerce knowledge (generated from the repository and a fixed-seed history). Facts about services, ports, dependencies, tables and events come from the repository; incidents, PRs, tests and runbooks are synthetic.\n"


class KB:
    def __init__(self, out: Path):
        self.out = out
        self.index: list[dict] = []

    def md(self, category: str, doc_id: str, title: str, body: str, services: list[str] | None = None, source_type: str = "document"):
        path = self.out / category / f"{doc_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {title}\n\n{SYNTH}\n{body.strip()}\n", encoding="utf-8")
        self.index.append({"id": doc_id, "category": category, "title": title, "file": f"{category}/{path.name}", "services": services or [], "source_type": source_type})

    def raw(self, category: str, doc_id: str, filename: str, content: bytes | str, title: str, services=None, source_type="document"):
        path = self.out / category / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        self.index.append({"id": doc_id, "category": category, "title": title, "file": f"{category}/{filename}", "services": services or [], "source_type": source_type})


def bullets(items) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "- none"


# ------------------------------------------------------------------ 1. architecture
def architecture(kb: KB, W: dict):
    S = W["services"]
    domains: dict[str, list] = {}
    for s in S.values():
        domains.setdefault(s.domain, []).append(s)
    fan_out = sorted(S.values(), key=lambda s: -len(s.dependencies))
    fan_in = sorted(S.values(), key=lambda s: -len(s.consumers))
    kb.md("architecture", "arch-system-overview", "OmniCommerce system architecture overview", f"""
OmniCommerce is a marketplace built from **{len(S)} independently deployable services** in five languages:
{', '.join(f"{sum(1 for s in S.values() if s.language == l)} {w.FRAMEWORK[l][1]} ({w.FRAMEWORK[l][0]})" for l in w.FRAMEWORK)}.
External traffic enters through **api-gateway** (port {S['api-gateway'].port}); services communicate over HTTP and integration events
(`contracts/events`). Each service owns its data store (ADR-001): PostgreSQL for transactional services, MongoDB for reviews and support,
Redis for carts, computed prices and rate limits, Elasticsearch for search, Neo4j for recommendations and ClickHouse for analytics.

## Domains
{chr(10).join(f"- **{d}**: {', '.join(x.name for x in v)}" for d, v in sorted(domains.items()))}

## Hotspots
- Highest fan-out (calls the most services): **{fan_out[0].name}** with {len(fan_out[0].dependencies)} dependencies — the checkout orchestrator.
- Most depended-on services: {', '.join(f"**{s.name}** ({len(s.consumers)} consumers)" for s in fan_in[:4])}.
- Shared contract hotspots: pricing-service (price shape), product-service (product identifier), user-service (identity token claims), OrderCreated event.

## Checkout flow
api-gateway → order-service → (user-service, cart-service, pricing-service, inventory-service, fraud-detection-service, payment-service) → OrderCreated →
(payment-service, shipping-service, notification-service, loyalty-service, analytics-service, audit-service, fraud-detection-service, customer-support-service).
""", list(S))
    for d, members in sorted(domains.items()):
        lines = []
        for s in members:
            lines.append(f"### {s.name}\n{s.description}. {s.runtime[1]} on {s.runtime[0]}, port {s.port}, data: {', '.join(w.DB_LABEL[x] for x in s.databases)}.\n"
                         f"- Depends on: {', '.join(s.dependencies) or 'no other service'}\n- Used by: {', '.join(s.consumers) or 'no other service (entry point or leaf)'}")
        kb.md("architecture", f"arch-domain-{d}", f"{d.capitalize()} domain architecture", "\n\n".join(lines), [s.name for s in members])
    edges = [(s.name, d) for s in S.values() for d in s.dependencies]
    kb.md("architecture", "arch-service-dependencies", "Service dependency map", f"""
The table lists every declared dependency (caller → provider). Source: `docs/dependency-graph.mmd` and each `service.json`.
There are **{len(edges)} dependencies** between {len(S)} services.

| Caller | Depends on |
|---|---|
{chr(10).join(f"| {s.name} | {', '.join(s.dependencies) or '—'} |" for s in S.values())}

## Reverse dependencies (who breaks if a provider changes)
| Provider | Direct consumers | Count |
|---|---|---|
{chr(10).join(f"| {s.name} | {', '.join(s.consumers) or '—'} | {len(s.consumers)} |" for s in sorted(S.values(), key=lambda s: -len(s.consumers)))}
""", list(S))
    mermaid = "\n".join(f"  {a.replace('-', '_')} --> {b.replace('-', '_')}" for a, b in edges)
    kb.md("architecture", "arch-component-diagram", "Component diagram", f"""
```mermaid
flowchart LR
{mermaid}
```
Event flows are shown in the event catalog (database-and-data/data-event-catalog). Dashed lines in architecture reviews denote asynchronous event consumption.
""", list(S))
    for adr in W["adrs"]:
        kb.md("architecture", adr["id"].lower(), f"{adr['id']}: {adr['title']}", f"""
**Status:** Accepted

## Decision
{adr['decision']}

## Consequences
{adr['consequences']}
""")
    hot = []
    for s in fan_in[:6]:
        hot.append(f"## {s.name}\nChanging the API or events of {s.name} can break {len(s.consumers)} direct consumers: {', '.join(s.consumers)}. "
                   f"Coordinate releases per ADR-007 (provider first, backward compatible).")
    kb.md("architecture", "arch-blast-radius-guide", "Blast-radius guide for shared providers", "\n\n".join(hot), [s.name for s in fan_in[:6]])


# ------------------------------------------------------------------ 2. source code
def source_code(kb: KB, W: dict, repo: Path):
    S = W["services"]
    for s in S.values():
        lang, fw, build = s.runtime
        code = (repo / s.entry_file).read_text() if s.entry_file else ""
        handlers = {"java": [("Application.main", "boots Spring"), ("Application.health", "GET /health"), ("Application.get", f"GET {s.resource}/{{id}}"), ("Application.create", f"POST {s.resource}")],
                    "python": [("health()", "GET /health"), ("get_entity(entity_id)", f"GET {s.resource}/{{entity_id}}"), ("create(command: Command)", f"POST {s.resource}")],
                    "node": [("app.get('/health')", "GET /health"), (f"app.get('{s.resource}/:id')", "read"), (f"app.post('{s.resource}')", "command (HTTP 202)")],
                    "go": [("main()", "registers Gin routes"), ('r.GET("/health")', "health"), (f'r.GET("{s.resource}/:id")', "read"), (f'r.POST("{s.resource}")', "command (HTTP 202)")],
                    "dotnet": [("app.MapGet(\"/health\")", "health"), (f"app.MapGet(\"{s.resource}/{{id}}\")", "read"), (f"app.MapPost(\"{s.resource}\")", "command (Accepted)")]}[s.language]
        imports = sorted({l.strip() for l in code.splitlines() if l.strip().startswith(("import ", "from ", "using ", "const ", "package "))})[:8]
        port_note = (f"The code default port is **{s.code_port}** but `service.json` assigns **{s.port}**; always set `PORT` (known configuration gap)."
                     if s.code_port and s.code_port != s.port else
                     f"Port {s.port} (code default matches service.json)." if s.code_port else f"No port default in code; the port ({s.port}) comes from `PORT` / the launch command.")
        kb.md("source-code", f"code-{s.short}", f"{s.name} source code guide", f"""
**Language:** {lang} · **Framework:** {fw} · **Build:** {build} · **Entry point:** `{s.entry_file}`

## Structure and handlers
{bullets(f"`{h}` — {d}" for h, d in handlers)}

All handlers are starter implementations: the GET route returns `{{service, id, status: "FOUND"}}` and the POST route accepts a JSON payload.
Persistence is not yet wired; the repository layer for {', '.join(w.DB_LABEL[d] for d in s.databases)} is the next implementation step.

## Imports
{bullets(f"`{i}`" for i in imports)}

## Configuration
Environment variables (from `.env.example`): {', '.join(f'`{v}`' for v in s.env_vars)}.
{port_note}

## Business logic (specification)
{bullets(w.RULES.get(s.name, []))}

## Outbound dependencies
{bullets(s.dependencies)}
""", [s.name], "code")
    kb.md("source-code", "code-conventions", "Cross-language coding conventions", f"""
- Every service exposes `GET /health`, `GET /api/v1/<resource>/{{id}}` and `POST /api/v1/<resource>`.
- POST command routes return **202 Accepted** in Node.js, Go and .NET services and 200 in Java services (inconsistency tracked as tech debt).
- Configuration comes only from environment variables; `.env` files are never committed (see each service's `.env.example`).
- Java services set `server.port=8020` in application.properties and Go services default to 8020; **always set PORT**, otherwise these services collide on 8020.
- Money is NUMERIC(12,2) with a CHAR(3) ISO currency (default INR).
- Identifiers are UUIDs, except `products.sku`, a unique VARCHAR(80) business key.
""")


# ------------------------------------------------------------------ 3. API documentation
def schema_for(s: w.Service) -> dict:
    props = {}
    for table, cols in list(s.tables.items())[:1]:
        for col in cols:
            name = col.split()[0]
            typ = col.split()[1].upper() if len(col.split()) > 1 else "STRING"
            props[name] = {"type": "number" if typ.startswith(("NUMERIC", "INT", "BIGINT", "DECIMAL")) else "boolean" if typ.startswith("BOOL") else "string"}
    if s.name == "pricing-service":
        props = {"productId": {"type": "string", "format": "uuid"}, "amount": {"type": "number"}, "currency": {"type": "string", "example": "INR"}}
    return {"type": "object", "properties": props or {"id": {"type": "string"}}}


def api_docs(kb: KB, W: dict):
    S = W["services"]
    for s in S.values():
        res = s.resource
        spec = {"openapi": "3.0.3", "info": {"title": s.name, "version": "1.4.0", "description": s.description},
                "servers": [{"url": f"http://localhost:{s.port}"}],
                "components": {"securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
                               "schemas": {"Resource": schema_for(s), "Command": {"type": "object", "properties": {"payload": {"type": "object"}}}}},
                "security": [{"bearer": []}],
                "paths": {"/health": {"get": {"summary": "Liveness check", "security": [], "responses": {"200": {"description": "UP"}}}},
                          f"{res}/{{id}}": {"get": {"summary": f"Get a {s.short} resource", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                                                                                                      {"name": "X-User-Id", "in": "header", "required": s.domain != "edge", "schema": {"type": "string"}}],
                                                   "responses": {"200": {"description": "Found", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Resource"}}}}, "404": {"description": "Not found"}}}},
                          res: {"post": {"summary": f"{s.short} command", "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Command"}}}},
                                         "responses": {"200" if s.language == "java" else "202": {"description": "Accepted"}, "422": {"description": "Validation error"}}}}},
                "x-dependencies": s.dependencies, "x-consumers": s.consumers}
        import yaml  # PyYAML ships with the backend
        kb.raw("api", f"openapi-{s.short}", f"openapi-{s.short}.yaml", yaml.safe_dump(spec, sort_keys=False), f"{s.name} OpenAPI specification", [s.name])
        extra = ""
        if s.name == "pricing-service":
            extra = "\n## Price response contract\n`GET /api/v1/pricing/{productId}` returns `{ productId, amount, currency }`. cart-service, order-service, payment-service, recommendation-service, analytics-service and api-gateway read `amount`; changing it requires a versioned endpoint (see rejected PR history)."
        kb.md("api", f"api-{s.short}", f"{s.name} API reference", f"""
Base URL `http://localhost:{s.port}` (behind api-gateway in production). OpenAPI: `openapi-{s.short}.yaml`.

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | /health | liveness (does not check dependencies) | 200 |
| GET | {res}/{{id}} | read one {s.short} resource | 200, 404 |
| POST | {res} | {s.short} command | {"200" if s.language == "java" else "202"}, 422 |

**Authentication:** bearer JWT validated at api-gateway; services read the caller from the `X-User-Id` header (the token's `userId` claim).
**Called by:** {', '.join(s.consumers) or 'external clients via api-gateway'}. **Calls:** {', '.join(s.dependencies) or 'nothing'}.
{extra}
""", [s.name])
    kb.md("api", "api-authentication", "API authentication and identity propagation", """
1. Clients authenticate with user-service and receive a JWT containing the claim **userId**.
2. api-gateway validates the token on every request and forwards `userId` as the **X-User-Id** header.
3. Downstream services (order, cart, loyalty, notification, customer-support, fraud-detection) authorize using X-User-Id.
4. Service-to-service calls inside the cluster use a service token with scope `internal`.

Renaming the `userId` claim (for example to `sub`) breaks every service that reads X-User-Id unless both claims are accepted during a migration window.
""", ["user-service", "api-gateway", "order-service", "cart-service", "loyalty-service", "notification-service", "customer-support-service", "fraud-detection-service"])
    kb.md("api", "api-catalog", "API catalog", "| Service | Port | Resource | OpenAPI |\n|---|---|---|---|\n" +
          "\n".join(f"| {s.name} | {s.port} | {s.resource} | openapi-{s.short}.yaml |" for s in S.values()), list(S))


# ------------------------------------------------------------------ 4. incidents
def incidents(kb: KB, W: dict):
    for inc in W["incidents"]:
        prs = [p for p in W["prs"] if p.get("incident") == inc["id"]]
        cause = next((p for p in prs if p["role"] == "caused"), None)
        fix = next((p for p in prs if p["role"] == "fixed"), None)
        kb.md("incidents", inc["id"].lower(), f"{inc['id']}: {inc['title']}", f"""
**Severity:** {inc['severity']} · **Date:** {inc['date']} · **Duration:** {inc['duration_min']} minutes · **Detected by:** {inc['detected_by']}
**Primary service:** {inc['service']} · **Affected services:** {', '.join(inc['affected'])}
**Customer impact:** {inc['customer_impact']}

## Root cause
{inc['root_cause']}

## Workaround
{inc['workaround']}

## Remediation
{inc['remediation']}

## Related changes
- Triggering change: {f"PR #{cause['number']} ({cause['title']})" if cause else 'unknown'}
- Fix: {f"PR #{fix['number']} ({fix['title']})" if fix else 'pending'}
""", inc["affected"], "incident")
    pm = [i for i in W["incidents"] if i["postmortem"]]
    for inc in pm[:4]:
        lines = [f"Postmortem {inc['id']} ({inc['severity']}, {inc['date']})", f"Service: {inc['service']}. Affected: {', '.join(inc['affected'])}.",
                 f"Impact: {inc['customer_impact']} for {inc['duration_min']} minutes.", f"Root cause: {inc['root_cause']}",
                 f"Remediation: {inc['remediation']}", "Action items: add consumer contract tests; add alert on error-budget burn; document rollback."]
        kb.raw("incidents", f"postmortem-{inc['id'].lower()}", f"postmortem-{inc['id'].lower()}.pdf", pdf(lines), f"Postmortem {inc['id']}", inc["affected"], "incident")
    for inc in pm[4:]:
        kb.md("incidents", f"postmortem-{inc['id'].lower()}", f"Postmortem {inc['id']}: {inc['title']}", f"""
## Summary
{inc['customer_impact']} for {inc['duration_min']} minutes on {inc['date']}.

## Timeline
- T+0: {inc['detected_by']} fired.
- T+10m: on-call identified {inc['service']} as the source.
- T+{inc['duration_min'] // 2}m: workaround applied — {inc['workaround']}
- T+{inc['duration_min']}m: service restored.

## Root cause
{inc['root_cause']}

## Action items
- {inc['remediation']}
- Add a regression test reproducing {inc['id']}.
- Review alert thresholds for {', '.join(inc['affected'])}.
""", inc["affected"], "incident")


# ------------------------------------------------------------------ 5. previous PRs
def prs(kb: KB, W: dict):
    for p in W["prs"]:
        kb.md("pull-requests", f"pr-{p['number']}", f"PR #{p['number']}: {p['title']}", f"""
**Service:** {p['service']} · **Type:** {p['type'].replace('_', ' ')} · **Status:** {p['status']} · **Date:** {p['date']} · **Author:** {p['author']}
**Files:** {', '.join(f'`{f}`' for f in p['files'] if f)}
{f"**Related incident:** {p['incident']} ({'caused it' if p['role'] == 'caused' else 'fixed it'})" if p.get('incident') else ''}
{f"**Fixes regression from:** PR #{p['fixes_pr']}" if p.get('fixes_pr') else ''}

## Change
{p['summary']}

## Review
{p['review']}
""", [p["service"]])


# ------------------------------------------------------------------ 6. testing
def testing(kb: KB, W: dict):
    S = W["services"]
    import random
    rnd = random.Random(99)
    gaps_by = {}
    for s in S.values():
        unit = rnd.randint(18, 140)
        integ = rnd.randint(2, 30)
        cov = rnd.randint(42, 88)
        incs = [i for i in W["incidents"] if s.name in i["affected"]]
        gaps = []
        if s.consumers:
            gaps.append(f"No consumer-driven contract tests with {', '.join(s.consumers[:3])}.")
        if any(e[0] == s.name for e in w.EVENTS.values()):
            gaps.append("Event schema is not validated against contracts/events in CI.")
        if s.databases and s.databases[0] == "postgresql":
            gaps.append("Repository layer not implemented, so integration tests run against an in-memory stub instead of PostgreSQL.")
        gaps_by[s.name] = gaps
        tool = {"java": "JUnit 5 + Spring Boot Test", "python": "pytest", "node": "Jest + supertest", "go": "go test + httptest", "dotnet": "xUnit + WebApplicationFactory"}[s.language]
        kb.md("testing", f"test-{s.short}", f"{s.name} test documentation", f"""
**Framework:** {tool} · **Unit tests:** {unit} · **Integration tests:** {integ} · **Line coverage:** {cov}%

## Covered behaviour
{bullets(f"{r}" for r in w.RULES.get(s.name, [])[:3])}

## Regression scenarios
{bullets(f"{i['id']}: {i['title']} — test reproduces: {i['root_cause'][:140]}" for i in incs[:4]) if incs else '- none recorded'}

## Known gaps
{bullets(gaps)}
""", [s.name], "document")
    kb.md("testing", "test-plan-release", "Release test plan", """
1. Unit and integration tests of every changed service (blocking).
2. Consumer contract tests for every provider whose API or event changed (blocking for pricing, product, user, order, payment, inventory).
3. End-to-end checkout scenario: browse → cart → order → fraud → payment → OrderCreated → shipping, notification, loyalty.
4. Migration rehearsal on a production-size snapshot for any change under database/.
5. Canary 10% for 30 minutes watching error rate, p95 latency and checkout success; then 50% and 100%.
""")
    kb.md("testing", "test-e2e-checkout", "End-to-end checkout test", "\n".join([
        "Covers api-gateway, order-service, cart-service, pricing-service, inventory-service, fraud-detection-service, payment-service, shipping-service, notification-service, loyalty-service.",
        "Assertions: order reaches PAID; stock reserved_quantity incremented; PaymentAuthorized published; loyalty points = total/100; notification row PENDING then SENT.",
        "Known gap: the E2E test does not cover REVIEW fraud decisions or payment retries."]))
    kb.md("testing", "test-coverage-summary", "Test coverage and known gaps summary", "\n".join(f"- **{n}**: {' '.join(g) or 'no major gaps'}" for n, g in gaps_by.items()), list(S))


# ------------------------------------------------------------------ 7. deployment & operations
def operations(kb: KB, W: dict):
    S = W["services"]
    for s in S.values():
        avail, p95 = w.SLO.get(s.domain, (99.5, 800))
        mig = [m for m in W["migrations"] if m["service"] == s.name]
        start = {"java": "mvn spring-boot:run", "python": f"uvicorn main:app --port {s.port}", "node": "npm start", "go": "go run .", "dotnet": "dotnet run"}[s.language]
        kb.md("operations", f"runbook-{s.short}", f"{s.name} runbook", f"""
## Service level objectives
- Availability: **{avail}%** over 30 days
- Latency: **p95 < {p95} ms** for {s.resource}

## Deploy
1. Confirm consumers are compatible: {', '.join(s.consumers) or 'no consumers'}.
2. Start: `PORT={s.port} {start}` with {', '.join(v for v in s.env_vars if v != 'PORT')} set from the secret store.
3. Canary 10% for 30 minutes; promote when error rate < 1% and p95 < {p95} ms.

## Rollback
1. Redeploy the previous image tag of {s.name}.
2. {"Database migrations are forward-only: roll back code first; the expand/contract policy (ADR-006) keeps the previous code compatible with the new schema." if mig else "No database migration rollback is needed."}
3. Verify `GET /health` and the checkout probe.

## Alerts
- `{s.short}_error_rate` > 2% for 5 minutes → page on-call ({s.domain} team).
- `{s.short}_latency_p95` > {p95} ms for 10 minutes → ticket.
{"- Consumer lag on events > 1,000 messages → page." if any(s.name in c for _, c in w.EVENTS.values()) else ""}
""", [s.name], "runbook")
    kb.md("operations", "ops-environment-configuration", "Environment configuration", "| Service | Port | Environment variables |\n|---|---|---|\n" +
          "\n".join(f"| {s.name} | {s.port} | {', '.join(s.env_vars)} |" for s in S.values()) +
          "\n\nCredentials come from the secret manager; `.env.example` values are for local development only.", list(S), "runbook")
    kb.md("operations", "ops-release-process", "Release process", """
1. Deploy providers before consumers (ADR-007). For an API change: provider releases the backward-compatible form, consumers update, then the old form is removed.
2. Event changes publish a new version alongside the old one (ADR-003).
3. Database changes follow expand/contract across two releases (ADR-006).
4. Deployment windows: Monday–Thursday 10:00–16:00 IST; no releases during sale events.
5. Every release has a rollback owner and a rollback plan in the release ticket.
""", source_type="runbook")
    kb.md("operations", "ops-monitoring", "Monitoring and observability", """
- Traces: OpenTelemetry SDKs in every service export OTLP to the collector; W3C traceparent is propagated by api-gateway.
- Metrics: RED metrics per route (`http_server_requests_total`, `http_server_duration_seconds`); checkout success rate is the key business SLI.
- Dashboards: Checkout overview, per-service RED, event consumer lag, database saturation.
- Burn-rate alerts: 2% of the 30-day error budget in 1 hour pages on-call.
""", source_type="runbook")
    kb.md("operations", "ops-on-call", "On-call procedure", """
1. Acknowledge the page within 5 minutes (SEV1) or 15 minutes (SEV2).
2. Open an incident channel, assign an incident commander for SEV1/SEV2.
3. Check the latest deployment first: most incidents follow a release; roll back if the timing matches.
4. Post updates every 30 minutes; write a postmortem within 5 working days for SEV1/SEV2.
""", source_type="runbook")
    kb.md("operations", "ops-rollback-playbook", "Rollback playbook", """
- Code-only change: redeploy previous tag; verify health and checkout probe.
- Change with a migration: roll back code only; never run a down migration in production; the schema stays expanded.
- Event change: keep publishing the previous event version; consumers continue on v1.
- Cache payload change (Redis): bump the key version so old and new code do not read each other's payloads.
""", source_type="runbook")


# ------------------------------------------------------------------ 8. database & data
def database(kb: KB, W: dict):
    S = W["services"]
    for s in S.values():
        if not s.tables:
            continue
        rows = []
        for t, cols in s.tables.items():
            rows.append(f"### {t}\n" + "\n".join(f"- `{c}`" for c in cols))
        mig = [m for m in W["migrations"] if m["service"] == s.name]
        kb.md("database", f"db-{s.short}", f"{s.name} data model", f"""
**Engine:** {', '.join(w.DB_LABEL[d] for d in s.databases)} · **Owner:** {s.name} (database per service, ADR-001)

## Tables / collections
{chr(10).join(rows)}

## Migrations
- V1__init (repository): initial schema
{bullets(f"{m['file']} ({m['date']}): {m['sql']}" for m in mig) if mig else ''}
""", [s.name])
    kb.md("database", "db-relationships", "Cross-service data relationships", """
Foreign keys exist only inside a service database (`order_items.order_id → orders.id`). Across services, references are logical (UUIDs) and kept consistent through events:

| Column | Refers to | Kept in sync by |
|---|---|---|
| order_items.product_id | products.id (product-service) | ProductUpdated |
| orders.customer_id | users.id (user-service) | identity token userId |
| payments.order_id | orders.id (order-service) | OrderCreated |
| shipments.order_id | orders.id | OrderCreated / PaymentAuthorized |
| stock.product_id, stock_reservations.product_id | products.id | ProductUpdated |
| stock_reservations.order_id | orders.id | InventoryReserved |
| fraud_assessments.order_id | orders.id | OrderCreated |
| loyalty_ledger.order_id | orders.id | OrderCreated |
| demand_forecasts.product_id | products.id | ProductUpdated |
| reviews.productId (MongoDB) | products.id | ProductUpdated |
""")
    kb.md("database", "db-stored-procedures", "Stored procedures and functions", """
## reserve_stock(p_order UUID, p_product UUID, p_qty INT) → UUID (inventory-service, V3)
Locks the `stock` row FOR UPDATE, checks available_quantity ≥ p_qty, moves p_qty from available_quantity to reserved_quantity and inserts a
`stock_reservations` row with status HELD and expires_at = now() + 15 minutes. Raises `insufficient_stock` otherwise.

## apply_loyalty_points(p_customer UUID, p_order UUID, p_amount NUMERIC) → BIGINT (loyalty-service, V2)
Adds floor(p_amount / 100) points to loyalty_accounts.points_balance and writes a loyalty_ledger row with reason ORDER_PAID. Idempotent per order_id.
""", ["inventory-service", "loyalty-service"])
    lines = ["| Event | Producer | Consumers | Fields | Required |", "|---|---|---|---|---|"]
    for ev, e in W["events"].items():
        lines.append(f"| {ev} | {e['producer']} | {', '.join(e['consumers'])} | {', '.join(e['fields'])} | {', '.join(e['required'])} |")
    kb.md("database", "data-event-catalog", "Integration event catalog", "\n".join(lines) + """

Schemas live in `contracts/events/<Event>.json` (JSON Schema 2020-12). Only `eventId` and `occurredAt` are required today; consumers must
validate the fields they use. Breaking changes publish a new version (ADR-003).""", list(S))
    for ev, e in W["events"].items():
        kb.md("database", f"event-{ev.lower()}", f"{ev} event schema", f"""
**Producer:** {e['producer']} · **Consumers:** {', '.join(e['consumers'])}
**Fields:** {', '.join(f'`{f}`' for f in e['fields'])} · **Required:** {', '.join(e['required'])}

Adding an optional field is safe. Removing or renaming a field, or making a field required, is breaking for: {', '.join(e['consumers'])}.
""", [e["producer"]] + e["consumers"])
    kb.md("database", "db-nosql-and-caches", "NoSQL stores, search index and caches", """
- MongoDB: `reviews` (index productId, customerId, createdAt), `review_analysis` (reviewId, sentiment), `support_tickets` (customerId, status, createdAt).
- Elasticsearch `products` index: productId keyword, sku keyword, name/description text, category keyword, price scaled_float (factor 100), active boolean, updatedAt date.
- Neo4j: unique constraints on Customer.id and Product.id; index on Product.category; relationships VIEWED, PURCHASED, RATED.
- ClickHouse `commerce_events`: MergeTree partitioned by toYYYYMM(occurred_at), ordered by (event_type, occurred_at, aggregate_id).
- Redis keys: gateway:ratelimit:{subject} (60 s), cart:{customerId} (24 h), pricing:{productId}:{region} (5 min).
""", ["review-service", "review-analysis-service", "customer-support-service", "search-service", "recommendation-service", "analytics-service", "cart-service", "pricing-service", "api-gateway"])


def pdf(lines: list[str]) -> bytes:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    wrapped = []
    for line in lines:
        while len(line) > 95:
            cut = line.rfind(" ", 0, 95)
            wrapped.append(line[:cut]); line = line[cut + 1:]
        wrapped.append(line)
    content = "BT /F1 10 Tf 50 790 Td 13 TL " + " ".join(f"({esc(l.encode('latin-1', 'replace').decode('latin-1'))}) Tj T*" for l in wrapped) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


def docx_adrs(kb: KB, W: dict):
    from docx import Document
    doc = Document()
    doc.add_heading("OmniCommerce architecture decision records", 0)
    for adr in W["adrs"]:
        doc.add_heading(f"{adr['id']}: {adr['title']}", 1)
        doc.add_paragraph(f"Decision: {adr['decision']}")
        doc.add_paragraph(f"Consequences: {adr['consequences']}")
    path = kb.out / "architecture" / "arch-decision-records.docx"
    doc.save(str(path))
    kb.index.append({"id": "arch-decision-records", "category": "architecture", "title": "Architecture decision records (Word)", "file": "architecture/arch-decision-records.docx", "services": [], "source_type": "architecture"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    shutil.rmtree(out, ignore_errors=True)
    W = w.load(Path(a.repo))
    kb = KB(out)
    architecture(kb, W); docx_adrs(kb, W); source_code(kb, W, Path(a.repo)); api_docs(kb, W); incidents(kb, W); prs(kb, W)
    testing(kb, W); operations(kb, W); database(kb, W)
    (out / "index.json").write_text(json.dumps(kb.index, indent=1), encoding="utf-8")
    from collections import Counter
    print(len(kb.index), "documents", dict(Counter(d["category"] for d in kb.index)))


if __name__ == "__main__":
    main()
