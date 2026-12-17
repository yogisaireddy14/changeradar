"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/app-context";
import { PageHead } from "@/components/shell";
import { Badge, Card, ErrorBox, ago } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import type { AIRun } from "@/components/ai-run";

type Safety = {
  controls: { name: string; scope: string; status: string; detail: string }[];
  llm_tls_verification: boolean; llm_system_trust: boolean; authentication_enabled: boolean; limits: string;
};
type Model = { provider: string; model: string; configured: boolean; requires_api_key: boolean; api_key_configured: boolean };
type ModelResponse = { models: Record<string, Model> };
type Check = { check: string; ok: boolean; detail: string; severity: string };
type Readiness = { ready: boolean; checks: Check[] };
type Dataset = { dataset: string; qa: number; pr: number };
type Evaluation = { run_id: string; created_at: string; pass_rate: number | null; dataset: string; cases: number; mode: string };
type State = {
  safety: Safety | null; models: ModelResponse | null; readiness: Readiness | null;
  datasets: Dataset[] | null; qa: Evaluation[] | null; pr: Evaluation[] | null;
  oracle: Evaluation[] | null; runs: AIRun[] | null; errors: Record<string, string>;
};
type ReportSection = "safety" | "governance" | "evaluation" | "reporting" | "all";

const EMPTY: State = { safety: null, models: null, readiness: null, datasets: null, qa: null, pr: null, oracle: null, runs: null, errors: {} };
const pct = (n: number | null) => n == null ? "No score" : Math.round(n * 100) + "%";
const stateLabel = (status: string) => status.replace(/_/g, " ");

function reportLines(value: unknown, depth = 0): string[] {
  const indent = "  ".repeat(depth);
  const singleLine = (item: unknown) => String(item ?? "Unavailable").split(String.fromCharCode(10)).join(" ").split(String.fromCharCode(13)).join(" ");
  if (Array.isArray(value)) {
    if (!value.length) return [indent + "- None"];
    return value.flatMap((item) => item && typeof item === "object"
      ? [indent + "-", ...reportLines(item, depth + 1)] : [indent + "- " + singleLine(item)]);
  }
  if (value && typeof value === "object") {
    return Object.entries(value).flatMap(([key, item]) => {
      const label = key.replace(/_/g, " ");
      return item && typeof item === "object"
        ? [indent + "- **" + label + "**", ...reportLines(item, depth + 1)]
        : [indent + "- **" + label + ":** " + singleLine(item)];
    });
  }
  return [indent + singleLine(value)];
}

function saveReport(name: string, data: unknown) {
  const newline = String.fromCharCode(10);
  const text = ["# ChangeRadar developer tools report", "", ...reportLines(data), ""].join(newline);
  const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name + ".md";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export default function DeveloperTools() {
  const { app, appId, can } = useApp();
  const [data, setData] = useState<State>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const admin = can("admin");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setData(EMPTY);
    const appQuery = appId ? "?application_id=" + encodeURIComponent(appId) : "";
    const qaQuery = appId ? "&application_id=" + encodeURIComponent(appId) : "";
    const requests: [string, Promise<unknown>][] = [
      ["safety", api<Safety>("/developer-tools/safety")],
      ["models", api<ModelResponse>("/ai/models")],
      ["datasets", api<Dataset[]>("/quality/datasets")],
      ["qa", api<Evaluation[]>("/quality/runs?suite=qa" + qaQuery)],
      ["pr", api<Evaluation[]>("/quality/runs?suite=pr")],
      ["runs", api<AIRun[]>("/ai-runs" + appQuery)],
    ];
    if (appId) requests.push(["oracle", api<Evaluation[]>("/quality/runs?suite=pr_oracle&dataset=" + encodeURIComponent(appId))]);
    if (admin) requests.push(["readiness", api<Readiness>("/admin/readiness")]);
    Promise.allSettled(requests.map(([, request]) => request)).then((results) => {
      if (cancelled) return;
      const next: State = { ...EMPTY, errors: {} };
      results.forEach((result, i) => {
        const key = requests[i][0] as keyof State;
        if (result.status === "fulfilled") {
          (next as unknown as Record<string, unknown>)[key] = result.value;
        } else {
          next.errors[key] = errorText(result.reason);
        }
      });
      setData(next);
      setLoading(false);
    });
    return () => { cancelled = true; };
  }, [appId, admin, revision]);

  const report = useCallback((section: ReportSection) => {
    const groups = {
      safety: data.safety ? { ...data.safety } : { unavailable: true },
      governance: {
        authentication_enabled: data.safety?.authentication_enabled ?? null,
        readiness: data.readiness ? { ready: data.readiness.ready, checks: data.readiness.checks.map(({ check, ok, severity }) => ({ check, ok, severity })) }
          : { unavailable: admin ? "Not available" : "Administrator access required" },
        models: data.models ? Object.fromEntries(Object.entries(data.models.models).map(([role, m]) => [role, {
          provider: m.provider, model: m.model, configured: m.configured, api_key_configured: m.api_key_configured,
        }])) : { unavailable: true },
      },
      evaluation: {
        datasets: data.datasets,
        qa_runs: data.qa?.map(({ run_id, created_at, pass_rate, dataset, cases, mode }) => ({ run_id, created_at, pass_rate, dataset, cases, mode })) ?? null,
        labelled_pr_runs: data.pr?.map(({ run_id, created_at, pass_rate, dataset, cases, mode }) => ({ run_id, created_at, pass_rate, dataset, cases, mode })) ?? null,
        oracle_runs: data.oracle?.map(({ run_id, created_at, pass_rate, dataset, cases, mode }) => ({ run_id, created_at, pass_rate, dataset, cases, mode })) ?? null,
        scope: "Question and oracle histories use the selected application; labelled PR runs are dataset-wide.",
        unavailable: Object.fromEntries(["datasets", "qa", "pr", "oracle"].filter((k) => data.errors[k]).map((k) => [k, "Unavailable"])),
      },
      reporting: {
        scope: "Most recent 30 runs for the selected application, including unscoped runs.",
        recent_runs: data.runs?.map(({ kind, status, model, inference_calls, started_at, duration_ms }) =>
          ({ kind, status, model, inference_calls, started_at, duration_ms })) ?? null,
        unavailable: data.errors.runs ? "Unavailable" : null,
      },
    };
    const payload = section === "all" ? groups : { [section]: groups[section] };
    saveReport("changeradar-developer-" + section + "-" + new Date().toISOString().slice(0, 10), {
      generated_at: new Date().toISOString(), application: app ? { id: app.id, name: app.name } : null,
      note: "Snapshot of available configuration and recent activity; it is not a compliance certification.",
      ...payload,
    });
  }, [data, app, admin]);

  const download = (section: ReportSection) => <button className="btn sm" disabled={loading} onClick={() => report(section)}>Download report</button>;
  const latest = (items: Evaluation[] | null) => items?.[0];
  const totalCases = data.datasets?.reduce((sum, d) => sum + d.qa + d.pr, 0);

  return (
    <>
      <PageHead title="Developer tools" sub="A single view of AI safety, governance, evaluation and reporting for the selected application."
        actions={<><button className="btn sm" disabled={loading} onClick={() => setRevision((n) => n + 1)}>Refresh</button><button className="btn primary sm" disabled={loading} onClick={() => report("all")}>Download full report</button></>} />
      <div className="note small" style={{ marginBottom: 16 }}>
        {app ? <>Application: <b>{app.name}</b>. </> : "No application selected. "}
        Configuration is not a live safety test. Evaluation scores depend on the dataset and evidence available.
      </div>
      {loading && <div className="small muted" style={{ marginBottom: 12 }}>Loading developer tools…</div>}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card title="AI safety" sub="Controls and their scope" actions={download("safety")}>
          {data.errors.safety && <ErrorBox error={data.errors.safety} />}
          {data.safety && <div className="stack" style={{ gap: 10 }}>
            <div className="row wrap"><Badge tone={data.safety.llm_tls_verification ? "good" : "warn"}>LLM TLS verification {data.safety.llm_tls_verification ? "on" : "off"}</Badge>
              {data.safety.llm_tls_verification && data.safety.llm_system_trust && <Badge>system trust store</Badge>}</div>
            {data.safety.controls.map((c) => <div key={c.name}><div className="small strong">{c.name}</div><div className="tiny muted">{c.scope} · {c.detail}</div></div>)}
            <div className="tiny faint">{data.safety.limits}</div>
          </div>}
          {!loading && !data.safety && !data.errors.safety && <div className="small muted">Safety details are unavailable.</div>}
        </Card>

        <Card title="AI governance" sub="Model configuration and operational readiness" actions={download("governance")}>
          {data.errors.models && <ErrorBox error={data.errors.models} />}
          {data.models && <div className="stack" style={{ gap: 8 }}>
            {Object.entries(data.models.models).map(([role, m]) => <div className="row between wrap" key={role}>
              <span className="small"><b>{role}</b> · {m.model || "No model"}</span>
              <Badge tone={m.configured && (!m.requires_api_key || m.api_key_configured) ? "good" : "warn"}>{m.configured && (!m.requires_api_key || m.api_key_configured) ? "configured" : "not configured"}</Badge>
            </div>)}
            <div className="tiny faint">Configuration only; model availability is not tested here.</div>
          </div>}
          <div style={{ marginTop: 14 }} className="small">
            <b>Authentication:</b> {data.safety ? (data.safety.authentication_enabled ? "enabled" : "disabled") : "unknown"}
          </div>
          <div className="small" style={{ marginTop: 6 }}>
            <b>Readiness:</b> {!admin ? "Administrator access required" : data.readiness ? data.readiness.checks.filter((c) => c.ok).length + " / " + data.readiness.checks.length + " checks pass" : data.errors.readiness ? "Unavailable" : "Loading"}
          </div>
          {data.errors.readiness && <ErrorBox error={data.errors.readiness} />}
          <div className="tiny muted" style={{ marginTop: 10 }}>Release approvals and role management remain in their existing workflows.</div>
          <Link className="btn sm" style={{ marginTop: 10 }} href="/settings?tab=operations">Open readiness settings</Link>
        </Card>

        <Card title="AI evaluation" sub="Latest available results; run evaluations in Quality" actions={download("evaluation")}>
          {(data.errors.datasets || data.errors.qa || data.errors.pr || data.errors.oracle) && <ErrorBox error={data.errors.datasets || data.errors.qa || data.errors.pr || data.errors.oracle} />}
          <div className="small"><b>Datasets:</b> {totalCases == null ? "Unavailable" : totalCases + " cases across " + data.datasets?.length + " datasets"}</div>
          {(["qa", "pr", "oracle"] as const).map((key) => {
            const item = latest(data[key]);
            const label = key === "qa" ? "Assistant answers" : key === "pr" ? "Labelled PR impact" : "PR impact oracle";
            return <div className="row between wrap" style={{ marginTop: 10 }} key={key}><span className="small">{label}</span>
              <span className="small muted">{item ? pct(item.pass_rate) + " · " + item.cases + " cases · " + ago(item.created_at) : data.errors[key] ? "Unavailable" : "No runs"}</span></div>;
          })}
          <div className="tiny faint" style={{ marginTop: 10 }}>Assistant and oracle history use the selected application; labelled PR history is dataset-wide. Oracle labels can be inferred.</div>
          <Link className="btn sm" style={{ marginTop: 10 }} href="/quality">Open Quality</Link>
        </Card>

        <Card title="AI reporting" sub="Recent activity and downloadable snapshots" actions={download("reporting")}>
          {data.errors.runs && <ErrorBox error={data.errors.runs} />}
          {data.runs && data.runs.length === 0 && <div className="small muted">No AI runs recorded.</div>}
          {data.runs?.slice(0, 5).map((r) => <div className="row between wrap" style={{ marginBottom: 10 }} key={r.id}>
            <span className="small">{r.title || stateLabel(r.kind)} <span className="tiny faint">· {ago(r.started_at)}</span></span>
            <Badge tone={r.status === "failed" ? "bad" : r.status === "succeeded" ? "good" : "warn"}>{stateLabel(r.status)}</Badge>
          </div>)}
          <div className="tiny faint">Shows up to 30 recent runs for the selected application, including unscoped runs. Downloads exclude prompts, answers and credentials.</div>
          <Link className="btn sm" style={{ marginTop: 10 }} href="/tasks">Open work and tasks</Link>
        </Card>
      </div>
    </>
  );
}