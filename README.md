# ChangeRadar — MVP Command Center

**Predict the impact. Prevent the failure. Protect production.**

This increment adds a working command center, application inventory, change intake,
and transparent provisional risk scoring.

## Architecture rules
- LangChain for model integrations, prompts, document processing, retrieval, vector stores and tools.
- LangGraph for stateful workflows and agent orchestration.
- ChromaDB accessed through `langchain-chroma`.
- OpenRouter chat models accessed through `langchain-openai` using `nvidia/nemotron-3-ultra-550b-a55b:free`.
- SQLite is local development storage; PostgreSQL remains the production target.
- Custom Python services are reserved for product/domain logic such as risk calculation and adapters.

## Backend setup (PowerShell)
From `ChangeRadar\backend`:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env -ErrorAction SilentlyContinue
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Configure `LLM_API_KEY` and the OpenRouter variables in `backend/.env`.

## Frontend setup (second PowerShell window)
From `ChangeRadar\frontend`:

```powershell
npm.cmd install
Copy-Item .env.local.example .env.local -ErrorAction SilentlyContinue
npm.cmd run dev
```

Open http://localhost:3000

## MVP capabilities in this build
- Live API, SQLite and Chroma health display.
- Application registration and inventory.
- Engineering change intake.
- Provisional rule-based risk score and risk band.
- Dashboard metrics and recent change activity.

## API endpoints
- `GET /api/v1/health`
- `GET /api/v1/dashboard/summary`
- `GET /api/v1/applications`
- `POST /api/v1/applications`
- `GET /api/v1/changes`
- `POST /api/v1/changes`
- `POST /api/v1/knowledge/documents`
- `POST /api/v1/knowledge/search`

Risk scoring is an explainable MVP heuristic, not a statistically calibrated probability of production failure.
The Ollama model factory is configured through LangChain. The Phase 06 AI Change Analysis workspace runs a bounded LangGraph Code Intelligence Agent using the configured LangChain coding model for structured PR/MR analysis. Multi-agent release orchestration remains planned for Phase 09.

## Existing local data
The updated code adds new SQLite tables and does not delete existing local database or Chroma data.


## Phase 04 — Golden Dataset and Reference Application

See [PHASE_04_IMPLEMENTATION.md](PHASE_04_IMPLEMENTATION.md) for setup, APIs, dataset design and validation. The reference commerce application runs separately on port 8100 and does not require Docker.


## Phase 05 + Phase 06 — Digital Twin and Change Intelligence

See [PHASE_05_06_IMPLEMENTATION.md](PHASE_05_06_IMPLEMENTATION.md) for implementation scope, API contracts, local setup and verification.

- Digital Twin UI: http://localhost:3000/digital-twin
- AI Change Analysis UI: http://localhost:3000/change-intelligence
- Repository discovery: `POST /api/v1/discovery/repositories`
- PR/MR analysis: `POST /api/v1/change-intelligence/analyze`

Discovery is bounded, read-only repository static analysis. It does not execute code or claim runtime-verified dependencies. PR/MR analysis uses LangChain structured output from the configured coding model; the separate deterministic risk score remains a heuristic, not a failure probability.
\n\n## Phase 07 & 08\n\nSee [Phase 07 & 08 implementation guide](PHASE_07_08_IMPLEMENTATION.md) for dependency risk, hybrid RAG, embeddings, ingestion and retrieval setup.\n\n**Graph storage:** NetworkX provides in-process dependency graph algorithms, persisted in SQLite using Python standard-library `sqlite3`. No Java, Docker, native graph DLL, or separate graph server is required. The same SQLite database can also store relational records; ChromaDB stores vectors.\n
\n## Phase 09 & 10 — Code, MCP, Release & Operations Intelligence

See [PHASE_09_10_IMPLEMENTATION.md](PHASE_09_10_IMPLEMENTATION.md) for implementation scope, APIs, configuration and verification.

- MCP Integration Hub: `/mcp`
- Multi-Agent Release Intelligence: `/release-intelligence`
- Deployment & Observability: `/operations`
- PR/MR analysis now performs bounded recursive retrieval of files in graph-dependent components on the target branch, when graph mappings and provider permissions are available.


## Phase 09 & 10 — Advanced Release and Operations Intelligence

The latest implementation scope, endpoints, configuration and integration examples are documented in [PHASE_09_10_IMPLEMENTATION.md](PHASE_09_10_IMPLEMENTATION.md).

- Six-specialist LangGraph release workflow with historical hybrid retrieval.
- Bounded dependent-source retrieval across repositories linked in the application dependency graph.
- MCP remote tool registry and guarded LangChain tool bridge.
- Optional Langfuse AI tracing.
- Authenticated CI/CD deployment webhook.
- OTLP/HTTP JSON ingestion for metrics, logs and traces.
- Robust baseline anomaly detection with automatic incident creation/update.
- Prometheus scrape endpoint for ChangeRadar operational counters.

See `docs/phase10-otel-collector.yaml` and `docs/phase10-prometheus-scrape.yml` for integration examples.

## Phase 1–9 completion work (2026-12-05)

- **Database migrations:** Alembic (`backend/migrations`). Startup runs `upgrade head`; databases created by older builds with `create_all` are adopted automatically (missing tables created, stamped at the baseline, then upgraded). Manual: `cd backend; alembic upgrade head`.
- **PR-specific change intelligence:** `app/services/pr_facts.py` extracts facts from the base and head versions of each changed file (endpoints with full paths, request/response field changes, status codes, error paths, validations, outbound calls and payloads, config reads, secret sign/verify mismatches). Facts are resolved against routes on the target branch, callers on the target branch (`caller_contract_gap`) and other open PRs (`provided_by_open_pr`, `overlapping_open_pr`). Model output that cites nothing from the PR is dropped and replaced with fact-based statements. With `AI_DETERMINISTIC_FALLBACK=true` an unreachable model yields a deterministic, labelled analysis instead of a failure.
- **Local git provider:** integration provider `local_git` reads cloned repositories under `LOCAL_GIT_ROOTS` (read-only).
- **Durable release intelligence:** six parallel specialists on a LangGraph `SqliteSaver` checkpoint (`LANGGRAPH_CHECKPOINT_PATH`), human approval (`POST /release-intelligence/runs/{id}/decision`), resume after failure or process crash (`POST /release-intelligence/runs/{id}/resume`); runs left `running` are marked `interrupted` on startup. UI: Release Intelligence page.
- **Runtime-verified topology:** `POST /discovery/applications/{id}/runtime-topology/refresh` derives service calls from ingested OTLP spans; UI: Digital Twin page.
- **Knowledge:** PDF/DOCX/Markdown/code upload (`POST /knowledge/documents/upload`), strategy comparison (`POST /knowledge/evaluate/compare`), labelled corpus in `backend/data/knowledge_eval` with `scripts/run_knowledge_evaluation.py`.
- **External MCP:** `backend/scripts/local_repo_mcp_server.py` is a read-only Streamable HTTP MCP server over local repositories for validation.
- **Docs check:** `docs/API_ENTITY_MATRIX.md` is generated from the code; `tests/test_phase1_documentation.py` fails if it drifts.

Status and evidence: [docs/PROGRESS.md](docs/PROGRESS.md), [docs/PHASE_AUDIT.md](docs/PHASE_AUDIT.md), [docs/PHASE_COMPLETION_REPORT.md](docs/PHASE_COMPLETION_REPORT.md).

## OmniCommerce knowledge base and golden dataset (2026-12-06)

Regenerate (PowerShell or bash, from `backend/` with the venv active; `<repo>` is the OmniCommerce git checkout):

```
python scripts/omnicommerce/gen_kb.py --repo <repo> --out data/omnicommerce/knowledge
python scripts/omnicommerce/gen_qa.py --repo <repo> --out data/omnicommerce/golden/qa.jsonl
python scripts/omnicommerce/gen_pr_scenarios.py --repo <repo> --out data/omnicommerce/golden/pr.jsonl
python scripts/omnicommerce/gen_holdout_prs.py --repo <repo>
python scripts/omnicommerce/gen_blindspot_prs.py --repo <repo>
python scripts/omnicommerce/gen_ai_breakage_prs.py --repo <repo>
python scripts/omnicommerce/ingest_knowledge.py --api http://127.0.0.1:8000/api/v1 --application <application id> --email <admin email> --password <password>
```

Then on **Quality**: *Seed* dataset `omnicommerce`, analyse the PRs, and run *QA*, *PR* and *PR impact (oracle)*.
See `docs/USER_GUIDE.md` → "OmniCommerce synthetic knowledge base" and "Release records".
