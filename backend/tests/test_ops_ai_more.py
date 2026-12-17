"""Incident grouping, AI fix, lessons learned, telemetry questions, trace explanation, error signatures, rollout gates and
release timing: each is one proof-checked model judgement with the checks as fallback and safety limits."""
import json
from datetime import timedelta
from types import SimpleNamespace

import app.ai.llm_gateway as gw
from app.models.application import ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import IncidentRecord, RemediationProposal
from tests.test_ops_ai import NOW, db, log, span, world  # noqa: F401  (fixture and builders)


class Model:
    """Answers per purpose; records the calls."""
    def __init__(self, monkeypatch, answers: dict):
        self.calls, self.answers = [], answers
        monkeypatch.setattr(gw, "llm_status", lambda role="general": {"available": True, "model": "fake:model", "error": None})
        monkeypatch.setattr(gw, "complete", self.complete)

    def complete(self, system, user, role="general", purpose=None):
        self.calls.append({"purpose": purpose, "user": user})
        a = self.answers.get(purpose)
        a = a(user) if callable(a) else a
        return (json.dumps(a) if a is not None else None), "fake:model"


def analysis_for(db, app, dep, facts=None):
    ch = ChangeRecord(title="ShipmentCreated: remove trackingNumber", application_id=app.id, description="pr")
    db.add(ch); db.commit()
    a = ChangeIntelligenceAnalysis(change_record_id=ch.id, provider="github", repository="omni/shop", external_number=306,
                                   external_url="x", model_provider="x", model_name="x", heuristic_risk_score=50, heuristic_risk_level="High",
                                   summary="s", semantic_change="s", evidence=facts or [
                                       {"type": "pr_fact", "id": "F1", "kind": "event_field_removed", "file": "contracts/events/ShipmentCreated.json",
                                        "detail": "ShipmentCreated no longer has trackingNumber"}])
    db.add(a); db.commit()
    dep.change_analysis_id = a.id
    db.commit()
    return a


def test_failures_of_one_release_become_one_incident_with_one_investigation(db, monkeypatch):
    from app.services.incident_service import detect
    app, dep = world(db, deploy_minutes_ago=6)
    for i in range(30):  # a second consumer fails too
        t = dep.started_at + timedelta(seconds=10 + i * 10)
        db.add_all([span(app.id, "audit-service", t, 500 if i % 2 else 200), span(app.id, "shipping-service", t, 500 if i % 2 else 200, peer="audit-service")])
    for i in range(30):
        db.add(span(app.id, "audit-service", dep.started_at - timedelta(minutes=20) + timedelta(seconds=i * 20)))
    db.commit()
    m = Model(monkeypatch, {
        "incident grouping": lambda u: {"groups": [{"services": sorted(x["service"] for x in json.loads(u.split("FACTS:\n", 1)[1])["newly_failing"]),
                                                    "attach_to": None, "reason": "both consume shipping-service events",
                                                    "evidence": "shipping-service -> audit-service"}]},
        "incident investigation": {"root_cause": "shipping-service abc123", "category": "deployment_regression",
                                   "culprit": {"kind": "deployment", "deployment_version": "abc123", "service": "shipping-service", "pr": None},
                                   "points": ["Consumers fail."], "evidence": [{"claim": "x", "quote": "missing trackingNumber"}],
                                   "actions": [], "matches_rule_hypothesis": "none"}})
    out = detect(db, app.id, 10)
    assert len(out["opened"]) == 1
    inc = db.get(IncidentRecord, out["opened"][0])
    assert {"notification-service", "audit-service"} <= {c["component_name"] for c in inc.impacted_components}
    assert "services failing together" in inc.title
    assert [c["purpose"] for c in m.calls].count("incident investigation") == 1


def test_without_a_model_grouping_follows_the_failing_calls(db, monkeypatch):
    from app.services.incident_service import _rule_groups
    calls = {("shipping-service", "notification-service"): [SimpleNamespace(attributes={"http.response.status_code": 500})],
             ("search-service", "x"): []}
    groups = _rule_groups([{"service": "notification-service"}, {"service": "shipping-service"}, {"service": "search-service"}], [], calls, [])
    assert sorted(map(sorted, (g["services"] for g in groups))) == [["notification-service", "shipping-service"], ["search-service"]]


def test_ai_fix_is_a_proposal_with_a_real_diff_and_needs_approval(db, monkeypatch):
    from app.services import ai_fix
    app, dep = world(db)
    a = analysis_for(db, app, dep)
    inc = IncidentRecord(application_id=app.id, title="t", severity="SEV2", status="investigating", summary="", impacted_components=[],
                         evidence=[{"type": "ai_investigation", "root_cause": "trackingNumber removed", "points": [], "evidence": [{"quote": "missing trackingNumber"}]}],
                         change_analysis_id=a.id, deployment_id=dep.id, first_seen_at=NOW, last_seen_at=NOW)
    db.add(inc); db.commit()
    schema_v2 = '{"properties": {"shipmentId": {"type": "string"}}}\n'

    class Adapter:
        def get_pull_request(self, repo, n, include_diff=True):
            return SimpleNamespace(title="remove trackingNumber", source_branch="pr/306", target_branch="main",
                                   changed_files=[SimpleNamespace(filename="contracts/events/ShipmentCreated.json", status="modified", patch="-trackingNumber")])

        def get_file_content(self, repo, path, ref, max_bytes=0):
            return schema_v2
    monkeypatch.setattr(ai_fix, "_adapter", lambda db, analysis: Adapter())
    Model(monkeypatch, {"incident fix": {"approach": "revert_change", "summary": ["Restore trackingNumber in ShipmentCreated."],
                                         "files": [{"path": "contracts/events/ShipmentCreated.json",
                                                    "content": '{"properties": {"shipmentId": {"type": "string"}, "trackingNumber": {"type": "string"}}}\n'},
                                                   {"path": "services/other/Secret.java", "content": "evil"}],
                                         "test": {"path": "tests/test_shipment_contract.py", "framework": "pytest", "content": "def test_x():\n    assert True\n"},
                                         "evidence": "missing trackingNumber", "risk": "none"}})
    out = ai_fix.propose(db, inc.id)
    row = db.get(RemediationProposal, out["id"])
    assert row.kind == "ai_patch" and row.status == "pending_approval"
    assert "+{\"properties\"" in row.patch_diff and "trackingNumber" in row.patch_diff
    assert list(row.target["files"]) == ["contracts/events/ShipmentCreated.json"]      # unshown file ignored
    from app.services.incident_service import execute_remediation
    try:
        execute_remediation(db, row.id, "tester")
        raise AssertionError("must require approval")
    except PermissionError:
        pass


def test_lessons_need_evidence_and_approval_before_pr_analysis_uses_them(db, monkeypatch):
    from app.services import lessons
    app, dep = world(db)
    a = analysis_for(db, app, dep)
    inc = IncidentRecord(application_id=app.id, title="consumers fail", severity="SEV2", status="resolved", summary="",
                         impacted_components=[{"component_name": "notification-service"}], evidence=[], change_analysis_id=a.id,
                         deployment_id=dep.id, first_seen_at=NOW, last_seen_at=NOW)
    db.add(inc); db.commit()
    Model(monkeypatch, {"lessons learned": {"lessons": [
        {"rule": "PRs that remove an event field must update every consumer in the same release.", "check": "List consumers in the catalog.",
         "applies_to": {"paths": ["contracts/events/"], "change_kinds": ["event_field_removed"], "services": ["notification-service"]},
         "evidence": "ShipmentCreated no longer has trackingNumber"},
        {"rule": "Test more.", "check": "-", "applies_to": {"services": ["notification-service"]}, "evidence": "not in the facts at all"}]}})
    out = lessons.extract(db, inc.id)
    assert len(out) == 1 and out[0]["status"] == "pending_approval"
    assert lessons.matching(db, app.id, ["contracts/events/OrderCreated.json"], set(), set()) == []   # not approved yet
    lessons.decide(db, out[0]["id"], "approve", "lead")
    hits = lessons.matching(db, app.id, ["contracts/events/OrderCreated.json"], set(), set())
    assert [h.rule for h in hits] == [out[0]["rule"]]


def test_telemetry_question_uses_tools_and_cites_results(db, monkeypatch):
    from app.services.assistant import ask
    app, dep = world(db)
    steps = iter([{"tool": "errors", "args": {"service": "notification-service", "window_minutes": 60}},
                  {"answer": {"headline": "notification-service rejects ShipmentCreated",
                              "points": ["notification-service logs 'missing trackingNumber' since abc123 [S2].", "Unsupported point without a source."],
                              "evidence": [{"quote": "missing trackingNumber", "source": "S2"}]}}])
    Model(monkeypatch, {"telemetry question": lambda u: next(steps)})
    out = ask(db, "why is notification-service failing right now?", application_id=app.id)
    assert out["intent"] == "telemetry" and out["mode"] == "llm"
    assert "[S2]" in out["answer"] and "Unsupported point" not in out["answer"]
    assert any(s["id"] == "S2" for s in out["sources"])


def test_trace_explanation_and_error_signatures(db, monkeypatch):
    from app.services.ops_traces import error_signatures, explain_trace, list_traces
    from app.models.phase9_10 import TelemetrySignal
    app, dep = world(db)
    tid = "ab" * 16
    root = TelemetrySignal(application_id=app.id, service="api-gateway", signal_type="trace", severity="error", fingerprint="t1",
                           message=f"Span POST /api/v1/order ({tid}/r1)", observed_at=NOW,
                           attributes={"trace_id": tid, "span_id": "r1", "span.kind": 2, "http.response.status_code": 502, "duration_ms": 900, "http.route": "/api/v1/order"})
    child = TelemetrySignal(application_id=app.id, service="order-service", signal_type="trace", severity="error", fingerprint="t2",
                            message=f"Span POST /api/v1/order ({tid}/c1)", observed_at=NOW + timedelta(milliseconds=5),
                            attributes={"trace_id": tid, "span_id": "c1", "parent_span_id": "r1", "span.kind": 2, "http.response.status_code": 500,
                                        "duration_ms": 850, "http.route": "/api/v1/order"})
    db.add_all([root, child]); db.commit()
    Model(monkeypatch, {"explain trace": {"headline": "order-service fails", "points": ["P2 returns 500 and P1 propagates it."],
                                          "bottleneck": {"span": "P2", "why": "850 ms"}, "error_origin": {"span": "P9", "why": "made up"}},
                        "error signatures": lambda u: {"patterns": [{"id": p["id"], "label": "Consumer rejects event", "meaning": "m",
                                                                     "likely_cause": "c", "related_release": "abc123"} for p in json.loads(u.split("FACTS:\n", 1)[1])["patterns"]]}})
    assert any(t["trace_id"] == tid and t["kind"] == "failing" for t in list_traces(db, app.id, 60))
    out = explain_trace(db, app.id, tid)
    assert out["decided_by"] == "ai" and out["bottleneck"]["service"] == "order-service"
    assert out["error_origin"]["span"] == "P2"            # invented ref P9 replaced by the checks' deepest failing span
    sig = error_signatures(db, app.id, 60)
    top = next(p for p in sig["patterns"] if "trackingNumber" in p["signature"])
    assert top["new_since_release"] and top["ai"]["label"] == "Consumer rejects event" and top["ai"]["related_release"] == "abc123"


def test_rollout_gate_and_release_timing(db, monkeypatch):
    from app.services.deployment_intel import gate, release_timing
    app, dep = world(db, deploy_minutes_ago=8)
    Model(monkeypatch, {"rollout stage gate": {"decision": "continue", "headline": "fine", "points": ["ok"], "regressions": []},
                        "release timing": {"advice": "release_now", "headline": "go", "points": ["quiet"], "best_window_utc": "now", "conditions": []}})
    g = gate(db, dep.id, "10%")
    assert g["decision"] == "rollback" and g["safety_notes"]          # strong regression overrides "continue"
    assert db.get(type(dep), dep.id).verdict_details["gates"][-1]["stage"] == "10%"
    from app.services.deployment_intel import evaluate_deployment
    monkeypatch.setattr(gw, "llm_status", lambda role="general": {"available": False, "model": None, "error": None})
    evaluate_deployment(db, dep.id, 8)
    assert db.get(type(dep), dep.id).verdict_details["gates"][-1]["stage"] == "10%"      # the verdict keeps the gate history
    Model(monkeypatch, {"release timing": {"advice": "release_now", "headline": "go", "points": ["quiet"], "best_window_utc": "now", "conditions": []}})
    inc = IncidentRecord(application_id=app.id, title="x", severity="SEV1", status="open", summary="", impacted_components=[], evidence=[],
                         first_seen_at=NOW, last_seen_at=NOW)
    db.add(inc); db.commit()
    t = release_timing(db, app.id)
    assert t["advice"] == "wait" and t["safety_notes"]                 # a SEV1 is open: never "release now"
