# ChangeRadar user guide

ChangeRadar answers four questions about one application at a time:

1. **What does this pull request change, and what can it break?** — *Pull requests*
2. **Should we release it, and how?** — *Pull requests → Release plan*
3. **Is the deployed application healthy, and did the last release make it worse?** — *Observability*, *Deployments*
4. **Something broke — why, and how do we fix it?** — *Incidents*

Everything else supports those questions: *Architecture* (which services call which), *Knowledge* (runbooks, postmortems,
decision records), *Ask ChangeRadar* (questions in plain language), *Quality* (is ChangeRadar itself giving correct answers),
*Integrations* and *Settings*.

Pick the application in the top bar; every page shows that application.

## First run (10 minutes)

The **Overview** page shows a setup checklist and a "Next" button. In order:

| Step | Where | What you do | What you get |
|---|---|---|---|
| Add application | Settings → Applications | Name, technology, criticality | The application in the top bar |
| Connect repository | Integrations → Source control | Provider (GitHub, GitLab, Bitbucket, Azure Repos, local git); tokens come from the backend `.env` | Repositories and open PRs become selectable |
| Discover architecture | Architecture → Discover from repository | Repository + branch | Services, dependencies, APIs and data stores |
| Analyse a PR | Pull requests → Analyse a pull request | Pick an open PR | PR facts, risk, release plan |
| Receive telemetry | Integrations → Observability | Run the OpenTelemetry Collector with the shown config (or SDK OTLP exporter) and an *ingest* token | Live RED metrics, SLOs, incident detection |
| Track deployments | Deployments → CI/CD integration | Add the two pipeline steps | Release gate in CI; deployments linked to PRs; health verdicts |
| Index knowledge | Knowledge → Add documents | Upload runbooks/postmortems/ADRs (PDF, Word, Markdown) | Better plans, investigations and answers |

## Pages

**Tasks** — follow-up work in one list. Created automatically: every blocker (P1) and prerequisite (P2) of a PR's latest
release plan, one task for the release documents the PR still needs (P3), an open incident (P1 *Resolve*), remediations
waiting for approval (P1) and an executed fix branch (P1 *Merge and deploy*). Automatic tasks close themselves when the
latest analysis or incident no longer needs them, and reopen if the problem comes back. Anything else — an agent
recommendation, a checklist item, a warning — becomes a task with **Track** / **Add to tasks**. Assign, change status,
filter by source; the sidebar badge counts open P1 tasks.

**Live AI progress** — every AI job (PR analysis, release plan, agent review, question, documents, incident scan and
investigation, deployment verdict, rollout simulation, discovery, quality evaluation) shows its steps while it runs: what
each step found, how long it took, each model call (or "model unavailable — evidence-based path used"), and the engine
that produced the result. Recent runs are listed under *AI activity* on the Overview. API: send `X-Run-Id: <uuid>` with
the request and poll `GET /api/v1/ai-runs/{id}`.

**Overview** — PRs waiting on a release decision (blocked / ready), open incidents, availability, change failure rate,
setup progress, service health, DORA metrics, recent activity.

**Pull requests** — list and analysis. A PR page has six tabs:
- *Release plan*: the decision (blocked, ready with prerequisites, ready), the fixes required before release (each with
  how to fix and how to verify, tied to a PR fact), why the chosen strategy (canary / blue-green / rolling, optional
  feature flag), deploy order across services, rollout stages with gates, rollback plan, the documents this release
  needs, related history and the pre-deployment checklist. *Simulate with live baseline* turns gates into concrete
  thresholds from the last hour of telemetry and estimates exposure per stage.
- *What changed*: the facts extracted from the diff and surrounding code — the basis for every statement.
- *Risk & blast radius*: risk index (not a probability), dimensions and the dependents found in the Digital Twin.
- *Agent review*: six specialists review the PR in parallel; the run waits for your approve / request changes / reject.
- *Documents*: generate deployment plan, release notes, rollback runbook, test plan, risk report (Markdown or Word);
  they are also indexed into Knowledge.
- *Ask*: questions scoped to this PR.

**Deployments** — releases with the PR they shipped, strategy and a *verdict* comparing each service's 5xx, rejected
requests and p95 latency in equal windows before and after. *Rejected requests* are 4xx codes that mean the request shape
was refused (400, 405, 406, 413, 415, 422) — the signature of an API contract break; they fail the verdict and open
incidents. Other 4xx (401, 404, 409 out of stock, 429…) are business, auth or capacity answers: a large rise is shown as
*watch* and never counted as a regression. CI/CD snippets for GitHub Actions, GitLab CI and Jenkins, plus the
OpenTelemetry Collector config.

**Observability** — from OpenTelemetry spans/metrics/logs (and optional Prometheus): requests per minute, server and
client error rates, p95, availability vs SLO, error budget per service, worst routes, observed service-to-service
calls, recent errors, metric sparklines, deployments on the timeline, anomalies.

**Incidents** — *Scan telemetry now* (also done when you investigate) opens one incident per degraded service. Each
incident shows severity (SEV1–SEV4), classification, the linked deployment and PR, validated hypotheses
(supported / contradicted / inconclusive with the evidence), remediations (rollback, or a generated patch with a
regression test), timeline and notes. Approve a patch, then *Create fix branch and run test* commits it to a local
branch and runs the test; nothing is pushed or deployed. *Create ticket* uses the MCP tool bound to `tickets.create`;
*Generate postmortem* writes a postmortem from the record.

**Ask ChangeRadar** — chat over the application's PR facts, plans, incidents, deployments, architecture and documents.
Each sentence cites a source ([S1]…); the panel on the right shows the sources. With a reachable LLM the answer is
written by the model from those sources; otherwise it is extracted from them (shown as "Evidence extract").

**Architecture** — dependency map (green = seen in runtime traces, red = errors seen, dashed = documented only),
component details, discovery, runtime verification.

**Knowledge** — documents, upload (PDF, Word, Markdown, code), hybrid search.

**Quality** — evaluates ChangeRadar against the golden dataset (see below).

**Integrations** — source control, telemetry sources and SLOs, MCP tools, SAP and Pega.

**Settings** — applications, users and roles, API tokens, backups and production readiness, audit log.

## How MCP is used

MCP (Model Context Protocol) is how ChangeRadar uses tools your team already runs, and how other tools use ChangeRadar.

- **ChangeRadar → your tools (capabilities).** Features call a *capability*; an admin binds it to a tool on any MCP
  server in *Integrations → Tools (MCP)*:
  `tickets.create` (Incidents → Create ticket: Jira, GitHub Issues, ServiceNow…), `notifications.send` (Slack, Teams),
  `observability.query_metrics` (Observability source "MCP": Grafana, Prometheus, Datadog MCP servers),
  `knowledge.search` (Confluence, Notion). Re-bind to switch products; only allowlisted tools can be called; secrets are
  referenced as `env:NAME`.
- **Your tools → ChangeRadar.** `backend/scripts/changeradar_mcp_server.py` exposes ChangeRadar to coding agents and IDEs
  (Claude Code, Cursor, VS Code Copilot): list applications, analyse a PR, get the deployment plan, ask questions, open
  incidents, service health. It calls the REST API with an *api* token, so roles and tenant isolation apply.

## How the golden dataset is used

A golden dataset is a set of inputs with **expert-written correct outputs** (ground truth). It is used to *measure*
ChangeRadar, never as training data and never shown as if it were live data.

- `backend/data/golden/qa.jsonl` — questions with the correct answer, the facts the answer must contain and the source
  documents that should be retrieved.
- `backend/data/golden/pr.jsonl` — PRs with the expected decision, strategy, acceptable risk level(s), blocking issues,
  affected services and PR-specific mentions.

*Quality → Run evaluation* sends every question/PR through the live system (whatever model or fallback is active) and
scores the real output against the ground truth:

| Metric | Meaning |
|---|---|
| Correctness | token F1 between the answer and the ground-truth answer |
| Semantic similarity | cosine similarity of their embeddings |
| Fact recall | share of required facts present |
| Faithfulness | share of answer sentences supported by the sources the answer cites (catches hallucination) |
| Context recall | share of relevant documents retrieved |
| LLM judge | optional 1–5 grade, only when an LLM is reachable |
| Decision / strategy / risk accuracy, blocker recall, service F1, specificity | for PR release decisions |

A case passes when all its metrics meet their thresholds. The page shows the pass rate, metric trends across runs and
only the failing cases with expected vs actual. Add cases with `POST /api/v1/quality/cases` when you find a wrong
answer, so it stays fixed.

### OmniCommerce synthetic knowledge base and golden dataset

`backend/scripts/omnicommerce/` builds everything from the OmniCommerce repository itself (services, `service.json`
dependencies, `contracts/events/catalog.json`, database folders), so the documents, the questions and the PR labels
agree with each other and with the code:

| Script | Output |
|---|---|
| `omni_world.py` | shared world model: 20 services, 5 events, 40 incidents, 100 historical PRs, 12 migrations, 7 ADRs |
| `gen_kb.py` | `data/omnicommerce/knowledge/` — 312 documents in the 8 categories (architecture, source code, API incl. OpenAPI, incidents incl. PDF postmortems, PRs/MRs, testing, deployment & operations, database & events) |
| `ingest_knowledge.py` | uploads them to an application's knowledge base with category metadata |
| `gen_qa.py` | `golden/qa.jsonl` — 670 questions across all categories plus unanswerable ones (abstention), split dev/holdout |
| `gen_pr_scenarios.py` | 54 PR branches (`pr/201`–`254`) of 12 change types + `golden/pr.jsonl` labels (split `dev`) |
| `gen_holdout_prs.py` | 14 more PRs (`pr/301`–`314`) on other services and in other code styles (split `holdout`) |

**Any future PR is covered** by the *PR impact (oracle)* suite: `app/services/impact_oracle.py` labels any PR from the
repository's own ground truth (which services changed, which consumers are impacted, breaking or not, blocked or not,
risk band) and the suite scores every PR analysed for the application — including ones nobody labelled.
The oracle is deliberately separate from the analysis code so it can act as an independent judge.

### Safeguards against blind spots

ChangeRadar's contract rules understand API routes and fields, event schemas and migrations. Breakage outside those
(a renamed key in a shared settings file, an environment variable, a shared-library function, a table another service
queries) has no declared contract. Three safeguards cover it:

1. **Cross-service usage scan** (`app/services/usage_scan.py`): distinctive names a PR removes or renames are searched
   in every other service's files on the PR branch. A service that still uses one makes the PR **blocked**, with file
   and line. Usages updated in the same PR are not flagged; a file's own setting or constant is not counted as a use.
2. **Shared-file dependencies**: Digital Twin discovery models top-level `shared/`, `common/`, `common-lib/` and
   `shared-config/` directories as components. A service that references a shared file path, unique filename or
   distinctive configuration key gets an evidence-backed dependency edge, so changes to that file can retrieve its
   consumers for impact analysis. These are static references, not proof of runtime use.
3. **Not verified instead of safe**: shared files with no discovered consumer, and removals the usage scan could not
   trace, are listed under *Not verified by ChangeRadar* with a human-check step; shared ones are never rated Low.
4. **Missed impact** (Quality page, `GET /quality/missed-impact`): approved release records are compared with what the
   analysis flagged before release. Any confirmed-affected service it missed is listed — this check does not depend on
   ChangeRadar's own rules.

In the *PR impact (oracle)* suite a person's answer beats the oracle: hand-labelled golden cases replace the oracle
label, and approved release records replace its impacted services. Example: PRs #315–#317
(`gen_blindspot_prs.py`) rename a key in `shared/config/customer-contact.properties`, which notification-service reads.
The oracle alone calls #315 "Low, not blocked"; the hand label and ChangeRadar both say blocked.

Limits: the scan finds names written literally in code or config. A name built at runtime (string concatenation,
reflection), a reader outside the repository (a cron job, another repo, a deployment config), or behaviour that changes
only through a value cannot be found by searching. Those are what *Not verified* and release records are for.

### AI review (breakage no rule describes)

New kinds of breakage are handled by an AI review, not by writing new rules. After the rules run, the model is shown
the PR diff, the code of other services that could be affected and the application's past incidents, and is asked what
else could break (changed values, units, types, error behaviour, validation, security). Code is chosen by searching
the other services for the PR's rare words (values like `PAYMENT_CONFIRMED`, names like `amountMinor`), so readers no
one declared are found too.
Candidate consumer files are reviewed in batches of 24 rather than one oversized prompt. A failed batch does not stop
later batches; the analysis records how many candidate files were reviewed and how many batches failed. The separate
dependent-source context included in the main analysis remains bounded to control prompt size, so check the reported
AI review coverage when a change has many dependents.

The model is never trusted on its word. Each finding must quote the changed line and the line in the affected service
that proves the impact, and ChangeRadar checks both quotes against the real files (`app/services/ai_review.py`):

| Result | When | Effect |
|---|---|---|
| verified | both quotes exist and the proof file belongs to the named service | finding labelled **found by AI**; can block |
| unconfirmed | plausible, but no proof quoted | "AI raised N concern(s) it could not prove — please check"; never blocks |
| rejected | invented quote, file or service | dropped; count shown on the PR |

The model can only add findings, never remove a rule finding; repository content is passed as data. If no model is
configured the PR page says so and only the rules run. Turn it off with `AI_REVIEW_ENABLED=false`.

**Running it with a model** (on your machine — keys never go in chat): in `backend/.env` set `LLM_PROVIDER=openrouter`,
`LLM_API_KEY=<new key>`, `LLM_MODEL=<model>`; optionally a stronger model only for code review with
`CODING_LLM_MODEL`. Re-analyse the PRs and run the PR suite: the `needs_ai:*` categories (PRs #318–#321, created by
`gen_ai_breakage_prs.py`) measure how many hidden breakages the model catches, and #322 measures false alarms.

### Model-written content (2026-12-07)

With a model configured, ChangeRadar's write-ups are written by the model in the same format as before; the rules still
decide, and exact values come from the data:

| Where | What the model writes | How it is checked |
|---|---|---|
| PR Documents (deployment plan, release notes, rollback runbook, test plan, risk report) and incident postmortems | the whole document, same headings in the same order | every heading present; decision/risk lines and table rows with values copied exactly; every service, file and number appears in the data. One retry with the problems listed; the plain template only if both attempts fail, with the reason shown |
| Agent review | each specialist's view from its own angle (code, dependency, history, risk, testing, release) and the release manager's conclusion | a specialist that only restates the PR is asked once more for its own conclusion; the conclusion is checked like the documents |
| Release plan, release records, incidents | summary, record summary, incident explanation | services, files and numbers must appear in the data |

Each write-up says which model wrote it, or why the template was used ("no model configured", "model unavailable",
"failed the checks twice: …").

### Release records (post-deployment learning with human approval)

Post-deployment metrics are not collected automatically yet. Instead, *Record outcome* on a PR (or the automatic draft
after a deployment verdict) writes a **release record** from current change intelligence: PR facts, blockers, risk,
deployment verdict and metric comparisons, and linked incidents. It stays `pending_approval` and editable (outcome,
confirmed impact, root cause, lessons). Only when a reviewer **approves** it is it added to the knowledge base as a
historical incident and as a real golden PR case (dataset `app:<application id>`). Rejecting needs a comment.

## Roles

| Role | Can |
|---|---|
| Viewer | read everything in their organization |
| Engineer | + analyse PRs, plan and record deployments, handle incidents, approve remediations, upload knowledge |
| Admin | + users, API tokens, integrations, MCP servers and bindings, backups, readiness, audit log |

## How a PR is analysed (AI investigation)

1. **Facts first.** ChangeRadar's checks read the diff and the dependency graph and list facts: contract changes, consumers, schema changes, risky patterns.
2. **Triage.** Small, low-risk diffs get a light investigation (1 step). Anything else gets a deep one (up to 6 steps).
3. **The model investigates.** It can read files, search the code, list dependents and look at history, then returns a structured, point-wise verdict: decision, risk, what changed, blast radius (with file:line proof), findings, rollout watch points.
4. **Proof checks.** Every claim must quote a line that really exists in a file the model was shown. Unproven claims are shown under "Not proven — please check" and do not drive the decision.
5. **Hard safety limits.** If the checks verify an unmitigated breaking change, the release is blocked even if the model disagrees. Disagreements are shown and flagged "needs a human check".
6. **One run, cached.** One investigation per PR version. Re-opening the page or re-analysing the same diff reuses it (0 model calls). There are no repeated runs for confidence; confidence comes from proof and agreement with the facts.
7. **No model?** The rule-based plan is used and labelled "decided by ChangeRadar's checks".

All summaries and points on the PR page, documents and agent review are written by the model; the checks only supply facts and limits.

## AI in Observability, Deployments and Incidents

These three sections use the same approach as PR analysis: ChangeRadar's checks collect the facts, the model reads them once and decides, and every claim must quote the facts it rests on.

| Section | What the model does | What the checks still do |
|---|---|---|
| **Observability → AI health briefing** | Reads per-service rate/errors/latency, SLO status, the worst routes, the call paths between services from the traces, recent errors, deployments and incidents. Writes the overall state, short points, suspect services, where errors start vs where they only propagate (from the traces), and next steps. | If a service breaches its SLO the state is never "healthy". Without a model the page shows the checks' state. |
| **Deployments → AI release verdict** | Reads before/after metrics of the deployed services *and* their callers, consumers and the PR's blast radius, error messages that appeared only after the release, failing call paths, and what the PR analysis predicted. Decides healthy / watch / degraded, whether the release caused it, whether it matched the PR prediction, and whether to roll back. | A sharp rise in server errors on a watched service keeps the verdict degraded even if the model disagrees. A "degraded" claim without proven evidence is not used. No traffic → insufficient data, without a model call. CI uses this verdict to roll back. |
| **Incidents → AI investigation** | Reads symptoms, failing routes and calls, error logs, the deployments before the first error (with each PR's facts and predicted impact), the rule hypotheses and similar incidents. Decides the root cause, the culprit (deployment, service, PR), category and actions. It can pick a different deployment than the time-window rule when the evidence points there. | Rule hypotheses stay as facts and as the fallback. If the AI's evidence doesn't hold up, the rules keep the root cause. Rollbacks and patches still need approval. |

**Token use.** One call per decision, cached: a deployment verdict is reused while its evidence is unchanged, an incident investigation runs when the incident opens (or on "Run investigation"), and the briefing is rewritten only when the health picture changes, at most every `OBSERVABILITY_BRIEFING_MIN_SECONDS` (default 120). Measured with OmniCommerce: about 2,000 tokens per release verdict, 1,200 per incident investigation, 1,500–2,000 per briefing. `OPS_AI_ENABLED=false` turns all three off.

## More AI features (incidents, telemetry, rollouts)

| Feature | Where | What the model does | What stays with ChangeRadar's checks / people |
|---|---|---|---|
| **Group related incidents** | Incidents (automatic) | When several services start failing together, decides which share one cause (connected by traces, same release) and opens one incident (or attaches to an open one), so there is one investigation instead of one per service. | Grouping claims must quote the failing calls or deployments; without a model, services connected by failing calls or the same release are grouped. |
| **AI-written fix** | Incidents → *Ask AI for a fix* | Reads the culprit PR's diff, the files it changed (as deployed) and the incident evidence; writes the smallest safe fix (complete files) and a regression test. | Only files it was shown, at most 300 changed lines. It is a proposal: a person approves; executing creates a local branch and runs a pytest test, or hands over the patch for hosted repositories. Never pushed. |
| **Lessons for future PRs** | Incidents → *Lessons*, proposed automatically on resolve | Turns the incident into checks for future PRs, with the services, paths, events and kinds of change they apply to. | A person approves each lesson. Approved lessons that match a PR are given to the PR investigation, which reports a finding when the PR repeats the mistake. |
| **Ask about live telemetry** | Ask ChangeRadar | Queries health, routes, errors, call paths, deployments, before/after comparisons and incidents itself (up to 4 queries), then answers point by point. | Every point must cite a query result; points that cite nothing are dropped. |
| **Explain a trace** | Observability → Traces | Explains one trace hop by hop: the bottleneck and where an error started versus where it only propagated. | Span refs must exist; the checks' own bottleneck / deepest failing span is shown when the model has none. |
| **Error signatures** | Observability → Error signatures | Labels error patterns (grouped by the checks) with meaning and likely cause, and links patterns new since a release to it. | Patterns, counts and "new since release" are computed by the checks; the model is asked again only when the set of patterns changes. |
| **Rollout stage gates** | Deployments → Rollout stage gates; CI snippet "stage gates" | After each rollout stage, decides continue / pause / roll back from the telemetry since the release. | Too little traffic → pause without a model call; a sharp error rise → roll back even if the model says continue; a rollback without evidence → pause. History is kept with the release. |
| **When to release** | Deployments and the PR's release plan | Advises release now / wait / not today, with the best window, from traffic by hour, health, incidents, today's releases and the PR's risk. | An open SEV1/SEV2 incident means "wait". |

Measured with OmniCommerce and the PR 306 release (stand-in model, so quality of a real model is not measured here): grouping ~600 tokens per detection run that opens incidents, fix ~1,250, lessons ~700, telemetry question ~1,100 per step, trace ~1,150, signatures ~950, stage gate ~1,600, timing ~550.
