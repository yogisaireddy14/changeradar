"""The investigator: the LLM investigates and decides; ChangeRadar checks its proof, format and a few hard limits."""
import json
from types import SimpleNamespace

from app.ai import investigator as inv

ORDER = "services/order-service/Order.java"
SHIP = "services/shipping-service/main.go"
FILES = {ORDER: 'static final String STATUS_PAID = "PAYMENT_CONFIRMED";\n',
         SHIP: 'r.POST("/events/order-created", func(c *gin.Context) {\n  if evt["status"] == "PAID" { ship() }\n})\n',
         "docs/readme.md": "hello\n"}
PATCH = '-static final String STATUS_PAID = "PAID";\n+static final String STATUS_PAID = "PAYMENT_CONFIRMED";\n'
CHANGES = [{"path": ORDER, "patch": PATCH, "head_source": FILES[ORDER], "base_source": 'static final String STATUS_PAID = "PAID";\n'}]
SNAP = SimpleNamespace(number=318, title="Publish PAYMENT_CONFIRMED", description="", source_branch="pr", target_branch="main")


class Repo:
    def list_repository_files(self, repository, branch, limit=0): return list(FILES)
    def get_file_content(self, repository, path, ref=None, max_bytes=0): return FILES[path]


def owner(path):
    return path.split("/")[1] if path.startswith("services/") else None


def ws():
    return inv.Workspace(adapter=Repo(), repository="r", branch="pr", owner_service=owner, services={"order-service", "shipping-service"},
                         dependents={"order-service": [{"service": "shipping-service", "relationship": "CONSUMES_EVENT", "evidence": "consumes OrderCreated"}]})


VERDICT = {"summary": ["order-service now publishes PAYMENT_CONFIRMED instead of PAID for paid orders."],
           "decision": "blocked", "decision_reason": "shipping-service only ships orders whose status is PAID.",
           "risk_level": "High", "risk_reasons": ["Paid orders would never ship."],
           "what_changed": [{"point": "STATUS_PAID value changes from PAID to PAYMENT_CONFIRMED", "file": ORDER}],
           "blast_radius": [{"service": "shipping-service", "impact": "breaks", "reason": "Checks status == PAID before shipping.",
                             "file": SHIP, "quote": 'if evt["status"] == "PAID"'}],
           "findings": [{"title": "Paid status value changed", "severity": "blocker", "service": "shipping-service", "category": "enum_value",
                         "problem": "shipping-service ships only PAID orders.", "fix": ["Keep publishing PAID"], "verify": ["Ship a paid order"],
                         "changed_file": ORDER, "changed_quote": 'STATUS_PAID = "PAYMENT_CONFIRMED"', "proof_file": SHIP, "proof_quote": 'if evt["status"] == "PAID"'}],
           "tests": ["Contract test: shipping-service ships an order with the new status."], "rollout": {"strategy": "canary", "watch": ["shipments created per minute"]},
           "open_questions": [], "confidence": 0.9}


def scripted(*answers):
    seen = []
    it = iter(answers)

    def complete(system, user, role="general", purpose=None):
        seen.append(user)
        a = next(it, None)
        return (json.dumps(a) if isinstance(a, dict) else a), "fake:model"
    return complete, seen


def test_model_investigates_with_tools_then_decides_with_proof():
    complete, seen = scripted({"tool": "search_code", "args": {"term": '"PAID"'}}, {"tool": "read_file", "args": {"path": SHIP, "around": "PAID"}}, {"verdict": VERDICT})
    out = inv.investigate(snapshot=SNAP, changes=CHANGES, facts=[{"id": "F1", "kind": "constant_changed", "detail": "STATUS_PAID changed", "data": {}}],
                          ws=ws(), changed_services={"order-service"}, complete=complete)
    v = out["verdict"]
    assert out["meta"]["triage"] == "deep" and out["meta"]["steps"] == 2 and out["meta"]["calls"] == 3
    assert "shipping-service | services/shipping-service/main.go:2" in seen[1]  # search result reached the model
    assert v["decision"] == "blocked" and v["blast_radius"][0]["line"] == 2 and v["findings"][0]["proof_line"] == 2
    assert v["proof"] == {"claims": 2, "proven": 2} and v["confidence"] == 0.9


def test_invented_proof_is_set_aside_and_lowers_confidence():
    bad = json.loads(json.dumps(VERDICT))
    bad["blast_radius"][0]["quote"] = 'if order.Status == "PAID"'
    bad["findings"][0]["proof_quote"] = "ship(order) only when PAID"
    complete, _ = scripted({"verdict": bad})
    v = inv.investigate(snapshot=SNAP, changes=CHANGES, facts=[], ws=ws(), changed_services={"order-service"}, complete=complete)["verdict"]
    assert v["blast_radius"] == [] and v["findings"] == [] and len(v["unproven"]) == 2
    assert v["confidence"] <= 0.4 and v["needs_human"]


def test_long_points_get_one_cheap_fix_up_without_code():
    wordy = json.loads(json.dumps(VERDICT))
    wordy["risk_reasons"] = [" ".join(["word"] * 45)]
    complete, seen = scripted({"verdict": wordy}, {"verdict": VERDICT})
    out = inv.investigate(snapshot=SNAP, changes=CHANGES, facts=[], ws=ws(), changed_services={"order-service"}, complete=complete)
    assert out["meta"]["fixups"] == 1 and "CONTEXT" not in seen[1] and out["verdict"]["risk_reasons"] == VERDICT["risk_reasons"]


def test_hard_limit_overrides_a_ready_decision_and_flags_disagreement():
    ready = json.loads(json.dumps(VERDICT))
    ready.update(decision="ready", blast_radius=[], findings=[], risk_level="Low")
    facts = [{"id": "F1", "kind": "event_field_removed", "detail": "ShipmentCreated loses trackingNumber",
              "data": {"breaking": True, "consumers": ["notification-service"], "consumers_unmitigated": ["notification-service"]}}]
    complete, _ = scripted({"verdict": ready})
    v = inv.investigate(snapshot=SNAP, changes=CHANGES, facts=facts, ws=ws(), changed_services={"order-service"}, complete=complete)["verdict"]
    assert v["decision"] == "blocked" and v["needs_human"]
    assert any("Safety limit" in n for n in v["safety_notes"]) and any("Disagreement" in n for n in v["safety_notes"])


def test_docs_only_pr_gets_a_light_investigation():
    assert inv.triage([{"kind": "non_source_change", "data": {}}], [{"path": "docs/readme.md"}]) == "light"
    assert inv.triage([{"kind": "event_field_removed", "data": {"breaking": True}}], [{"path": "contracts/events/X.json"}]) == "deep"


def test_no_model_leaves_the_decision_to_the_rules():
    out = inv.investigate(snapshot=SNAP, changes=CHANGES, facts=[], ws=ws(), changed_services=set(), complete=lambda *a, **k: (None, None))
    assert out["verdict"] is None and out["meta"]["reason"] == "no model available"


def test_plan_follows_the_verdict_and_keeps_hard_limits():
    from app.services.deployment_strategy import apply_verdict
    v = inv.safety_and_confidence(inv.check(json.loads(json.dumps(VERDICT)), _shown(), CHANGES, {"order-service"}), [])
    v["decision"] = "ready_with_conditions"; v["findings"] = []
    analysis = SimpleNamespace(evidence=[{"type": "ai_verdict", "verdict": v, "meta": {"model": "fake:model", "calls": 1}}])
    hard = {"id": "F1", "kind": "event_field_removed", "data": {"breaking": True, "consumers_unmitigated": ["notification-service"]}}
    soft = {"id": "F2", "kind": "unguarded_outbound_call", "data": {}}
    plan = {"decision": "blocked", "summary": "rules", "prerequisites": [], "risk": {"score": 40, "level": "Moderate"},
            "blockers": [{"fact": "F1", "title": "event broken", "severity": "blocker"}, {"fact": "F2", "title": "no timeout", "severity": "blocker"}]}
    out = apply_verdict(plan, analysis, [hard, soft])
    assert out["decided_by"] == "ai" and out["decision"] == "blocked"            # hard limit stands
    assert [b["fact"] for b in out["blockers"]] == ["F1"] and out["prerequisites"][0]["title"] == "Check: no timeout"
    assert out["summary"] == VERDICT["decision_reason"] and out["risk"]["level"] == "High" and out["ai_summary"]["text"].startswith("- ")
    plan2 = {"decision": "blocked", "summary": "rules", "prerequisites": [], "risk": {"score": 40, "level": "Moderate"},
             "blockers": [{"fact": "F2", "title": "no timeout", "severity": "blocker"}]}
    assert apply_verdict(plan2, analysis, [soft])["decision"] == "ready_with_prerequisites"  # the model decides; the rule finding becomes a check


def _shown():
    w = ws()
    w.shown[SHIP] = FILES[SHIP]
    return w


def test_unknown_contract_consumers_are_not_described_as_updated():
    from app.services.deployment_strategy import _solution
    fact = {"id": "F1", "kind": "endpoint_modified", "file": "user-service/Application.java",
            "detail": "GET /user removes status and adds state",
            "data": {"path": "/user", "breaking": True, "response_fields_removed": ["status"],
                     "consumers_unmitigated": [], "consumers_updated": []}}
    item = _solution(fact)
    assert item["severity"] == "prerequisite"
    assert "status" in item["title"]
    assert "No affected consumers were identified" in item["problem"]
    assert "updated in this PR" not in item["problem"]


def test_human_review_shows_unproven_concerns_as_unverified():
    from app.services.deployment_strategy import apply_verdict
    verdict = {"decision": "ready_with_conditions", "risk_level": "Medium", "confidence": 0.4,
               "needs_human": True, "unproven": [{"what": "finding: Breaking API field removal",
                                                    "why": "unknown service"}]}
    analysis = SimpleNamespace(evidence=[{"type": "ai_verdict", "verdict": verdict}])
    plan = {"decision": "ready", "summary": "", "prerequisites": [], "blockers": [],
            "risk": {"score": 40, "level": "Moderate"}}
    item = apply_verdict(plan, analysis, [])["prerequisites"][0]
    assert "Unverified concerns" in item["problem"]
    assert "Breaking API field removal" in item["problem"]
    assert "unknown service" in item["problem"]


def test_contract_review_uses_actual_pr_fact_without_duplicate_task():
    from app.services.deployment_strategy import _solution, apply_verdict
    fact = {"id": "F1", "kind": "endpoint_modified", "file": "services/user-service/Application.java",
            "detail": "GET /api/v1/user/{id} removes status and adds state",
            "data": {"method": "GET", "path": "/api/v1/user/{id}", "breaking": True,
                     "response_fields_removed": ["status"], "response_fields_added": ["state"],
                     "consumers_unmitigated": [], "consumers_updated": []}}
    verdict = {"decision": "ready_with_conditions", "risk_level": "High", "confidence": 0.4,
               "needs_human": True, "unproven": [{"what": "finding: Breaking field rename", "why": "unknown service"}]}
    analysis = SimpleNamespace(evidence=[{"type": "ai_verdict", "verdict": verdict}])
    plan = {"decision": "ready_with_prerequisites", "summary": "", "prerequisites": [_solution(fact)],
            "blockers": [], "risk": {"score": 40, "level": "Moderate"}}
    result = apply_verdict(plan, analysis, [fact])
    assert len(result["prerequisites"]) == 1
    item = result["prerequisites"][0]
    assert "GET /api/v1/user/{id}" in item["title"]
    assert "status" in item["problem"] and "state" in item["problem"]
    assert "not confirmed" in item["problem"] and "unknown service" in item["problem"]
    assert "status" in item["fix"][0] and "contract test" in item["verify"][0]
    assert item["source"] == "rule" and item["fact"] == "F1" and item["ai_reviewed"] is True


def test_investigator_blocks_secret_files_and_path_traversal():
    w = ws()
    for path in ("../secrets.txt", "/etc/passwd", "C:/secrets.txt", ".env", "config/.env.production",
                 ".git/config", "private.pem", "dir" + chr(92) + "secret.txt"):
        assert not w._allowed_path(path)
        assert not w._read(path)
    assert w._allowed_path("config/.env.example")
    assert w._allowed_path(ORDER)


def test_investigator_redacts_tool_results_and_limits_search():
    w = ws()
    class SecretRepo(Repo):
        def get_file_content(self, repository, path, ref=None, max_bytes=0):
            return "api_key=very-secret-value" + chr(10) + "normal content"
    w.adapter = SecretRepo()
    result = w.run("read_file", {"path": ORDER})
    assert "very-secret-value" not in result and "[REDACTED]" in result
    w.files = ["file%d.py" % i for i in range(3001)]
    assert "not performed" in w.run("search_code", {"term": "customer"})
