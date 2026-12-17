"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, Stat, ago, fmt } from "@/components/ui";
import { Icon } from "@/components/icons";

type OverviewData = {
  application: { name: string; criticality: string; technology: string };
  steps: { key: string; label: string; done: boolean; href: string }[]; next_step: { label: string; href: string } | null;
  pull_requests: { analysis_id: string; repository: string; number: number; summary: string; risk_score: number; risk_level: string; decision: string | null; strategy: string | null; created_at: string }[];
  dora: { deployments: number; deploys_per_week: number; change_failure_rate: number | null; mttr_minutes: number | null; lead_time_hours: number | null; days: number };
  incidents: { open: number; by_severity: Record<string, number>; mtta_minutes: number | null; mttr_minutes: number | null };
  telemetry_receiving: boolean; counts: { components: number; documents: number; deployments: number; analyses: number };
  activity: { at: string; kind: string; text: string }[];
};
type TaskRow = { id: string; title: string; priority: string; status: string; source_label: string | null; link: string | null; assignee: string | null };
type RunRow = { id: string; title: string; status: string; model: string | null; inference_calls: number; duration_ms: number | null; started_at: string; steps: { name: string }[] };
type Health = { totals: { availability: number | null; error_rate: number; p95_ms: number | null; rpm: number }; services: { service: string; status: string }[] };

export default function OverviewPage() {
  const { appId, app } = useApp();
  const [data, setData] = useState<OverviewData | null>(null), [health, setHealth] = useState<Health | null>(null), [error, setError] = useState("");
  const [tasks, setTasks] = useState<TaskRow[]>([]), [runs, setRuns] = useState<RunRow[]>([]);
  useEffect(() => {
    if (!appId) return;
    setData(null);
    api<OverviewData>(`/overview?application_id=${appId}`).then(setData).catch((e) => setError(errorText(e)));
    api<Health>(`/observability/applications/${appId}/overview?window_minutes=60`).then(setHealth).catch(() => undefined);
    api<TaskRow[]>(`/tasks?application_id=${appId}&status=open`).then(setTasks).catch(() => undefined);
    api<RunRow[]>(`/ai-runs?application_id=${appId}&limit=6`).then(setRuns).catch(() => undefined);
  }, [appId]);
  const blocked = data?.pull_requests.filter((p) => p.decision === "blocked").length ?? 0;
  const breaching = health?.services.filter((s) => s.status !== "healthy").length ?? 0;
  const setupDone = !!data && data.steps.every((s) => s.done);
  const tasksCard = (
    <Card title="Open tasks" sub={`${tasks.filter((t) => t.priority === "P1").length} P1 · ${tasks.length} open`} pad={false} actions={<Link className="btn sm" href="/tasks">All tasks</Link>}>
      {tasks.length === 0 ? <Empty title="No open tasks">Fixes required by release plans and incident actions appear here.</Empty> :
        <div className="list">{tasks.slice(0, 6).map((t) => (
          <Link key={t.id} href={t.link ?? "/tasks"} className="list-item click" style={{ color: "inherit", alignItems: "flex-start" }}>
            <span className={`prio ${t.priority}`}>{t.priority}</span>
            <div style={{ flex: 1, minWidth: 0 }}><div className="small strong">{t.title}</div><div className="tiny faint">{t.source_label}{t.assignee ? ` · ${t.assignee}` : " · unassigned"}</div></div>
          </Link>))}</div>}
    </Card>
  );
  return (
    <NeedApp>
      <PageHead title={app ? app.name : "Overview"} sub="What needs attention now: pull requests waiting on a release decision, service health, incidents and delivery performance."
        actions={data?.next_step && <Link className="btn primary" href={data.next_step.href}>Next: {data.next_step.label}</Link>} />
      <ErrorBox error={error} />
      <div className="grid g4">
        <Stat label="PRs blocked from release" value={blocked} tone={blocked ? "bad" : "good"} sub={`${data?.pull_requests.length ?? 0} analysed PRs`} />
        <Stat label="Open incidents" value={data?.incidents.open ?? "–"} tone={data?.incidents.open ? "bad" : "good"} sub={Object.entries(data?.incidents.by_severity ?? {}).map(([k, v]) => `${v} ${k}`).join(" · ") || "none"} />
        <Stat label="Availability (1h)" value={health?.totals.availability != null ? `${fmt(health.totals.availability, 2)}%` : "–"} tone={breaching ? "warn" : "good"} sub={health ? `${breaching} service(s) outside SLO · p95 ${fmt(health.totals.p95_ms, 0, " ms")}` : "no telemetry"} />
        <Stat label="Change failure rate" value={data?.dora.change_failure_rate != null ? `${data.dora.change_failure_rate}%` : "–"} sub={`${data?.dora.deployments ?? 0} deployments in ${data?.dora.days ?? 30} days · MTTR ${fmt(data?.dora.mttr_minutes, 0, " min")}`} tone={(data?.dora.change_failure_rate ?? 0) > 15 ? "warn" : undefined} />
      </div>
      <div className="grid g3">
        <Card className="span2" title="Pull requests and release decisions" sub="Each decision comes from this PR's facts, risk, deployment history and incidents." pad={false} actions={<Link className="btn sm" href="/pull-requests">All PRs</Link>}>
          {!data ? <Empty title="Loading…" /> : data.pull_requests.length === 0 ? <Empty title="No pull requests analysed yet" action={<Link className="btn primary" href="/pull-requests">Analyse a pull request</Link>} /> : (
            <div className="list">{data.pull_requests.map((p) => (
              <Link key={p.analysis_id} href={`/pull-requests?id=${p.analysis_id}`} className="list-item click" style={{ color: "inherit" }}>
                <div className="icon-box"><Icon name="pr" /></div>
                <div style={{ flex: 1, minWidth: 0 }}><div className="row"><span className="strong">#{p.number}</span><span className="faint small">{p.repository}</span></div><div className="muted small" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{(p.summary ?? "").split("\n").map((l: string) => l.replace(/^- /, "").trim()).find(Boolean)}</div></div>
                <div className="stack" style={{ alignItems: "flex-end", gap: 4 }}><Badge>{(p.decision ?? "unknown").replace(/_/g, " ")}</Badge><span className="tiny faint">{p.strategy?.replace("_", "/")} · risk {p.risk_score}</span></div>
              </Link>))}</div>)}
        </Card>
        {setupDone ? tasksCard : <Card title="Setup progress" sub="Each step unlocks more of ChangeRadar.">
          <div className="steps">{data?.steps.map((s) => (
            <Link key={s.key} href={s.href} className={`step ${s.done ? "done" : data.next_step?.label === s.label ? "current" : ""}`} style={{ color: "inherit" }}>
              <span className="step-dot">{s.done ? "✓" : ""}</span><span style={{ flex: 1 }}>{s.label}</span>
            </Link>))}</div>
        </Card>}
      </div>
      <div className="grid g3">
        <Card title="Service health" sub="Last hour, from OpenTelemetry" actions={<Link className="btn sm" href="/observability">Open</Link>}>
          {!health || health.services.length === 0 ? <Empty title="No telemetry yet">Send OTLP data from the application (see Observability).</Empty> :
            <div className="stack">{health.services.map((s) => <div key={s.service} className="row between"><span className="row"><span className={`dot ${s.status === "healthy" ? "good" : s.status === "at_risk" ? "warn" : "bad"}`} />{s.service}</span><Badge>{s.status.replace("_", " ")}</Badge></div>)}</div>}
        </Card>
        <Card title="Delivery performance" sub={`DORA metrics, last ${data?.dora.days ?? 30} days`}>
          <dl className="kv">
            <dt>Deploy frequency</dt><dd>{data ? `${data.dora.deploys_per_week} / week` : "–"}</dd>
            <dt>Lead time</dt><dd>{fmt(data?.dora.lead_time_hours, 1, " h")} <span className="faint tiny">analysis → deploy</span></dd>
            <dt>Change failure rate</dt><dd>{data?.dora.change_failure_rate != null ? `${data.dora.change_failure_rate}%` : "–"}</dd>
            <dt>MTTA / MTTR</dt><dd>{fmt(data?.incidents.mtta_minutes, 0, " min")} / {fmt(data?.incidents.mttr_minutes, 0, " min")}</dd>
          </dl>
        </Card>
        <Card title="Recent activity" pad={false}>
          {!data?.activity.length ? <Empty title="Nothing yet" /> : <div className="list">{data.activity.slice(0, 7).map((a, i) => (
            <div key={i} className="list-item"><Badge tone={a.kind === "incident" ? "bad" : a.kind === "deployment" ? "accent" : "neutral"}>{a.kind}</Badge><div style={{ flex: 1 }} className="small">{a.text}</div><span className="tiny faint">{ago(a.at)}</span></div>))}</div>}
        </Card>
      </div>
      <div className="grid g2">
        {!setupDone && tasksCard}
        <Card className={setupDone ? "span2" : ""} title="AI activity" sub="Recent analyses, plans, reviews, answers and investigations — with the model used and how long they took." pad={false}>
          {runs.length === 0 ? <Empty title="No AI runs yet">Analyse a PR or ask a question; each run shows its steps live.</Empty> :
            <div className="table-wrap"><table className="table"><thead><tr><th>Run</th><th>Steps</th><th>Engine</th><th>Duration</th><th>When</th></tr></thead><tbody>
              {runs.map((r) => <tr key={r.id}><td><span className="row" style={{ gap: 8 }}><span className={`dot ${r.status === "succeeded" ? "good" : r.status === "failed" ? "bad" : ""}`} />{r.title}</span></td>
                <td className="tiny muted">{r.steps.length} · {r.steps[r.steps.length - 1]?.name ?? ""}</td>
                <td className="tiny">{r.model === "deterministic" || !r.model ? "Evidence-based" : r.model}{r.inference_calls ? ` · ${r.inference_calls} call${r.inference_calls === 1 ? "" : "s"}` : ""}</td>
                <td className="tiny">{r.duration_ms == null ? "running" : r.duration_ms < 1000 ? `${r.duration_ms} ms` : `${(r.duration_ms / 1000).toFixed(1)} s`}</td>
                <td className="tiny faint">{ago(r.started_at)}</td></tr>)}
            </tbody></table></div>}
        </Card>
      </div>
    </NeedApp>
  );
}
