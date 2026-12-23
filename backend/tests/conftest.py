"""Most tests exercise features in single-user mode; tests/test_phase12_security.py enables authentication itself."""
import os
import json
from pathlib import Path

import pytest

os.environ.setdefault("AUTH_ENABLED", "false")
os.environ.setdefault("DASHBOARD_CACHE_SECONDS", "0")  # tests read fresh data after every write
os.environ.setdefault("AI_GUARDRAIL_MODEL_ENABLED", "false")  # tests opt in with mocked classifier


@pytest.fixture
def benchmark_dataset(tmp_path, monkeypatch):
    """Synthetic persistence/API test input, not an expert-labelled quality benchmark.

    These unit tests exercise seeding, splits and stored metric shapes; they must not
    depend on a private/unshipped runtime golden_dataset.jsonl or write production data.
    """
    from app.services import benchmark_service
    path = tmp_path / "benchmark-unit-records.jsonl"
    levels = ("Low", "Moderate", "High", "Critical")
    rows = []
    for i in range(72):
        rows.append({"record_id": f"unit-benchmark-{i:03}", "scenario_id": f"unit-scenario-{i:03}",
                     "split": "train" if i < 40 else "validation" if i < 56 else "test",
                     "features": {"change_complexity": i, "dependency_depth": i % 5,
                                  "api_contract_break": i % 2 == 0, "test_coverage": 0.8},
                     "changed_files": ["services/order/api.py"],
                     "ground_truth": {"risk_level": levels[i % 4], "risk_score": 10 + 25 * (i % 4),
                                      "failure_category": "unit-test-only", "impacted_components": ["order-service"]}})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(benchmark_service, "DATASET_PATH", path)
    return path


@pytest.fixture
def knowledge_upload_documents(tmp_path):
    """Create the existing ingestion sample documents only in an isolated test directory."""
    import importlib.util
    script = Path(__file__).resolve().parents[1] / "scripts/build_knowledge_eval_corpus.py"
    spec = importlib.util.spec_from_file_location("ingestion_fixture_writer", script)
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)
    docs = tmp_path / "upload-documents"
    docs.mkdir()
    writer.write_pdf(docs / "postmortem-currency-rollout.pdf", writer.PDF_LINES)
    writer.write_docx(docs / "adr-007-inventory-reads-orders.docx", writer.DOCX_PARAGRAPHS)
    (docs / "inc-202-oversell.md").write_text(
        "# Synthetic inventory oversell incident\n\n"
        "Test fixture: concurrent checkout requests exhausted inventory reservations. "
        "A reservation check prevented further overselling.\n", encoding="utf-8")
    return docs
