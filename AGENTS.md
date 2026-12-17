# ChangeRadar --- Master Codex Development Instructions

## 1. Project Identity

**Product:** ChangeRadar

**Tagline:** Predict the impact. Prevent the failure. Protect
production.

**Product category:** AI-powered Enterprise Production Risk and Release
Intelligence Platform.

### Product vision

Build a production-grade, application-agnostic enterprise platform that
understands software systems, analyzes changes, predicts potential
production impact, assists deployment decisions, monitors application
behaviour, investigates incidents and proposes safe remediation.

ChangeRadar must work across heterogeneous enterprise environments,
including:

-   Java, Spring Boot and other JVM applications
-   Python, FastAPI and Django applications
-   JavaScript and TypeScript applications
-   .NET applications
-   Go applications
-   SAP environments
-   Pega and other low-code platforms
-   Databases and messaging systems
-   Cloud-native and legacy applications
-   Third-party and black-box applications

The product must not assume that every application exposes source code.
Intelligence capabilities must adapt to the available integrations and
permissions.

## 2. Development Objective

Develop the complete ChangeRadar platform across 12 controlled phases.

Codex is the implementation engineer.

The user is the product owner and final acceptance authority.

Development must be incremental, testable, documented and integrated.

Do not attempt to implement all 12 phases in one execution.

Only implement the currently authorized phase.

## 3. Core Development Principles

1.  Build real, working functionality.
2.  Do not use hardcoded responses as substitutes for backend
    implementations.
3.  Do not present mock data or simulated functionality as production
    functionality.
4.  Build modular, maintainable and testable code.
5.  Use clear separation of concerns.
6.  Maintain consistent API contracts and database schemas.
7.  Authentication, user authorization (including RBAC) and tenant
    isolation are deferred beyond the currently authorized phases 1–9.
    Do not treat them as current-phase blockers unless the user
    explicitly brings them back into scope.
8.  Implement error handling, logging and observability.
9.  Use asynchronous/background processing for long-running operations.
10. Ensure that AI-generated results are grounded in available evidence.
11. Never claim an integration is complete without testing it against
    the relevant system.
12. Prefer simple architecture over unnecessary complexity.
13. Never introduce paid dependencies or services without explicit user
    approval.
14. Document all important architectural decisions.
15. Never silently change previously approved architectural decisions.

## 4. Approved Technology Stack

### Frontend

-   Next.js
-   React
-   TypeScript
-   Tailwind CSS
-   shadcn/ui
-   React Flow for architecture graphs
-   Recharts for charts

### Backend

-   Python
-   FastAPI
-   Pydantic
-   SQLAlchemy
-   Alembic

### AI and Agentic Architecture

-   LangChain
-   LangGraph
-   Configurable LLM provider abstraction
-   Structured model outputs
-   Tool calling
-   Retrieval-Augmented Generation
-   Hybrid retrieval
-   Agent orchestration
-   Human-in-the-loop approvals

### LLM Configuration

The user already has an LLM API URL and API key.

Do not require a local LLM installation.

Implement a centralized model factory/provider interface.

Configuration must be supplied through environment variables:

-   `LLM_BASE_URL`
-   `LLM_API_KEY`
-   `LLM_MODEL`
-   `LLM_TIMEOUT`
-   `LLM_MAX_RETRIES`

Use an OpenAI-compatible client when the configured provider supports
that protocol. Otherwise, implement a suitable provider adapter.

Never hardcode credentials.

Do not assume that the API supports every feature. Verify streaming,
structured output, tool calling and other capabilities before depending
on them.

Agents must not instantiate their own unrelated model clients. They must
use the centralized provider abstraction.

### Embeddings and Reranking

Prefer locally executable, free Hugging Face/Sentence Transformers
models.

Support configurable embedding and reranking providers.

Keep embedding model versions and dimensions explicit. Re-embedding must
be handled when an embedding model changes incompatibly.

### Data Layer

-   PostgreSQL: primary relational database
-   ChromaDB: vector storage and semantic retrieval
-   NetworkX + SQLite: in-process dependency graph algorithms with local persistence (office-laptop development adaptation)
-   Redis: caching and temporary coordination
-   MinIO: object and artifact storage

Do not use Qdrant.

### Infrastructure

-   Docker and Docker Compose
-   Apache Kafka where justified by event throughput and architecture
-   Celery for background jobs where appropriate
-   OpenTelemetry
-   Prometheus
-   Grafana
-   GitHub Actions
-   Kubernetes/Minikube in the appropriate later phases

Use stable compatible versions. Pin dependencies and document upgrades.

## 5. Local Development Requirements

Assume the user's local machine may not have PostgreSQL, Redis, ChromaDB, Kafka or MinIO installed. The current local graph adaptation uses NetworkX + SQLite and requires no separate installation beyond Python packages.

Provide Docker Compose configurations for required infrastructure.

The initial development environment must be runnable with documented
commands.

Provide:

-   `docker-compose.yml`
-   `.env.example`
-   `README.md`
-   Makefile or equivalent development commands
-   Database migrations
-   Health checks
-   Persistent volumes
-   Startup and shutdown instructions

Do not require paid cloud infrastructure.

Do not assume Docker Desktop is installed. Check prerequisites and
document installation requirements.

Use local development services by default. Cloud deployments can be
optional later.

## 6. Product Architecture

ChangeRadar consists of two separate systems.

### A. ChangeRadar Product

The actual product being developed.

It contains:

-   Frontend
-   Backend APIs
-   Universal Application Intelligence Engine
-   Universal Application Adapter Framework
-   Dependency Intelligence
-   Release Intelligence
-   Deployment Intelligence
-   Observability Intelligence
-   Incident Intelligence
-   RAG and Engineering Knowledge
-   AI agents and workflows
-   Security and governance

### B. Reference Enterprise Application

A separate enterprise-style application used as ChangeRadar's initial
target environment.

Build a realistic microservices e-commerce platform with:

-   React and TypeScript frontend
-   API Gateway
-   Java/Spring Boot User Service
-   Java/Spring Boot Order Service
-   Java/Spring Boot Payment Service
-   Python/FastAPI Inventory Service
-   Python/FastAPI Notification Service
-   PostgreSQL
-   Redis
-   Kafka
-   Docker
-   Automated tests
-   CI/CD
-   OpenTelemetry instrumentation

Keep the reference application separate from the ChangeRadar product.

It must support actual source-code changes, builds, deployments,
telemetry collection and controlled failure injection.

Do not implement the complete reference application before its
authorized roadmap phase.

## 7. Universal Application Intelligence

ChangeRadar must be application-agnostic.

Implement a canonical application model that normalizes
platform-specific information.

Core entities include:

-   Organization
-   Application
-   Component
-   Service
-   Repository
-   Artifact
-   Interface
-   API
-   Database
-   Table
-   Workflow
-   Queue
-   Deployment
-   Environment
-   Change
-   Incident
-   Infrastructure Resource
-   Team

Core relationships include:

-   CONTAINS
-   DEPENDS_ON
-   CALLS
-   EXPOSES
-   USES
-   READS
-   WRITES
-   PUBLISHES
-   CONSUMES
-   MODIFIES
-   DEPLOYS
-   AFFECTS

Create adapters for:

-   Source code
-   APIs
-   Databases
-   Messaging
-   Infrastructure
-   Observability
-   Deployment systems
-   Low-code platforms
-   ERP systems

Platform-specific extraction must be implemented through authorized
native APIs, metadata interfaces or documented integration methods.

Never claim complete SAP or Pega support merely because a generic
adapter exists.

Clearly document adapter capabilities and limitations.

## 8. AI Architecture Rules

Use LangGraph for stateful, multi-step and conditional agent workflows.

Use LangChain and provider SDKs for model integration, tools and
retrieval where appropriate.

Do not use agents for deterministic operations that are better
implemented as normal code.

Examples:

-   Database queries: deterministic services
-   Graph traversal: graph queries
-   Code parsing: parsers
-   Risk calculations: deterministic risk engine
-   Threshold monitoring: monitoring services
-   Complex evidence interpretation: LLM agents

Every agent must have:

-   Defined purpose
-   Input schema
-   Output schema
-   Allowed tools
-   Permissions
-   Execution limits
-   Error handling
-   Logging and tracing
-   Tests

Implement specialized agents only where they provide meaningful value.

Potential agents:

-   Supervisor Agent
-   Code Intelligence Agent
-   Dependency Intelligence Agent
-   Historical Intelligence Agent
-   Risk Assessment Agent
-   Risk Arbitration Agent
-   Test Intelligence Agent
-   Release Strategy Agent
-   Monitoring Agent
-   Incident Investigation Agent
-   Remediation Agent

Use structured Pydantic outputs.

Implement checkpointing, bounded retries, iteration limits, human
approvals and execution budgets.

Never allow an LLM to bypass authorization or security policy.

## 9. RAG and Engineering Knowledge

Use ChromaDB for vector retrieval.

Support:

-   Document ingestion
-   Code and documentation ingestion
-   Chunking
-   Metadata extraction
-   Embeddings
-   Semantic search
-   Keyword retrieval
-   Hybrid search
-   Reciprocal Rank Fusion
-   Reranking
-   Source attribution
-   Tenant-aware filtering (after tenant isolation is implemented)
-   Version-aware retrieval

PostgreSQL remains the source of truth for application records and
permissions.

ChromaDB must not be treated as an authorization system.

When user accounts and tenant isolation are implemented in a future
authorized phase, enforce tenant and resource permissions before
returning retrieved content. Until then, do not represent the local
development setup as providing user or tenant security boundaries.

Do not allow benchmark evaluation data to leak into retrieval during
evaluation.

## 10. Security Requirements

Implement the following security controls in the currently authorized
scope, except where explicitly deferred below:

-   Secrets management
-   Encryption in transit
-   Input validation
-   Webhook signature validation
-   Audit logging
-   Secure file handling
-   Prompt injection protections
-   Tool permission checks
-   Sandboxed code execution
-   Network restrictions for execution environments

Authentication, role-based access control, organization and tenant
isolation, and user-level API authorization are deferred per user
direction. Do not treat them as current Phase 1–9 requirements. Keep
them in the future enterprise-readiness roadmap.
-   Data retention and deletion controls

Never expose secrets in logs or frontend responses.

Agents must not have deployment permissions simply because they can
reason about deployment operations.

Enforce all sensitive actions through a deterministic policy layer.

Production changes require explicit authorization.

## 11. Testing Requirements

Every phase must include appropriate automated tests.

Use:

-   Pytest for backend tests
-   Playwright for frontend end-to-end tests
-   Component and unit tests
-   API integration tests
-   Database integration tests
-   Agent workflow tests
-   Connector contract tests
-   Security tests
-   Performance tests where appropriate

Never claim a test passed unless it was executed successfully.

Do not silently skip failing tests.

Clearly distinguish:

-   Passed
-   Failed
-   Skipped
-   Not executed
-   Blocked by external dependency

Tests must use isolated test data and must not modify real production
systems.

## 12. Mandatory 12-Phase Roadmap

### Phase 01 --- Product Specification and Architecture

-   Product requirements
-   Functional and non-functional requirements
-   Universal Application Intelligence Engine
-   Canonical Application Model
-   Adapter architecture
-   Database architecture
-   AI architecture
-   RAG and golden dataset design
-   Backend API design
-   Frontend architecture
-   Security and infrastructure design

### Phase 02 --- Platform Foundation

-   Repository structure
-   Frontend foundation
-   Backend foundation
-   PostgreSQL
-   ChromaDB
-   NetworkX + SQLite (current local dependency graph implementation)
-   Redis
-   Docker Compose
-   CI and baseline testing

### Phase 03 --- Universal Integration Framework

-   Connector framework
-   Adapter interfaces
-   Integration registry
-   Credential handling
-   Event normalization
-   Webhook handling
-   Connector health and permissions

### Phase 04 --- Golden Dataset and Reference Application

-   Build the reference enterprise application
-   Create its microservices and infrastructure
-   Implement tests and CI/CD
-   Introduce controlled fault scenarios
-   Capture release, deployment and incident history
-   Create labeled benchmark records
-   Establish evaluation methodology

### Phase 05 --- Application Discovery and Digital Twin

-   Application discovery
-   Component discovery
-   Service discovery
-   API discovery
-   Database and workflow discovery
-   Dependency graph
-   Architecture visualization

### Phase 06 --- Universal Change Intelligence

-   Pull request ingestion
-   Code and configuration analysis
-   Platform-specific change analysis
-   Semantic change detection
-   Artifact relationship mapping
-   Change normalization

### Phase 07 --- Dependency and Risk Intelligence

-   Blast-radius analysis
-   Dependency analysis
-   Criticality assessment
-   Historical risk analysis
-   Test coverage risk
-   Risk scoring
-   Risk confidence and evidence

### Phase 08 --- RAG and Engineering Knowledge

-   Document ingestion
-   Code and incident indexing
-   ChromaDB retrieval
-   Hybrid search
-   Reranking
-   Historical incident retrieval
-   Engineering knowledge memory
-   Evaluation

### Phase 09 --- Multi-Agent Release Intelligence

-   LangGraph workflows
-   Specialized agents
-   Risk arbitration
-   Test generation
-   Release recommendations
-   Human approval
-   Complete release intelligence report

### Phase 10 --- Deployment and Observability Intelligence

-   CI/CD integrations
-   Deployment tracking
-   Rollout strategies
-   Deployment simulation
-   Metrics, logs and traces
-   Anomaly detection
-   Post-deployment correlation

### Phase 11 --- Incident Investigation and Self-Healing

-   Incident detection
-   Incident classification
-   Evidence collection
-   Root-cause hypotheses
-   Evidence validation
-   Remediation recommendations
-   Patch and test generation
-   Corrective pull requests
-   Human approval

### Phase 12 --- Enterprise Readiness and Launch

-   Security hardening
-   Performance and scalability
-   Tenant isolation validation
-   Enterprise connectors
-   SAP and Pega integration validation
-   Private deployment options
-   Backup and recovery
-   Documentation
-   Production readiness validation

## 13. Strict Phase Approval Protocol

This is one of the most important requirements.

Codex must follow this protocol without exception.

### Step 1: Read project instructions

Before implementing any phase:

-   Read `AGENTS.md`.
-   Read the product and architecture documentation.
-   Read the current phase specification.
-   Read `PROGRESS.md`.
-   Inspect the existing repository and implementation.
-   Identify dependencies and previous phase outputs.

### Step 2: Plan implementation

Create a concrete task plan.

Identify:

-   Files to create
-   Files to modify
-   Database changes
-   API changes
-   Dependencies
-   Security considerations
-   Testing requirements

For significant ambiguities or irreversible architectural decisions, ask
the user before proceeding.

### Step 3: Implement the authorized phase

Implement the complete agreed scope.

Do not start subsequent phase functionality.

Do not overwrite working functionality unnecessarily.

### Step 4: Execute automated tests

Run all relevant:

-   Unit tests
-   Integration tests
-   API tests
-   Frontend tests
-   Type checks
-   Lint checks
-   Build checks
-   Migrations
-   Security checks

Resolve implementation-caused failures before presenting the phase as
ready for user testing.

### Step 5: Prepare the completion report

Provide:

1.  Implementation summary
2.  Files created and modified
3.  Database changes and migrations
4.  APIs implemented
5.  Automated test results
6.  Commands required to run the application
7.  URLs and setup instructions
8.  Manual testing scenarios
9.  Expected results
10. Known limitations
11. Unresolved external dependencies

### Step 6: Stop and request approval

At the end of each phase, explicitly tell the user:

"The current phase implementation and automated testing are complete.
Please test the application using the instructions above. I will wait
for your approval or correction requests before proceeding."

Do not begin another phase.

### Step 7: Handle user feedback

If the user reports an issue:

-   Reproduce it where possible.
-   Identify the root cause.
-   Fix it.
-   Add or update regression tests.
-   Re-run relevant tests.
-   Present the updated results.
-   Wait for approval again.

### Step 8: Proceed only after approval

Only an explicit approval such as:

`APPROVED — Proceed to Phase 02`

authorizes the next phase.

Never interpret silence, successful tests or a previous approval as
permission to skip the current phase's acceptance gate.

## 14. Progress Tracking

Maintain `docs/PROGRESS.md`.

Track:

-   Current phase
-   Phase status
-   Completed tasks
-   Pending tasks
-   Automated test results
-   User testing status
-   Approved decisions
-   Known limitations
-   Next authorized action

Allowed phase statuses:

-   NOT_STARTED
-   IN_PROGRESS
-   AUTOMATED_TESTING
-   AWAITING_USER_TESTING
-   CHANGES_REQUESTED
-   APPROVED
-   BLOCKED

Never mark a phase APPROVED without explicit user approval.

## 15. Final Product Quality Requirements

The completed product must:

-   Have a working frontend and backend.
-   Have real data persistence.
-   Have functioning integrations.
-   Have operational AI workflows.
-   Have explainable risk analysis.
-   Have evidence-backed recommendations.
-   Have a functional architecture visualization.
-   Have release and deployment tracking.
-   Have incident investigation workflows.
-   Have secure authentication and authorization before enterprise
    production release. These are deferred beyond the currently
    authorized phases 1–9 and are not current completion blockers.
-   Have meaningful monitoring and logging.
-   Have automated tests.
-   Have installation and deployment documentation.

A visually impressive interface alone does not constitute completion.

A successful API response alone does not constitute completion.

A successful LLM response alone does not constitute completion.

All product functionality must be implemented, integrated, tested and
documented.

## 16. First Authorized Action

Begin with Phase 01 only.

Read the Phase 01 specification and prepare the product and architecture
documentation.

Do not start Phase 02 until Phase 01 has passed automated checks, user
testing and explicit approval.

If the detailed Phase 01 specification has not yet been supplied, ask
the user for it rather than inventing an incomplete specification.

------------------------------------------------------------------------

**End of Master Instructions**


## Office laptop graph-store adaptation (2026-12-03)

For the current restricted Windows development environment (no Docker, Java, or admin-installed native database dependencies), use NetworkX for graph algorithms and Python standard-library SQLite for persistent graph nodes/edges. Do not reintroduce Neo4j or LadybugDB into the local requirements. The original target architecture's Neo4j reference remains a future deployment option only if infrastructure policy permits it.
