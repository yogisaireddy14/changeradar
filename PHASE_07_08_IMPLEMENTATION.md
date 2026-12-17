# ChangeRadar — Phase 07 & 08 Implementation

**Scope:** Dependency and Risk Intelligence (Phase 07) and RAG and Engineering Knowledge (Phase 08). This package is a local-development implementation and does not claim enterprise production readiness.

## Phase 07 — Dependency and Risk Intelligence

Repository discovery supports both nested service folders (for example, `services/order-service/`) and root-level Maven multi-module layouts (for example, `order-service/pom.xml` declared in the root `pom.xml`). Explicit Markdown architecture maps using `Service A -> Service B, Service C` are extracted as `documented_architecture` edges. These are distinguished from `static_reference` edges found in source/configuration text and must not be interpreted as proof of live runtime calls.

Implemented:
- Reverse multi-hop dependency traversal using NetworkX over graph nodes and edges persisted in SQLite. The discovered edge `source DEPENDS_ON target` means a change to the target may affect the source; blast-radius traversal follows that direction.
- Multi-hop dependent discovery with path confidence, relationship type, discovery method and source evidence.
- Explainable weighted risk score using the Phase 01 provisional dimensions and weights:
  - Change complexity 10%
  - Dependency impact 20%
  - API compatibility 15%
  - Database impact 15%
  - Historical risk 15%
  - Test coverage risk 10%
  - Service criticality 10%
  - Deployment complexity 5%
- Confidence is separate from the risk score.
- Unknown graph/history data uses a neutral 50 score and is marked unavailable; it is not silently treated as zero risk.
- Historical proxy uses previous ChangeRadar change records for the same application; verified incident outcomes are not yet integrated.
- Test risk is a changed-test-path heuristic; measured coverage integration is not yet connected.
- Persisted risk assessments and assessment history.
- Risk Intelligence UI with dimension rationale, blast-radius components and limitations.

API:
- `POST /api/v1/risk-intelligence/assessments` — body `{"change_analysis_id":"..."}`
- `GET /api/v1/risk-intelligence/assessments?application_id=...&limit=50`
- `GET /api/v1/risk-intelligence/assessments/{assessment_id}`

## Phase 08 — RAG and Engineering Knowledge

Implemented:
- Replaced FakeEmbeddings with real configurable LangChain embeddings.
- Default: local Hugging Face Sentence Transformers using `sentence-transformers/all-MiniLM-L6-v2` (384-dimensional embeddings).
- Ollama embeddings remain available as an explicitly configured alternative.
- Versioned Chroma collection (`changeradar_knowledge_hf_minilm_v1`) keeps vectors from different embedding models separate; documents must be re-indexed into this collection after switching providers/models.
- PostgreSQL source-of-truth for document text, metadata, versions and chunks.
- RecursiveCharacterTextSplitter chunking.
- Document, code, runbook, architecture, incident and change-analysis indexing.
- Change-analysis report indexing endpoint.
- LangChain Chroma semantic retrieval + LangChain BM25 lexical retrieval + Reciprocal Rank Fusion.
- Optional local Sentence Transformers cross-encoder reranking.
- Application-scoped retrieval: global documents plus documents for the selected application. This is resource scoping, not a substitute for authenticated tenant/RBAC authorization.
- Source attribution for every retrieved chunk.
- Retrieval evaluation metrics: hit-rate@k, precision@k, recall@k and MRR@k; evaluation runs are persisted and queryable.

API:
- `POST /api/v1/knowledge/documents`
- `GET /api/v1/knowledge/documents?application_id=...`
- `DELETE /api/v1/knowledge/documents/{document_id}`
- `POST /api/v1/knowledge/index/change-analysis/{analysis_id}`
- `POST /api/v1/knowledge/search`
- `POST /api/v1/knowledge/evaluate`
- `GET /api/v1/knowledge/evaluations`

## Local setup (Windows, no Docker and no Java)

The dependency graph uses **NetworkX + SQLite**. NetworkX performs in-process directed-graph algorithms; Python standard-library `sqlite3` persists graph nodes and edges. This avoids a separate graph server, Java runtime, Docker daemon, native graph database engine, and external DLL dependencies. The graph database file is `backend/data/changeradar_graph.sqlite3` by default.

Install the backend requirements with your existing Python installation:

```powershell
cd ChangeRadar\backend
python -m pip install --user -r requirements.txt
```

Verify the graph library and run the persistence/traversal smoke test:

```powershell
python -c "import networkx as nx; print('NetworkX', nx.__version__)"
python scripts\smoke_test_dependency_graph.py
```

Configure the graph file in `backend/.env` only if you want to override the default:

```env
GRAPH_DATABASE_PATH=./data/changeradar_graph.sqlite3
```

The directory is created automatically. The backend initializes the SQLite schema at startup. NetworkX loads the selected application's persisted nodes and edges when Digital Twin or blast-radius operations run. Repository discovery writes graph snapshots to SQLite; graph traversal is performed in memory by NetworkX.

Install backend requirements. Hugging Face downloads the configured model on first use and caches it locally:

```powershell
cd ChangeRadar\backend
python -m pip install --user -r requirements.txt
```

Keep your existing `.env` and add/update:

```env
EMBEDDING_PROVIDER=huggingface
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
EMBEDDING_DEVICE=cpu
CHROMA_COLLECTION_NAME=changeradar_knowledge_hf_minilm_v1
RAG_CHUNK_SIZE=1000
RAG_CHUNK_OVERLAP=150
RAG_RERANKER_ENABLED=false
RAG_RERANKER_MODEL=BAAI/bge-reranker-base
```

Start the backend:

```powershell
python -m uvicorn app.main:app --reload --port 8000
```

Frontend:

```powershell
cd ChangeRadar\frontend
npm.cmd run dev
```

Pages:
- `http://localhost:3000/risk-intelligence`
- `http://localhost:3000/knowledge`
- API docs: `http://localhost:8000/docs`

Optional cross-encoder reranker:
```powershell
python -m pip install sentence-transformers
```
Then set `RAG_RERANKER_ENABLED=true`. This downloads the configured model on first use and is not required for hybrid RRF search.

## Important migration / data note

The new Chroma collection name is intentionally versioned because the previous implementation used FakeEmbeddings. Old vectors are not compatible with real embedding dimensions and are not automatically migrated. Re-ingest the documents you want searchable into the new collection. Existing PostgreSQL application, integration, change and Phase 05/06 data remain in place because this package adds tables rather than replacing them.

The dependency graph engine in this package is NetworkX + SQLite. It writes to `backend/data/changeradar_graph.sqlite3`; existing Neo4j or LadybugDB graph data is not automatically imported. Re-run repository discovery for each repository to rebuild the graph. No graph server is required.

## Known limitations

- NetworkX is the graph algorithm layer; SQLite is the persistent graph source of truth. There is no separate graph database server or native graph engine.
- Dependency edges can be extracted from explicit architecture documentation and static source/configuration references. Documented edges are labelled separately from code references; neither is runtime-verified.
- Risk weights and thresholds remain provisional and are not failure probabilities.
- Historical-risk proxy is based on prior ChangeRadar changes, not a verified incident database.
- Test coverage is inferred from changed test files, not actual coverage reports.
- Application scoping exists for retrieval, but this codebase does not yet implement authenticated organization-level RBAC/tenant isolation. Do not expose this deployment to untrusted users.
- Retrieval evaluation requires a separately curated query/relevance set. Do not index locked golden test records into the retrieval corpus.
- Optional reranking requires the separately installed Sentence Transformers dependency and a local model download.

## Phase 07/08 acceptance testing

Run:
```powershell
cd ChangeRadar\backend
python -m pytest -v
```

Manual:
1. Run a Phase 6 change analysis with an application selected.
2. Open `/risk-intelligence`, assess the saved analysis and inspect downstream components and dimension evidence.
3. Open `/knowledge`, ingest a runbook or incident record scoped to an application.
4. Search for a term in the ingested content and verify source/title/version/chunk attribution.
5. Index an existing Phase 6 analysis from the API and retrieve it using a query.
6. Re-ingest the same document ID with changed text; verify the version increments.
7. Delete a document and verify it no longer appears in search.
8. Submit a curated evaluation case with known relevant document IDs and inspect the retrieval metrics.

## Dependency graph data model (NetworkX + SQLite)

- `graph_components` SQLite table: `{application_id, component_id, name, component_type, technology, repository, path, confidence, discovery_method}`; composite primary key is `(application_id, component_id)`.
- `graph_dependencies` SQLite table stores `(application_id, repository, source_component_id, target_component_id, relationship_type, evidence, confidence, discovery_method)`; NetworkX loads these as directed edges.

Direction is intentional: if Service A depends on Service B, the edge is `A -[:DEPENDS_ON]-> B`. When B changes, blast-radius traversal walks incoming paths to find A and its upstream dependents.

