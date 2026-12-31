# ChangeRadar API and entity matrix

Generated from the code by `backend/scripts/generate_api_entity_matrix.py`. Do not edit by hand;
`tests/test_phase1_documentation.py` fails when this file is out of date.

## HTTP API (159 operations)

| Phase | Method | Path | Tag |
|---|---|---|---|
| 2 | GET | `/` | - |
| 2 | GET | `/api/v1/ai-runs` | AI runs |
| 2 | GET | `/api/v1/ai-runs/{run_id}` | AI runs |
| 2 | GET | `/api/v1/ai/models` | AI model registry |
| 2 | GET | `/api/v1/applications` | applications |
| 2 | POST | `/api/v1/applications` | applications |
| 2 | GET | `/api/v1/changes` | changes |
| 2 | POST | `/api/v1/changes` | changes |
| 2 | GET | `/api/v1/dashboard/summary` | dashboard |
| 2 | GET | `/api/v1/health` | health |
| 2 | GET | `/api/v1/organizations` | organizations |
| 2 | POST | `/api/v1/organizations` | organizations |
| 2 | GET | `/api/v1/overview` | overview |
| 3 | GET | `/api/v1/integrations` | integrations |
| 3 | POST | `/api/v1/integrations` | integrations |
| 3 | GET | `/api/v1/integrations/providers` | integrations |
| 3 | GET | `/api/v1/integrations/{integration_id}/pull-requests` | integrations |
| 3 | GET | `/api/v1/integrations/{integration_id}/pull-requests/{number}` | integrations |
| 3 | GET | `/api/v1/integrations/{integration_id}/repositories` | integrations |
| 3 | POST | `/api/v1/integrations/{integration_id}/sync` | integrations |
| 3 | POST | `/api/v1/integrations/{integration_id}/test` | integrations |
| 3 | POST | `/api/v1/webhooks/github` | webhooks |
| 3 | POST | `/api/v1/webhooks/gitlab` | webhooks |
| 4 | POST | `/api/v1/benchmarks/evaluate` | golden-dataset-and-benchmarks |
| 4 | GET | `/api/v1/benchmarks/records` | golden-dataset-and-benchmarks |
| 4 | GET | `/api/v1/benchmarks/runs` | golden-dataset-and-benchmarks |
| 4 | POST | `/api/v1/benchmarks/seed` | golden-dataset-and-benchmarks |
| 4 | GET | `/api/v1/benchmarks/summary` | golden-dataset-and-benchmarks |
| 4 | GET | `/api/v1/quality/cases` | quality |
| 4 | POST | `/api/v1/quality/cases` | quality |
| 4 | GET | `/api/v1/quality/datasets` | quality |
| 4 | POST | `/api/v1/quality/evaluate` | quality |
| 4 | GET | `/api/v1/quality/missed-impact` | quality |
| 4 | GET | `/api/v1/quality/readiness` | quality |
| 4 | GET | `/api/v1/quality/runs` | quality |
| 4 | POST | `/api/v1/quality/seed` | quality |
| 5 | GET | `/api/v1/discovery/applications/{application_id}/components` | application discovery and digital twin |
| 5 | GET | `/api/v1/discovery/applications/{application_id}/dependency-graph` | application discovery and digital twin |
| 5 | GET | `/api/v1/discovery/applications/{application_id}/digital-twin` | application discovery and digital twin |
| 5 | GET | `/api/v1/discovery/applications/{application_id}/runs` | application discovery and digital twin |
| 5 | GET | `/api/v1/discovery/applications/{application_id}/runtime-topology` | application discovery and digital twin |
| 5 | POST | `/api/v1/discovery/applications/{application_id}/runtime-topology/refresh` | application discovery and digital twin |
| 5 | POST | `/api/v1/discovery/repositories` | application discovery and digital twin |
| 6 | GET | `/api/v1/change-intelligence` | universal change intelligence |
| 6 | POST | `/api/v1/change-intelligence/analyze` | universal change intelligence |
| 6 | GET | `/api/v1/change-intelligence/{analysis_id}` | universal change intelligence |
| 7 | GET | `/api/v1/risk-intelligence/assessments` | dependency-and-risk-intelligence |
| 7 | POST | `/api/v1/risk-intelligence/assessments` | dependency-and-risk-intelligence |
| 7 | GET | `/api/v1/risk-intelligence/assessments/{assessment_id}` | dependency-and-risk-intelligence |
| 8 | GET | `/api/v1/knowledge/documents` | engineering-knowledge |
| 8 | POST | `/api/v1/knowledge/documents` | engineering-knowledge |
| 8 | POST | `/api/v1/knowledge/documents/upload` | engineering-knowledge |
| 8 | DELETE | `/api/v1/knowledge/documents/{document_id}` | engineering-knowledge |
| 8 | GET | `/api/v1/knowledge/documents/{document_id}` | engineering-knowledge |
| 8 | POST | `/api/v1/knowledge/evaluate` | engineering-knowledge |
| 8 | POST | `/api/v1/knowledge/evaluate/compare` | engineering-knowledge |
| 8 | GET | `/api/v1/knowledge/evaluations` | engineering-knowledge |
| 8 | POST | `/api/v1/knowledge/index/change-analysis/{analysis_id}` | engineering-knowledge |
| 8 | GET | `/api/v1/knowledge/outcomes` | knowledge |
| 8 | POST | `/api/v1/knowledge/outcomes` | knowledge |
| 8 | GET | `/api/v1/knowledge/outcomes/{record_id}` | knowledge |
| 8 | PATCH | `/api/v1/knowledge/outcomes/{record_id}` | knowledge |
| 8 | POST | `/api/v1/knowledge/outcomes/{record_id}/decision` | knowledge |
| 8 | POST | `/api/v1/knowledge/search` | engineering-knowledge |
| 9 | POST | `/api/v1/mcp/bindings` | MCP integrations |
| 9 | DELETE | `/api/v1/mcp/bindings/{binding_id}` | MCP integrations |
| 9 | POST | `/api/v1/mcp/bindings/{binding_id}/test` | MCP integrations |
| 9 | GET | `/api/v1/mcp/capabilities` | MCP integrations |
| 9 | GET | `/api/v1/mcp/servers` | MCP integrations |
| 9 | POST | `/api/v1/mcp/servers` | MCP integrations |
| 9 | DELETE | `/api/v1/mcp/servers/{server_id}` | MCP integrations |
| 9 | POST | `/api/v1/mcp/servers/{server_id}/agent` | MCP integrations |
| 9 | PUT | `/api/v1/mcp/servers/{server_id}/allowlist` | MCP integrations |
| 9 | POST | `/api/v1/mcp/servers/{server_id}/discover` | MCP integrations |
| 9 | POST | `/api/v1/mcp/servers/{server_id}/tools/call` | MCP integrations |
| 9 | POST | `/api/v1/release-intelligence/analyze/{analysis_id}` | multi-agent release intelligence |
| 9 | GET | `/api/v1/release-intelligence/runs` | multi-agent release intelligence |
| 9 | GET | `/api/v1/release-intelligence/runs/{run_id}` | multi-agent release intelligence |
| 9 | POST | `/api/v1/release-intelligence/runs/{run_id}/decision` | multi-agent release intelligence |
| 9 | POST | `/api/v1/release-intelligence/runs/{run_id}/resume` | multi-agent release intelligence |
| 10 | POST | `/api/v1/assistant/ask` | assistant |
| 10 | GET | `/api/v1/assistant/deployment-plan/{analysis_id}` | assistant |
| 10 | GET | `/api/v1/assistant/documents` | assistant |
| 10 | POST | `/api/v1/assistant/documents` | assistant |
| 10 | POST | `/api/v1/assistant/documents/required/{analysis_id}` | assistant |
| 10 | GET | `/api/v1/assistant/documents/{doc_id}` | assistant |
| 10 | GET | `/api/v1/assistant/documents/{doc_id}/download` | assistant |
| 10 | GET | `/api/v1/assistant/status` | assistant |
| 10 | GET | `/api/v1/observability/applications/{application_id}/briefing` | observability |
| 10 | GET | `/api/v1/observability/applications/{application_id}/error-signatures` | observability |
| 10 | GET | `/api/v1/observability/applications/{application_id}/overview` | observability |
| 10 | GET | `/api/v1/observability/applications/{application_id}/sources` | observability |
| 10 | POST | `/api/v1/observability/applications/{application_id}/sources` | observability |
| 10 | GET | `/api/v1/observability/applications/{application_id}/traces` | observability |
| 10 | DELETE | `/api/v1/observability/sources/{source_id}` | observability |
| 10 | PATCH | `/api/v1/observability/sources/{source_id}` | observability |
| 10 | POST | `/api/v1/observability/sources/{source_id}/refresh` | observability |
| 10 | POST | `/api/v1/observability/traces/{trace_id}/explain` | observability |
| 10 | GET | `/api/v1/operations/cicd` | deployment and observability |
| 10 | GET | `/api/v1/operations/deployments` | deployment and observability |
| 10 | POST | `/api/v1/operations/deployments` | deployment and observability |
| 10 | GET | `/api/v1/operations/deployments/{deployment_id}` | deployment and observability |
| 10 | POST | `/api/v1/operations/deployments/{deployment_id}/evaluate` | deployment and observability |
| 10 | POST | `/api/v1/operations/deployments/{deployment_id}/gate` | deployment and observability |
| 10 | GET | `/api/v1/operations/dora` | deployment and observability |
| 10 | GET | `/api/v1/operations/incidents` | deployment and observability |
| 10 | POST | `/api/v1/operations/incidents/investigate` | deployment and observability |
| 10 | POST | `/api/v1/operations/incidents/{incident_id}/ai-investigate` | deployment and observability |
| 10 | GET | `/api/v1/operations/incidents/{incident_id}/remediations` | deployment and observability |
| 10 | POST | `/api/v1/operations/incidents/{incident_id}/remediations` | deployment and observability |
| 10 | POST | `/api/v1/operations/otlp/v1/logs` | deployment and observability |
| 10 | POST | `/api/v1/operations/otlp/v1/metrics` | deployment and observability |
| 10 | POST | `/api/v1/operations/otlp/v1/traces` | deployment and observability |
| 10 | GET | `/api/v1/operations/prometheus` | deployment and observability |
| 10 | POST | `/api/v1/operations/release-timing` | deployment and observability |
| 10 | POST | `/api/v1/operations/remediations/{proposal_id}/decision` | deployment and observability |
| 10 | POST | `/api/v1/operations/simulate/{analysis_id}` | deployment and observability |
| 10 | GET | `/api/v1/operations/telemetry` | deployment and observability |
| 10 | POST | `/api/v1/operations/telemetry/ingest` | deployment and observability |
| 10 | POST | `/api/v1/operations/webhooks/deployment` | deployment and observability |
| 11 | GET | `/api/v1/incidents` | incidents |
| 11 | POST | `/api/v1/incidents/detect` | incidents |
| 11 | POST | `/api/v1/incidents/remediations/{proposal_id}/decision` | incidents |
| 11 | POST | `/api/v1/incidents/remediations/{proposal_id}/execute` | incidents |
| 11 | GET | `/api/v1/incidents/stats` | incidents |
| 11 | GET | `/api/v1/incidents/{incident_id}` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/ai-fix` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/investigate` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/lessons` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/notes` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/postmortem` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/status` | incidents |
| 11 | POST | `/api/v1/incidents/{incident_id}/ticket` | incidents |
| 11 | GET | `/api/v1/lessons` | incidents |
| 11 | POST | `/api/v1/lessons/{lesson_id}/decision` | incidents |
| 11 | GET | `/api/v1/tasks` | tasks |
| 11 | POST | `/api/v1/tasks` | tasks |
| 11 | GET | `/api/v1/tasks/summary` | tasks |
| 11 | DELETE | `/api/v1/tasks/{task_id}` | tasks |
| 11 | PATCH | `/api/v1/tasks/{task_id}` | tasks |
| 12 | GET | `/api/v1/admin/backups` | administration |
| 12 | POST | `/api/v1/admin/backups` | administration |
| 12 | POST | `/api/v1/admin/backups/{file_name}/verify` | administration |
| 12 | GET | `/api/v1/admin/readiness` | administration |
| 12 | GET | `/api/v1/audit` | authentication and administration |
| 12 | POST | `/api/v1/auth/login` | authentication and administration |
| 12 | POST | `/api/v1/auth/logout` | authentication and administration |
| 12 | GET | `/api/v1/auth/me` | authentication and administration |
| 12 | POST | `/api/v1/auth/setup` | authentication and administration |
| 12 | GET | `/api/v1/auth/status` | authentication and administration |
| 12 | GET | `/api/v1/auth/tokens` | authentication and administration |
| 12 | POST | `/api/v1/auth/tokens` | authentication and administration |
| 12 | DELETE | `/api/v1/auth/tokens/{token_id}` | authentication and administration |
| 12 | GET | `/api/v1/auth/users` | authentication and administration |
| 12 | POST | `/api/v1/auth/users` | authentication and administration |
| 12 | PATCH | `/api/v1/auth/users/{user_id}` | authentication and administration |
| 12 | GET | `/api/v1/developer-tools/safety` | developer tools |
| 12 | POST | `/api/v1/enterprise/connectors/sync` | enterprise connectors |
| 12 | POST | `/api/v1/enterprise/connectors/test` | enterprise connectors |

## Relational entities (35 tables, managed by Alembic)

| Phase | Table | Columns |
|---|---|---|
| 2 | `applications` | id, name, slug, technology, environment, criticality, owner, description, created_at, organization_id |
| 2 | `change_records` | id, title, application_id, change_type, description, risk_score, risk_level, status, created_at, organization_id |
| 2 | `organizations` | id, name, slug, created_at |
| 3 | `integration_connections` | id, provider, name, base_url, enabled, status, last_sync_at, created_at, organization_id |
| 3 | `integration_events` | id, provider, delivery_id, event_type, repository, external_url, payload, processing_status, change_record_id, received_at, organization_id |
| 4 | `benchmark_runs` | id, dataset_version, split, model_name, metrics_json, sample_count, created_at |
| 4 | `golden_dataset_records` | id, scenario_id, split, risk_level, failure_category, payload_json, dataset_version, created_at |
| 5 | `digital_twin_apis` | id, application_id, component_id, method, path, framework, source_file, confidence, organization_id |
| 5 | `digital_twin_components` | id, application_id, external_key, name, component_type, technology, repository, path, description, discovery_method, confidence, metadata_json, last_seen_at, organization_id |
| 5 | `digital_twin_data_assets` | id, application_id, component_id, asset_type, name, source_file, confidence, organization_id |
| 5 | `discovery_runs` | id, application_id, provider, repository, branch, status, files_scanned, components_discovered, apis_discovered, data_assets_discovered, dependencies_discovered, warnings, created_at, organization_id |
| 6 | `change_intelligence_analyses` | id, change_record_id, provider, repository, external_number, external_url, model_provider, model_name, heuristic_risk_score, heuristic_risk_level, summary, semantic_change, change_categories, affected_components, potential_impacts, risk_signals, test_recommendations, open_questions, evidence, confidence, limitations, created_at, organization_id |
| 7 | `risk_assessments` | id, change_analysis_id, application_id, risk_score, risk_level, confidence, dimensions, affected_components, evidence, limitations, scoring_version, created_at, organization_id |
| 8 | `knowledge_chunks` | id, document_id, application_id, version, chunk_index, content, metadata_json, organization_id |
| 8 | `knowledge_documents` | id, application_id, title, source, source_type, content, content_hash, version, metadata_json, indexing_status, created_at, updated_at, organization_id |
| 8 | `knowledge_evaluation_runs` | id, application_id, case_count, top_k, metrics_json, created_at, organization_id |
| 8 | `release_outcome_records` | id, application_id, analysis_id, deployment_id, status, outcome, title, content_md, facts, confirmed_impacted, root_cause, lessons, created_by, reviewed_by, review_comment, reviewed_at, knowledge_document_id, golden_case_id, created_at, updated_at, organization_id |
| 9 | `ai_runs` | id, application_id, kind, title, status, steps, model, inference_calls, error, created_by, started_at, finished_at, organization_id |
| 9 | `mcp_servers` | id, name, url, enabled, allowed_tools, headers_json, last_status, last_error, created_at, updated_at, organization_id |
| 9 | `mcp_tool_bindings` | id, capability, server_id, tool_name, argument_map, enabled, last_status, last_used_at, created_at, organization_id |
| 9 | `release_intelligence_runs` | id, change_analysis_id, application_id, status, specialist_results, overall_summary, recommendations, limitations, created_at, thread_id, mode, completed_specialists, mean_specialist_confidence, error, decision, decided_by, decision_comment, decided_at, updated_at, organization_id |
| 10 | `cosmos_telemetry_checkpoints` | id, continuation |
| 10 | `cosmos_telemetry_processed` | id |
| 10 | `deployment_records` | id, application_id, repository, environment, version, commit_sha, status, deployed_by, metadata_json, started_at, finished_at, change_analysis_id, strategy, verdict, verdict_details, organization_id |
| 10 | `generated_documents` | id, application_id, change_analysis_id, incident_id, doc_type, title, content_md, knowledge_document_id, created_by, created_at, organization_id |
| 10 | `incident_records` | id, application_id, title, severity, status, summary, root_cause_hypothesis, impacted_components, evidence, source_signal_ids, first_seen_at, last_seen_at, created_at, classification, owner, deployment_id, change_analysis_id, hypotheses, ticket_ref, acknowledged_at, mitigated_at, resolved_at, organization_id |
| 10 | `observability_sources` | id, application_id, kind, name, config, slo_availability, slo_latency_ms, last_status, last_error, created_at, organization_id |
| 10 | `remediation_proposals` | id, incident_id, proposal, rationale, status, approved_by, approved_at, created_at, kind, target, patch_diff, test_code, branch_name, execution_result, organization_id |
| 10 | `telemetry_signals` | id, application_id, deployment_id, service, signal_type, severity, metric_name, metric_value, message, attributes, fingerprint, observed_at, created_at, organization_id |
| 11 | `incident_events` | id, incident_id, kind, message, actor, data, created_at, organization_id |
| 11 | `learned_lessons` | id, application_id, incident_id, rule, check, applies_to, evidence, status, created_by, decided_by, times_applied, created_at, decided_at, organization_id |
| 11 | `tasks` | id, application_id, title, detail, source_kind, source_id, source_label, link, priority, status, assignee, due_date, dedupe_key, resolution, created_by, created_at, updated_at, completed_at, organization_id |
| 12 | `api_tokens` | id, name, scope, role, token_prefix, token_hash, created_by, revoked, last_used_at, created_at, organization_id |
| 12 | `audit_log` | id, actor, action, resource, status_code, details, created_at, organization_id |
| 12 | `users` | id, email, name, role, password_hash, active, failed_logins, locked_until, last_login_at, created_at, organization_id |

## Graph store (NetworkX + SQLite, `GRAPH_DATABASE_PATH`)

| Table | Purpose |
|---|---|
| `graph_components` | Digital Twin nodes per application |
| `graph_dependencies` | Static/documented dependency edges (replaced on re-discovery) |
| `graph_runtime_observations` | Runtime-verified service calls derived from OTLP traces (kept across re-discovery) |

## LangGraph checkpoints (`LANGGRAPH_CHECKPOINT_PATH`)

SqliteSaver tables `checkpoints` and `writes`, one thread per release-intelligence run.
