# ChangeRadar Phases 1–12 Progress

Updated: 2026-12-06

This tracker separates local implementation, automated tests and live validation from user acceptance. **No phase is marked APPROVED**; approval requires the user's explicit sign-off. Evidence: [PHASE_AUDIT.md](PHASE_AUDIT.md), [PHASE_COMPLETION_REPORT.md](PHASE_COMPLETION_REPORT.md). Authentication, roles and tenant isolation were deferred during Phases 1–9 and are implemented in Phase 12 at the user's direction (2026-12-05).

| Phase | Status | Evidence | Remaining / external | User acceptance |
|---|---|---|---|---|
| 1 — Product and architecture | COMPLETE — AWAITING APPROVAL | Spec sections machine-checked; [API_ENTITY_MATRIX.md](API_ENTITY_MATRIX.md) generated from code (every route and table mapped to a phase); link check over all docs. | – | Pending |
| 2 — Platform foundation | COMPLETE — AWAITING APPROVAL | Alembic migrations 0001–0004; fresh-database and legacy-database adoption tests; frontend lint 0 warnings, typecheck and build pass. | Auth/roles/tenancy delivered in Phase 12. | Pending |
| 3 — Integration framework | COMPLETE — AWAITING APPROVAL | New read-only `local_git` provider; GitHub/GitLab/Bitbucket/Azure adapters unchanged and tested. | Hosted GitHub API not reachable from the validation sandbox (see report); verify on your laptop. | Pending |
| 4 — Golden dataset / reference app | COMPLETE — AWAITING APPROVAL | Six separately running services (4 Python, 2 Node.js) with trace propagation; real multi-language PR scenario repository; multi-process test passes. | Java ecommerce services need Java/Maven to run (not available here or on the office laptop). | Pending |
| 5 — Discovery / Digital Twin | COMPLETE — AWAITING APPROVAL | Runtime-verified topology from OTLP spans: 5 static edges confirmed from 33 live spans; runtime-only edges added; UI panel. Duplicate-API discovery crash fixed. | – | Pending |
| 6 — Change intelligence | COMPLETE — AWAITING APPROVAL | PR-specific fact extraction + grounding; live analyses of ecommerce PR #1–#4, Twitter_backend PR #1 and reference PR 101/102, each citing only PR-specific facts. | Live LLM run must be repeated where OpenRouter is reachable. | Pending |
| 7 — Dependency / risk | COMPLETE — AWAITING APPROVAL | Cross-PR facts (PR #3 provides the route PR #4 calls; PR #1/#2 overlap); caller contract gap for PR 102 confirmed by runtime HTTP 400. | – | Pending |
| 8 — RAG / knowledge | COMPLETE — AWAITING APPROVAL | PDF/DOCX/MD upload; 12-document corpus, 24 labelled paraphrased queries; strategy comparison (hit@5: vector 1.000, BM25 0.917, hybrid 0.958, hybrid+rerank 1.000). | Repeat with MiniLM embeddings and the cross-encoder reranker on a machine that reaches Hugging Face. | Pending |
| 9 — Advanced intelligence / agents | COMPLETE — AWAITING APPROVAL | Durable checkpoints, crash (SIGKILL) resume without re-running finished specialists, human approval API + UI, startup recovery, external MCP execution against a real MCP server; live run on ecommerce PR #4. | Live LLM specialists where the model endpoint is reachable. | Pending |
| 10 — Deployment and observability | COMPLETE — AWAITING APPROVAL | CI/CD deployment webhooks and pipeline gate script; OTLP traces/metrics/logs receiver, Prometheus scrape and Prometheus-via-MCP sources; RED metrics, SLOs, error budgets; release plans with strategy, deploy order, gates, rollback, required documents; rollout simulation from live baseline; post-deploy verdicts (contract 4xx vs business 4xx); DORA. Live: 6 deployments of the reference system; v1.4.0 785/785 checkouts OK, verdict healthy; PR 102 verdict degraded (400 contract break). | Live LLM not reachable from sandbox. | Pending |
| 11 — Incident investigation and self-healing | COMPLETE — AWAITING APPROVAL | Detection → classification → evidence → hypotheses validated against evidence → remediation (rollback or generated patch + regression test) → human approval → fix branch with passing test (never pushed) → ticket via MCP → postmortem; lifecycle, MTTA/MTTR; tasks follow incidents. Live: PR 102 incident SEV1 api_contract_break, patch test passed, resolved, MTTR 9 min; no false incident during healthy v1.4.0. | Opening a hosted PR needs GitHub access (not available here). | Pending |
| 12 — Enterprise readiness | COMPLETE — AWAITING APPROVAL | Login with sessions/CSRF/lockout, admin/engineer/viewer roles, API tokens (api/ingest scopes), tenant isolation by ORM filter, audit log, security headers and rate limits, readiness checks, backup/verify/restore, SAP and Pega connectors validated against bundled simulators, private-deployment guide, dashboard cache. Live load test: 242 req/s at 16 concurrent clients, 0 errors, p95 < 50 ms (twin 603 ms). | Real SAP/Pega systems, PostgreSQL and HTTPS deployment to validate on your infrastructure. | Pending |

### Added on request (2026-12-06)

- **Live AI progress** for every AI job (`X-Run-Id`, `GET /ai-runs/{id}`), with model calls and fallbacks shown; *AI activity* on the Overview.
- **Tasks** page: automatic tasks from release plans and incidents (self-closing), "Track" on recommendations, warnings and checklist items.
- **Golden-dataset evaluation** fixed (citation parsing) and assistant extraction improved: QA pass rate 0/12 → 7/12 in evidence-extract mode (faithfulness 0.95, fact recall 0.97, context recall 1.0); PR release-decision suite 100%.

## Current verification (2026-12-06)

- Backend: **101 passed**.
- Reference app: **7 passed**, including the multi-process Python + Node.js test.
- Frontend: ESLint **0 errors, 0 warnings** (was 4 warnings); `tsc --noEmit` clean; production build passes, 15 pages incl. /tasks.
- Knowledge evaluation: `scripts/run_knowledge_evaluation.py` live against the API (hashing embeddings, lexical reranker).

## OmniCommerce knowledge base and golden dataset (2026-12-06)

- Knowledge base: 312 synthetic documents in 8 categories, ingested live (475 chunks).
- Golden QA: 670 questions (dev/holdout). Without an LLM: 33.4% pass (95% CI 30.0–37.1%), holdout 34.3%; abstention on unanswerable 72%. Weakest: operations, testing, database (extractive answers among near-identical documents).
- Golden PR: 68 PRs. 54 generated scenarios (dev) 54/54; 14 held-out PRs on unseen services/styles 14/14 (95% CI 78.5–100%). First run before fixes: 1.9%.
- Fixes found by the PR suite: event/migration facts, breaking-change consumers, blockers for unmitigated breaking changes, plan service ownership, change-type risk.
- Release records with human approval feed approved outcomes into the KB and golden set.
- Golden PR now 71 PRs: 54 dev 54/54, 17 held-out 17/17 (14 oracle-labelled + 3 hand-labelled blind-spot PRs).
- AI review layer: model reviews each PR for breakage no rule covers; every finding's quotes are checked against the real files (verified → can block, unproven → please check, invented → rejected). Without a model (this workspace) only rules run.
- Golden PR now 76: 54 dev 54/54; 22 held-out 18/22 without a model — the 4 misses are the needs_ai PRs (#318 enum value, #319 units, #320 removed permission check, #321 stricter validation) that only the AI layer can catch; control #322 correctly not flagged. With a scripted stand-in model the pipeline blocks #318–#321 with verified proof and rejects an invented claim on #322 (proves wiring and checking, not model quality).
- Fixed: "before" file versions were read from the current target-branch tip instead of where the PR branched, blaming PRs for newer main commits (affected GitHub too).
- Blind-spot safeguards: cross-service usage scan, "not verified" files, missed-impact report from approved release records; human labels override the oracle.
- Caveat: oracle and scenarios share an author; held-out and hand-labelled PRs reduce but do not remove that bias. Runtime-built names and readers outside the repo cannot be found by the scan.

## Security

- The uploaded `backend/.env` contains a live GitHub token and LLM API key. They were never printed or copied into any deliverable; `.env` is excluded from the package. **Rotate both**, because they were shared in an archive.
- No GitHub PR was commented on, modified, merged or pushed.


## 2026-12-07 — model-written content and merge

- Merged the user's uploaded version (with another session's changes: Azure Responses provider, Retry-After handling, parallel source fetch, shared-folder components, run recovery, task de-duplication) with the later fixes: readable errors + error log, GitHub one-download snapshots, SQLite WAL, progress settle-after-success and resume after reload, Windows/locale-safe I/O, AI writer.
- Agent review specialists gave the same PR summary six times and the overall summary was the six joined: role briefs, repetition check with one retry, model-written conclusion.
- Documents are now written entirely by the model in the template's format, checked (headings, exact values, claims) with one retry.
- Fixed 15 tests that the uploaded version failed (model hook rename, gateway status signature, intentional application-selection rule).

### 2026-12-07 — AI investigator decides releases
- New `backend/app/ai/investigator.py`: one tool-using investigation per PR version (light/deep triage), structured point-wise verdict, proof checks, hard safety limits, cached per diff hash.
- `deployment_strategy.apply_verdict`: decision and risk come from the verdict; non-hard rule blockers become "Check:" prerequisites.
- Token use on PR 306 (stand-in model): ~56.9k → ~21k tokens per full PR workflow; repeat views and re-analysis: 0 calls.
- Release guidance cached per plan version, including failures.
- Rules-only fallback on the 76 golden PRs: 94.7% (dev 100%, holdout 81.8%).

### 2026-12-09 — AI decides in Observability, Deployments and Incidents
- New `app/ai/ops_ai.py`: one structured, point-wise model judgement per fact pack, proof-checked quotes, one format fix-up, cached per pack.
- Deployments: AI release verdict (healthy/watch/degraded) from before/after telemetry of deployed services and their callers/consumers, new error messages, failing call paths and the PR prediction; safety limit; rollback recommendation; CI uses it.
- Incidents: AI investigation replaces the explanation call; decides root cause, culprit deployment/PR and actions when its evidence holds up; rules stay as facts and fallback. Evidence uses the first real error time.
- Observability: AI health briefing with suspects and trace findings; regenerated only when the health picture changes.
- Ported from the 2026-12-08 work: model-call retries and real error reasons, continuous incident detection (org-scoped), deployment check watches callers/consumers/blast radius, application id in Settings. Release-record summaries are rewritten at most every 2 minutes when several incidents sync at once.
- Tested end to end with OmniCommerce telemetry and the PR 306 release (stand-in model): briefing degraded with the failing consumers and trace paths, incident root cause = release of shipping-service / PR 306, release verdict degraded → automatic rollback.

### 2026-12-09 (later) — Eight more AI features
- Incident grouping (detection opens one incident per cause; PR 306: 5 failing consumers → 1 incident, 1 investigation instead of 5).
- AI-written fix + regression test as an approval-gated proposal (`app/services/ai_fix.py`); executed on a local branch with the test run (PR 306: schema field restored, test passed).
- Lessons learned (`learned_lessons` table, migration 0007): proposed on resolve, approved by people, matched to PRs and given to the PR investigator.
- Telemetry questions in Ask ChangeRadar with a query loop (`app/services/telemetry_qa.py`).
- Trace list, waterfall and AI explanation; error signatures with AI labels (`app/services/ops_traces.py`).
- Rollout stage gates (continue/pause/rollback, with safety limits; CI snippet) and release timing advice.
- 198 tests pass.
