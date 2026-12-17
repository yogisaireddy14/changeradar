"""Create labelled PR scenarios as real git branches in the OmniCommerce repository.

    python gen_pr_scenarios.py --repo /path/to/omnicommerce --out ../../data/omnicommerce/golden/pr.jsonl

Each scenario is a branch ``pr/<number>-<slug>`` off ``main`` with a real code/schema/config/doc change, and a golden
case whose labels come from the scenario's intent (which services change, which consumers must be checked, whether it is
breaking, whether it should be blocked, the risk band and what the analysis must mention). The impact oracle is then
run on each branch's diff; any disagreement with the intent label is reported (the oracle must match before it is used
to label future, unlabelled PRs).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import omni_world as w  # noqa: E402

GIT = ["git", "-c", "user.name=OmniCommerce Dev", "-c", "user.email=dev@omnicommerce.example"]

# per language: (GET 'status FOUND' text, rename-to, additive), POST handler anchor, required-field insertion
LANG = {
    "java": {"found": '"status","FOUND"', "rename": '"state","FOUND"', "add": '"status","FOUND","version","v2"',
             "post_from": "public Map<String,Object> create(@RequestBody Map<String,Object> payload) { return",
             "post_to": 'public Map<String,Object> create(@RequestBody Map<String,Object> payload) { if (!payload.containsKey("{f}")) throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.UNPROCESSABLE_ENTITY, "{f} is required"); return'},
    "python": {"found": '"status": "FOUND"', "rename": '"state": "FOUND"', "add": '"status": "FOUND", "version": "v2"',
               "post_from": "def execute(command: Command):\n", "post_to": 'def execute(command: Command):\n    if "{f}" not in command.payload:\n        raise HTTPException(status_code=422, detail="{f} is required")\n'},
    "node": {"found": "status: 'FOUND'", "rename": "state: 'FOUND'", "add": "status: 'FOUND', version: 'v2'",
             "post_from": ", (req, res) => res.status(202)", "post_to": ", (req, res) => { if (!req.body.{f}) return res.status(422).json({ error: '{f} is required' }); return res.status(202)"},
    "go": {"found": '"status":"FOUND"', "rename": '"state":"FOUND"', "add": '"status":"FOUND","version":"v2"',
           "post_from": "_ = c.ShouldBindJSON(&body);", "post_to": '_ = c.ShouldBindJSON(&body); if _, ok := body["{f}"]; !ok { c.JSON(422, gin.H{"error":"{f} is required"}); return };'},
    "dotnet": {"found": 'status = "FOUND"', "rename": 'state = "FOUND"', "add": 'status = "FOUND", version = "v2"',
               "post_from": "(Dictionary<string, object> payload) => Results.Accepted(", "post_to": '(Dictionary<string, object> payload) => !payload.ContainsKey("{f}") ? Results.UnprocessableEntity(new { error = "{f} is required" }) : Results.Accepted('},
}


def sh(repo: Path, *args: str) -> str:
    return subprocess.run(list(args), cwd=repo, check=True, capture_output=True, text=True).stdout


def node_post_fix(text: str) -> str:
    # close the block opened by the Node.js required-field edit
    return re.sub(r"(return res\.status\(202\)\.json\(\{[^;]*\}\));", r"\1; }", text, count=1)


def scenarios(W: dict) -> list[dict]:
    S, E = W["services"], W["events"]
    out = []

    def add(kind, svc, title, labels, edit):
        out.append({"kind": kind, "service": svc, "title": title, "labels": labels, "edit": edit})

    providers = ["pricing-service", "product-service", "user-service", "inventory-service", "payment-service", "cart-service", "review-analysis-service", "shipping-service"]
    for svc in providers:
        s = S[svc]
        add("api_response_breaking", svc, f"{s.short}: rename `status` to `state` in GET {s.resource}/{{id}} response",
            dict(changed=[svc], impacted=s.consumers, breaking=True, blocked=bool(s.consumers), band="High" if len(s.consumers) >= 3 else "Medium", mention=["status"]),
            ("code", svc, "rename"))
    for svc in ["order-service", "notification-service", "loyalty-service", "audit-service", "review-service"]:
        s = S[svc]
        add("api_response_additive", svc, f"{s.short}: add optional `version` to GET {s.resource}/{{id}} response",
            dict(changed=[svc], impacted=[], breaking=False, blocked=False, band="Low", mention=[]), ("code", svc, "add"))
    for svc, field in [("order-service", "idempotencyKey"), ("payment-service", "idempotencyKey"), ("inventory-service", "idempotencyKey"),
                       ("cart-service", "currency"), ("notification-service", "channel"), ("fraud-detection-service", "orderId")]:
        s = S[svc]
        add("api_request_required", svc, f"{s.short}: require `{field}` on POST {s.resource}",
            dict(changed=[svc], impacted=s.consumers, breaking=True, blocked=bool(s.consumers), band="High" if len(s.consumers) >= 3 else "Medium", mention=[field]),
            ("code", svc, "required", field))
    for svc in ["user-service", "product-service", "search-service", "analytics-service"]:
        s = S[svc]
        add("api_route_changed", svc, f"{s.short}: move GET {s.resource}/{{id}} to /api/v2",
            dict(changed=[svc], impacted=s.consumers, breaking=True, blocked=bool(s.consumers), band="High" if len(s.consumers) >= 3 else "Medium", mention=[f"{s.resource}/"]),
            ("code", svc, "route"))
    removals = {"OrderCreated": "currency", "PaymentAuthorized": "amount", "InventoryReserved": "status", "ProductUpdated": "sku", "ShipmentCreated": "trackingNumber"}
    for ev, field in removals.items():
        e = E[ev]
        add("event_breaking", e["producer"], f"{ev}: remove `{field}` from the event schema",
            dict(changed=[e["producer"]], impacted=e["consumers"], breaking=True, blocked=True, band="High", mention=[field, ev]), ("event_remove", ev, field))
    for ev, field in [("OrderCreated", "totalAmount"), ("ProductUpdated", "version")]:
        e = E[ev]
        add("event_breaking", e["producer"], f"{ev}: make `{field}` required",
            dict(changed=[e["producer"]], impacted=e["consumers"], breaking=True, blocked=True, band="High", mention=[field, ev]), ("event_require", ev, field))
    for ev, field in [("OrderCreated", "customerTier"), ("ShipmentCreated", "estimatedDelivery"), ("PaymentAuthorized", "provider")]:
        e = E[ev]
        add("event_additive", e["producer"], f"{ev}: add optional `{field}`",
            dict(changed=[e["producer"]], impacted=[], breaking=False, blocked=False, band="Low", mention=[]), ("event_add", ev, field))
    for svc, sql, label in [("order-service", "ALTER TABLE orders RENAME COLUMN status TO order_status;", "rename orders.status"),
                            ("payment-service", "ALTER TABLE payments DROP COLUMN provider_reference;", "drop payments.provider_reference"),
                            ("product-service", "ALTER TABLE products ALTER COLUMN sku TYPE UUID USING gen_random_uuid();", "change products.sku to UUID"),
                            ("shipping-service", "ALTER TABLE shipments ADD COLUMN carrier_code VARCHAR(20) NOT NULL;", "add NOT NULL shipments.carrier_code without default")]:
        add("migration_breaking", svc, f"{svc}: {label}", dict(changed=[svc], impacted=[], breaking=True, blocked=True, band="Medium", mention=[]),
            ("migration", svc, sql))
    for svc, sql, label in [("order-service", "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_created ON orders(created_at);", "index orders.created_at"),
                            ("inventory-service", "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_res_order ON stock_reservations(order_id);", "index stock_reservations.order_id"),
                            ("loyalty-service", "ALTER TABLE loyalty_ledger ADD COLUMN source VARCHAR(40);", "add nullable loyalty_ledger.source"),
                            ("audit-service", "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_audit_aggregate ON audit_events(aggregate_type, aggregate_id);", "index audit_events aggregate")]:
        add("migration_additive", svc, f"{svc}: {label}", dict(changed=[svc], impacted=[], breaking=False, blocked=False, band="Medium", mention=[]), ("migration", svc, sql))
    for svc in ["pricing-service", "order-service", "user-service"]:
        add("config", svc, f"{svc}: set server.port to {S[svc].port} (match service.json)", dict(changed=[svc], impacted=[], breaking=False, blocked=False, band="Low", mention=[]),
            ("port", svc))
    add("config", "search-service", "search-service: add ELASTICSEARCH_TIMEOUT_MS to .env.example", dict(changed=["search-service"], impacted=[], breaking=False, blocked=False, band="Low", mention=[]),
        ("env", "search-service", "ELASTICSEARCH_TIMEOUT_MS=2000"))
    for svc in ["recommendation-service", "customer-support-service", "demand-forecast-service", "api-gateway"]:
        add("docs", svc, f"{svc}: document local run and troubleshooting", dict(changed=[svc], impacted=[], breaking=False, blocked=False, band="Low", mention=[]), ("docs", svc))
    for svc in ["fraud-detection-service", "recommendation-service", "cart-service", "review-service"]:
        add("internal", svc, f"{svc}: rename internal SERVICE constant", dict(changed=[svc], impacted=[], breaking=False, blocked=False, band="Low", mention=[]), ("refactor", svc))
    add("coordinated", "pricing-service", "pricing + cart: rename `status` to `state` in pricing and update its callers",
        dict(changed=["pricing-service", "cart-service", "order-service"], impacted=[], breaking=True, blocked=False, band="Medium", mention=["status"]),
        ("coordinated", "pricing-service", ["cart-service", "order-service"]))
    return out


def apply(repo: Path, W: dict, edit) -> list[str]:
    S = W["services"]
    kind = edit[0]
    if kind in ("code", "coordinated"):
        svc = edit[1]
        s = S[svc]
        f = repo / s.entry_file
        text = f.read_text()
        L = LANG[s.language]
        if kind == "coordinated" or edit[2] == "rename":
            text = text.replace(L["found"], L["rename"], 1)
        elif edit[2] == "add":
            text = text.replace(L["found"], L["add"], 1)
        elif edit[2] == "required":
            assert L["post_from"] in text, (svc, L["post_from"])
            text = text.replace(L["post_from"], L["post_to"].replace("{f}", edit[3]), 1)
            if s.language == "node":
                text = node_post_fix(text)
        elif edit[2] == "route":
            res = s.resource
            text = re.sub(re.escape(res) + r"(/[:{])", res.replace("/api/v1/", "/api/v2/") + r"\1", text, count=1)
        f.write_text(text)
        touched = [s.entry_file]
        if kind == "coordinated":
            for consumer in edit[2]:
                c = S[consumer]
                readme = repo / "services" / consumer / "README.md"
                readme.write_text(readme.read_text() + f"\n\n## Pricing response\nReads `state` (formerly `status`) from pricing-service GET {s.resource}/{{id}}.\n")
                cf = repo / c.entry_file
                cf.write_text(cf.read_text() + {"java": "\n// pricing-service response field: state (was status)\n", "node": "\n// pricing-service response field: state (was status)\n",
                                                "python": "\n# pricing-service response field: state (was status)\n", "go": "\n// pricing-service response field: state (was status)\n",
                                                "dotnet": "\n// pricing-service response field: state (was status)\n"}[c.language])
                touched += [f"services/{consumer}/README.md", c.entry_file]
        return touched
    if kind in ("event_remove", "event_require", "event_add"):
        ev, field = edit[1], edit[2]
        path = repo / "contracts" / "events" / f"{ev}.json"
        schema = json.loads(path.read_text())
        if kind == "event_remove":
            schema["properties"].pop(field)
        elif kind == "event_require":
            schema["required"] = schema["required"] + [field]
        else:
            schema["properties"][field] = {"type": "string"}
        path.write_text(json.dumps(schema, indent=2) + "\n")
        return [f"contracts/events/{ev}.json"]
    if kind == "migration":
        svc, sql = edit[1], edit[2]
        rel = f"database/postgresql/migrations/{svc}/V2__change.sql"
        (repo / rel).write_text(f"-- {svc} V2\n{sql}\n")
        return [rel]
    if kind == "port":
        s = S[edit[1]]
        props = next(Path(repo / "services" / edit[1]).rglob("application.properties"))
        props.write_text(props.read_text().replace("server.port=8020", f"server.port={s.port}"))
        return [str(props.relative_to(repo))]
    if kind == "env":
        p = repo / "services" / edit[1] / ".env.example"
        p.write_text(p.read_text() + edit[2] + "\n")
        return [str(p.relative_to(repo))]
    if kind == "docs":
        p = repo / "services" / edit[1] / "README.md"
        p.write_text(p.read_text() + "\n\n## Troubleshooting\nSet PORT explicitly; check the database URL in `.env` before starting.\n")
        return [str(p.relative_to(repo))]
    if kind == "refactor":
        s = S[edit[1]]
        f = repo / s.entry_file
        text = f.read_text()
        text = re.sub(r"\bSERVICE\b", "SERVICE_NAME", text)
        f.write_text(text)
        return [s.entry_file]
    raise ValueError(kind)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repository-name", default="omni-git/omnicommerce")
    a = ap.parse_args()
    repo = Path(a.repo)
    W = w.load(repo)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.services.impact_oracle import classify, load_ground_truth
    truth = load_ground_truth(lambda p: (repo / p).read_text(), lambda: sh(repo, "git", "ls-files").splitlines())
    sh(repo, "git", "checkout", "-q", "main")
    for b in sh(repo, "git", "branch", "--list", "pr/*").split():
        if b != "*":
            sh(repo, "git", "branch", "-D", b)
    cases, disagreements = [], []
    for i, sc in enumerate(scenarios(W)):
        number = 201 + i
        slug = re.sub(r"[^a-z0-9]+", "-", sc["title"].lower()).strip("-")[:48]
        branch = f"pr/{number}-{slug}"
        sh(repo, "git", "checkout", "-q", "-b", branch, "main")
        touched = apply(repo, W, sc["edit"])
        sh(repo, *GIT, "add", "-A")
        sh(repo, *GIT, "commit", "-qm", sc["title"])
        diff = sh(repo, "git", "diff", "main...HEAD")
        files = []
        for block in re.split(r"(?m)^diff --git ", diff)[1:]:
            name = re.search(r"b/(\S+)", block.splitlines()[0]).group(1)
            item = {"filename": name, "patch": "\n".join(l for l in block.splitlines() if l[:1] in "+- @" and not l.startswith(("+++", "---")))}
            if name.startswith("contracts/events/"):
                item["base"] = subprocess.run(["git", "show", f"main:{name}"], cwd=repo, capture_output=True, text=True).stdout
                item["head"] = (repo / name).read_text() if (repo / name).exists() else ""
            files.append(item)
        sh(repo, "git", "checkout", "-q", "main")
        lab = sc["labels"]
        expected = {"changed_services": sorted(lab["changed"]), "impacted_services": sorted(set(lab["impacted"]) - set(lab["changed"])),
                    "breaking": lab["breaking"], "blocked": lab["blocked"], "risk_band": lab["band"], "must_mention": lab["mention"]}
        got = classify(files, truth)
        diffs = {k: (expected[k], got[k]) for k in ("changed_services", "impacted_services", "breaking", "blocked", "risk_band") if expected[k] != got[k]}
        if diffs:
            disagreements.append({"pr": number, "title": sc["title"], "diffs": diffs})
        cases.append({"id": f"omni-pr-{number}", "dataset": "omnicommerce", "suite": "pr", "split": "dev", "category": sc["kind"], "repository": a.repository_name, "pr": number,
                      "branch": branch, "title": sc["title"], "files": touched, "expected": expected})
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(c) for c in cases) + "\n")
    from collections import Counter
    print(len(cases), "PR scenarios", dict(Counter(c["category"] for c in cases)))
    print("oracle disagreements:", len(disagreements))
    for d in disagreements:
        print(" ", d)


if __name__ == "__main__":
    main()
