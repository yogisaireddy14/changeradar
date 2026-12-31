from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "ChangeRadar API"
    app_env: str = "development"
    database_url: str = "sqlite:///./data/changeradar.db"
    chroma_persist_directory: str = "./data/chroma"
    # Versioned collection prevents incompatible legacy FakeEmbeddings vectors
    # from being queried with the real embedding model.
    chroma_collection_name: str = "changeradar_knowledge_hf_minilm_v1"
    embedding_provider: str = "huggingface"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_base_url: str = ""
    embedding_device: str = "cpu"
    rag_chunk_size: int = 1000
    rag_chunk_overlap: int = 150
    rag_reranker_enabled: bool = False
    rag_reranker_model: str = "BAAI/bge-reranker-base"
    # cross_encoder (local sentence-transformers model) or lexical (offline, no model download)
    rag_reranker_provider: str = "cross_encoder"

    # NetworkX graph algorithms with SQLite persistence; no graph server/native engine.
    graph_database_path: str = "./data/changeradar_graph.sqlite3"

    # Backward-compatible default model configuration.
    # Ask safety classifier: enabled by default, fail closed on uncertain or unavailable decisions.
    ai_guardrail_model_enabled: bool = True
    ai_guardrail_model_role: str = "general"
    llm_provider: str = "ollama"
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "llama-3.2-3b-it:latest"
    llm_temperature: float = 0.0
    llm_api_key: str = ""
    # Use the operating system CA store for corporate TLS gateways when enabled.
    llm_use_system_trust: bool = False
    llm_verify_tls: bool = True
    llm_timeout: float = 60.0
    llm_max_retries: int = 2
    ollama_num_gpu: int = 0
    ollama_keep_alive: int = 0

    # Role-based model configuration. Empty role values inherit the defaults above.
    coding_llm_provider: str = ""
    coding_llm_model: str = ""
    coding_llm_base_url: str = ""
    coding_llm_api_key: str = ""
    coding_llm_temperature: float = 0.0
    coding_llm_num_ctx: int = 4096
    # Code analysis is on the synchronous PR request path. Keep it bounded;
    # callers can raise these values explicitly when their provider needs it.
    coding_llm_timeout: float = 120.0
    coding_llm_max_retries: int = 2

    reasoning_llm_provider: str = ""
    reasoning_llm_model: str = ""
    reasoning_llm_base_url: str = ""
    reasoning_llm_api_key: str = ""
    reasoning_llm_temperature: float = 0.0
    reasoning_llm_num_ctx: int = 4096

    general_llm_provider: str = ""
    general_llm_model: str = ""
    general_llm_base_url: str = ""
    general_llm_api_key: str = ""
    general_llm_temperature: float = 0.0
    general_llm_num_ctx: int = 2048

    vision_llm_provider: str = ""
    vision_llm_model: str = ""
    vision_llm_base_url: str = ""
    vision_llm_api_key: str = ""
    vision_llm_temperature: float = 0.0
    vision_llm_num_ctx: int = 2048

    # Hugging Face token is used only when the selected provider is huggingface.
    huggingface_api_token: str = ""
    # Source-control integrations. Secrets are environment-only and never persisted.
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    github_webhook_secret: str = ""
    gitlab_token: str = ""
    gitlab_base_url: str = "https://gitlab.com"
    gitlab_webhook_secret: str = ""
    bitbucket_token: str = ""
    bitbucket_api_url: str = "https://api.bitbucket.org/2.0"
    azure_repos_token: str = ""
    azure_repos_api_url: str = "https://dev.azure.com"

    # Prefer a corporate CA bundle. Disabling TLS verification is for temporary local troubleshooting only.
    source_control_verify_tls: bool = False
    source_control_ca_bundle: str = ""

    # PR-specific analysis. When the configured LLM is unreachable or fails, produce a clearly
    # labelled deterministic analysis derived only from this PR's facts instead of failing.
    dashboard_cache_seconds: int = 10
    discovery_max_files: int = 400
    ai_investigator_enabled: bool = True  # one tool-using LLM investigation per PR version decides; rules check it
    ai_review_enabled: bool = True  # files fetched per repository scan (manifests, catalogs and build files first)
    db_pool_size: int = 20  # >= expected concurrent requests; uvicorn's thread pool runs up to 40 sync endpoints
    db_max_overflow: int = 20
    ai_deterministic_fallback: bool = True
    pr_fact_max_files: int = 32
    pr_fact_max_file_chars: int = 60000
    pr_route_index_max_files: int = 120
    pr_cross_check_max_prs: int = 15
    # Durable LangGraph checkpoints for release-intelligence runs (resume/recovery/approval).
    langgraph_checkpoint_path: str = "./data/langgraph_checkpoints.sqlite"

    # Local git provider (read-only). Comma-separated directories that may contain repositories.
    local_git_roots: str = ""

    # Phase 09: remote MCP servers are registered through the API. HTTP transport only.
    mcp_enabled: bool = True
    mcp_request_timeout_seconds: int = 30
    mcp_allow_insecure_http: bool = False

    # Phase 10: telemetry ingestion limits and anomaly thresholds.
    telemetry_max_batch_size: int = 500
    telemetry_anomaly_zscore: float = 3.5
    telemetry_baseline_min_samples: int = 8
    cosmos_telemetry_enabled: bool = False
    cosmos_endpoint: str = ""
    cosmos_database: str = "changeradar-telemetry"
    cosmos_container: str = "telemetry"
    cosmos_application_id: str = ""
    cosmos_poll_seconds: int = 10
    cosmos_busy_poll_seconds: float = 1.0
    cosmos_managed_identity_client_id: str = ""

    # Langfuse AI observability (optional; callbacks are disabled without keys).
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # CI/CD webhook shared secret for generic deployment events.
    cicd_webhook_secret: str = ""

    frontend_origin: str = "http://localhost:3000"

    # Phase 12: authentication, RBAC, tenant isolation and hardening
    auth_enabled: bool = True
    auth_secret_key: str = ""  # empty: generated once and stored in AUTH_SECRET_FILE
    auth_secret_file: str = "./data/.auth_secret"
    auth_session_hours: int = 12
    auth_cookie_secure: bool = False  # set true behind HTTPS
    auth_max_failed_logins: int = 5
    auth_lockout_minutes: int = 15
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    max_request_bytes: int = 25 * 1024 * 1024
    backup_directory: str = "./backups"

    # Phase 10: observability and deployment intelligence
    post_deploy_window_minutes: int = 30
    ops_ai_enabled: bool = True              # model judges deployments, investigates incidents, briefs observability
    observability_briefing_min_seconds: int = 120
    incident_auto_detect_minutes: int = 5   # 0 = only when someone presses Detect
    incident_detect_window_minutes: int = 15
    observability_http_timeout_seconds: float = 10.0
    # Grafana Cloud read credentials stay in the backend environment.
    prometheus_url: str = ""
    prometheus_user: str = ""
    loki_url: str = ""
    loki_user: str = ""
    tempo_url: str = ""
    tempo_user: str = ""
    grafana_cloud_read_token: str = ""
    grafana_sync_seconds: int = 60  # 0 disables background pulls

    # Phase 11: self-healing (corrective branches are created only in local clones under LOCAL_GIT_ROOTS)
    self_healing_branch_prefix: str = "changeradar/fix"
    self_healing_test_timeout_seconds: int = 180

    model_config = SettingsConfigDict(env_file=(
        str(Path(__file__).resolve().parents[2] / ".env"),
        str(Path(__file__).resolve().parents[2] / ".env.grafana"),
        str(Path(__file__).resolve().parents[2] / ".env.grafana.local"),
    ), extra="ignore")


settings = Settings()


