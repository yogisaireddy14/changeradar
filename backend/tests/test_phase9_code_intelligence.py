from types import SimpleNamespace
from app.services.code_structure import extract_structure, is_source_file
from app.services import dependent_file_retrieval as retrieval
from app.services import ai_review


def test_python_ast_extracts_classes_functions_and_imports():
    source = """import uuid
class OrderService:
    def create_order(self):
        return uuid.uuid4()
"""
    result = extract_structure("src/orders.py", source)
    assert any(x["name"] == "OrderService" for x in result["symbols"])
    assert any(x["name"] == "create_order" for x in result["symbols"])
    assert result["imports"] == ["import uuid"]


def test_changed_file_evidence_uses_pr_head_source_and_redacts_secrets():
    from app.services.change_intelligence_service import _collect_changed_file_evidence

    requested = []

    class Adapter:
        def get_file_content(self, repository, path, ref, max_bytes):
            requested.append((repository, path, ref, max_bytes))
            return "class Checkout { String api_key = 'sensitive'; }"

    snapshot = SimpleNamespace(
        source_branch="feature/checkout",
        changed_files=[SimpleNamespace(
            filename="src/Checkout.java", status="modified", additions=2,
            deletions=1, patch="+class Checkout {}",
        )],
    )
    files, limitations = _collect_changed_file_evidence(
        Adapter(), "owner/store", snapshot
    )
    assert requested == [("owner/store", "src/Checkout.java", "feature/checkout", 12000)]
    assert files[0]["head_source_excerpt"]
    assert "sensitive" not in files[0]["head_source_excerpt"]
    assert "[REDACTED]" in files[0]["head_source_excerpt"]
    assert limitations == []


def test_analysis_context_includes_existing_tests_for_changed_component():
    from app.services.change_intelligence_service import _collect_component_test_evidence

    component = SimpleNamespace(id="orders", name="Order Service", path="order-service")

    class Adapter:
        def list_repository_files(self, repository, ref, limit=5000):
            return [
                "order-service/src/main/java/OrdersController.java",
                "order-service/src/test/java/OrdersControllerTest.java",
                "cart-service/src/test/java/CartTest.java",
            ]

        def get_file_content(self, repository, path, ref, max_bytes=20000):
            assert repository == "owner/shop"
            assert ref == "main"
            return "class OrdersControllerTest { String password = 'do-not-store'; }"

    files, limitations = _collect_component_test_evidence(
        Adapter(), "owner/shop", "main", [component]
    )
    assert len(files) == 1
    assert files[0]["component"] == "Order Service"
    assert files[0]["path"].endswith("OrdersControllerTest.java")
    assert "do-not-store" not in files[0]["source"]
    assert limitations == []


def test_multilanguage_repository_fixtures_extract_expected_symbols_imports_and_calls():
    """Golden snippets exercise each supported non-Python source family."""
    fixtures = {
        "src/Cart.ts": (
            "import { OrderClient } from './orders';\n"
            "export class CartService {\n"
            "  submit() { return orderClient.createOrder(); }\n"
            "}\n",
            "CartService", "./orders", "createOrder",
        ),
        "src/main.go": (
            'package main\nimport "net/http"\n'
            "type OrderService struct{}\n"
            "func (o OrderService) Submit() { paymentClient.Charge() }\n",
            "OrderService", '"net/http"', "Charge",
        ),
        "src/Payment.cs": (
            "using System.Net;\n"
            "public class PaymentService {\n"
            "  public void Charge() { gateway.Authorize(); }\n"
            "}\n",
            "PaymentService", "System.Net", "Authorize",
        ),
        "src/Order.java": (
            "import java.util.List;\n"
            "public class OrderService {\n"
            "  public void submit() { paymentClient.charge(); }\n"
            "}\n",
            "OrderService", "java.util.List", "charge",
        ),
    }
    for path, (source, expected_symbol, expected_import, expected_call) in fixtures.items():
        result = extract_structure(path, source)
        assert result["analysis_kind"] == "lexical_candidate_extraction"
        assert any(item["name"] == expected_symbol for item in result["symbols"]), path
        assert any(expected_import in item for item in result["imports"]), path
        assert any(item["name"] == expected_call for item in result["calls"]), path
        assert result["resolution_status"] == "unresolved_candidates"


def test_javascript_commonjs_arrow_handler_and_express_route_are_extracted():
    source = """const express = require('express');
const router = express.Router();
const validateLogin = async (credentials) => credentials.username;
router.post('/login', async (req, res) => {
  const user = await validateLogin(req.body);
  res.json({ user });
});
"""
    result = extract_structure("app.js", source)
    assert any("express" in item for item in result["imports"])
    assert any(item["name"] == "validateLogin" for item in result["symbols"])
    assert {"method": "POST", "path": "/login", "line": 4,
            "analysis_kind": "lexical_candidate"} in result["api_references"]
    assert any(item["name"] == "validateLogin" for item in result["calls"])


def test_source_file_filter_excludes_generated_and_vendor_paths():
    assert is_source_file("services/order/src/Order.java")
    assert not is_source_file("node_modules/pkg/index.js")
    assert not is_source_file("target/classes/Order.java")


def test_recursive_dependent_file_retrieval_is_bounded_and_structured(monkeypatch):
    monkeypatch.setattr(retrieval, "get_blast_radius", lambda *a, **k: {
        "components": [{"component_id": "dependent-1", "component_name": "payment-service", "depth": 1}]
    })
    component = SimpleNamespace(id="dependent-1", name="payment-service", path="services/payment")
    class Adapter:
        def list_repository_files(self, repository, ref, limit=5000):
            return ["services/payment/PaymentService.java", "services/payment/README.md"]
        def get_file_content(self, repository, path, ref, max_bytes=20000):
            return "public class PaymentService { public void charge() {} }"
    result = retrieval.retrieve_dependent_files(Adapter(), "owner/repo", "main", "app-1", ["changed-1"], [component])
    assert result["files_retrieved"] == 1
    assert result["files"][0]["component_name"] == "payment-service"
    assert result["files"][0]["structure"]["symbols"]


def test_dependent_retrieval_fetches_repository_tree_once_per_repo_branch(monkeypatch):
    monkeypatch.setattr(retrieval, "get_blast_radius", lambda *a, **k: {
        "components": [
            {"component_id": "cart", "component_name": "cart-service", "depth": 1},
            {"component_id": "orders", "component_name": "order-service", "depth": 2},
        ]
    })

    components = [
        SimpleNamespace(id="cart", name="cart-service", path="services/cart",
                        repository="owner/shop", default_branch="main"),
        SimpleNamespace(id="orders", name="order-service", path="services/orders",
                        repository="owner/shop", default_branch="main"),
    ]

    class Adapter:
        tree_requests = 0

        def list_repository_files(self, repository, ref, limit=5000):
            self.tree_requests += 1
            return [
                "services/cart/CartService.java",
                "services/orders/OrderService.java",
            ]

        def get_file_content(self, repository, path, ref, max_bytes=20000):
            return f"public class {path.rsplit('/', 1)[-1].removesuffix('.java')} {{}}"

    adapter = Adapter()
    result = retrieval.retrieve_dependent_files(
        adapter, "owner/shop", "main", "app-1", ["changed"], components
    )
    assert adapter.tree_requests == 1
    assert result["files_retrieved"] == 2
    assert {item["component_id"] for item in result["files"]} == {"cart", "orders"}


def test_dependent_retrieval_reads_more_than_twelve_files_and_all_candidates(monkeypatch):
    monkeypatch.setattr(retrieval, "get_blast_radius", lambda *a, **k: {
        "components": [{"component_id": "payments", "component_name": "payments", "depth": 1}]
    })
    component = SimpleNamespace(id="payments", name="payments", path="services/payments")
    paths = [f"services/payments/Handler{i}.py" for i in range(16)]

    class Adapter:
        def list_repository_files(self, repository, ref, limit=5000):
            return paths

        def get_file_content(self, repository, path, ref, max_bytes=20000):
            return "x" * 15000

    result = retrieval.retrieve_dependent_files(
        Adapter(), "owner/repo", "main", "app-1", ["changed"], [component]
    )
    assert result["files_retrieved"] == 16
    assert result["files_considered"] == 16
    assert result["files_attempted"] == 16


def test_ai_review_distinguishes_empty_and_invalid_model_responses():
    assert ai_review.parse_with_status('{"findings":[]}') == ([], None)
    findings, status = ai_review.parse_with_status("not json")
    assert findings == []
    assert status == "invalid_json"


def test_ai_review_counts_findings_already_covered_by_rules():
    finding = {
        "title": "Changed value impacts caller", "category": "other", "severity": "warning",
        "changed_file": "services/api.py", "changed_quote": "NEW_VALUE",
        "affected_service": "api", "evidence_file": "services/api.py",
        "evidence_quote": "NEW_VALUE", "explanation": "Already represented by a rule.", "fix": [],
    }
    verified, unconfirmed, rejected, duplicate_count = ai_review.verify_with_metrics(
        [finding], [{"path": "services/api.py", "service": "api", "patch": "+NEW_VALUE"}],
        {}, lambda _path: "api", {"api"}, {"api"}, {("services/api.py", "api")},
    )
    assert verified == [] and unconfirmed == [] and rejected == []
    assert duplicate_count == 1


def test_risk_engine_recovers_changed_component_from_changed_file_path(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db.base import Base
    from app.models.application import Application, ChangeRecord
    from app.models.digital_twin import Component
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.services.dependency_risk_service import assess_change_risk

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    app = Application(name="Shop", slug="shop-risk-path", technology="Java", environment="test",
                      criticality="Medium", owner="QA")
    db.add(app); db.flush()
    change = ChangeRecord(title="Payment change", application_id=app.id, change_type="Pull Request",
                          description="Update payment", risk_score=20, risk_level="Low", status="Submitted")
    db.add(change); db.flush()
    component = Component(application_id=app.id, external_key="payment", name="payment-service",
                          component_type="service", technology="Java", repository="owner/repo",
                          path="services/payment-service")
    db.add(component); db.flush()
    analysis = ChangeIntelligenceAnalysis(
        change_record_id=change.id, provider="github", repository="owner/repo",
        external_number=7, external_url="https://example.test/pr/7", model_provider="test",
        model_name="test", heuristic_risk_score=20, heuristic_risk_level="Low",
        summary="summary", semantic_change="change", change_categories=[], affected_components=[],
        potential_impacts=[], risk_signals=[], test_recommendations=[], open_questions=[],
        evidence=[{"file":"services/payment-service/src/Payment.java","additions":5,"deletions":2}],
        confidence=0.7, limitations=[]
    )
    db.add(analysis); db.commit()
    captured = {}
    def fake_blast(app_id, changed_ids):
        captured["app_id"] = app_id; captured["changed_ids"] = changed_ids
        return {"components": [], "evidence": [], "graph_available": True}
    monkeypatch.setattr("app.services.dependency_graph.get_blast_radius", fake_blast)
    assess_change_risk(db, analysis.id)
    assert component.id in captured["changed_ids"]
    db.close()


def test_release_intelligence_graph_compiles_with_six_specialists():
    from app.ai.agents.release_intelligence import build_release_intelligence_graph

    graph = build_release_intelligence_graph()
    assert graph is not None


def test_release_recommendations_are_deduplicated_and_bounded_per_specialist():
    from app.ai.agents.release_intelligence import aggregate_recommendations

    results = {
        "risk": {"recommendations": ["Add contract tests.", "Add contract tests.", "Verify timeout." ]},
        "testing": {"recommendations": ["  ADD contract tests. ", "Test Cart failure.", "Test invalid payload."]},
    }
    aggregated = aggregate_recommendations(results, max_per_specialist=2)
    assert aggregated == [
        {"specialist": "risk", "recommendation": "Add contract tests."},
        {"specialist": "risk", "recommendation": "Verify timeout."},
        {"specialist": "testing", "recommendation": "Test Cart failure."},
        {"specialist": "testing", "recommendation": "Test invalid payload."},
    ]


def test_changed_source_budget_is_shared_across_files():
    from app.services.change_intelligence_service import _collect_changed_file_evidence
    class Adapter:
        def get_file_content(self, repository, path, ref, max_bytes):
            return "x" * max_bytes
    snapshot = SimpleNamespace(source_branch="feature", changed_files=[
        SimpleNamespace(filename=f"src/file{i}.py", status="modified", additions=1, deletions=0, patch="+" + "x" * 7000)
        for i in range(24)
    ])
    files, _ = _collect_changed_file_evidence(Adapter(), "repo", snapshot)
    assert len([f for f in files if f["head_source_excerpt"]]) == 24
    assert all(len(f["head_source_excerpt"]) == 6000 for f in files)
    assert all(len(f["patch"]) == 2000 for f in files)
