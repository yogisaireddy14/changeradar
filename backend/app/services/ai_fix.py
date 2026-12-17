"""AI-written fix for an incident: the model reads the culprit PR's change, the files it touched (as deployed) and the
incident evidence, and writes the smallest safe fix plus a regression test.

Nothing is applied automatically: the fix is a remediation proposal that a human must approve. Executing it creates a
local branch (when the repository is available locally) and runs the test if it is a pytest test; for hosted repositories
ChangeRadar hands over the patch to apply in a normal PR. It never pushes.
"""
from __future__ import annotations

import difflib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import DeploymentRecord, IncidentRecord, RemediationProposal

FILE_CHARS, TOTAL_CHARS, MAX_CHANGED_LINES = 9000, 24000, 300

SYSTEM = """You fix a production incident caused by a code change. FACTS hold the incident (root cause, error messages,
failing calls), the pull request that caused it (its diff) and the current content of the files it changed, as deployed.
Write the smallest safe fix that stops the failures:
- revert_change: undo the breaking part of the PR (often safest when consumers were not updated)
- fix_provider / update_consumers: change code so both sides agree again
- config: the fix is configuration, not code
Return the COMPLETE new content of every file you change (only files shown in FACTS, at most 3), and one regression test
that fails before the fix and passes after it, in the repository's language and test style. Do not touch unrelated code."""

SCHEMA = """{"approach": "revert_change" | "fix_provider" | "update_consumers" | "config",
 "summary": ["2-4 points: what the fix changes and why it stops the incident"],
 "files": [{"path": "<file shown in FACTS>", "content": "<complete new file content>"}],
 "test": {"path": "<new test file path>", "framework": "pytest" | "junit" | "jest" | "go test" | "xunit" | "other", "content": "<test code>"},
 "evidence": "<exact quote from FACTS showing what the fix addresses>",
 "risk": "<=20 words: what could go wrong with this fix"}"""


def _adapter(db: Session, analysis: ChangeIntelligenceAnalysis):
    from app.integrations.factory import build_adapter
    from app.models.integration import IntegrationConnection
    integration = db.scalar(select(IntegrationConnection).where(IntegrationConnection.provider == analysis.provider,
                                                                IntegrationConnection.enabled.is_(True)))
    if integration:
        return build_adapter(integration.provider, integration.base_url)
    from app.integrations.adapters.local_git import LocalGitAdapter
    return LocalGitAdapter(roots=settings.local_git_roots)


def _local_repo(repository: str) -> bool:
    try:
        from app.integrations.adapters.local_git import LocalGitAdapter
        LocalGitAdapter(roots=settings.local_git_roots)._repo_path(repository)
        return True
    except Exception:
        return False


def propose(db: Session, incident_id: str, actor: str = "system") -> dict:
    from app.ai import ops_ai
    from app.services.ai_runs import progress, progress_detail
    from app.services.incident_service import event, remediation_out
    incident = db.get(IncidentRecord, incident_id)
    if incident is None:
        raise LookupError("Incident not found.")
    analysis = db.get(ChangeIntelligenceAnalysis, incident.change_analysis_id) if incident.change_analysis_id else None
    if analysis is None:
        raise ValueError("No pull request is linked to this incident yet: run the investigation first.")
    deployment = db.get(DeploymentRecord, incident.deployment_id) if incident.deployment_id else None
    progress("Read the PR's change and the files it touched", f"{analysis.repository} #{analysis.external_number}")
    adapter = _adapter(db, analysis)
    snap = adapter.get_pull_request(analysis.repository, analysis.external_number, include_diff=True)
    ref = (deployment.commit_sha if deployment and deployment.commit_sha else None) or snap.source_branch or snap.target_branch
    files, diff_parts, total = {}, [], 0
    for f in snap.changed_files[:6]:
        diff_parts.append(f"--- {f.filename} ({f.status})\n{(f.patch or '')[:2500]}")
        if f.status == "removed" or len(files) >= 4 or total >= TOTAL_CHARS:
            continue
        try:
            text = adapter.get_file_content(analysis.repository, f.filename, ref, max_bytes=60000)
        except Exception:  # the deployed commit is not in this repository (e.g. built elsewhere): use the PR branch
            try:
                text = adapter.get_file_content(analysis.repository, f.filename, snap.source_branch, max_bytes=60000)
                ref = snap.source_branch
            except Exception:
                continue
        if len(text) <= FILE_CHARS:
            files[f.filename] = text
            total += len(text)
    ai = next((e for e in (incident.evidence or []) if e.get("type") == "ai_investigation"), {}) or {}
    facts = {"incident": {"title": incident.title, "root_cause": ai.get("root_cause") or incident.root_cause_hypothesis,
                          "points": ai.get("points") or [], "evidence": [e.get("quote") for e in ai.get("evidence") or []][:4],
                          "symptoms": [e.get("detail") for e in incident.evidence or [] if e.get("type") in ("symptom", "failing_route", "downstream_call")][:8]},
             "pull_request": {"number": analysis.external_number, "title": snap.title[:200], "diff": "\n\n".join(diff_parts)[:9000]},
             "files_as_deployed": files}
    if not files:
        raise ValueError("The files changed by the PR could not be read from the repository.")
    progress("AI writes the fix and a regression test")
    answer, meta = ops_ai.ask(SYSTEM, facts, purpose="incident fix", schema=SCHEMA, required=("approach", "files", "test"), role="coding")
    if not answer:
        raise RuntimeError(f"No AI fix: {meta.get('reason')}")
    text = ops_ai.compact(facts)
    new_files, diffs, changed = {}, [], 0
    for item in (answer.get("files") or [])[:3]:
        path, content = str((item or {}).get("path") or ""), (item or {}).get("content")
        if path not in files or not isinstance(content, str) or not content.strip():
            continue
        if not content.endswith("\n") and files[path].endswith("\n"):
            content += "\n"
        d = list(difflib.unified_diff(files[path].splitlines(True), content.splitlines(True), f"a/{path}", f"b/{path}"))
        if not d:
            continue
        changed += sum(1 for line in d if line[:1] in "+-" and not line.startswith(("+++", "---")))
        new_files[path], diffs = content, diffs + ["".join(d)]
    test = answer.get("test") if isinstance(answer.get("test"), dict) else {}
    test_path = str(test.get("path") or "")
    problems = []
    if not new_files:
        problems.append("the AI changed none of the files it was shown")
    if changed > MAX_CHANGED_LINES:
        problems.append(f"the fix changes {changed} lines (limit {MAX_CHANGED_LINES})")
    if test_path and (".." in test_path or test_path.startswith("/") or not re.fullmatch(r"[\w./-]{3,200}", test_path)):
        problems.append("invalid test path")
    if problems:
        raise RuntimeError("AI fix rejected: " + "; ".join(problems))
    proven = ops_ai.proven(answer.get("evidence"), text)
    points = ops_ai.bullets(answer.get("summary"), 4)
    approach = str(answer.get("approach") or "fix")
    row = RemediationProposal(incident_id=incident.id, organization_id=incident.organization_id, kind="ai_patch",
                              proposal=f"AI fix ({approach.replace('_', ' ')}): {points[0] if points else 'see patch'}",
                              rationale=ops_ai.as_text(points) + (f"\n- Risk: {ops_ai.clip_words(answer.get('risk'), 20)}" if answer.get("risk") else "")
                              + ("" if proven else "\n- Note: the AI's evidence quote was not found in the incident data; review carefully."),
                              target={"repository": analysis.repository, "pr": analysis.external_number, "ref": ref, "files": new_files,
                                      "test_path": test_path, "framework": test.get("framework"), "approach": approach,
                                      "evidence": str(answer.get("evidence") or "")[:200], "evidence_proven": proven,
                                      "model": meta.get("model"), "meta": meta},
                              patch_diff="\n".join(diffs), test_code=test.get("content") or None)
    db.add(row)
    event(db, incident, "remediation", f"AI wrote a fix ({approach.replace('_', ' ')}, {changed} changed lines) and a regression test — awaiting approval", actor)
    db.commit()
    progress_detail(f"{approach}: {len(new_files)} file(s), {changed} changed lines, test {test_path or 'none'}")
    return remediation_out(row)


def execute(db: Session, row: RemediationProposal, incident: IncidentRecord, actor: str) -> None:
    from app.services.incident_service import event
    t = row.target or {}
    repository = t.get("repository", "")
    if not _local_repo(repository):
        row.status = "executed"
        row.execution_result = {"action": "export", "message": "Apply this patch in a normal pull request (git apply), with its regression test. "
                                "ChangeRadar does not push to hosted repositories.", "files": sorted((t.get("files") or {}).keys())}
        event(db, incident, "remediation", "AI fix approved: apply the patch in a pull request", actor)
        return
    from app.services.patch_generator import create_corrective_branch
    files = dict(t.get("files") or {})
    tests = []
    if row.test_code and t.get("test_path"):
        files[t["test_path"]] = row.test_code
        if t.get("framework") == "pytest" and t["test_path"].endswith(".py"):
            tests.append(t["test_path"])
    branch = f"{settings.self_healing_branch_prefix}/incident-{incident.id[:8]}-ai"
    result = create_corrective_branch(repository, t.get("ref") or "HEAD", branch, files,
                                      f"AI fix for incident {incident.id}: {t.get('approach', 'fix')}\n\nGenerated by ChangeRadar, approved by {actor}", tests)
    if not tests:
        result["note"] = f"Regression test ({t.get('framework') or 'unknown framework'}) added to the branch; run it in your CI."
    row.branch_name, row.execution_result = branch, result
    row.status = "executed" if all(x["passed"] for x in result["tests"]) else "tests_failed"
    event(db, incident, "remediation", f"AI fix branch {branch} created at {result['commit'][:10]}"
          + (f"; tests {'passed' if row.status == 'executed' else 'FAILED'}" if tests else "; test not run here") + " (not pushed)", actor)
