import json
from pathlib import Path
from typing import Any
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.benchmark import GoldenDatasetRecord, BenchmarkRun

DATASET_PATH = Path(__file__).resolve().parents[2] / "data" / "golden_dataset.jsonl"
DATASET_VERSION = "1.0.0"


def seed_dataset(db: Session) -> dict[str, int]:
    if not DATASET_PATH.exists():
        raise FileNotFoundError(f"Golden dataset not found: {DATASET_PATH}")
    inserted = updated = 0
    for line in DATASET_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        gt = item["ground_truth"]
        row = db.get(GoldenDatasetRecord, item["record_id"])
        values = {
            "scenario_id": item["scenario_id"], "split": item["split"],
            "risk_level": gt["risk_level"], "failure_category": gt["failure_category"],
            "payload_json": json.dumps(item, ensure_ascii=False), "dataset_version": DATASET_VERSION,
        }
        if row:
            for key, value in values.items(): setattr(row, key, value)
            updated += 1
        else:
            db.add(GoldenDatasetRecord(id=item["record_id"], **values))
            inserted += 1
    db.commit()
    return {"inserted": inserted, "updated": updated, "total": inserted + updated}


def _predict(record: dict[str, Any]) -> dict[str, Any]:
    f = record["features"]
    # Transparent baseline, intentionally separate from ground-truth labels.
    score = (
        0.10 * f.get("change_complexity", 0)
        + 0.20 * min(100, f.get("dependency_depth", 0) * 25)
        + 0.15 * (100 if f.get("api_contract_break") else 0)
        + 0.15 * (100 if f.get("db_migration") else 0)
        + 0.15 * min(100, (f.get("historical_failure_rate", 0) / 0.30) * 100)
        + 0.10 * (1 - f.get("test_coverage", 1)) * 100
        + 0.10 * f.get("criticality", 0)
        + 0.05 * f.get("deployment_complexity", 0)
    )
    score = max(0, min(100, round(score)))
    level = "Low" if score < 30 else "Moderate" if score < 50 else "High" if score < 75 else "Critical"
    # Component prediction is inferred from changed-file path prefixes, not ground truth.
    predicted = set()
    for path in record.get("changed_files", []):
        parts = path.replace("\\", "/").split("/")
        if len(parts) > 1:
            segment = parts[1] if parts[0] in {"services", "apps", "packages"} else parts[0]
            segment = segment.replace("_", "-").lower()
            aliases = {"gateway":"api-gateway", "web":"storefront", "identity":"identity-service", "order":"order-service", "payment":"payment-service", "inventory":"inventory-service", "notification":"notification-service", "catalog":"catalog-service"}
            predicted.add(aliases.get(segment, segment))
    return {"risk_score": score, "risk_level": level, "impacted_components": sorted(predicted)}


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}


def evaluate_dataset(db: Session, split: str = "test") -> dict[str, Any]:
    if split not in {"train", "validation", "test"}:
        raise ValueError("split must be train, validation or test")
    rows = list(db.scalars(select(GoldenDatasetRecord).where(GoldenDatasetRecord.split == split).order_by(GoldenDatasetRecord.id)).all())
    if not rows:
        raise ValueError("No dataset records found. Seed the golden dataset first.")
    labels = ["Low", "Moderate", "High", "Critical"]
    confusion = {actual: {pred: 0 for pred in labels} for actual in labels}
    exact = 0; abs_errors = []; impact_tp = impact_fp = impact_fn = 0
    class_metrics = {}
    for row in rows:
        rec = json.loads(row.payload_json)
        truth = rec["ground_truth"]
        pred = _predict(rec)
        actual_level = truth["risk_level"]
        confusion[actual_level][pred["risk_level"]] += 1
        exact += int(actual_level == pred["risk_level"])
        abs_errors.append(abs(truth["risk_score"] - pred["risk_score"]))
        actual = set(truth.get("impacted_components", [])); predicted = set(pred["impacted_components"])
        impact_tp += len(actual & predicted); impact_fp += len(predicted - actual); impact_fn += len(actual - predicted)
    for label in labels:
        tp = confusion[label][label]
        fp = sum(confusion[a][label] for a in labels if a != label)
        fn = sum(confusion[label][p] for p in labels if p != label)
        class_metrics[label] = _prf(tp, fp, fn)
    macro_f1 = sum(x["f1"] for x in class_metrics.values()) / len(labels)
    metrics = {
        "risk_level_accuracy": round(exact / len(rows), 4),
        "risk_score_mae": round(sum(abs_errors) / len(abs_errors), 2),
        "risk_level_macro_f1": round(macro_f1, 4),
        "impact_component_micro": _prf(impact_tp, impact_fp, impact_fn),
        "per_class": class_metrics,
        "confusion_matrix": confusion,
        "evaluation_note": "Transparent deterministic baseline only; not an LLM/agent result or a production failure probability.",
    }
    run = BenchmarkRun(dataset_version=DATASET_VERSION, split=split, model_name="deterministic-baseline-v1", metrics_json=json.dumps(metrics), sample_count=len(rows))
    db.add(run); db.commit(); db.refresh(run)
    return {"run_id": run.id, "dataset_version": DATASET_VERSION, "split": split, "model_name": run.model_name, "sample_count": len(rows), "metrics": metrics, "created_at": run.created_at.isoformat()}
