# ChangeRadar — Phase 09 & 10 completion increment

This increment extends the existing Phase 07–08 package. It keeps FastAPI, Next.js, SQLAlchemy, NetworkX + SQLite, ChromaDB, LangChain and LangGraph. It does not require Docker, Java, local Git, a graph server or a hosted paid service.

## Phase 09 — Advanced Code Intelligence & Multi-Agent Release Intelligence

### Code intelligence
- Python source is parsed with the standard-library AST for classes, functions, imports and call-site candidates.
- Java, JavaScript/TypeScript, Go, C#, Kotlin, Ruby, PHP, Scala, Rust and Swift have bounded lexical extraction for symbols, imports and candidate call sites.
- Non-Python call sites are explicitly marked as unresolved lexical candidates; they are not presented as compiler-verified call graphs. Full compiler-grade interprocedural call-graph resolution still requires language-specific build metadata and resolvers.
- Repository components are linked through the existing application dependency graph. Components may point to different repositories under the configured source-control provider; this is cross-repository dependency traversal, not a compiler-verified cross-language call graph.
- Recursive dependent-source retrieval traverses up to six graph levels and retrieves from each dependent component's own repository and branch, subject to bounded file/context budgets.

### Six-agent LangGraph workflow
1. Code Analysis
2. Dependency Analysis
3. Historical Intelligence
4. Risk Assessment
5. Test Generation
6. Release Strategy

Agents execute as parallel specialist nodes and combine structured findings, recommendations, confidence and limitations. Historical Intelligence uses Phase 8 application-scoped hybrid retrieval. The workflow is explicitly invoked to avoid unexpected LLM cost on every webhook.

### MCP
- Remote Streamable HTTP MCP server registry.
- Tool discovery, allowlists and guarded invocation.
- MCP tools can be exposed as LangChain StructuredTools for agent use.
- Secrets must be supplied through environment-variable references such as `env:GITHUB_MCP_AUTHORIZATION`.
- Only allowlist read-only tools unless a separately reviewed approval policy protects mutations.

### Langfuse AI observability
- Optional Langfuse Python SDK v4 callback integration for the existing LangChain 0.3.x stack. SDK v5 requires langchain-core 1.x, so it is intentionally not installed until the LangChain stack is upgraded.
- Release-agent traces include specialist execution, model calls, latency and token/cost fields when the selected model/provider reports them.
- Langfuse is optional and must not break analysis when unavailable.
- Configure `LANGFUSE_ENABLED`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST`.

### Phase 9 APIs
- `POST /api/v1/release-intelligence/analyze/{analysis_id}`
- `GET /api/v1/release-intelligence/runs?application_id=...`
- `GET /api/v1/mcp/servers`
- `POST /api/v1/mcp/servers`
- `POST /api/v1/mcp/servers/{server_id}/discover`
- `PUT /api/v1/mcp/servers/{server_id}/allowlist`
- `POST /api/v1/mcp/servers/{server_id}/tools/call`
- `POST /api/v1/mcp/servers/{server_id}/agent`
- `DELETE /api/v1/mcp/servers/{server_id}`

## Phase 10 — Deployment & Observability Intelligence

### CI/CD deployment integration
- Generic authenticated deployment webhook suitable for GitHub Actions, GitLab CI, Jenkins and Azure DevOps.
- Captures application, repository, environment, version, commit SHA, provider, pipeline ID, status and timestamps.
- Webhook secret is checked with constant-time comparison.
- Deployment records can be correlated to telemetry and release history.

Endpoint: `POST /api/v1/operations/webhooks/deployment`

Set `CICD_WEBHOOK_SECRET` in the backend environment and send it as `X-ChangeRadar-Secret`.

Example GitHub Actions step:
```yaml
- name: Report deployment to ChangeRadar
  if: always()
  env:
    CHANGERADAR_URL: ${{ secrets.CHANGERADAR_URL }}
    CHANGERADAR_SECRET: ${{ secrets.CHANGERADAR_SECRET }}
    CR_APPLICATION_ID: ${{ vars.CHANGERADAR_APPLICATION_ID }}
    DEPLOY_VERSION: ${{ github.sha }}
  run: |
    curl --fail-with-body -X POST "$CHANGERADAR_URL/api/v1/operations/webhooks/deployment" \
      -H "Content-Type: application/json" \
      -H "X-ChangeRadar-Secret: $CHANGERADAR_SECRET" \
      -d "{\\"application_id\\":\\"$CR_APPLICATION_ID\\",\\"repository\\":\\"${{ github.repository }}\\",\\"environment\\":\\"production\\",\\"version\\":\\"$DEPLOY_VERSION\\",\\"commit_sha\\":\\"${{ github.sha }}\\",\\"status\\":\\"completed\\",\\"provider\\":\\"github-actions\\",\\"pipeline_id\\":\\"${{ github.run_id }}\\"}"
```

For GitLab CI, call the same endpoint from a deployment job using `$CI_PROJECT_PATH`, `$CI_COMMIT_SHA`, `$CI_PIPELINE_ID` and protected CI variables.

### OpenTelemetry ingestion
The following OTLP/HTTP JSON routes accept metrics, logs and traces from an OpenTelemetry Collector:
- `POST /api/v1/operations/otlp/v1/metrics`
- `POST /api/v1/operations/otlp/v1/logs`
- `POST /api/v1/operations/otlp/v1/traces`

Resource attributes may override the query application ID using `changeradar.application_id`; `service.name` identifies the service. These endpoints accept OTLP JSON payloads, not OTLP protobuf. Configure the Collector exporter to use HTTP/protobuf JSON encoding supported by the selected Collector/exporter; do not assume protobuf payloads are accepted.

### Anomaly detection and operations
- Rolling robust median/MAD anomaly detection, with a constant-baseline fallback.
- Configurable minimum baseline sample count and threshold.
- Telemetry signals retain metric/log/trace/alert type, severity, timestamp and attributes.
- Anomaly ingestion automatically opens or updates incidents; incident investigation correlates recent elevated signals with deployments and graph dependents.
- Optional AI incident investigation is evidence-grounded.
- Remediation proposals and approval/rejection are audit records only; they do not execute production commands.
- Prometheus text exposition at `GET /api/v1/operations/prometheus` exposes ChangeRadar's own deployment, telemetry and incident counters.

### Phase 10 APIs
- `POST /api/v1/operations/deployments`
- `GET /api/v1/operations/deployments?application_id=...`
- `POST /api/v1/operations/webhooks/deployment`
- `POST /api/v1/operations/telemetry/ingest`
- `GET /api/v1/operations/telemetry?application_id=...`
- `POST /api/v1/operations/otlp/v1/metrics`
- `POST /api/v1/operations/otlp/v1/logs`
- `POST /api/v1/operations/otlp/v1/traces`
- `GET /api/v1/operations/prometheus`
- `GET /api/v1/operations/incidents?application_id=...`
- `POST /api/v1/operations/incidents/investigate?application_id=...&window_minutes=60`
- `POST /api/v1/operations/incidents/{incident_id}/ai-investigate`
- `GET /api/v1/operations/incidents/{incident_id}/remediations`
- `POST /api/v1/operations/incidents/{incident_id}/remediations`
- `POST /api/v1/operations/remediations/{proposal_id}/decision`

## Frontend
- `/mcp` — MCP registration, tool discovery and controlled execution.
- `/release-intelligence` — six-specialist release assessment.
- `/operations` — deployments, telemetry and incident operations.

## Configuration
Add to `backend/.env` as needed:
```dotenv
LANGFUSE_ENABLED=false
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=https://cloud.langfuse.com
CICD_WEBHOOK_SECRET=
TELEMETRY_MAX_BATCH_SIZE=500
TELEMETRY_ANOMALY_ZSCORE=3.5
TELEMETRY_BASELINE_MIN_SAMPLES=8
```

## Verification and deployment notes
Run:
```powershell
cd ChangeRadar\backend
python -m compileall app
python -m pytest -q
```
Then install frontend dependencies and run `npm.cmd run build` / `npm.cmd run dev`.

## Remaining external/production prerequisites
This is a local-development implementation. Real external integration requires credentials, reachable endpoints, correct application IDs, webhook registration and an OpenTelemetry Collector configured by the operator. The generic CI/CD webhook and OTLP/HTTP JSON receiver are integration surfaces, not preconfigured vendor accounts.

Before production:
- Restore TLS certificate verification and configure corporate/public CA bundles.
- Add authentication/RBAC, tenant isolation, rate limiting and audit logs to every operational route.
- Put webhook/MCP credentials in a secret manager.
- Restrict MCP egress with DNS/IP allowlists and use least-privilege scopes.
- Configure OTLP authentication, TLS, retention, sampling and backpressure.
- Add durable background jobs for long-running analysis and telemetry processing.
- Use a production database and migrations.
- Validate vendor-specific CI/CD and observability payloads in staging.
- Langfuse traces may contain source code, prompts and incident data; configure masking, retention and access controls before enabling it with sensitive repositories.
