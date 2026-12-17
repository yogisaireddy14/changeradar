"""Ownership, declared dependencies, event catalog, impact oracle and golden-dataset scoring for OmniCommerce-style repos."""
import json
from types import SimpleNamespace

from app.services.impact_oracle import classify
from app.services.ownership import event_consumers, owner, parse_catalog
from app.services.quality_eval import ABSTAIN, wilson

CATALOG = parse_catalog(json.dumps({"events": {"OrderCreated": {"schema": "contracts/events/OrderCreated.json", "producer": "order-service",
                                                                "consumers": ["payment-service", "shipping-service"]}}}))


def comp(name, path):
    return SimpleNamespace(name=name, path=path, component_type="service", id=name)


COMPONENTS = [comp("Order Service", "services/order-service"), comp("Review Service", "services/review-service"),
              SimpleNamespace(name="Repository application", path=".", component_type="application", id="root")]


def test_ownership_resolves_files_outside_service_folders():
    assert owner("services/order-service/src/A.java", COMPONENTS).name == "Order Service"
    assert owner("database/postgresql/migrations/order-service/V2.sql", COMPONENTS).name == "Order Service"
    assert owner("database/mongodb/migrations/review-service.js", COMPONENTS).name == "Review Service"
    assert owner("contracts/events/OrderCreated.json", COMPONENTS, CATALOG).name == "Order Service"
    assert owner("docs/overview.md", COMPONENTS) is None
    assert event_consumers("contracts/events/OrderCreated.json", CATALOG) == ("OrderCreated", ["payment-service", "shipping-service"])


def test_discovery_reads_manifests_mermaid_and_event_catalog():
    from app.services.discovery_service import _extract_documented_dependencies
    comps = [comp("Order Service", "services/order-service"), comp("Payment Service", "services/payment-service"), comp("Shipping Service", "services/shipping-service")]
    contents = {"services/order-service/service.json": json.dumps({"service": "order-service", "dependencies": ["payment-service"]}),
                "docs/graph.mmd": "flowchart LR\n  shipping_service --> order_service\n  order_service -.-> payment_service\n",
                "contracts/events/catalog.json": json.dumps({"events": {"OrderCreated": {"producer": "order-service", "consumers": ["payment-service"]}}})}
    edges = {(e["source_component_id"], e["target_component_id"]): e for e in _extract_documented_dependencies(contents, comps)}
    assert edges[("Order Service", "Payment Service")]["discovery_method"] == "declared_manifest"
    assert edges[("Shipping Service", "Order Service")]["discovery_method"] == "documented_architecture"
    assert edges[("Payment Service", "Order Service")]["relationship_type"] == "CONSUMES_EVENT"


TRUTH = {"services": {"pricing-service": {"dependencies": [], "callers": ["cart-service", "order-service"]},
                      "cart-service": {"dependencies": ["pricing-service"], "callers": []}, "order-service": {"dependencies": ["pricing-service"], "callers": []}},
         "events": {"OrderCreated": {"producer": "order-service", "consumers": ["payment-service", "shipping-service"], "schema": "contracts/events/OrderCreated.json"}}}


def test_oracle_labels_unseen_change_styles():
    # response key removed in a style the scenario generator never produced (Map.of with a different key order)
    java = {"filename": "services/pricing-service/src/main/java/Price.java",
            "patch": '-  @GetMapping("/api/v1/pricing/{id}") public Map<String,Object> get() { return Map.of("amount",1,"currency","INR"); }\n'
                     '+  @GetMapping("/api/v1/pricing/{id}") public Map<String,Object> get() { return Map.of("total",1,"currency","INR"); }'}
    r = classify([java], TRUTH)
    assert r["breaking"] and r["impacted_services"] == ["cart-service", "order-service"] and r["blocked"] and "amount" in r["must_mention"]
    # same change with the callers updated in the PR: breaking but not blocked
    r = classify([java, {"filename": "services/cart-service/server.js", "patch": "+// reads total"},
                  {"filename": "services/order-service/src/O.java", "patch": "+// reads total"}], TRUTH)
    assert r["breaking"] and not r["blocked"] and r["updated_consumers"] == ["cart-service", "order-service"]
    # event schema: rename via full documents (base/head)
    ev = {"filename": "contracts/events/OrderCreated.json", "patch": "",
          "base": json.dumps({"properties": {"eventId": {}, "currency": {}}, "required": ["eventId"]}),
          "head": json.dumps({"properties": {"eventId": {}, "currencyCode": {}}, "required": ["eventId"]})}
    r = classify([ev], TRUTH)
    assert r["risk_band"] == "High" and r["impacted_services"] == ["payment-service", "shipping-service"] and r["changed_services"] == ["order-service"]
    # destructive migration written differently (RENAME TO): owner only, blocked until expand/contract
    mig = {"filename": "database/postgresql/migrations/order-service/V9__x.sql", "patch": "+ALTER TABLE orders RENAME TO orders_v2;"}
    r = classify([mig], TRUTH)
    assert r["blocked"] and r["impacted_services"] == [] and r["changed_services"] == ["order-service"] and r["risk_band"] == "Medium"
    # docs, config, refactor: nothing impacted, not blocked
    for f in ({"filename": "services/cart-service/README.md", "patch": "+text"}, {"filename": "services/cart-service/app.yaml", "patch": "+timeout: 2"}):
        r = classify([f], TRUTH)
        assert not r["breaking"] and not r["blocked"] and r["risk_band"] == "Low"


def test_confidence_interval_and_abstention():
    assert wilson(7, 12) == [0.32, 0.807] and wilson(0, 0) is None
    lo, hi = wilson(470, 536)
    assert hi - lo < 0.06
    assert ABSTAIN.search("I could not find anything about that in the knowledge base.")
    assert not ABSTAIN.search("order-service listens on port 8111 [S1].")


def test_omnicommerce_golden_files_are_consistent():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "data" / "omnicommerce"
    index = {d["id"] for d in json.loads((root / "knowledge" / "index.json").read_text())}
    qa = [json.loads(l) for l in (root / "golden" / "qa.jsonl").read_text().splitlines() if l]
    pr = [json.loads(l) for l in (root / "golden" / "pr.jsonl").read_text().splitlines() if l]
    assert len(index) >= 300 and len(qa) >= 600 and len(pr) >= 50
    assert all(d in index for c in qa for d in c["relevant_document_ids"])
    assert {c["category"] for c in qa} >= {"architecture", "source-code", "api", "incidents", "pull-requests", "testing", "operations", "database", "unanswerable"}
    assert sum(c["split"] == "holdout" for c in qa) >= 100
    assert len({c["category"] for c in pr}) >= 10 and all(set(c["expected"]) >= {"changed_services", "impacted_services", "blocked", "risk_band"} for c in pr)

def test_unanswerable_answer_requires_explicit_abstention(monkeypatch):
    from contextlib import nullcontext
    from app.services import ai_runs, assistant, quality_eval

    case = {"id": "unanswerable", "question": "Unknown?", "ground_truth": "Not documented", "category": "unanswerable"}
    monkeypatch.setattr(quality_eval, "cases", lambda *args: [case])
    monkeypatch.setattr(quality_eval, "_store", lambda db, suite, results, dataset, **kwargs: results)
    monkeypatch.setattr(ai_runs, "current", lambda: None)
    monkeypatch.setattr(ai_runs, "case_step", lambda *args: nullcontext({}))
    monkeypatch.setattr(assistant, "ask", lambda *args, **kwargs: {"answer": "The answer is 42.", "mode": "llm"})
    assert not quality_eval.evaluate_qa(None, None)[0]["passed"]
    monkeypatch.setattr(assistant, "ask", lambda *args, **kwargs: {"answer": "This is not documented.", "mode": "llm"})
    assert quality_eval.evaluate_qa(None, None)[0]["passed"]