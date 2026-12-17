"""OmniCommerce world model: facts read from the repository plus a consistent synthetic history.

Everything the knowledge base and the golden dataset say comes from this one model, so a golden answer always matches
a document. Repository facts (services, languages, ports, dependencies, tables, columns, events, routes, env vars,
code-level port defaults) are read from the repo; business rules, incidents, PRs, tests, SLOs and migration history are
synthetic but deterministic (fixed seed) and constrained by the real dependency graph.
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

FRAMEWORK = {"java": ("Java 17", "Spring Boot 3", "Maven"), "python": ("Python 3.11", "FastAPI", "pip"),
             "node": ("Node.js 18", "Express 4", "npm"), "go": ("Go 1.22", "Gin", "Go modules"), "dotnet": ("C# / .NET 8", "ASP.NET Core minimal APIs", "dotnet")}
DB_LABEL = {"postgresql": "PostgreSQL 16", "mongodb": "MongoDB 7", "redis": "Redis 7", "elasticsearch": "Elasticsearch 8",
            "neo4j": "Neo4j 5", "clickhouse": "ClickHouse 24"}

# Integration events: producer and consumers (from docs/changeradar-scenarios.md impact lists).
EVENTS = {
    "OrderCreated": ("order-service", ["payment-service", "shipping-service", "notification-service", "analytics-service", "loyalty-service",
                                       "audit-service", "fraud-detection-service", "customer-support-service"]),
    "PaymentAuthorized": ("payment-service", ["order-service", "analytics-service", "audit-service", "notification-service", "customer-support-service"]),
    "InventoryReserved": ("inventory-service", ["order-service", "demand-forecast-service", "analytics-service"]),
    "ProductUpdated": ("product-service", ["search-service", "recommendation-service", "inventory-service", "demand-forecast-service", "review-service", "cart-service"]),
    "ShipmentCreated": ("shipping-service", ["order-service", "notification-service", "analytics-service", "customer-support-service", "audit-service"]),
}

# Synthetic business rules per service (specification; the starter handlers do not implement them yet).
RULES = {
    "order-service": ["Order status moves CREATED → PENDING_PAYMENT → PAID → FULFILLING → SHIPPED → DELIVERED; CANCELLED is allowed only before SHIPPED.",
                      "An order is rejected when total_amount is negative or currency is not a 3-letter ISO code.",
                      "Checkout calls fraud-detection-service before payment-service; a REVIEW decision holds the order in PENDING_PAYMENT.",
                      "OrderCreated is published only after the orders row and its order_items rows commit (transactional outbox)."],
    "payment-service": ["Payment status values are INITIATED, AUTHORIZED, FAILED and REFUNDED.",
                        "Authorization is idempotent per order_id: a second authorize call for the same order returns the first payment.",
                        "Provider calls time out after 3 seconds and are retried at most twice with jitter.",
                        "PaymentAuthorized is emitted with amount and currency copied from the payments row."],
    "inventory-service": ["A reservation holds stock for 15 minutes (expires_at) and has status HELD, CONSUMED or RELEASED.",
                          "Reservation decrements available_quantity and increments reserved_quantity in one transaction; the CHECK constraint prevents negative stock.",
                          "Expired HELD reservations are released by a sweeper every 60 seconds."],
    "pricing-service": ["The price returned by GET /api/v1/pricing/{productId} is { amount, currency } where amount = base price minus the best active DISCOUNT rule.",
                        "Computed prices are cached in Redis under pricing:{productId}:{region} for 5 minutes and invalidated when price rules change.",
                        "Currency defaults to INR when a price rule does not specify one."],
    "cart-service": ["The active cart is stored in Redis under cart:{customerId} with a 24-hour TTL.",
                     "Adding an item re-prices it through pricing-service and checks availability through inventory-service.",
                     "A cart holds at most 50 lines; quantities above 20 per line are rejected with HTTP 422."],
    "fraud-detection-service": ["risk_score ≥ 0.85 → decision REJECT; 0.60 ≤ risk_score < 0.85 → REVIEW; otherwise APPROVE.",
                                "Reason codes include NEW_ACCOUNT, VELOCITY, ADDRESS_MISMATCH and HIGH_VALUE.",
                                "Scoring must answer within 300 ms; on timeout the order service treats the decision as REVIEW."],
    "loyalty-service": ["Customers earn 1 point per 100 INR of a PAID order total, credited when OrderCreated reaches PAID.",
                        "points_balance can never go negative (CHECK constraint); redemptions are written as negative points_delta ledger rows."],
    "notification-service": ["Notifications are written to notification_outbox with status PENDING and delivered by a worker over EMAIL, SMS or PUSH.",
                             "Delivery is retried 5 times with exponential backoff (1, 2, 4, 8, 16 minutes) before status FAILED."],
    "shipping-service": ["A shipment is created after payment is AUTHORIZED; carrier and tracking_number come from the carrier booking response.",
                         "Shipment status values are BOOKED, IN_TRANSIT, DELIVERED and RETURNED."],
    "user-service": ["Email addresses are unique and stored lower-cased; status is ACTIVE, SUSPENDED or DELETED.",
                     "Identity tokens issued for users carry the claim userId, which downstream services read for authorization."],
    "product-service": ["sku is unique and immutable after the first sale; price_amount must be ≥ 0.",
                        "Every product change publishes ProductUpdated with an incremented version."],
    "search-service": ["The products index is updated from ProductUpdated events; price is a scaled_float with scaling factor 100.",
                       "Inactive products (active=false) are excluded from search results."],
    "recommendation-service": ["Recommendations traverse (Customer)-[:PURCHASED]->(Product) and (Customer)-[:VIEWED]->(Product) relationships in Neo4j.",
                               "Products with an average review sentiment below -0.3 (from review-analysis-service) are excluded."],
    "review-service": ["A customer may post one review per product; reviews are stored in the reviews collection keyed by productId and customerId.",
                       "Ratings are integers from 1 to 5."],
    "review-analysis-service": ["Sentiment is scored between -1.0 and 1.0 and stored in review_analysis with the reviewId.",
                                "Reviews are analysed asynchronously within 10 minutes of creation."],
    "demand-forecast-service": ["Forecasts are produced nightly at 02:00 UTC per product and stored in demand_forecasts with model_version.",
                                "Forecasts read sales history from analytics-service and product data from product-service."],
    "analytics-service": ["All integration events are written to ClickHouse commerce_events, partitioned by month of occurred_at.",
                          "occurred_at uses DateTime64(3, 'UTC'): millisecond precision in UTC."],
    "audit-service": ["audit_events is append-only; rows are never updated or deleted.",
                      "Every state change of orders, payments, shipments, stock and loyalty is recorded with actor_id and payload."],
    "customer-support-service": ["Support tickets are stored in support_tickets with status OPEN, PENDING_CUSTOMER or RESOLVED.",
                                 "Agents see the order, payment and shipment timeline for the ticket's customer."],
    "api-gateway": ["The gateway validates the identity token and forwards the userId claim as the X-User-Id header.",
                    "Rate limit: 120 requests per minute per subject, counted in Redis under gateway:ratelimit:{subject} (60 s TTL)."],
}

SLO = {"edge": (99.95, 300), "commerce": (99.9, 400), "identity": (99.9, 250), "catalog": (99.9, 300), "supply": (99.9, 400),
       "engagement": (99.5, 800), "intelligence": (99.5, 1200), "operations": (99.5, 800), "data": (99.0, 2000)}


@dataclass
class Service:
    name: str
    language: str
    domain: str
    description: str
    port: int
    dependencies: list[str]
    databases: list[str]
    routes: list[str]
    entry_file: str
    env_vars: list[str]
    code_port: int | None
    tables: dict[str, list[str]] = field(default_factory=dict)
    consumers: list[str] = field(default_factory=list)

    @property
    def short(self) -> str:
        return self.name.replace("-service", "")

    @property
    def runtime(self) -> tuple[str, str, str]:
        return FRAMEWORK[self.language]

    @property
    def resource(self) -> str:
        return f"/api/v1/{self.short if self.name != 'api-gateway' else 'api-gateway'}"


def _columns(sql: str) -> dict[str, list[str]]:
    out = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\);", sql, re.S):
        cols, depth, cur = [], 0, ""
        for ch in m.group(2):
            depth += ch == "("
            depth -= ch == ")"
            if ch == "," and depth == 0:
                cols.append(cur.strip()); cur = ""
            else:
                cur += ch
        cols.append(cur.strip())
        out[m.group(1)] = [c for c in cols if c and not c.upper().startswith(("UNIQUE", "PRIMARY", "FOREIGN", "CHECK"))]
    return out


def load(repo: Path) -> dict:
    catalog = {s["name"]: s for s in json.loads((repo / "docs" / "service-catalog.json").read_text())}
    services: dict[str, Service] = {}
    for sj in sorted((repo / "services").glob("*/service.json")):
        meta = json.loads(sj.read_text())
        root = sj.parent
        code_files = [p for p in root.rglob("*") if p.suffix in (".java", ".py", ".js", ".go", ".cs")]
        code = "\n".join(p.read_text() for p in code_files)
        props = "\n".join(p.read_text() for p in root.rglob("application.properties"))
        m = re.search(r"server\.port=(\d+)", props) or re.search(r"(?:PORT\s*\|\|\s*|port == \"\" \{ port = \"|GetEnv\(\"PORT\"\)[^\n]*\")(\d{4})", code) \
            or re.search(r"\"PORT\"[^\n]*?(\d{4})", code) or re.search(r"port=int\(os\.getenv\(\"PORT\", \"(\d+)\"\)", code)
        env = [l.split("=", 1)[0] for l in (root / ".env.example").read_text().splitlines() if "=" in l and not l.startswith("#")]
        services[meta["service"]] = Service(
            name=meta["service"], language=meta["language"], domain=meta["domain"], description=meta["description"], port=meta["port"],
            dependencies=catalog.get(meta["service"], {}).get("dependencies", meta.get("dependencies", [])), databases=meta["databases"],
            routes=sorted(set(re.findall(r"[\"'](/api/v1/[^\"']+|/health)[\"']", code))),
            entry_file=str(code_files[0].relative_to(repo)) if code_files else "", env_vars=env, code_port=int(m.group(1)) if m else None)
    for mig in (repo / "database" / "postgresql" / "migrations").glob("*/V1__init.sql"):
        if mig.parent.name in services:
            services[mig.parent.name].tables = _columns(mig.read_text())
    nosql = {"review-service": {"reviews": ["productId", "customerId", "rating", "text", "createdAt"]},
             "review-analysis-service": {"review_analysis": ["reviewId", "sentiment", "score", "analysedAt"]},
             "customer-support-service": {"support_tickets": ["customerId", "status", "subject", "orderId", "createdAt"]},
             "search-service": {"products (index)": ["productId", "sku", "name", "description", "category", "price", "active", "updatedAt"]},
             "recommendation-service": {"(:Customer), (:Product)": ["Customer.id", "Product.id", "Product.category", "PURCHASED", "VIEWED", "RATED"]},
             "analytics-service": {"commerce_events": ["event_id", "event_type", "occurred_at", "service", "aggregate_id", "customer_id", "amount", "currency", "payload"]},
             "cart-service": {"cart:{customerId}": ["customerId", "items", "updatedAt", "version"]},
             "api-gateway": {"gateway:ratelimit:{subject}": ["count"]}}
    for name, tables in nosql.items():
        services[name].tables = tables
    for s in services.values():
        s.consumers = sorted(o.name for o in services.values() if s.name in o.dependencies)
    events = {}
    for ev, (producer, consumers) in EVENTS.items():
        schema = json.loads((repo / "contracts" / "events" / f"{ev}.json").read_text())
        events[ev] = {"producer": producer, "consumers": consumers, "fields": list(schema["properties"]), "required": schema.get("required", [])}
    world = {"services": services, "events": events}
    world["incidents"] = _incidents(services)
    world["prs"] = _prs(services, world["incidents"])
    world["migrations"] = _migrations(services)
    world["adrs"] = _adrs()
    return world


# ------------------------------------------------------------------ synthetic history
INCIDENT_TEMPLATES = [
    ("contract_break", "SEV1", "{svc} changed the response of {route} and {consumer} could not parse it",
     "{consumer} expected the field `{field}` in the {svc} response; the deployed version renamed it without a compatibility period.",
     "Rolled back {svc} to the previous release; added a consumer contract test in {consumer}.",
     "Temporarily pinned {consumer} to the previous {svc} version through the gateway route table."),
    ("timeout_cascade", "SEV2", "Slow {svc} responses exhausted {consumer} worker threads",
     "{consumer} called {svc} without a client timeout; p95 latency of {svc} rose to {lat} ms after a slow database query and requests queued.",
     "Added a {timeout} ms client timeout and a circuit breaker in {consumer}; added the missing index in {svc}.",
     "Raised the {consumer} thread pool and shed non-critical traffic at the api-gateway."),
    ("event_schema_drift", "SEV2", "{event} consumers dropped events after a schema change",
     "{svc} started publishing {event} with `{field}` missing; consumers that require it rejected the events and stopped processing.",
     "Republished the missing events from the outbox and restored `{field}`; enforced schema validation in CI.",
     "Replayed {event} from the outbox table for the affected window."),
    ("migration_lock", "SEV2", "A {svc} migration locked `{table}` during peak traffic",
     "An ALTER TABLE on `{table}` without a concurrent strategy held an exclusive lock for {mins} minutes; writes queued and timed out.",
     "Split the migration into expand/contract steps and moved index creation to CREATE INDEX CONCURRENTLY.",
     "Paused the deployment and killed the blocking migration session."),
    ("duplicate_processing", "SEV2", "Duplicate {thing} created by retries in {svc}",
     "Client retries after a {timeout} ms timeout were not idempotent; {svc} created a second {thing} for the same order.",
     "Introduced an idempotency key per order and a unique constraint; reconciled the duplicates manually.",
     "Disabled automatic client retries until the fix shipped."),
    ("cache_stampede", "SEV3", "Cache stampede on {svc} after a Redis flush",
     "A Redis restart emptied the {key} keys; all requests recomputed at once and {svc} CPU reached 100%.",
     "Added request coalescing and jittered TTLs for {key}.",
     "Pre-warmed the cache with the top 5,000 products."),
    ("config_error", "SEV3", "{svc} started with the wrong {var} in staging",
     "The deployment used a stale environment file; {var} pointed to the wrong database and health checks still passed because /health does not check dependencies.",
     "Added a readiness check that verifies the database connection; environment files are now validated in the pipeline.",
     "Restarted the service with the correct {var}."),
    ("auth_claim", "SEV1", "Authorization failures in {consumer} after an identity token change",
     "The token issued by user-service no longer carried `userId` for some sessions; {consumer} read X-User-Id as empty and returned 403.",
     "Restored the userId claim and added a compatibility shim that accepts both userId and sub.",
     "Forced re-login for affected sessions."),
    ("index_mapping", "SEV3", "Search results missing after an index mapping change",
     "The products index was recreated with `price` as a keyword instead of scaled_float; range filters returned nothing.",
     "Reindexed with the correct mapping; mapping changes now go through an alias swap.",
     "Pointed the products alias back to the previous index."),
    ("data_precision", "SEV3", "Analytics dashboards showed orders in the wrong hour",
     "{svc} wrote occurred_at in local time without a zone; ClickHouse stored it as UTC and hourly aggregates shifted by 5.5 hours.",
     "All producers now emit ISO-8601 UTC timestamps; affected partitions were rebuilt.",
     "Annotated the dashboards for the affected period."),
]


def _incidents(services: dict[str, Service]) -> list[dict]:
    rnd = random.Random(20261206)
    with_consumers = [s for s in services.values() if s.consumers]
    out, day = [], date(2025, 2, 3)
    fields = {"pricing-service": "amount", "product-service": "sku", "order-service": "totalAmount", "payment-service": "status",
              "inventory-service": "reservationId", "user-service": "userId", "shipping-service": "trackingNumber"}
    for i in range(40):
        kind, sev, title_t, cause_t, fix_t, work_t = INCIDENT_TEMPLATES[i % len(INCIDENT_TEMPLATES)]
        if kind == "auth_claim":
            svc = services["user-service"]
        elif kind == "index_mapping":
            svc = services["search-service"]
        elif kind == "data_precision":
            svc = services[rnd.choice(["order-service", "payment-service", "shipping-service"])]
        elif kind == "cache_stampede":
            svc = services[rnd.choice(["pricing-service", "cart-service"])]
        elif kind == "event_schema_drift":
            svc = services[EVENTS[rnd.choice(list(EVENTS))][0]]
        else:
            svc = rnd.choice(with_consumers)
        consumer = services[rnd.choice(svc.consumers)] if svc.consumers else services["api-gateway"]
        event = next((e for e, (p, _) in EVENTS.items() if p == svc.name), "OrderCreated")
        table = next(iter(svc.tables), "orders")
        thing = {"payment-service": "payment", "inventory-service": "reservation", "shipping-service": "shipment"}.get(svc.name, "order")
        key = {"pricing-service": "pricing:{productId}:{region}", "cart-service": "cart:{customerId}"}.get(svc.name, "cache")
        var = next((v for v in svc.env_vars if v != "PORT"), "DATABASE_URL")
        vals = dict(svc=svc.name, consumer=consumer.name, route=f"GET {svc.resource}/{{id}}", field=fields.get(svc.name, "status"), event=event,
                    table=table, mins=rnd.choice([4, 7, 11, 18]), lat=rnd.choice([2400, 3800, 5200]), timeout=rnd.choice([800, 1500, 2000]),
                    thing=thing, key=key, var=var)
        affected = sorted({svc.name, consumer.name} | ({"api-gateway"} if sev == "SEV1" else set())
                          | (set(EVENTS[event][1][:3]) if kind == "event_schema_drift" else set()))
        day += timedelta(days=rnd.randint(9, 18))
        duration = {"SEV1": rnd.randint(25, 70), "SEV2": rnd.randint(30, 120), "SEV3": rnd.randint(45, 240)}[sev]
        out.append({"id": f"INC-{2401 + i}", "kind": kind, "severity": sev, "date": day.isoformat(), "service": svc.name,
                    "affected": affected, "title": title_t.format(**vals), "root_cause": cause_t.format(**vals), "remediation": fix_t.format(**vals),
                    "workaround": work_t.format(**vals), "duration_min": duration, "detected_by": rnd.choice(["SLO burn-rate alert", "customer support tickets", "synthetic checkout probe", "error-rate alert"]),
                    "customer_impact": {"SEV1": "Checkout unavailable or failing for most customers", "SEV2": "Degraded checkout for a subset of customers",
                                        "SEV3": "Non-critical feature degraded"}[sev], "postmortem": i % 4 == 0, **{k: vals[k] for k in ("field", "event", "table")}})
    return out


def _prs(services: dict[str, Service], incidents: list[dict]) -> list[dict]:
    rnd = random.Random(7)
    prs, num = [], 1001
    reviewers = ["asha.k", "rahul.m", "li.wei", "maria.g", "devon.p", "fatima.r"]
    for inc in incidents:  # each incident: the change that caused it and the fix
        svc = services[inc["service"]]
        cause = {"number": num, "type": "feature", "service": svc.name, "title": f"{svc.short}: {inc['kind'].replace('_', ' ')} change ({inc['field']})",
                 "status": "merged", "date": (date.fromisoformat(inc["date"]) - timedelta(days=1)).isoformat(), "author": rnd.choice(reviewers),
                 "files": [svc.entry_file, f"services/{svc.name}/README.md"], "incident": inc["id"], "role": "caused",
                 "summary": f"Changed {svc.name} ({inc['kind'].replace('_', ' ')}); later linked to {inc['id']}: {inc['root_cause']}",
                 "review": f"Approved by {rnd.choice(reviewers)} without a consumer contract check for {', '.join(inc['affected'])}."}
        num += 1
        fix = {"number": num, "type": "regression_fix" if inc["kind"] in ("contract_break", "event_schema_drift", "auth_claim") else "bug_fix",
               "service": svc.name, "title": f"Fix {inc['id']}: {inc['remediation'].split(';')[0][:90]}", "status": "merged",
               "date": (date.fromisoformat(inc["date"]) + timedelta(days=1)).isoformat(), "author": rnd.choice(reviewers),
               "files": [svc.entry_file] + ([f"database/postgresql/migrations/{svc.name}/V2__fix.sql"] if inc["kind"] == "migration_lock" else []),
               "incident": inc["id"], "role": "fixed", "summary": inc["remediation"],
               "review": f"{rnd.choice(reviewers)} asked for a regression test reproducing {inc['id']}; added before merge.", "fixes_pr": cause["number"]}
        num += 1
        prs += [cause, fix]
    rejected = [("pricing-service", "Return { subtotal, tax, total, currency } from the pricing API",
                 "Rejected: cart-service, order-service, payment-service, recommendation-service, analytics-service and api-gateway read `amount`; needs a versioned v2 endpoint."),
                ("product-service", "Switch product id from SKU to UUID in ProductUpdated",
                 "Rejected: search, recommendation, inventory, review and demand-forecast persist the old identifier; requires a dual-write migration plan."),
                ("user-service", "Rename token claim userId to sub",
                 "Rejected: api-gateway forwards userId as X-User-Id to order, cart, loyalty, notification, customer-support and fraud-detection; needs a compatibility window."),
                ("order-service", "Drop orders.currency and derive it from payments",
                 "Rejected: analytics-service and customer-support-service read order currency; payment may not exist for unpaid orders."),
                ("inventory-service", "Remove reservation expiry to simplify the sweeper",
                 "Rejected: abandoned carts would hold stock forever; see INC history of overselling and stale reservations."),
                ("notification-service", "Send notifications synchronously from order-service",
                 "Rejected: couples checkout latency to email/SMS providers; the outbox pattern is required by ADR-004.")]
    for svc, title, why in rejected:
        prs.append({"number": num, "type": "rejected", "service": svc, "title": title, "status": "closed", "date": f"2026-0{rnd.randint(3, 9)}-{rnd.randint(10, 28)}",
                    "author": rnd.choice(reviewers), "files": [services[svc].entry_file], "incident": None, "role": None, "summary": why,
                    "review": why})
        num += 1
    features = [("cart-service", "Add max 50 lines per cart and quantity validation"), ("loyalty-service", "Credit points on PAID instead of CREATED"),
                ("shipping-service", "Add RETURNED shipment status"), ("fraud-detection-service", "Add VELOCITY reason code"),
                ("demand-forecast-service", "Store model_version with every forecast"), ("review-service", "Enforce one review per product per customer"),
                ("audit-service", "Record actor_id for system actions"), ("search-service", "Exclude inactive products from results"),
                ("recommendation-service", "Exclude products with negative sentiment"), ("api-gateway", "Add per-subject rate limit of 120 req/min"),
                ("customer-support-service", "Show shipment timeline on tickets"), ("analytics-service", "Partition commerce_events by month"),
                ("payment-service", "Make authorization idempotent per order"), ("inventory-service", "Release expired reservations every 60 seconds")]
    for svc, title in features:
        prs.append({"number": num, "type": "feature", "service": svc, "title": title, "status": "merged", "date": f"2026-{rnd.randint(1, 11):02d}-{rnd.randint(10, 28)}",
                    "author": rnd.choice(reviewers), "files": [services[svc].entry_file, f"services/{svc}/README.md"], "incident": None, "role": None,
                    "summary": f"{title} in {svc}. Consumers: {', '.join(services[svc].consumers) or 'none (leaf service)'}.",
                    "review": f"Reviewed by {rnd.choice(reviewers)}; deployed with canary 10% → 50% → 100%."})
        num += 1
    for p in prs[:6:2]:  # some caused-incident changes were reverted
        p["status"] = "reverted"
    return prs


def _migrations(services: dict[str, Service]) -> list[dict]:
    plan = [("order-service", "V2__orders_status_index.sql", "CREATE INDEX CONCURRENTLY idx_orders_customer_status ON orders(customer_id, status);", "2025-04-02"),
            ("payment-service", "V2__payments_idempotency.sql", "ALTER TABLE payments ADD COLUMN idempotency_key VARCHAR(80); CREATE UNIQUE INDEX CONCURRENTLY ux_payments_order ON payments(order_id) WHERE status <> 'FAILED';", "2025-06-18"),
            ("inventory-service", "V2__reservation_expiry_index.sql", "CREATE INDEX CONCURRENTLY idx_reservations_status_expiry ON stock_reservations(status, expires_at);", "2025-05-09"),
            ("inventory-service", "V3__reserve_stock_function.sql", "CREATE FUNCTION reserve_stock(p_order UUID, p_product UUID, p_qty INT) RETURNS UUID ...", "2025-08-21"),
            ("product-service", "V2__products_category.sql", "ALTER TABLE products ADD COLUMN category VARCHAR(80); CREATE INDEX CONCURRENTLY idx_products_category ON products(category);", "2025-03-14"),
            ("loyalty-service", "V2__apply_points_function.sql", "CREATE FUNCTION apply_loyalty_points(p_customer UUID, p_order UUID, p_amount NUMERIC) RETURNS BIGINT ...", "2025-10-02"),
            ("notification-service", "V2__outbox_attempts.sql", "ALTER TABLE notification_outbox ADD COLUMN attempts INT NOT NULL DEFAULT 0, ADD COLUMN next_attempt_at TIMESTAMPTZ;", "2025-07-11"),
            ("shipping-service", "V2__shipments_order_unique.sql", "CREATE UNIQUE INDEX CONCURRENTLY ux_shipments_order ON shipments(order_id);", "2025-09-30"),
            ("user-service", "V2__users_email_lower.sql", "CREATE UNIQUE INDEX CONCURRENTLY ux_users_email_lower ON users(lower(email));", "2025-02-20"),
            ("audit-service", "V2__audit_partitioning.sql", "Convert audit_events to monthly range partitions on occurred_at.", "2026-01-15"),
            ("fraud-detection-service", "V2__assessment_order_index.sql", "CREATE INDEX CONCURRENTLY idx_fraud_order ON fraud_assessments(order_id);", "2025-11-04"),
            ("pricing-service", "V2__price_rules_active_window.sql", "CREATE INDEX CONCURRENTLY idx_price_rules_product_active ON price_rules(product_id, active, starts_at, ends_at);", "2026-02-10")]
    return [{"service": s, "file": f, "sql": q, "date": d} for s, f, q, d in plan if s in services]


def _adrs() -> list[dict]:
    return [
        {"id": "ADR-001", "title": "Database per service", "decision": "Each service owns its database or schema; no service reads another service's tables. Data is shared through APIs and integration events.",
         "consequences": "Cross-service joins are impossible; reporting goes through analytics-service (ClickHouse)."},
        {"id": "ADR-002", "title": "Polyglot services behind one API gateway", "decision": "External clients reach the platform only through api-gateway, which validates identity tokens and forwards the userId claim as X-User-Id.",
         "consequences": "A token claim change affects every service that reads X-User-Id."},
        {"id": "ADR-003", "title": "Versioned integration events", "decision": "Events in contracts/events are additive-only within a version; breaking changes publish a new version (e.g. OrderCreated v2) while v1 is kept for at least one release.",
         "consequences": "Producers must dual-publish during migrations; consumers must ignore unknown fields."},
        {"id": "ADR-004", "title": "Transactional outbox for notifications and events", "decision": "Services write events and notifications to an outbox table in the same transaction as the state change; a relay publishes them.",
         "consequences": "Delivery is at-least-once; consumers must be idempotent."},
        {"id": "ADR-005", "title": "Redis for ephemeral data only", "decision": "Redis holds carts, computed prices and rate-limit counters with explicit TTLs; PostgreSQL remains the source of truth for pricing.",
         "consequences": "A Redis flush must never lose committed data; caches are rebuilt on demand."},
        {"id": "ADR-006", "title": "Expand/contract database migrations", "decision": "Schema changes are deployed in expand (add) and contract (remove) steps across separate releases; indexes are built CONCURRENTLY.",
         "consequences": "Renaming a column takes at least two releases."},
        {"id": "ADR-007", "title": "Providers deploy before consumers", "decision": "A change to an API or event is released by the provider first in a backward-compatible form, then by consumers, then the old form is removed.",
         "consequences": "Release plans must order deployments by the dependency graph."},
    ]
