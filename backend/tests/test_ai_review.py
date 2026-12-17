"""AI review with a scripted model: only findings whose quotes check out against the real files survive."""
import json
from types import SimpleNamespace

from app.services.ai_review import review

ORDER = "services/order-service/Order.java"
SHIP = "services/shipping-service/main.go"
FILES = {
    ORDER: 'static final String STATUS_PAID = "PAYMENT_CONFIRMED";\n',
    SHIP: 'r.POST("/events/order-created", func(c *gin.Context) {\n  if evt["status"] == "PAID" { ship() }\n})\n',
    "services/cart-service/server.js": "const id = req.params.id;\n",
}
PATCH = '-static final String STATUS_PAID = "PAID";\n+static final String STATUS_PAID = "PAYMENT_CONFIRMED";\n'


class Repo:
    def list_repository_files(self, repository, branch, limit=0): return list(FILES)
    def get_file_content(self, repository, path, ref=None, max_bytes=0): return FILES[path]


def owner(path):
    return path.split("/")[1] if path.startswith("services/") else None


def run(findings, pr_facts=None):
    seen = {}

    def model(system, user, role="general", purpose=None):
        seen["prompt"] = json.loads(user)
        return json.dumps({"findings": findings}), "fake:model"

    out = review(db=None, adapter=Repo(), repository="r", snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="Rename paid status"),
                 application_id=None, fact_inputs=[{"path": ORDER, "patch": PATCH, "head_source": FILES[ORDER], "base_source": ""}],
                 pr_facts=pr_facts or [], owner_service=owner, changed_services={"order-service"},
                 known_services={"order-service", "shipping-service", "cart-service"}, dependents={"shipping-service"}, complete=model)
    return out, seen


GOOD = {"title": "Paid status value changed", "category": "enum_value", "severity": "blocker", "changed_file": ORDER,
        "changed_quote": 'STATUS_PAID = "PAYMENT_CONFIRMED"', "affected_service": "shipping-service", "evidence_file": SHIP,
        "evidence_quote": 'if evt["status"] == "PAID"', "explanation": "shipping only ships orders with status PAID", "fix": ["keep PAID"]}


def test_consumer_code_is_found_by_the_changed_value_and_shown_to_the_model():
    _, seen = run([])
    assert [c["file"] for c in seen["prompt"]["consumer_code"]] == [SHIP]


def test_verified_finding_becomes_a_blocking_fact_with_proof():
    out, _ = run([GOOD])
    [f] = out["facts"]
    assert f["kind"] == "ai_finding" and f["data"]["verified"] and f["data"]["consumers_unmitigated"] == ["shipping-service"]
    assert f["data"]["evidence"] == {"file": SHIP, "line": 2, "quote": GOOD["evidence_quote"]}


def test_invented_quotes_files_and_services_are_rejected():
    out, _ = run([{**GOOD, "evidence_quote": 'if order.Status == "PAID"'},
                  {**GOOD, "evidence_file": "services/shipping-service/handlers.go"},
                  {**GOOD, "affected_service": "warehouse-service"},
                  {**GOOD, "changed_quote": "STATUS_SHIPPED = 1"},
                  {**GOOD, "evidence_file": "services/cart-service/server.js", "evidence_quote": "const id = req.params.id"}])
    assert out["facts"] == []
    assert [r["reason"] for r in out["rejected"]] == [
        "evidence_quote is not in evidence_file", "evidence_file was not shown to the model or does not exist",
        "unknown service 'warehouse-service'", "changed_quote is not in the PR diff", "evidence_file was not shown to the model or does not exist"]


def test_plausible_concern_without_proof_is_unconfirmed_not_blocking():
    out, _ = run([{**GOOD, "evidence_file": "", "evidence_quote": ""}])
    assert out["facts"] == [] and out["unconfirmed"][0]["reason"] == "no evidence quoted"


def test_finding_already_reported_by_rules_is_not_duplicated():
    out, _ = run([GOOD], pr_facts=[{"file": ORDER, "detail": "rule", "data": {"consumers": ["shipping-service"]}}])
    assert out["facts"] == []


def test_without_a_model_only_rules_run():
    out = review(db=None, adapter=Repo(), repository="r", snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="t"),
                 application_id=None, fact_inputs=[{"path": ORDER, "patch": PATCH}], pr_facts=[], owner_service=owner,
                 changed_services={"order-service"}, known_services={"shipping-service"}, dependents=set(), complete=lambda *a, **k: (None, None))
    assert out["ran"] is False and "only rule-based checks ran" in out["limitations"][0]


def test_rate_limited_model_is_distinguished_from_unconfigured_model(monkeypatch):
    from app.ai import llm_gateway

    monkeypatch.setattr(
        llm_gateway,
        "llm_status",
        lambda role="general": {"configured": True, "available": False, "model": "openrouter:test", "error": "RateLimitError: throttled"},
    )
    out = review(db=None, adapter=Repo(), repository="r", snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="t"),
                 application_id=None, fact_inputs=[{"path": ORDER, "patch": PATCH}], pr_facts=[], owner_service=owner,
                 changed_services={"order-service"}, known_services={"shipping-service"}, dependents=set(),
                 complete=lambda *a, **k: (None, None))

    assert out["ran"] is False
    assert out["limitations"] == [
        "AI review skipped: configured model unavailable (RateLimitError); only rule-based checks ran."
    ]


def test_model_error_does_not_abort_ai_review():
    def failed_model(*args, **kwargs):
        raise RuntimeError("model provider returned 500")

    out = review(db=None, adapter=Repo(), repository="r", snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="t"),
                 application_id=None, fact_inputs=[{"path": ORDER, "patch": PATCH}], pr_facts=[], owner_service=owner,
                 changed_services={"order-service"}, known_services={"shipping-service"}, dependents=set(), complete=failed_model)
    assert out["ran"] is False and out["facts"] == []
    assert out["limitations"] == ["AI review failed (RuntimeError); only rule-based checks ran."]


def test_ai_review_batches_every_dependent_file():
    files = {
        f"services/shipping-service/handler-{index}.py": f"def handler_{index}(): pass"
        for index in range(50)
    }

    class ManyRepo:
        def list_repository_files(self, repository, branch, limit=0):
            return list(files)

        def get_file_content(self, repository, path, ref=None, max_bytes=0):
            return files[path]

    batches = []

    def model(system, user, role="general", purpose=None):
        batches.append(json.loads(user)["consumer_code"])
        return '{"findings":[]}', "fake:model"

    out = review(
        db=None,
        adapter=ManyRepo(),
        repository="r",
        snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="Change"),
        application_id=None,
        fact_inputs=[{"path": ORDER, "patch": PATCH}],
        pr_facts=[],
        owner_service=owner,
        changed_services={"order-service"},
        known_services={"order-service", "shipping-service"},
        dependents={"shipping-service"},
        complete=model,
    )

    assert [len(batch) for batch in batches] == [40, 10]
    assert out["candidate_files"] == out["reviewed_files"] == 50
    assert out["failed_batches"] == 0
    assert "covered all 50 candidate consumer files" in out["limitations"][-1]


def test_ai_review_continues_after_a_batch_failure():
    files = {
        f"services/shipping-service/handler-{index}.py": f"def handler_{index}(): pass"
        for index in range(50)
    }

    class ManyRepo:
        def list_repository_files(self, repository, branch, limit=0):
            return list(files)

        def get_file_content(self, repository, path, ref=None, max_bytes=0):
            return files[path]

    calls = 0

    def model(system, user, role="general", purpose=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary model error")
        return '{"findings":[]}', "fake:model"

    out = review(
        db=None,
        adapter=ManyRepo(),
        repository="r",
        snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="Change"),
        application_id=None,
        fact_inputs=[{"path": ORDER, "patch": PATCH}],
        pr_facts=[],
        owner_service=owner,
        changed_services={"order-service"},
        known_services={"order-service", "shipping-service"},
        dependents={"shipping-service"},
        complete=model,
    )

    assert calls == 2
    assert out["candidate_files"] == 50
    assert out["reviewed_files"] == 10
    assert out["failed_batches"] == 1
    assert "covered 10 of 50 candidate consumer files" in out["limitations"][-1]


def test_plan_turns_verified_ai_finding_into_labelled_blocker():
    from app.services.deployment_strategy import _solution
    out, _ = run([GOOD])
    sol = _solution(out["facts"][0])
    assert sol["severity"] == "blocker" and sol["source"] == "ai" and sol["title"].startswith("Found by AI:")


def test_proof_from_another_services_file_is_rejected():
    out, _ = run([{**GOOD, "affected_service": "cart-service"}])  # shipping code cited as proof that cart breaks
    assert out["rejected"][0]["reason"] == "evidence_file does not belong to cart-service"


def test_invalid_model_response_does_not_count_consumer_as_reviewed():
    out = review(db=None, adapter=Repo(), repository="r", snapshot=SimpleNamespace(source_branch="pr", target_branch="main", title="t"),
                 application_id=None, fact_inputs=[{"path": ORDER, "patch": PATCH}], pr_facts=[], owner_service=owner,
                 changed_services={"order-service"}, known_services={"shipping-service"}, dependents={"shipping-service"},
                 complete=lambda *a, **k: ("invalid json", "test"))
    assert out["candidate_files"] > 0
    assert out["reviewed_files"] == 0
    assert out["parse_failures"] == 1
