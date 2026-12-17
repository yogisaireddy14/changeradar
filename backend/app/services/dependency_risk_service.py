"""Deterministic, evidence-backed dependency blast-radius and risk scoring."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.risk_assessment import RiskAssessment

WEIGHTS = {
    "change_complexity": 0.10,
    "dependency_impact": 0.20,
    "api_compatibility": 0.15,
    "database_impact": 0.15,
    "historical_risk": 0.15,
    "test_coverage_risk": 0.10,
    "service_criticality": 0.10,
    "deployment_complexity": 0.05,
}
SCORING_VERSION = "risk-v1.1"


def _compatible(fact: dict) -> bool:
    """Facts that cannot break an existing caller or consumer: additive fields, body-only edits, internal symbols."""
    data = fact.get("data") or {}
    if fact["kind"] in ("symbol_modified", "symbol_added", "event_field_added", "config_read_added", "non_source_change"):
        return True
    if fact["kind"] == "ai_finding":
        return not data.get("breaking")  # AI warnings inform; only verified AI blockers change the risk band
    if fact["kind"] == "endpoint_modified":
        return not (data.get("response_fields_removed") or data.get("request_fields_added") or data.get("status_codes_removed"))
    return False


def _level(score: int) -> str:
    if score < 30:
        return "Low"
    if score < 50:
        return "Moderate"
    if score < 75:
        return "High"
    return "Critical"


def _risk_dimension(score: float, available: bool, rationale: str) -> dict:
    return {
        "score": int(max(0, min(100, round(score)))),
        "available": bool(available),
        "rationale": rationale,
    }


def _ai_risk_interpretation(analysis, dimensions: dict, blast_radius: list, score: int, level: str) -> dict:
    """Ask the configured reasoning model to interpret the graph and deterministic score."""
    from app.ai.llm_gateway import complete, llm_status

    facts = [
        {"id": row.get("id"), "kind": row.get("kind"), "file": row.get("file"), "detail": str(row.get("detail") or "")[:350]}
        for row in (analysis.evidence or [])
        if isinstance(row, dict) and row.get("type") == "pr_fact"
    ][:50]
    context = {
        "pr": f"{analysis.repository}#{analysis.external_number}",
        "summary": analysis.summary,
        "risk_index": {"score": score, "level": level, "dimensions": dimensions},
        "downstream_components": blast_radius[:40],
        "pr_facts": facts,
    }
    system = (
        "You are a release-risk analyst. Interpret only the supplied PR facts and dependency graph. "
        "Explain the most relevant downstream impact and uncertainty in 2-4 concise sentences. Cite fact IDs such as [F2]. "
        "Do not invent runtime behavior, change the supplied risk score, or give generic advice."
    )
    text, model = complete(
        system, json.dumps(context, ensure_ascii=False, default=str),
        role="reasoning", purpose="AI interpretation: risk and blast radius",
    )
    if text:
        return {"type": "ai_assessment", "section": "risk_blast_radius", "mode": "llm", "model": model,
                "summary": text[:1800]}
    status = llm_status("reasoning")
    reason = "model unavailable" if not status.get("configured") else f"model unavailable ({str(status.get('last_error') or status.get('error') or 'no response').split(':', 1)[0]})"
    return {"type": "ai_assessment", "section": "risk_blast_radius", "mode": "deterministic_fallback",
            "model": None, "summary": "The graph and risk index are shown from deterministic evidence; AI interpretation was unavailable.",
            "unavailable_reason": reason}


def assess_change_risk(db: Session, analysis_id: str) -> RiskAssessment:
    analysis = db.get(ChangeIntelligenceAnalysis, analysis_id)
    if not analysis:
        raise ValueError("Change analysis not found.")

    change = db.get(ChangeRecord, analysis.change_record_id)
    application = db.get(Application, change.application_id) if change and change.application_id else None
    app_id = application.id if application else None

    changed_ids = {
        str(row.get("component_id"))
        for row in (analysis.affected_components or [])
        if row.get("component_id")
    }
    # Recover deterministic component mappings from changed-file paths when
    # the model did not return affected_components or returned unmatched names.
    components: list = []
    if app_id:
        from app.models.digital_twin import Component
        components = list(db.scalars(
            select(Component).where(Component.application_id == app_id)
        ).all())
        by_name = {component.name.lower(): component for component in components}
        for finding in (analysis.affected_components or []):
            component_name = str(finding.get("component_name") or "").lower()
            matched = by_name.get(component_name)
            if matched:
                changed_ids.add(matched.id)
        changed_paths = [
            str(item.get("file") or "").replace("\\\\", "/").lstrip("./")
            for item in (analysis.evidence or [])
            if item.get("file") and not item.get("type")
        ]
        from app.services.ownership import owner
        for path in changed_paths:
            hit = owner(path, components)
            if hit is not None:
                changed_ids.add(hit.id)
            else:
                root_component = next((c for c in components if c.component_type == "application"), None)
                if root_component:
                    changed_ids.add(root_component.id)

    graph_result = {"components": [], "evidence": [], "graph_available": False}
    if app_id and changed_ids:
        from app.services.dependency_graph import get_blast_radius
        graph_result = get_blast_radius(app_id, sorted(changed_ids))
    blast_radius = graph_result["components"]
    graph_evidence = graph_result["evidence"]
    graph_available = graph_result["graph_available"]

    # Only snapshot rows describe changed files; facts and retrieved context are not files changed by the PR.
    files = [item for item in (analysis.evidence or []) if isinstance(item, dict) and item.get("file") and not item.get("type")]
    paths = [str(item.get("file", "")).lower() for item in files]
    additions = sum(int(item.get("additions", 0) or 0) for item in files)
    deletions = sum(int(item.get("deletions", 0) or 0) for item in files)
    changed_count = len(files)

    complexity = min(100, 15 + changed_count * 5 + (additions + deletions) // 8) if files else 50
    dependency_score = (
        min(100, 15 + len(blast_radius) * 12 + max((x["depth"] for x in blast_radius), default=0) * 8)
        if graph_available and changed_ids else 50
    )
    api_files = [p for p in paths if any(token in p for token in ("api", "controller", "route", "openapi", "swagger", "endpoint"))]
    api_score = (min(100, 20 + len(api_files) * 20) if api_files else 20) if files else 50
    db_files = [p for p in paths if any(token in p for token in ("migration", "schema", "database", "/db/", ".sql", "entity", "repository"))]
    db_score = (min(100, 20 + len(db_files) * 25) if db_files else 15) if files else 50

    history_count = 0
    high_history = 0
    history_available = False
    if app_id:
        since = datetime.now(timezone.utc) - timedelta(days=180)
        history = list(db.scalars(
            select(ChangeRecord).where(
                ChangeRecord.application_id == app_id,
                ChangeRecord.created_at >= since,
                ChangeRecord.id != (change.id if change else ""),
            ).limit(200)
        ).all())
        history_count = len(history)
        high_history = sum(1 for row in history if row.risk_level in {"High", "Critical"})
        history_available = bool(history)
    historical_score = min(100, 20 + (high_history / max(history_count, 1)) * 80) if history_available else 50

    test_paths = [
        p for p in paths
        if any(segment in {"test", "tests", "__tests__", "spec"} for segment in p.split("/"))
        or "test_" in p or ".spec." in p or ".test." in p
    ]
    test_score = max(10, 80 - min(70, len(test_paths) * 20)) if changed_count else 50
    criticality = (application.criticality if application else "Unknown").lower()
    criticality_scores = {"low": 20, "medium": 50, "high": 75, "critical": 100}
    service_score = criticality_scores.get(criticality, 50)

    deploy_paths = [p for p in paths if any(token in p for token in (".github/workflows", ".gitlab-ci", "jenkins", "pipeline", "docker", "helm", "terraform", "kubernetes", "k8s", "deploy", "config"))]
    deploy_score = (min(100, 20 + len(deploy_paths) * 25) if deploy_paths else 20) if files else 50

    dimensions = {
        "change_complexity": _risk_dimension(complexity, bool(files), f"{changed_count} changed files; {additions} additions and {deletions} deletions."),
        "dependency_impact": _risk_dimension(
            dependency_score, bool(graph_available and changed_ids),
            (f"Graph loaded and {len(changed_ids)} changed component(s) matched; {len(blast_radius)} downstream dependents found."
             if graph_available and changed_ids else
             "The graph could not match any changed component IDs; component path mapping or discovery must be checked. Neutral score used.")
        ),
        "api_compatibility": _risk_dimension(api_score, bool(files), f"{len(api_files)} changed paths appear API/interface-related."),
        "database_impact": _risk_dimension(db_score, bool(files), f"{len(db_files)} changed paths appear database/schema-related."),
        "historical_risk": _risk_dimension(historical_score, history_available, f"{high_history} of {history_count} prior changes were High/Critical in the last 180 days." if history_available else "No comparable application change history is available; neutral score used."),
        "test_coverage_risk": _risk_dimension(test_score, bool(files), f"{len(test_paths)} test-related changed paths detected. This is a change-scope heuristic, not measured coverage."),
        "service_criticality": _risk_dimension(service_score, bool(application), f"Application criticality is {application.criticality}." if application else "No application mapping; neutral score used."),
        "deployment_complexity": _risk_dimension(deploy_score, bool(files), f"{len(deploy_paths)} deployment/configuration-related changed paths detected."),
    }

    sources = {"change_complexity": "Saved PR diff", "dependency_impact": "Dependency graph", "api_compatibility": "Changed-path heuristic", "database_impact": "Changed-path heuristic", "historical_risk": "Prior change records", "test_coverage_risk": "Changed test paths (not coverage)", "service_criticality": "Application configuration", "deployment_complexity": "Changed-path heuristic"}
    for key, source in sources.items():
        dimensions[key]["source"] = source
        dimensions[key]["weight"] = WEIGHTS[key]

    weighted = sum(dimensions[key]["score"] * weight for key, weight in WEIGHTS.items())
    score = int(round(weighted))
    # What kind of change this is matters more than how many components sit downstream of it:
    # a README edit and a removed event field can have the same blast radius but very different risk.
    facts = [e for e in (analysis.evidence or []) if e.get("type") == "pr_fact"]
    breaking = [f for f in facts if (f.get("data") or {}).get("breaking") and (f.get("kind") != "ai_finding" or (f.get("data") or {}).get("verified") is True)]
    exposed = {c for f in breaking for c in (f.get("data") or {}).get("consumers", [])}
    change_type_note = None
    if any((f.get("data") or {}).get("category") == "security" and (f.get("data") or {}).get("breaking") for f in breaking):
        score, change_type_note = max(score, 60), "verified security weakening (found by AI review)"
    elif breaking and (any(f["kind"].startswith("event_field") for f in breaking) or len(exposed) >= 3):
        score, change_type_note = max(score, 60), f"contract-breaking change exposed to {len(exposed)} consumer(s)"
    elif breaking:
        score, change_type_note = max(score, 35), "contract-breaking change with few consumers"
    elif any(f["kind"].startswith("migration") for f in facts):
        score, change_type_note = max(score, 35), "database migration"
    from app.services.usage_scan import unverified_files
    shared_unverified = [u for u in unverified_files(facts, {e.get("file") for e in files},
                                                     components if app_id else []) if u["reason"].startswith("shared")]
    if shared_unverified and score < 30:
        score, change_type_note = 35, f"{len(shared_unverified)} shared file(s) changed that ChangeRadar cannot verify (not rated Low until checked)"
    if change_type_note:
        dimensions["change_type"] = {"score": score, "available": True, "explanation": f"Adjusted for change type: {change_type_note}."}
    available_weight = sum(weight for key, weight in WEIGHTS.items() if dimensions[key]["available"])
    graph_confidence = (
        sum(float(row.get("confidence", 0)) for row in blast_radius) / len(blast_radius)
        if blast_radius else (0.0 if not graph_available else 0.35)
    )
    evidence_confidence = min(1.0, 0.25 + available_weight * 0.65 + graph_confidence * 0.10)
    limitations = [
        "Re-assessment uses the saved PR analysis; re-analyze the PR to fetch its latest diff.",
        "Unavailable dimensions use a neutral value of 50 in the weighted score; they are not measurements.",
        "LLM finding citations are checked against source text; this does not prove the interpretation is correct.",
        "Risk weights and bands are provisional and have not yet been calibrated against production outcomes.",
        "The score is a prioritization index, not a probability of release failure.",
        "Test risk is inferred from changed test paths; measured coverage integration is not connected yet.",
        "Historical risk uses prior ChangeRadar change records as a proxy; verified incident outcomes are not connected yet.",
    ]
    if not facts:
        limitations.append("No PR facts were extracted; the change type and compatibility could not be verified.")
    ai_interpretation = _ai_risk_interpretation(analysis, dimensions, blast_radius, score, _level(score))
    if ai_interpretation["mode"] != "llm":
        limitations.append(f"AI risk interpretation unavailable ({ai_interpretation['unavailable_reason']}); deterministic graph and score retained.")
    if not app_id:
        limitations.append("No application is linked to this change analysis, so dependency and criticality evidence is limited.")
    if app_id and not graph_available:
        limitations.append("The persisted dependency graph did not contain any of the changed component IDs inferred from the analysis; blast-radius completeness is unknown.")
    elif app_id and graph_available and changed_ids and not blast_radius:
        limitations.append("The graph was available and changed components were matched, but no downstream dependents were reachable for those changed components.")

    evidence = graph_evidence + [ai_interpretation] + [
        {"type": "changed_file", "path": row.get("file"), "status": row.get("status"), "additions": row.get("additions"), "deletions": row.get("deletions")}
        for row in files
    ]

    assessment = RiskAssessment(
        change_analysis_id=analysis.id,
        application_id=app_id,
        risk_score=score,
        risk_level=_level(score),
        confidence=round(evidence_confidence, 3),
        dimensions=dimensions,
        affected_components=blast_radius,
        evidence=evidence[:500],
        limitations=limitations,
        scoring_version=SCORING_VERSION,
    )
    db.add(assessment)
    db.commit()
    db.refresh(assessment)
    return assessment
