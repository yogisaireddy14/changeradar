# ChangeRadar Phase 04 — Golden Dataset and Reference Application

## Delivered scope

- Separate FastAPI reference commerce application in `reference-app/`, backed by SQLite and runnable without Docker, PostgreSQL, Redis or Kafka.
- Reference APIs for products, orders, inventory and notifications.
- Seeded release and incident history for controlled correlation exercises.
- Seven guarded, reversible fault scenarios with an `X-Scenario-Key` requirement.
- Deterministic synthetic golden dataset: 72 records across 18 scenarios, with scenario-group train/validation/test splits.
- Dataset provenance and manifest, including explicit synthetic-data limitations.
- ChangeRadar backend APIs to seed, browse and evaluate the dataset.
- Persisted benchmark runs and transparent deterministic baseline metrics.
- Frontend Golden Dataset workspace.
- GitHub Actions CI workflows for the reference application and backend; no Docker required.

## Local setup

### ChangeRadar product backend

From `ChangeRadar/backend`:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

Open `http://localhost:8000/docs`, use `POST /api/v1/benchmarks/seed` once, or use the Golden Dataset page's seed action.

### Reference application

From `ChangeRadar/reference-app` in another terminal:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8100
```

Open `http://localhost:8100/docs`.

### Run tests

```powershell
# From ChangeRadar root
python -m pip install -r reference-app/requirements.txt
python -m pytest -q reference-app/tests

cd backend
python -m pip install -r requirements.txt
python -m pytest -q tests
```

## Dataset API

- `GET /api/v1/benchmarks/summary`
- `GET /api/v1/benchmarks/records?split=test`
- `POST /api/v1/benchmarks/seed`
- `POST /api/v1/benchmarks/evaluate?split=test`
- `GET /api/v1/benchmarks/runs`

## Acceptance and limitations

The generated records are synthetic and labels represent expected outcomes for controlled scenarios. They are not real incident observations or failure probabilities. The baseline evaluator is a transparent deterministic reference implementation, not an LLM/agent score. Scenario groups are kept disjoint across splits to reduce near-duplicate leakage. Do not tune on the held-out test split.

The reference application is intentionally a lightweight local harness rather than the final production-scale polyglot microservices environment. It supports actual API calls, persistence, release/incident history and safe controlled fault injection. It avoids Docker/Kafka per the local development constraint. CI uses GitHub-hosted runners but does not require any container runtime in local development.

## Not yet delivered

- Live CI/CD provider integration and deployment execution.
- Real telemetry/traces/metrics collection.
- Actual production incident imports.
- LLM/agent benchmark evaluation and judge calibration.
- A multi-language Spring Boot service mesh. This can be introduced as an optional later reference environment without blocking the no-Docker local workflow.
