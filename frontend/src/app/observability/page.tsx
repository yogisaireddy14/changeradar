"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, errorText, type Overview } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { NeedApp, PageHead } from "@/components/shell";
import { AreaChart, Badge, Card, Empty, ErrorBox, Ring, Sparkline, Stat, ago, fmt } from "@/components/ui";
import { DecidedBy, PointList, ProofList, SafetyNotes, StateBadge, Unproven, type AiMeta, type Proof } from "@/components/ai-panel";
import { SignaturesCard, TracesCard } from "@/components/ops-ai";

type Briefing = { status: string; decided_by: string; headline?: string | null; points: string[]; suspects?: Proof[]; trace_findings?: Proof[]; unproven?: Proof[];
  actions?: string[]; safety_notes?: string[]; note?: string | null; meta?: AiMeta; generated_at?: string; fresh?: boolean; next_update_in?: number };

const WINDOWS = [15, 60, 360, 1440];

export default function ObservabilityPage() {
  const { appId } = useApp();
  const [o, setO] = useState<Overview | null>(null), [win, setWin] = useState(60), [error, setError] = useState(""), [metric, setMetric] = useState<"requests" | "error_rate" | "p95_ms">("requests");
  const load = useCallback(() => { if (appId) api<Overview>(`/observability/applications/${appId}/overview?window_minutes=${win}`).then((r) => { setO(r); setError(""); }).catch((e) => setError(errorText(e))); }, [appId, win]);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);
  const [brief, setBrief] = useState<Briefing | null>(null), [briefBusy, setBriefBusy] = useState(false);
  const loadBrief = useCallback((refresh = false) => {
    if (!appId) return;
    setBriefBusy(true);
    api<Briefing>(`/observability/applications/${appId}/briefing?window_minutes=${win}${refresh ? "&refresh=true" : ""}`).then(setBrief).catch(() => undefined).finally(() => setBriefBusy(false));
  }, [appId, win]);
  // the server only asks the model again when the health picture changed; polling just picks that up
  useEffect(() => { setBrief(null); loadBrief(); const t = setInterval(() => loadBrief(), 60000); return () => clearInterval(t); }, [loadBrief]);
  const markers = (o?.deployments ?? []).map((d) => ({ t: d.started_at, label: d.version, tone: d.verdict === "degraded" ? "bad" : undefined }));
  return (
    <NeedApp>
      <PageHead title="Observability" sub="Live health of the deployed application from OpenTelemetry traces, metrics and logs: rate, errors and latency per service and route, SLOs and error budgets, with deployments marked on the timeline."
        actions={<><div className="seg">{WINDOWS.map((w) => <button key={w} className={win === w ? "active" : ""} onClick={() => setWin(w)}>{w < 60 ? `${w}m` : w < 1440 ? `${w / 60}h` : "24h"}</button>)}</div><Link className="btn sm" href="/integrations?tab=observability">Sources</Link></>} />
      <ErrorBox error={error} />
      {o && !o.freshness.last_signal_at ? <Card><Empty title="No telemetry received yet" action={<Link className="btn primary" href="/integrations?tab=observability">Connect OpenTelemetry</Link>}>Point your application or OpenTelemetry Collector at ChangeRadar&apos;s OTLP endpoint, or add a Prometheus source.</Empty></Card> : o && <>
        <div className="grid g6">
          <Stat label="Requests / min" value={fmt(o.totals.rpm, 1)} sub={`${o.totals.requests} in window`} />
          <Stat label="Server errors" value={`${fmt(o.totals.error_rate, 2)}%`} tone={o.totals.error_rate > 100 - o.slo.availability ? "bad" : "good"} sub={`${o.totals.errors} × 5xx`} />
          <Stat label="Rejected requests" value={`${fmt(o.totals.contract_error_rate ?? 0, 2)}%`} tone={(o.totals.contract_error_rate ?? 0) > 1 ? "warn" : "good"}
            sub={`400/422 etc. = contract breaks · other 4xx ${fmt(o.totals.client_error_rate - (o.totals.contract_error_rate ?? 0), 1)}%${Object.keys(o.totals.error_codes ?? {}).length ? ` (${Object.entries(o.totals.error_codes ?? {}).filter(([c]) => c.startsWith("4")).map(([c, n]) => `${c}×${n}`).join(", ")})` : ""}`} />
          <Stat label="p95 latency" value={fmt(o.totals.p95_ms, 0, " ms")} tone={(o.totals.p95_ms ?? 0) > o.slo.latency_p95_ms ? "bad" : undefined} sub={`SLO ${o.slo.latency_p95_ms} ms`} />
          <Stat label="Availability" value={o.totals.availability != null ? `${fmt(o.totals.availability, 2)}%` : "–"} sub={`SLO ${o.slo.availability}%`} tone={(o.totals.availability ?? 100) < o.slo.availability ? "bad" : "good"} />
          <Stat label="Data" value={o.freshness.receiving ? "Live" : "Stale"} tone={o.freshness.receiving ? "good" : "warn"} sub={`last signal ${ago(o.freshness.last_signal_at)}`} />
        </div>
        <BriefingCard b={brief} busy={briefBusy} onRefresh={() => loadBrief(true)} />
        {o.anomalies.length > 0 && <div className="warnbox">Anomaly: {o.anomalies.map((a) => `${a.metric.replace("_", " ")} is ${a.value} vs baseline ${a.baseline}`).join("; ")}. <Link href="/incidents">Check incidents →</Link></div>}
        <Card title="Traffic, errors and latency" sub={`${o.bucket_minutes}-minute buckets · dashed lines are deployments`} actions={<div className="seg">{(["requests", "error_rate", "p95_ms"] as const).map((m) => <button key={m} className={metric === m ? "active" : ""} onClick={() => setMetric(m)}>{m === "requests" ? "Requests" : m === "error_rate" ? "Error %" : "p95 ms"}</button>)}</div>}>
          <AreaChart series={o.series.map((p) => ({ t: p.t, v: p[metric] }))} markers={markers} color={metric === "error_rate" ? "var(--bad)" : metric === "p95_ms" ? "var(--warn)" : "var(--accent)"} format={(v) => metric === "error_rate" ? `${v.toFixed(1)}%` : String(Math.round(v))} />
        </Card>
        {appId && <div className="grid g2" style={{ alignItems: "start" }}><TracesCard appId={appId} win={win} /><SignaturesCard appId={appId} win={win} /></div>}
        <div className="grid g4">{o.services.map((s) => (
          <div key={s.service} className="card card-pad stack" style={{ gap: 8 }}>
            <div className="row between"><span className="strong">{s.service}</span><Badge>{s.status.replace("_", " ")}</Badge></div>
            <div className="row between">
              <div className="stack small" style={{ gap: 2 }}><span><span className="faint">rpm</span> {fmt(s.rpm, 1)}</span><span><span className="faint">5xx</span> {fmt(s.error_rate, 2)}%</span><span title={Object.entries(s.error_codes ?? {}).map(([c, n]) => `${c}×${n}`).join(", ")}><span className="faint">rejected</span> {fmt(s.contract_error_rate ?? 0, 2)}% <span className="faint tiny">· other 4xx {fmt(s.client_error_rate - (s.contract_error_rate ?? 0), 1)}%</span></span><span><span className="faint">p95</span> {fmt(s.p95_ms, 0)} ms</span></div>
              <div className="stack" style={{ alignItems: "center", gap: 2 }}><Ring value={s.error_budget_remaining} size={64} tone={s.error_budget_remaining < 25 ? "bad" : s.error_budget_remaining < 60 ? "warn" : "good"} /><span className="tiny faint">error budget</span></div>
            </div>
          </div>))}</div>
        <div className="grid g2">
          <Card title="Routes" sub="Worst first" pad={false}>{o.routes.length === 0 ? <Empty title="No routes" /> :
            <div className="table-wrap"><table className="table"><thead><tr><th>Service</th><th>Route</th><th>Req</th><th>5xx</th><th>4xx</th><th>p95</th></tr></thead><tbody>{o.routes.slice(0, 12).map((r, i) => <tr key={i}><td className="small">{r.service}</td><td className="mono">{r.route}</td><td>{r.requests}</td><td className={r.error_rate ? "tone-bad" : ""}>{fmt(r.error_rate, 1)}%</td><td className={r.client_error_rate > 5 ? "tone-warn" : ""}>{fmt(r.client_error_rate, 1)}%</td><td>{fmt(r.p95_ms, 0)}</td></tr>)}</tbody></table></div>}</Card>
          <Card title="Service calls" sub="Observed caller → callee traffic" pad={false}>{o.calls.length === 0 ? <Empty title="No cross-service calls in window" /> :
            <table className="table"><thead><tr><th>Caller → callee</th><th>Calls</th><th>Errors</th><th>p95</th></tr></thead><tbody>{o.calls.map((c, i) => <tr key={i}><td>{c.source} → {c.target}</td><td>{c.requests}</td><td className={c.error_rate ? "tone-bad" : ""}>{fmt(c.error_rate, 1)}%</td><td>{fmt(c.p95_ms, 0)} ms</td></tr>)}</tbody></table>}</Card>
        </div>
        <div className="grid g3">
          <Card title="Recent errors" pad={false}>{o.logs.recent_errors.length === 0 ? <Empty title="No errors in window" /> : <div className="list">{o.logs.recent_errors.map((e, i) => <div key={i} className="list-item"><span className="dot bad" style={{ marginTop: 6 }} /><div style={{ flex: 1 }}><div className="small">{e.message}</div><div className="tiny faint">{e.service} · {ago(e.at)}</div></div></div>)}</div>}</Card>
          <Card title="Metrics" sub="From OTLP metrics and Prometheus /metrics, totalled per service" pad={false}>{o.metrics.length === 0 ? <Empty title="No metric series">Add a Prometheus scrape source or send OTLP metrics.</Empty> :
            <div className="list">{o.metrics.slice(0, 8).map((m, i) => <div key={i} className="list-item" style={{ alignItems: "flex-start" }}><div style={{ flex: 1, minWidth: 0 }}>
              <div className="small"><span className="strong">{m.service}</span> <span className="faint">· {m.metric.replace(/_/g, " ")}</span></div>
              {Object.keys(m.by_status).length > 0 ? <div className="row wrap" style={{ gap: 4, marginTop: 4 }}>{Object.entries(m.by_status).map(([code, v]) => <Badge key={code} tone={code.startsWith("5") ? "bad" : code.startsWith("4") ? "warn" : "good"}>{`${code}: ${Math.round(v)}`}</Badge>)}</div>
                : m.spark.length > 1 && <Sparkline values={m.spark} width={140} height={22} />}
            </div><span className="strong small">{Math.round(m.latest).toLocaleString()}</span></div>)}</div>}</Card>
          <Card title="Deployments in view" pad={false}>{o.deployments.length === 0 ? <Empty title="No deployments" /> : <div className="list">{o.deployments.map((d) => <Link key={d.id} href={`/deployments?id=${d.id}`} className="list-item click" style={{ color: "inherit" }}><div style={{ flex: 1 }}><div className="strong small">{d.version}</div><div className="tiny faint">{d.environment} · {ago(d.started_at)}</div></div><Badge>{d.verdict ?? d.status}</Badge></Link>)}</div>}</Card>
        </div>
      </>}
    </NeedApp>
  );
}


function BriefingCard({ b, busy, onRefresh }: { b: Briefing | null; busy: boolean; onRefresh: () => void }) {
  return (
    <Card title={<span className="row" style={{ gap: 8 }}><span>AI health briefing</span>{b && <StateBadge state={b.status === "no_data" ? null : b.status} />}</span>}
      sub={b?.headline ?? (busy && !b ? "Reading the telemetry and traces…" : undefined)}
      actions={<button className="btn sm" onClick={onRefresh} disabled={busy}>{busy ? "Updating…" : "Refresh"}</button>}>
      {!b ? <div className="small faint">{busy ? "Writing the briefing…" : "No briefing yet."}</div> : b.decided_by !== "ai" ? (
        <div className="stack" style={{ gap: 6 }}>
          <div className="small">{b.status === "no_data" ? "No traces in this window yet." : `ChangeRadar's checks: ${b.status.replace("_", " ")}.`}</div>
          <DecidedBy by="rules" meta={b.meta ?? (b.note ? { reason: b.note } : null)} />
        </div>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          <SafetyNotes notes={b.safety_notes} />
          <PointList points={b.points} />
          <div className="grid g2" style={{ gap: 16 }}>
            <ProofList title="Suspect services" items={b.suspects} label={(p) => <><span className="strong">{p.service}</span> — {p.why}</>} />
            <ProofList title="From the traces" items={b.trace_findings} label={(p) => <><span className="strong mono">{p.path}</span> — {p.finding}</>} />
          </div>
          {b.actions?.length ? <div className="stack" style={{ gap: 4 }}><div className="tiny faint" style={{ textTransform: "uppercase", letterSpacing: ".06em" }}>Next steps</div><PointList points={b.actions} /></div> : null}
          <Unproven items={b.unproven} />
          <div className="row between"><DecidedBy by="ai" meta={b.meta} /><span className="tiny faint">{b.generated_at ? `written ${ago(b.generated_at)}` : ""}{b.fresh === false && b.next_update_in ? ` · health changed, update in ${b.next_update_in}s` : ""}</span></div>
        </div>
      )}
    </Card>
  );
}
