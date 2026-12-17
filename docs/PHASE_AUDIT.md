# ChangeRadar Phase 1–9 Audit

Audit date: 2026-12-05 (second pass: completion of outstanding items)

This audit distinguishes local implementation, executed tests and live evidence. Nothing here is user acceptance: **no phase is marked APPROVED**. Authentication, RBAC and tenant isolation are deferred to a later phase per user direction.

| Phase | Outstanding item (first audit) | Resolution | Test evidence |
|---|---|---|---|
| 1 | Documentation acceptance checks; machine-checked API/entity matrix | `scripts/generate_api_entity_matrix.py` writes [API_ENTITY_MATRIX.md](API_ENTITY_MATRIX.md) from the FastAPI routes and SQLAlchemy metadata; every route and table carries a phase. | `test_phase1_documentation.py`: matrix in sync, all rows phase-assigned, required spec sections present, links resolve. |
| 2 | Database migrations; 4 ESLint warnings | Alembic with SQLite batch mode; `0001_baseline_schema` (22 tables), `0002_release_workflow_approval`. Startup upgrades and adopts legacy `create_all` databases. Hook dependencies fixed with `useCallback`. | Fresh DB builds full schema at 0002; legacy DB keeps its rows and gains new columns. ESLint 0 warnings; build passes. |
| 3 | Live coverage beyond GitHub listing | `local_git` adapter (PR refs, `pr/N` branches, merge-base diffs, path traversal rejected). | `test_pr_specific_analysis.py::test_local_git_lists_branch_prs_read_only`; live use for all analyses below. |
| 4 | Reference app was a single-process simulation | `reference-app/services`: six processes, Python + Node.js, W3C traceparent, OTLP export, faults. `create_pr_scenario.py` builds a git repo with PR 101 (consistent) and PR 102 (provider-only). | `test_multiprocess_system.py`: main and PR 101 checkout succeed; PR 102 returns 400 `currency is required`; spans from all six services incl. Node.js. |
| 5 | Runtime relationships not verified | `runtime_topology.py` derives calls from `peer.service` and cross-service parent/child spans; `graph_runtime_observations` survives re-discovery; refresh/report API and UI. | Unit test (verified + runtime-only edge with error count and route); live: 5 static edges confirmed from 33 spans. |
| 6 | Multi-language multi-service PR not validated; output too generic | `pr_facts.py` + `pr_analysis_builder.py`: facts from base/head sources, grounding filter, deterministic labelled fallback. | Live PR evidence below; tests assert PR-specific file/route/field facts and reject generic text. |
| 7 | Cross-PR and runtime contract validation | Route index of target branch, caller contract facts, cross-PR provider/overlap facts. | PR 102 gap predicted statically and confirmed at runtime; ecommerce PR #3→#4 provider relation found. |
| 8 | PDF/DOCX, reranking, corpus evaluation | PDF (pypdf) / DOCX (python-docx) extraction with signature checks and 20 MB limit; upload endpoint; vector / BM25 / hybrid / hybrid+rerank comparison; lexical reranker for offline networks; labelled corpus. | `test_runtime_and_ingestion.py`; live run (table below). |
| 9 | Checkpoint recovery, interruption/resume, approval UX, external MCP | `release_intelligence.py` rewritten: parallel specialists → combine → `interrupt()` approval → finalize, `SqliteSaver`; resume/decision endpoints with 409 guards; startup marks orphaned runs `interrupted`; read-only MCP server script; UI for approval and resume. | `test_phase9_workflow.py` (10 tests) incl. SIGKILL crash mid-run then resume without re-running finished specialists, external MCP discovery/allowlist/call/403. |

## Live evidence

PR analyses ran through the API with the `local_git` provider on clones of the public repositories (deterministic mode; model endpoints unreachable from the sandbox):

- **ecommerce PR #4** — adds `POST /api/orders/place`; calls `/api/cart/checkout/preview`, which is missing on `main` and provided by open **PR #3**; no timeout and no downstream error handling on that call; open question on the HTTP 500 returned for "Checkout amount verification failed". Release intelligence run: paused at `awaiting_approval` with 6 specialists, resume refused (409) while waiting, `changes_requested` recorded, second decision refused (409).
- **ecommerce PR #1 / #2** — both add `POST /api/promotion/validate` (overlapping open PRs). **PR #3** calls that route, provided by the open PRs.
- **Twitter_backend PR #1** — `jwt.sign` uses `process.env.JWT_SECRET` but `jwt.verify` uses a literal secret.
- **Reference PR 101** — caller `services/order/main.py` updated in the same PR to send `currency`; runtime checkout 200 with currency INR.
- **Reference PR 102** — `caller_contract_gap`: `services/order/main.py` calls `POST /api/payments/charge` without `currency`; runtime checkout 400 `currency is required` from payment-service.

Knowledge evaluation (12 documents: 10 Markdown, 1 PDF, 1 DOCX; 24 paraphrased queries; hashing embeddings, lexical reranker):

| Strategy | hit@3 | MRR@3 | recall@3 | hit@5 |
|---|---|---|---|---|
| vector | 0.917 | 0.868 | 0.896 | 1.000 |
| keyword_bm25 | 0.917 | 0.875 | 0.854 | 0.917 |
| hybrid_rrf | 0.917 | 0.868 | 0.875 | 0.958 |
| hybrid_rrf_rerank | 0.917 | 0.868 | 0.875 | 1.000 |

Reranking changed the top-3 order on 16 of 24 queries. Two queries miss at k=3 (the oversell paraphrase and "checkout orchestrator"); hashing embeddings have no semantics, so MiniLM numbers should be higher.

## Limitations and external requirements

- **GitHub REST API** was unreachable from the validation sandbox (proxy: no linked GitHub account). PRs were fetched by `git clone` + PR refs. To repeat through the GitHub adapter, run on your laptop with `GITHUB_TOKEN`, or link GitHub in claude.ai connector settings for this environment.
- **OpenRouter / Hugging Face** were unreachable: LLM specialists, MiniLM embeddings and the cross-encoder reranker were not executed live. The deterministic and hashing/lexical paths were. Repeat on a machine that reaches them.
- **Java ecommerce services** were not executed (Maven Central blocked; the office laptop has no Java). The multi-language runtime validation uses the Python + Node.js reference system instead.
- Non-Python parsing is lexical (regex symbol tables), not compiler-resolved.
- User acceptance pending for every phase.


## Phases 10–12 and requested additions (2026-12-06)

No phase is marked APPROVED. Phases 10–12 were authorised by the user on 2026-12-05 together with a UI redesign.

| Phase | Requirement (AGENTS.md) | Implementation | Evidence |
|---|---|---|---|
| 10 | CI/CD integrations, deployment tracking | Deployment webhook + ingest token; `scripts/changeradar_gate.py` blocks a pipeline on a blocked plan; snippets for GitHub Actions, GitLab CI, Jenkins | `test_phase10_11_operations.py`; live deployments reported by `run_services.py` |
| 10 | Rollout strategies, deployment simulation | Release plan per PR: decision, fixes with verification, canary / blue-green / rolling (+ flag), deploy order, gates, rollback, required documents; simulation turns gates into thresholds from the live baseline | `test_deployment_plan_is_specific_to_each_pr`; PR suite 6/6 metrics = 1.0 |
| 10 | Metrics, logs, traces; anomaly detection; post-deploy correlation | OTLP receiver, Prometheus scrape, metrics via MCP; RED/SLO/error budget per service and route; verdict per deployment separating contract 4xx (400/405/406/413/415/422) from business 4xx | Live: v1.4.0 healthy (785/785 OK); PR 102 degraded ("400×474 — API contract break"); main/fix re-scored healthy after 409 stock-outs stopped counting as regressions |
| 11 | Detection → classification → evidence → hypotheses → validation → remediation → patch/test → corrective PR → approval | `incident_service.py`; patch committed to a local branch with a regression test, executed only after approval; nothing pushed | `test_deploy_pr102_then_detect_investigate_patch_and_heal`; live incident resolved, MTTR 9 min; no false incident during healthy traffic |
| 12 | Security hardening, tenant isolation | Sessions + CSRF + lockout, roles, API tokens, ORM-level tenant filter, audit log, security headers, rate limits | `test_phase12_security.py` (6 tests) |
| 12 | Performance and scalability | Dashboard cache with single flight (`DASHBOARD_CACHE_SECONDS`), sized DB pool, throttled token writes | Live load test, 16 clients × 30 s: 7,276 requests, 242 req/s, 0 errors; p95 29–49 ms (digital twin 603 ms). Before: 3.8 req/s, p50 3–4 s |
| 12 | Enterprise connectors (SAP, Pega) | `app/integrations/enterprise.py` | Validated against bundled simulators only |
| 12 | Backup and recovery, readiness, private deployment | `scripts/backup_restore.py`, `/admin/backups`, `/admin/readiness`, `PRIVATE_DEPLOYMENT.md` | Live backup verified (3 databases, hashes and integrity OK); readiness lists HTTPS, MCP-over-HTTPS and PostgreSQL as open for production |

Requested additions: live AI progress (`ai_runs`, migration 0004; `test_ai_runs_and_tasks.py`), Tasks (`tasks` table, automatic sync from plans and incidents), dashboards redesigned (dark + light), MCP used as capabilities (tickets, notifications, metrics) and as ChangeRadar's own MCP server for IDEs.

Defects found and fixed during live validation: healthy deployments judged degraded by out-of-stock 409s; golden-set faithfulness misparsed citations (all QA cases failed); assistant pulled unrelated incidents into answers; plans listed a new HTTP 200 as something to fix; resolved incidents kept an actionable rollback; readiness reported an unreachable model as reachable; Node.js services discovered as "Unknown" and Python services as React/Django.

Limitations: no LLM, Hugging Face or GitHub API access from the validation environment (evidence-based paths validated; repeat with your keys); SAP/Pega validated against simulators only; live progress is served by the process running the job (single worker or sticky sessions).
