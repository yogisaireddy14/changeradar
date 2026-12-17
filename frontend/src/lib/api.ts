/** Full page load on purpose: used after sign-out / session expiry so no in-memory data from the old session survives. */
export function reloadTo(path: string) {
  window.location.replace(path);
}

export const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

/** Fetch wrapper: sends the session cookie, the CSRF header on writes, and turns errors into readable messages. */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  const headers: Record<string, string> = { "X-Requested-With": "ChangeRadar", ...(init.headers as Record<string, string> ?? {}) };
  if (!isForm && init.body) headers["Content-Type"] = "application/json";
  const response = await fetch(`${API}${path}`, { ...init, headers, credentials: "include", cache: "no-store" });
  if (response.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    reloadTo("/login");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : Array.isArray(body?.detail) ? body.detail.map((d: { msg: string }) => d.msg).join("; ") : `Request failed (${response.status})`;
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown, headers?: Record<string, string>) => api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body), headers });
export const patch = <T,>(path: string, body?: unknown) => api<T>(path, { method: "PATCH", body: JSON.stringify(body ?? {}) });
export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });
export const errorText = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

// ---------- shared types ----------
export type App = { id: string; name: string; slug: string; technology: string; environment: string; criticality: string; owner: string; description?: string | null };
export type User = { id: string; email: string; name?: string; role: "admin" | "engineer" | "viewer"; org?: string };
export type Analysis = {
  id: string; application_id?: string | null; repository: string; external_number: number; external_url: string; summary: string; semantic_change: string;
  heuristic_risk_score: number; heuristic_risk_level: string; model_provider: string; model_name: string;
  change_categories: string[]; affected_components: { component_id?: string; component_name: string; reason?: string }[]; potential_impacts: { component_name?: string; impact_type?: string; explanation: string }[];
  risk_signals: string[]; test_recommendations: string[]; open_questions: string[]; limitations: string[];
  evidence: Record<string, unknown>[]; confidence: number; created_at: string;
};
export type PlanItem = { severity: string; fact: string | null; file: string; title: string; problem: string; fix: string[]; verify: string[]; source?: "ai" | "rule" | "rules"; ai_reviewed?: boolean; ai_explanation?: string; ai_explanation_model?: string; ai_fix?: string[]; ai_verify?: string[]; category?: string };
export type AIReview = {
  ran: boolean; model: string | null; verified: number; unconfirmed: number; rejected: number;
  response_status?: string; model_findings?: number; parse_failures?: number; duplicate_rule_findings?: number;
  candidate_files?: number; reviewed_files?: number; failed_batches?: number; unavailable_reason?: string | null;
  rejected_items: { title: string; reason: string }[];
};
export type Plan = {
  analysis_id: string; pr: string; application: string | null; decision: "blocked" | "ready_with_prerequisites" | "ready"; summary: string;
  strategy: "canary" | "blue_green" | "rolling"; feature_flag: boolean; reasons: { reason: string; evidence: string }[];
  blockers: PlanItem[]; prerequisites: PlanItem[]; solutions: PlanItem[]; deploy_order: { step: number; action: string }[];
  rollout: { step: number; traffic_percent: number; hold_minutes: number; gates: string[] }[]; gates: { metric: string; condition: string; scope: string }[];
  rollback: { trigger: string; target_version: string; steps: string[]; data: string[] }; pre_deploy_checks: string[];
  history: { type: string; id: string; text: string }[]; services: string[]; risk: { score: number; level: string; blast_radius: number; rules_level?: string; reasons?: string[] };
  ai_review?: AIReview; unverified_files?: { file: string; reason: string }[];
  ai_summary?: { text: string | null; model: string | null; note: string };
  decided_by?: "ai" | "rules";
  verdict?: { decision: string; decision_reason: string; risk_level: string; risk_reasons: string[]; confidence: number; needs_human: boolean;
    blast_radius: { service: string; impact: "breaks" | "degraded" | "safe"; reason: string; file?: string; quote?: string; line?: number | null }[];
    tests: string[]; rollout?: { strategy?: string; watch?: string[] }; open_questions: string[]; unproven?: { what: string; why: string }[];
    safety_notes?: string[]; what_changed?: { point: string; file?: string | null }[]; summary?: string[] };
  investigation?: { model?: string; triage?: string; calls?: number; steps?: number; fixups?: number; est_tokens?: number; reused?: boolean };
  documents_required: { doc_type: string; reason: string; document_id: string | null }[];
};
export type DocRow = { id: string; doc_type: string; title: string; created_at: string; created_by?: string; content_md?: string; knowledge_document_id?: string | null; incident_id?: string | null; change_analysis_id?: string | null };
export type Source = { id: string; type: string; title: string; excerpt: string; ref: Record<string, unknown> };
export type Answer = { question: string; intent: string; answer: string; mode: string; model: string | null; fallback_reason?: string | null; sources: Source[]; follow_ups: string[]; analysis_id: string | null; tool_calls?: number };
export type ServiceHealth = { service: string; requests: number; rpm: number; errors: number; client_errors: number; error_rate: number; client_error_rate: number; contract_errors?: number; contract_error_rate?: number; error_codes?: Record<string, number>; p50_ms: number | null; p95_ms: number | null; p99_ms: number | null; availability: number; error_budget_remaining: number; status: string; last_seen: string };
export type Overview = {
  window_minutes: number; bucket_minutes: number; slo: { availability: number; latency_p95_ms: number };
  totals: { requests: number; rpm: number; errors: number; error_rate: number; client_error_rate: number; contract_error_rate?: number; error_codes?: Record<string, number>; p95_ms: number | null; services: number; open_incidents: number; availability: number | null };
  services: ServiceHealth[]; routes: (ServiceHealth & { route: string })[]; series: { t: string; requests: number; errors: number; error_rate: number; p95_ms: number | null }[];
  anomalies: { metric: string; value: number; baseline: number; score: number }[]; calls: { source: string; target: string; requests: number; error_rate: number; p95_ms: number | null }[];
  metrics: { service: string; metric: string; latest: number; samples: number; series: number; by_status: Record<string, number>; spark: number[] }[];
  logs: { counts: Record<string, number>; recent_errors: { service: string; severity: string; message: string; at: string }[] };
  deployments: { id: string; version: string; environment: string; status: string; verdict: string | null; started_at: string }[];
  sources: { id: string; kind: string; name: string; status: string; error: string | null }[]; freshness: { last_signal_at: string | null; receiving: boolean };
};
export type Incident = {
  id: string; application_id: string; title: string; severity: string; status: string; classification: string | null; summary: string; root_cause_hypothesis: string;
  owner: string | null; deployment_id: string | null; change_analysis_id: string | null; ticket_ref: string | null; first_seen_at: string; last_seen_at: string;
  acknowledged_at: string | null; mitigated_at: string | null; resolved_at: string | null; impacted_components: { component_name?: string }[];
};
export type Hypothesis = { id: string; statement: string; status: string; confidence: number; supporting: string[]; contradicting: string[]; fact_kind?: string };
export type Remediation = { id: string; kind: string; proposal: string; rationale: string; status: string; approved_by: string | null; patch_diff: string | null; test_code: string | null; branch_name: string | null; target: Record<string, unknown>; execution_result: Record<string, unknown> };
export type IncidentDetail = Incident & { evidence: { type: string; detail?: string; service?: string }[]; hypotheses: Hypothesis[]; timeline: { id: string; kind: string; message: string; actor: string; at: string }[]; remediations: Remediation[]; documents: { id: string; title: string; doc_type: string }[] };
