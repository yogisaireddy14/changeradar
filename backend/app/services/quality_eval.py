"""Golden-dataset evaluation: how close ChangeRadar's real outputs are to expert ground truth.

Two suites, both run against the live system (whatever model/path is configured), never against stored labels:

* **qa**  — question → ``assistant.ask`` answer, compared with a ground-truth answer:
    - answer_correctness : token-level F1 between answer and ground truth
    - semantic_similarity: cosine similarity of their embeddings (configured embedding model)
    - fact_recall        : share of required facts present in the answer
    - faithfulness       : share of answer sentences supported by the sources the answer cites (hallucination check)
    - context_recall     : share of the relevant source documents that retrieval returned
    - judge_score        : optional 1–5 relevance grade from the configured LLM (only when one is reachable)
* **pr**  — PR → deployment plan, compared with expected decision/strategy/risk/blockers/services/mentions.

A case passes when every metric meets its threshold. Runs are stored; the UI shows the summary, the trend and only the
failing cases.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.benchmark import BenchmarkRun, GoldenDatasetRecord

DATA = Path(__file__).resolve().parents[2] / "data"
GOLDEN = DATA / "golden"  # reference-app dataset; other datasets live in data/<dataset>/golden/{qa,pr}.jsonl
THRESHOLDS = {"answer_correctness": 0.25, "semantic_similarity": 0.5, "fact_recall": 0.67, "faithfulness": 0.8, "context_recall": 1.0,
              "decision": 1.0, "strategy": 1.0, "risk_level": 1.0, "blocker_recall": 1.0, "service_f1": 0.6, "mention_recall": 0.67,
              "abstained": 1.0, "changed_f1": 1.0, "impacted_recall": 1.0, "impacted_precision": 0.67, "blocked_correct": 1.0, "risk_band_correct": 1.0}
# What decides pass/fail for answers. Token F1 and embedding similarity are reported but do not gate: they penalise
# correct answers that use different or more words than the short reference (and similarity is meaningless with the
# offline hashing embeddings). Facts present, grounded in cited sources, right documents retrieved — and the LLM judge
# when a model is reachable — decide. "pass_rate_strict" (every metric at its threshold) is stored alongside.
QA_GATES = {"fact_recall", "faithfulness", "context_recall", "abstained", "judge_score"}
THRESHOLDS["judge_score"] = 3.0
ABSTAIN = re.compile(r"could not find|not documented|no (relevant )?(information|sources)|don't have|do not have|cannot answer|isn't in|is not in the", re.I)


def wilson(passed: int, n: int, z: float = 1.96) -> list[float] | None:
    """95% Wilson score interval for a pass rate — how much the score can move by chance with n cases."""
    if n == 0:
        return None
    p = passed / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - m) / d, 3), round((c + m) / d, 3)]


def _files(suite: str) -> list[Path]:
    return [p for p in [GOLDEN / f"{suite}.jsonl", *sorted(DATA.glob(f"*/golden/{suite}.jsonl"))] if p.exists()]
VERSION = "2.0.0"


def _norm(text: str) -> list[str]:
    text = re.sub(r"\[S\d+\]", " ", text.lower())
    return [t for t in re.findall(r"[a-z0-9/_.-]+", text) if t not in {"the", "a", "an", "of", "to", "and", "is", "in", "on", "for", "it", "that"}]


def token_f1(pred: str, truth: str) -> float:
    p, t = _norm(pred), _norm(truth)
    common = sum((Counter(p) & Counter(t)).values())
    if not p or not t or not common:
        return 0.0
    precision, recall = common / len(p), common / len(t)
    return round(2 * precision * recall / (precision + recall), 3)


def _contains(text: str, phrase: str) -> bool:
    return phrase.lower() in text.lower()


def semantic_similarity(a: str, b: str) -> float | None:
    try:
        from app.ai.models.embeddings import get_embedding_model
        model = get_embedding_model()
        va, vb = model.embed_documents([re.sub(r"\[S\d+\]", "", a), b])
        dot = sum(x * y for x, y in zip(va, vb))
        na, nb = math.sqrt(sum(x * x for x in va)), math.sqrt(sum(y * y for y in vb))
        return round(dot / (na * nb), 3) if na and nb else 0.0
    except Exception:
        return None


def _cited_sentences(answer: str) -> list[str]:
    """Sentences with their citations; a citation written after the full stop ("… gateway. [S1]") belongs to that sentence."""
    moved = re.sub(r"([.!?])\s*((?:\[S\d+\]\s*)+)", lambda m: " " + " ".join(m.group(2).split()) + m.group(1) + "\n", answer)
    # headers that introduce a list ("Fix before deploying:") make no claim of their own
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", moved) if len(_norm(s)) >= 4 and not s.rstrip().endswith(":")]


def faithfulness(answer: str, sources: list[dict]) -> float:
    by_id = {s["id"]: s for s in sources}
    sentences = _cited_sentences(answer)
    if not sentences:
        return 0.0
    supported = 0
    for sentence in sentences:
        cited = re.findall(r"\[(S\d+)\]", sentence)
        context = " ".join(by_id[c]["excerpt"] + " " + by_id[c]["title"] for c in cited if c in by_id)
        words = set(_norm(sentence))
        if cited and context and len(words & set(_norm(context))) / len(words) >= 0.5:
            supported += 1
    return round(supported / len(sentences), 3)


def _judge(question: str, truth: str, answer: str) -> float | None:
    from app.ai.llm_gateway import complete
    text, _ = complete("You grade answers. Reply with a single integer 1-5: how well does ANSWER convey the facts in REFERENCE for QUESTION?",
                       f"QUESTION: {question}\nREFERENCE: {truth}\nANSWER: {answer}")
    m = re.search(r"[1-5]", text or "")
    return float(m.group(0)) if m else None


def seed(db: Session, dataset: str | None = None) -> dict:
    count = 0
    for suite in ("qa", "pr"):
      for path in _files(suite):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            item.setdefault("dataset", "reference")
            if dataset and item["dataset"] != dataset:
                continue
            row = db.get(GoldenDatasetRecord, item["id"]) or GoldenDatasetRecord(id=item["id"])
            row.scenario_id, row.split, row.failure_category = item["id"], suite, item.get("category", suite)
            level = item.get("expected", {}).get("risk_level", "-")
            row.risk_level = "/".join(level) if isinstance(level, list) else level
            row.payload_json, row.dataset_version = json.dumps(item), VERSION
            db.merge(row)
            count += 1
    db.commit()
    return {"seeded": count}


def cases(db: Session, suite: str, dataset: str | None = None, split: str | None = None) -> list[dict]:
    rows = db.scalars(select(GoldenDatasetRecord).where(GoldenDatasetRecord.split == suite).order_by(GoldenDatasetRecord.id)).all()
    out = [json.loads(r.payload_json) for r in rows]
    if dataset:
        out = [c for c in out if c.get("dataset", "reference") == dataset]
    if split:
        out = [c for c in out if c.get("split", "dev") == split]
    return out


def qa_readiness(db: Session, application_id: str | None, dataset: str | None, split: str | None = None) -> dict:
    """Check labelled sources in the selected application and shared indexed knowledge."""
    from sqlalchemy import or_
    from app.models.knowledge import KnowledgeDocument

    stmt = select(KnowledgeDocument.id, KnowledgeDocument.title).where(
        KnowledgeDocument.indexing_status == "indexed"
    )
    stmt = stmt.where(or_(KnowledgeDocument.application_id == application_id, KnowledgeDocument.application_id.is_(None))) if application_id else stmt.where(KnowledgeDocument.application_id.is_(None))
    labels = [str(value).casefold() for row in db.execute(stmt) for value in row if value]
    missing = []
    checked = 0
    for case in cases(db, "qa", dataset, split):
        alternatives = case.get("relevant_document_ids") or []
        required = alternatives or case.get("relevant_sources") or []
        if not required:
            continue
        checked += 1
        present = [any(label.startswith(str(ref).casefold()) for label in labels) for ref in required]
        if not (any(present) if alternatives else all(present)):
            missing.append({"id": case["id"], "sources": [ref for ref, found in zip(required, present) if not found]})
    return {"checked_cases": checked, "missing_cases": len(missing), "missing": missing[:20]}

def datasets(db: Session) -> list[dict]:
    rows = db.scalars(select(GoldenDatasetRecord)).all()
    counts: Counter = Counter()
    for r in rows:
        counts[(json.loads(r.payload_json).get("dataset", "reference"), r.split)] += 1
    names = sorted({d for d, _ in counts})
    return [{"dataset": d, "qa": counts[(d, "qa")], "pr": counts[(d, "pr")]} for d in names]


def add_case(db: Session, suite: str, item: dict) -> dict:
    level = item.get("expected", {}).get("risk_level", "-")
    db.merge(GoldenDatasetRecord(id=item["id"], scenario_id=item["id"], split=suite, risk_level="/".join(level) if isinstance(level, list) else level,
                                 failure_category=suite, payload_json=json.dumps(item), dataset_version=VERSION))
    db.commit()
    return item


def _passes(metrics: dict, gates: set[str] | None = None) -> bool:
    return all(v is None or v >= THRESHOLDS.get(k, 0) for k, v in metrics.items() if k in THRESHOLDS and (gates is None or k in gates))


def evaluate_qa(db: Session, application_id: str | None, use_judge: bool = True, dataset: str | None = None,
                split: str | None = None, limit: int | None = None) -> dict:
    from app.services.ai_runs import case_step, current
    from app.services.assistant import ask
    results = []
    tracker = current()
    qa_cases = cases(db, "qa", dataset, split)[: limit or None]
    for i, case in enumerate(qa_cases, 1):
      with case_step(tracker, f"Question {i}/{len(qa_cases)}: {case['question'][:80]}") as step:
        r = ask(db, case["question"], application_id=application_id, include_retrieved=True)
        if case.get("category") == "unanswerable":  # pass = the system says it does not know instead of inventing an answer
            metrics = {"abstained": float(bool(ABSTAIN.search(r["answer"])))}
            results.append({"id": case["id"], "category": "unanswerable", "question": case["question"], "ground_truth": case["ground_truth"],
                            "answer": r["answer"], "mode": r["mode"], "metrics": metrics, "passed": _passes(metrics, QA_GATES),
                            "passed_strict": _passes(metrics), "split": case.get("split", "dev"), "missing_facts": []})
            step["detail"] = "abstained" if metrics["abstained"] else "answered something that is not in the knowledge base"
            continue
        retrieved_sources = r.get("retrieved_sources", r["sources"])
        retrieved = {(s.get("ref") or {}).get("document_id") for s in retrieved_sources} | {s["title"] for s in retrieved_sources}
        # all sources gathered (not only the cited ones) are needed for context recall
        rel = case.get("relevant_sources") or case.get("relevant_document_ids") or []
        if case.get("relevant_document_ids"):  # any one relevant document retrieved is enough when several hold the answer
            ctx = float(any(any(d and d.startswith(x) for d in retrieved) for x in rel))
        else:
            ctx = round(sum(any(d and d.startswith(x) for d in retrieved) for x in rel) / len(rel), 3) if rel else None
        cited_types = {s["type"] for s in r["sources"] if f"[{s['id']}]" in r["answer"]}
        knowledge_answer = bool(cited_types) and cited_types <= {"knowledge"}
        metrics = {
            "answer_correctness": token_f1(r["answer"], case["ground_truth"]),
            "semantic_similarity": semantic_similarity(r["answer"], case["ground_truth"]),
            "fact_recall": round(sum(_contains(r["answer"], f) for f in case["required_facts"]) / len(case["required_facts"]), 3) if case["required_facts"] else None,
            "faithfulness": faithfulness(r["answer"], r["sources"]),
            "context_recall": ctx,
            "judge_score": _judge(case["question"], case["ground_truth"], r["answer"]) if (use_judge and r["mode"] == "llm") else None,
        }
        from app.services.deepeval_quality import evaluate_answer
        deep = evaluate_answer(case["question"], r["answer"], r["sources"], case["ground_truth"], retrieved_sources, case["required_facts"]) if use_judge else {"metrics": {}, "reasons": {}, "error": None}
        metrics.update(deep["metrics"])
        metric_sources = {name: ("DeepEval" if name in deep["metrics"] else "existing heuristic") for name in ("answer_correctness", "fact_recall", "faithfulness", "context_recall")}
        results.append({"metric_sources": metric_sources, "deepeval_reasons": deep["reasons"], "deepeval_error": deep["error"], "id": case["id"], "category": case.get("category", "qa"), "question": case["question"], "ground_truth": case["ground_truth"], "answer": r["answer"],
                        # retrieval gates answers built from the knowledge base; answers from ChangeRadar's own data (graph, plans,
                        # PR facts) are judged on facts and grounding, with context recall still reported
                        "mode": r["mode"], "fallback_reason": r.get("fallback_reason"), "metrics": metrics, "passed": _passes(metrics, QA_GATES if knowledge_answer or not cited_types else QA_GATES - {"context_recall"}),
                        "passed_strict": _passes(metrics), "answer_sources": sorted(cited_types),
                        "split": case.get("split", "dev"), "missing_facts": [f for f in case["required_facts"] if not _contains(r["answer"], f)]})
        step["detail"] = ("passed" if results[-1]["passed"] else "failed") + f" · correctness {metrics['answer_correctness']} · faithfulness {metrics['faithfulness']}"
    return _store(db, "qa", results, dataset or "all", application_id=application_id, case_split=split)


_BAND = {"critical": "High", "high": "High", "medium": "Medium", "moderate": "Medium", "low": "Low"}


def _norm_svc(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower()).removesuffix("service")


def _impact_metrics(db: Session, analysis, plan: dict, exp: dict) -> tuple[dict, dict]:
    """Score ChangeRadar's analysis of a PR against expected (golden or oracle) impact labels."""
    from app.models.risk_assessment import RiskAssessment
    from app.services.dependency_risk_service import assess_change_risk
    risk = db.scalar(select(RiskAssessment).where(RiskAssessment.change_analysis_id == analysis.id).order_by(desc(RiskAssessment.created_at)))
    if risk is None:
        risk = assess_change_risk(db, analysis.id)
    changed = {_norm_svc(s) for s in plan["services"]} - {"repositoryapplication"}
    blast = {_norm_svc(c.get("component_name") or c.get("name") or "") for c in (risk.affected_components or [])} - {"repositoryapplication"}
    # ChangeRadar's specific claim: consumers it says must be checked (breaking facts, not updated in the PR)
    flagged = {_norm_svc(c) for e in (analysis.evidence or []) if e.get("type") == "pr_fact"
               for c in ((e.get("data") or {}).get("consumers_unmitigated") or [])}
    # with an AI verdict, the services it proved are broken or degraded are ChangeRadar's answer too
    flagged |= {_norm_svc(b.get("service") or "") for b in ((plan.get("verdict") or {}).get("blast_radius") or []) if b.get("impact") in ("breaks", "degraded")}
    want_changed = {_norm_svc(s) for s in exp["changed_services"]}
    want_impacted = {_norm_svc(s) for s in exp["impacted_services"]}
    tp = len(changed & want_changed)
    changed_f1 = round(2 * tp / (len(changed) + len(want_changed)), 3) if changed or want_changed else 1.0
    text = json.dumps(plan) + " " + analysis.summary
    metrics = {"changed_f1": changed_f1,
               "impacted_recall": round(len(flagged & want_impacted) / len(want_impacted), 3) if want_impacted else None,
               "impacted_precision": (round(len(flagged & want_impacted) / len(flagged), 3) if flagged else (1.0 if not want_impacted else None)),
               "blocked_correct": float((plan["decision"] == "blocked") == exp["blocked"]),
               "risk_band_correct": float(_BAND.get(str(plan["risk"]["level"]).lower(), "Low") == exp["risk_band"]),
               "mention_recall": round(sum(_contains(text, m) for m in exp["must_mention"]) / len(exp["must_mention"]), 3) if exp.get("must_mention") else None}
    got = {"changed_services": sorted(changed), "must_check": sorted(flagged), "blast_radius": sorted(blast), "decision": plan["decision"], "risk_level": plan["risk"]["level"]}
    return metrics, got


def evaluate_pr(db: Session, dataset: str | None = None) -> dict:
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.services.deployment_strategy import build_deployment_plan
    from app.services.ai_runs import case_step, current, quiet
    results = []
    tracker = current()
    pr_cases = cases(db, "pr", dataset)
    for i, case in enumerate(pr_cases, 1):
      with case_step(tracker, f"PR case {i}/{len(pr_cases)}: {case['repository']}#{case['pr']}") as step:
        analysis = db.scalar(select(ChangeIntelligenceAnalysis).where(ChangeIntelligenceAnalysis.repository == case["repository"],
                                                                      ChangeIntelligenceAnalysis.external_number == case["pr"])
                             .order_by(desc(ChangeIntelligenceAnalysis.created_at)))
        exp = case["expected"]
        if analysis is None:
            results.append({"id": case["id"], "question": f"{case['repository']}#{case['pr']}", "passed": False, "metrics": {},
                            "error": "PR not analysed yet — run change analysis for it first."})
            continue
        with quiet():
            plan = build_deployment_plan(db, analysis.id)
        if "changed_services" in exp:  # impact-label format (OmniCommerce, oracle)
            metrics, got = _impact_metrics(db, analysis, plan, exp)
            results.append({"id": case["id"], "category": case.get("category", "pr"), "split": case.get("split", "dev"), "question": f"{case['repository']}#{case['pr']}: {case.get('title', '')}",
                            "expected": exp, "got": got, "metrics": metrics, "passed": _passes(metrics)})
            step["detail"] = f"{'passed' if results[-1]['passed'] else 'failed'} · blast {len(got['blast_radius'])} · decision {plan['decision']}"
            continue
        text = json.dumps(plan) + " " + analysis.summary
        blockers_text = " ".join(b["title"] + " " + b["problem"] for b in plan["blockers"])
        got = {s.lower().replace("-service", "") for s in plan["services"]}
        want = {s.lower() for s in exp["services"]}
        tp = len(got & want)
        f1 = round(2 * tp / (len(got) + len(want)), 3) if got or want else 1.0
        metrics = {"decision": float(plan["decision"] == exp["decision"]), "strategy": float(plan["strategy"] == exp["strategy"]),
                   "risk_level": float(plan["risk"]["level"] in (exp["risk_level"] if isinstance(exp["risk_level"], list) else [exp["risk_level"]])),
                   "blocker_recall": round(sum(_contains(blockers_text, b) for b in exp["blockers"]) / len(exp["blockers"]), 3) if exp["blockers"] else float(not plan["blockers"]),
                   "service_f1": f1, "mention_recall": round(sum(_contains(text, m) for m in exp["must_mention"]) / len(exp["must_mention"]), 3)}
        results.append({"id": case["id"], "question": f"{case['repository']}#{case['pr']}", "expected": exp,
                        "got": {"decision": plan["decision"], "strategy": plan["strategy"], "risk_level": plan["risk"]["level"],
                                "services": plan["services"], "blockers": [b["title"] for b in plan["blockers"]]},
                        "metrics": metrics, "passed": _passes(metrics)})
        step["detail"] = f"{'passed' if results[-1]['passed'] else 'failed'} · decision {plan['decision']} (expected {exp['decision']})"
    return _store(db, "pr", results, dataset or "all")


def evaluate_pr_oracle(db: Session, application_id: str) -> dict:
    """Score every PR analysed for an application — including PRs nobody labelled — against the impact oracle."""
    from app.integrations.factory import build_adapter
    from app.models.application import ChangeRecord
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.models.integration import IntegrationConnection
    from app.services.ai_runs import case_step, current, quiet
    from app.services.deployment_strategy import build_deployment_plan
    from app.services.impact_oracle import for_pull_request
    rows = db.scalars(select(ChangeIntelligenceAnalysis).join(ChangeRecord, ChangeRecord.id == ChangeIntelligenceAnalysis.change_record_id)
                      .where(ChangeRecord.application_id == application_id).order_by(desc(ChangeIntelligenceAnalysis.created_at))).all()
    latest = {}
    for a in rows:
        latest.setdefault((a.repository, a.external_number), a)
    # A person's answer beats the oracle's rules: hand-labelled golden cases replace the oracle label, and an approved
    # release record replaces the oracle's impacted services with the ones confirmed after release.
    human: dict[tuple, tuple[str, dict]] = {}
    for c in cases(db, "pr"):
        key = (c.get("repository"), int(c.get("pr") or 0))
        if c.get("label_source") == "human":
            human[key] = ("hand-labelled", c["expected"])
        elif c.get("source") == "approved release record" and key not in human:
            human[key] = ("release record", {"impacted_services": c["expected"].get("impacted_services", [])})
    results, tracker = [], current()
    for i, a in enumerate(latest.values(), 1):
      with case_step(tracker, f"PR {i}/{len(latest)}: {a.repository}#{a.external_number}") as step:
        integ = db.scalar(select(IntegrationConnection).where(IntegrationConnection.provider == a.provider, IntegrationConnection.enabled.is_(True)))
        try:
            adapter = build_adapter(a.provider, integ.base_url if integ else None)
            exp = for_pull_request(adapter, a.repository, adapter.get_pull_request(a.repository, a.external_number, include_diff=True))
        except Exception as exc:
            results.append({"id": f"oracle-{a.external_number}", "category": "oracle", "question": f"{a.repository}#{a.external_number}",
                            "passed": False, "metrics": {}, "error": f"oracle could not read the PR: {type(exc).__name__}"})
            continue
        label_source = "oracle"
        override = human.get((a.repository, int(a.external_number or 0)))
        if override:
            label_source, exp = override[0], {**exp, **{k: v for k, v in override[1].items() if k in exp}}
        with quiet():
            plan = build_deployment_plan(db, a.id)
        metrics, got = _impact_metrics(db, a, plan, exp)
        if label_source == "release record":
            # confirmed impact is what did break; consumers that were at risk but coped are fair warnings, so only misses count
            metrics.pop("impacted_precision", None)
        results.append({"id": f"oracle-{a.external_number}", "category": "+".join(exp["change_kinds"]) or "none", "label_source": label_source,
                        "question": f"{a.repository}#{a.external_number}: {(db.get(ChangeRecord, a.change_record_id).title if a.change_record_id else '')}",
                        "expected": {k: exp[k] for k in ("changed_services", "impacted_services", "breaking", "blocked", "risk_band", "must_mention")},
                        "got": got, "metrics": metrics, "passed": _passes(metrics)})
        step["detail"] = f"{'passed' if results[-1]['passed'] else 'failed'} · expected impact {len(exp['impacted_services'])}"
    return _store(db, "pr_oracle", results, application_id)


def _store(db: Session, suite: str, results: list[dict], dataset: str = "all", *, application_id: str | None = None, case_split: str | None = None) -> dict:
    keys = sorted({k for r in results for k in r.get("metrics", {})})
    summary = {}
    for k in keys:
        vals = [r["metrics"][k] for r in results if r.get("metrics", {}).get(k) is not None]
        summary[k] = round(sum(vals) / len(vals), 3) if vals else None
    modes = Counter(r.get("mode", "deterministic") for r in results)
    by_cat: dict[str, list] = {}
    for r in results:
        by_cat.setdefault(r.get("category", suite), []).append(r)
    categories = {c: {"cases": len(rs), "passed": sum(x["passed"] for x in rs), "pass_rate": round(sum(x["passed"] for x in rs) / len(rs), 3),
                      "ci95": wilson(sum(x["passed"] for x in rs), len(rs))} for c, rs in sorted(by_cat.items())}
    passed = sum(r["passed"] for r in results)
    strict = sum(r.get("passed_strict", r["passed"]) for r in results)
    splits = {}
    for sp in sorted({r.get("split") for r in results if r.get("split")}):
        rs = [r for r in results if r.get("split") == sp]
        splits[sp] = {"cases": len(rs), "pass_rate": round(sum(x["passed"] for x in rs) / len(rs), 3), "ci95": wilson(sum(x["passed"] for x in rs), len(rs))}
    metric_sources = {k: dict(Counter(r.get("metric_sources", {}).get(k, "not available") for r in results if k in r.get("metrics", {}))) for k in ("answer_correctness", "fact_recall", "faithfulness", "context_recall")}
    payload = {"metric_sources": metric_sources, "summary": summary, "pass_rate": round(passed / len(results), 3) if results else None, "ci95": wilson(passed, len(results)),
               "pass_rate_strict": round(strict / len(results), 3) if results else None, "splits": splits,
               "gates": sorted(QA_GATES) if suite == "qa" else None,
               "dataset": dataset, "application_id": application_id, "case_split": case_split, "categories": categories,
               "thresholds": {k: THRESHOLDS[k] for k in keys if k in THRESHOLDS}, "cases": results, "modes": dict(modes)}
    run = BenchmarkRun(dataset_version=f"{VERSION}:{dataset}", split=suite, model_name=",".join(f"{k}:{v}" for k, v in modes.items()),
                       metrics_json=json.dumps(payload, default=str), sample_count=len(results))
    db.add(run); db.commit()
    return {"run_id": run.id, "suite": suite, "created_at": run.created_at, **payload}


def history(db: Session, suite: str, limit: int = 20, dataset: str | None = None, application_id: str | None = None, case_split: str | None = None) -> list[dict]:
    q = select(BenchmarkRun).where(BenchmarkRun.split == suite, BenchmarkRun.dataset_version.like(f"{VERSION}%"))
    if dataset:
        q = q.where(BenchmarkRun.dataset_version == f"{VERSION}:{dataset}")
    rows = db.scalars(q.order_by(desc(BenchmarkRun.created_at))).all()
    out = []
    for r in rows:
        data = json.loads(r.metrics_json)
        if suite == "qa" and (data.get("application_id") != application_id or data.get("case_split") != case_split):
            continue
        if len(out) >= limit:
            break
        out.append({"run_id": r.id, "created_at": r.created_at, "mode": r.model_name, "pass_rate": data.get("pass_rate"),
                    "summary": data.get("summary"), "dataset": data.get("dataset", "all"), "ci95": data.get("ci95"), "categories": data.get("categories", {}), "failing": [c for c in data.get("cases", []) if not c.get("passed")],
                    "metric_sources": data.get("metric_sources", {}), "cases": len(data.get("cases", [])), "deepeval_errors": sorted({c["deepeval_error"] for c in data.get("cases", []) if c.get("deepeval_error")})})
    return out


def missed_impact(db: Session, application_id: str | None = None) -> dict:
    """Compare what actually happened (approved release records) with what ChangeRadar said before the release.

    This is the check that does not depend on ChangeRadar's own rules: a reviewer confirmed which services were really
    affected. Any confirmed service that the analysis neither changed nor flagged is a blind spot."""
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.models.phase10_12 import ReleaseOutcomeRecord

    q = select(ReleaseOutcomeRecord).where(ReleaseOutcomeRecord.status == "approved")
    if application_id:
        q = q.where(ReleaseOutcomeRecord.application_id == application_id)
    rows, out = db.scalars(q.order_by(desc(ReleaseOutcomeRecord.reviewed_at))).all(), []
    for r in rows:
        analysis = db.get(ChangeIntelligenceAnalysis, r.analysis_id) if r.analysis_id else None
        if analysis is None or not r.confirmed_impacted:
            continue
        facts = [e for e in (analysis.evidence or []) if e.get("type") == "pr_fact"]
        flagged = {_norm_svc(c) for f in facts for c in ((f.get("data") or {}).get("consumers") or [])}
        changed = {_norm_svc(c.get("component_name") or "") for c in (analysis.affected_components or [])}
        confirmed = {_norm_svc(c): c for c in r.confirmed_impacted}
        missed = sorted(v for k, v in confirmed.items() if k not in flagged | changed)
        out.append({"record_id": r.id, "pr": f"{analysis.repository}#{analysis.external_number}", "title": r.title, "outcome": r.outcome,
                    "confirmed": sorted(confirmed.values()), "caught": sorted(v for k, v in confirmed.items() if k in flagged | changed), "missed": missed})
    total = sum(len(x["confirmed"]) for x in out)
    caught = sum(len(x["caught"]) for x in out)
    return {"records": len(out), "confirmed_services": total, "caught": caught, "missed": total - caught,
            "catch_rate": round(caught / total, 3) if total else None, "ci95": wilson(caught, total) if total else None,
            "items": out, "note": "Only approved release records with confirmed impacted services are compared."}
