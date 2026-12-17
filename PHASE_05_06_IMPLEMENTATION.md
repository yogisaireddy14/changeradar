# ChangeRadar — Phase 05 + Phase 06 Implementation

**Phases:** 05 Application Discovery & Digital Twin; 06 Universal Change Intelligence  
**Delivery state:** Implemented in this package; awaiting owner testing against the user's configured GitHub/GitLab and Ollama environment.

## What is included

### Phase 05 — Application Discovery & Digital Twin

- Repository discovery for GitHub and GitLab using the existing Phase 03 integration credentials.
- Bounded source/configuration inspection. The scanner reads repository tree metadata and at most 55 selected files; it never executes repository code.
- Static component discovery for common monorepo layouts (`services/`, `apps/`, `packages/`, `modules/`, `microservices/`) and coarse top-level modules when no service layout is present.
- Technology hints for Java/Spring, Python/FastAPI/Django, TypeScript/React, JavaScript/Node, .NET and Go.
- API endpoint discovery from common FastAPI, Flask, Spring MVC, Express and NestJS annotations/decorators.
- Data asset discovery from SQL DDL and common SQLAlchemy/JPA table declarations.
- CI/workflow file discovery for GitHub Actions, GitLab CI, Jenkins and Azure Pipelines file locations.
- Inferred component-to-component `DEPENDS_ON` edges when service source/config references another discovered service name.
- Persisted discovery runs, components, dependencies, API endpoints and data assets in SQLite through SQLAlchemy.
- Digital Twin UI with architecture graph, components, API inventory, data assets and discovery history.

### Phase 06 — Universal Change Intelligence

- GitHub pull request and GitLab merge request ingestion through existing provider adapters.
- Changed-file metadata and bounded diff excerpts are sent to the configured coding model using LangChain.
- A bounded, single-specialist LangGraph Code Intelligence Agent that invokes the centralized LangChain coding model with Pydantic structured output for semantic change summary, categories, affected components, potential impacts, qualitative risk signals, test recommendations, open questions, confidence and limitations.
- Known component names and discovered dependency evidence are supplied as context. Model-generated component names are filtered against the discovered application inventory.
- Changed file paths are deterministically mapped to discovered component paths and retained as separately identified evidence.
- Analysis reports and source-control evidence are persisted in SQLite.
- Existing deterministic risk heuristic is retained and explicitly labelled as a heuristic signal, not a production-failure probability. It is not represented as the LLM's risk prediction.
- AI Change Analysis UI with report history, evidence, impacted components and test recommendations.

## API endpoints

### Digital Twin

- `POST /api/v1/discovery/repositories` — discover a repository for an existing application.
- `GET /api/v1/discovery/applications/{application_id}/digital-twin` — graph nodes, edges, APIs and data assets.
- `GET /api/v1/discovery/applications/{application_id}/components` — discovered components.
- `GET /api/v1/discovery/applications/{application_id}/runs` — discovery history.

Example request:

```json
{
  "integration_id": "<integration-id>",
  "application_id": "<application-id>",
  "repository": "owner/repository",
  "branch": "main"
}
```

For GitLab, use `group/project` as the repository value.

### Change Intelligence

- `POST /api/v1/change-intelligence/analyze` — fetch and analyze one PR/MR.
- `GET /api/v1/change-intelligence` — recent persisted reports.
- `GET /api/v1/change-intelligence/{analysis_id}` — one persisted report.

Example request:

```json
{
  "integration_id": "<integration-id>",
  "application_id": "<application-id>",
  "repository": "owner/repository",
  "number": 12
}
```

`application_id` is optional. Supplying it enables component and dependency context.

## Local setup

No new Python or npm dependencies were added for these phases. Existing Phase 03 `requirements.txt` and frontend `package.json` are retained.

1. Preserve the existing `backend/.env`; do not replace it with `.env.example`.
2. Ensure the configured GitHub/GitLab token is present in the backend environment.
3. Ensure Ollama is running and the configured coding model exists. The default coding role inherits `LLM_PROVIDER`, `LLM_BASE_URL` and `LLM_MODEL` unless role-specific `CODING_LLM_*` values are supplied.
4. Restart the backend. SQLAlchemy `create_all` creates the new Phase 05/06 tables without deleting existing SQLite data.
5. Restart the frontend. Open `/digital-twin` and `/change-intelligence` from the new navigation links.

PowerShell:

```powershell
cd .\backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

Second terminal:

```powershell
cd .\frontend
npm.cmd install
npm.cmd run dev
```

## Recommended verification sequence

1. Confirm `/docs` loads and the new `discovery` and `change-intelligence` tags are visible.
2. In Integrations, test the existing GitHub/GitLab connection.
3. In Applications, select an application already linked to the repository.
4. Open `/digital-twin`, choose the integration and application, enter `owner/repository` (or GitLab `group/project`), and run discovery.
5. Verify component/API/data asset counts and inspect the Digital Twin graph and discovery run.
6. Open `/change-intelligence`, select the same integration/application, enter the repository and a real PR/MR number, and run analysis.
7. Verify the report records the model/provider, summary, semantic change, changed-file evidence, affected components, qualitative risk signals and test recommendations.
8. Restart the backend and confirm the Digital Twin and reports persist.

## Explicit capability boundaries

- Discovery is source-repository static analysis, not live runtime/service-mesh discovery. A static reference creates an inferred edge with confidence and evidence; it is not proof of a live call.
- The scanner fetches a bounded set of selected source/configuration files. Very large repositories, generated code, binary assets, submodules and provider permission restrictions can limit coverage.
- API extraction supports common code annotations/decorators; it is not a full compiler or language server. OpenAPI contract parsing, runtime API catalog integration and full AST/semantic parsing are future enhancements.
- Database discovery identifies schema/table declarations and migration evidence. It does not connect to a live database or inspect production schemas.
- Workflow discovery identifies repository pipeline files. It does not execute or manage CI/CD pipelines.
- GitHub and GitLab are supported through the existing Phase 03 adapters. SAP, Pega, Bitbucket, Azure DevOps, Jenkins runtime, cloud and observability-native discovery are not claimed as implemented.
- The first change-analysis path is PR/MR diff analysis. It does not run tests, compile the project, execute code, approve a release or create a corrective PR.
- LangGraph executes one bounded Code Intelligence Agent node using LangChain structured output. Multi-agent supervision, agent handoffs, risk arbitration and release recommendations remain Phase 09 scope.
- The LLM's confidence is a model-reported qualitative estimate, not statistically calibrated. The separate existing heuristic score is not a failure probability.
- The configured model must support LangChain structured output. If the provider/model does not, the API returns an analysis error rather than silently substituting a fake or deterministic LLM result.
- Source code and PR text are treated as untrusted evidence; repository code is never executed by discovery or analysis.

## Test evidence from the build environment

- Python compilation: passed for the backend source tree.
- Backend pytest suite: 7 passed (including 4 new Digital Twin/structured-output tests).
- Full FastAPI application import/startup: not verified in the build environment because `langchain_chroma` is not installed in that environment. The user's local environment previously confirmed LangChain Chroma working; restart and verify there.
- Live GitHub/GitLab API discovery: not run; requires the user's credentials and network access.
- Live Ollama structured-output analysis: not run; requires the user's running Ollama server/model and LangChain packages.
- Frontend Next.js build: not run because this build environment has no installed frontend `node_modules`; `tsc` reports missing Next/React/Node type packages for that reason. Run `npm.cmd install` and `npm.cmd run build` locally.

## Security and operational notes

- Provider tokens remain environment-only and are not persisted in discovery or analysis rows.
- Source-control HTTPS verification is enabled by default. For corporate TLS inspection, set `SOURCE_CONTROL_CA_BUNDLE` to the approved CA bundle path. `SOURCE_CONTROL_VERIFY_TLS=false` is a temporary local troubleshooting workaround only and must not be used in production.
- Repository file reads are bounded and read-only; no repository code is executed.
- No deployment, write, approval or repository mutation tools are exposed to the model.
- Before production use, add tenant-scoped authorization, rate limits, asynchronous job execution, provider pagination/large-diff handling, structured audit events, migration management and stronger static analysis.

## Phase 6 follow-up: automatic open PR/MR discovery

The Change Intelligence workspace now loads repositories from the selected source-control integration and automatically lists open pull requests (GitHub) or merge requests (GitLab) for the selected repository.

Backend endpoint:
- `GET /api/v1/integrations/{integration_id}/pull-requests?repository=owner/repo&state=open&limit=100`

The response includes PR/MR number, title, author, source and target branches, state, draft flag, URL and update time. The UI lets the user select an item and starts AI analysis using its number. A refresh control reloads the open changes.

Validation added:
- Route test verifies normalized PR list response.
- Backend suite: 10 tests passed.
- Python compileall passed.
- TypeScript/TSX transpilation syntax check passed.
