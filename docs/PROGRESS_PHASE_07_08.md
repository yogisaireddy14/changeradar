# ChangeRadar Progress — Phases 07 & 08

**Current phase scope:** Phase 07 — Dependency and Risk Intelligence; Phase 08 — RAG and Engineering Knowledge.
**Status:** AWAITING_USER_TESTING (after implementation and automated validation).
**User authorization:** User explicitly requested Phases 07 and 08 together.

## Phase 07
- [x] NetworkX performs graph traversal over dependency nodes/edges persisted in SQLite; discovery writes graph snapshots and Digital Twin/risk analysis read them through the shared graph adapter.
- [x] Provisional weighted risk dimensions and explainable evidence.
- [x] Confidence separated from risk score.
- [x] Missing evidence marked unavailable and assigned neutral score.
- [x] Historical ChangeRecord proxy and test-path heuristic documented.
- [x] Persisted risk assessments and REST APIs.
- [x] Risk Intelligence frontend.

## Phase 08
- [x] Real configurable LangChain embeddings; FakeEmbeddings removed.
- [x] ChromaDB versioned collection.
- [x] PostgreSQL source-of-truth for knowledge documents and chunks.
- [x] Chunking and version-aware re-ingestion.
- [x] Code, document, runbook, architecture, incident and Phase 6 change analysis ingestion.
- [x] Chroma semantic + BM25 lexical hybrid retrieval and RRF.
- [x] Optional local cross-encoder reranking.
- [x] Application resource scope and source attribution.
- [x] Retrieval evaluation endpoint and metrics.
- [x] Engineering Knowledge frontend.

## Validation
- 21 backend tests passed in the packaging environment.
- NetworkX + SQLite smoke test passed: schema initialization, persisted nodes/edges, graph reads, idempotent sync and three-hop blast-radius traversal.
- Python compilation passed. Full FastAPI startup and live Ollama/Chroma behavior still require validation in the user's environment because the packaging environment does not include `langchain_chroma`.
- Existing `.env`, SQLite data, GitHub/GitLab credentials and source-control settings must be preserved.

## Known limitations
- NetworkX + SQLite run in-process; no Docker, Java, separate service, native graph DLL, or external graph server is required.
- Risk weights remain provisional; risk score is not failure probability.
- Historical risk and test coverage are proxy signals, not verified incident/coverage integrations.
- No authenticated organization-level tenant authorization is present in this current codebase; application filtering is not a substitute for RBAC.
- Existing fake-embedding Chroma collection is intentionally not reused; re-index documents into `changeradar_knowledge_v2`.
- Phase 09 has not been started.


## Environment adaptation (2026-12-03)

- Replaced Neo4j and the attempted LadybugDB engine with NetworkX graph algorithms plus SQLite persistence.
- No Java runtime, Docker, database server process, Bolt endpoint, or admin-installed Windows service is required.
- Graph file: `backend/data/changeradar_graph.sqlite3` by default.
- Existing Neo4j/LadybugDB data is not auto-migrated; rediscover repositories to repopulate the graph.
- SQLite stores the local graph nodes and edges; the application relational database stores application/change/knowledge records; ChromaDB remains vector storage.
