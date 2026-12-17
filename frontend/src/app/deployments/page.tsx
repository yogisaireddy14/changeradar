"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, errorText, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { AIProgress, useAIRun } from "@/components/ai-run";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, Stat, ago, fmt } from "@/components/ui";
import { DecidedBy, PointList, ProofList, SafetyNotes, StateBadge, Unproven, type AiMeta, type Proof } from "@/components/ai-panel";
import { GatesCard, TimingCard } from "@/components/ops-ai";

type Dep = { id: string; environment: string; version: string; status: string; repository: string | null; started_at: string; strategy: string | null; verdict: string | null; change_analysis_id: string | null; source: string };
type M = { requests: number; error_rate: number; client_error_rate: number; p95_ms: number | null } | null;
type AiVerdict = { verdict: string; headline?: string; points?: string[]; regressions?: Proof[]; unproven?: Proof[]; caused_by_release?: string; prediction?: string;
  prediction_note?: string; rollback?: { recommended: boolean; why?: string }; safety_notes?: string[]; needs_human?: boolean; new_errors?: { service: string; message: string; count: number }[] };
type Detail = Dep & { pipeline_error?: string | null; metadata?: { pipeline_id?: string | number; run_url?: string }; verdict_details: { findings?: string[]; comparisons?: { service: string; before: M; after: M; status: string }[]; window_minutes?: number; complete?: boolean;
  ai_explanation?: { headline: string; points: string[] }; explanation_meta?: AiMeta;
  decided_by?: string; ai?: AiVerdict; ai_meta?: AiMeta; ai_note?: string; rules_verdict?: string; rules_findings?: string[]; watched?: Record<string, string>;
  gates?: Parameters<typeof GatesCard>[0]["gates"] } };
type Dora = { deployments: number; deploys_per_week: number; change_failure_rate: number | null; mttr_minutes: number | null; lead_time_hours: number | null; days: number };

export default function Page() { return <Suspense><Deployments /></Suspense>; }

function Deployments() {
  const { appId } = useApp();
  return <DeploymentView key={appId} />;
}

function DeploymentView() {
  const { appId, can } = useApp();
  const id = useSearchParams().get("id");
  const router = useRouter();
  const [rows, setRows] = useState<Dep[] | null>(null), [dora, setDora] = useState<Dora | null>(null);
  const [selection, setSelection] = useState<{ id: string; detail?: Detail; error?: string } | null>(null);
  const [detailRevision, setDetailRevision] = useState(0);
  const detail = selection?.id === id ? selection?.detail : undefined;
  const detailError = selection?.id === id ? selection?.error : undefined;
  const aiNote = detail?.verdict_details?.ai_note ?? (!detail?.verdict_details?.explanation_meta && (
    detail?.verdict === "insufficient_data" ? "AI skipped because there was too little post-deployment traffic."
      : detail?.verdict === "failed" && detail.verdict_details?.decided_by === "rules"
        ? "AI skipped because the deployment was marked failed or rolled back."
        : undefined
  ) || undefined);
  const [tab, setTab] = useState<"history" | "record" | "cicd">("history"), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [snips, setSnips] = useState<Record<string, string> | null>(null), [snip, setSnip] = useState("github_actions");
  const [form, setForm] = useState({ environment: "production", version: "", status: "succeeded", repository: "", pr_number: "", strategy: "rolling" });
  const load = useCallback(() => {
    if (!appId) return;
    api<Dep[]>(`/operations/deployments?application_id=${appId}&limit=100`).then(setRows).catch((e) => setError(errorText(e)));
    api<Dora>(`/operations/dora?application_id=${appId}`).then(setDora).catch(() => undefined);
  }, [appId]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!id || !appId) return;
    let active = true;
    api<Detail & { application_id: string }>(`/operations/deployments/${id}`).then((result) => {
      if (!active) return;
      setSelection(result.application_id === appId
        ? { id, detail: result }
        : { id, error: "This release belongs to a different application." });
    }).catch((e) => { if (active) setSelection({ id, error: errorText(e) }); });
    return () => { active = false; };
  }, [id, appId, detailRevision]);
  useEffect(() => { if (tab === "cicd" && appId) api<Record<string, string>>(`/operations/cicd?application_id=${appId}`).then(setSnips).catch((e) => setError(errorText(e))); }, [tab, appId]);
  const refreshDetail = () => setDetailRevision((revision) => revision + 1);
  const ai = useAIRun({ kinds: ["deployment_verdict", "simulation"], applicationId: appId, onFinished: () => { refreshDetail(); load(); } });
  const evaluate = async () => { if (!detail) return; setBusy(true); setError(""); try { await ai.track((h) => post(`/operations/deployments/${detail.id}/evaluate`, undefined, h), async () => undefined); refreshDetail(); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const record = async () => {
    setBusy(true); setError("");
    try { const d = await post<Dep>("/operations/deployments", { application_id: appId, ...form, repository: form.repository || null, pr_number: form.pr_number ? Number(form.pr_number) : null }); load(); setTab("history"); router.push(`/deployments?id=${d.id}`); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return (
    <NeedApp>
      <PageHead title="Deployments" sub="Every release of this application, which PR it shipped, the strategy used, and whether service health got worse afterwards (compared with the same window before)." />
      <ErrorBox error={error} />
      <div className="grid g4">
        <Stat label="Deployments" value={dora?.deployments ?? "–"} sub={`${dora?.deploys_per_week ?? 0} per week`} />
        <Stat label="Change failure rate" value={dora?.change_failure_rate != null ? `${dora.change_failure_rate}%` : "–"} tone={(dora?.change_failure_rate ?? 0) > 15 ? "bad" : "good"} sub="failed, rolled back or degraded" />
        <Stat label="Lead time" value={fmt(dora?.lead_time_hours, 1, " h")} sub="PR analysed → deployed" />
        <Stat label="MTTR" value={fmt(dora?.mttr_minutes, 0, " min")} sub="incident first seen → resolved" />
      </div>
      <div className="tabs">{([["history", "History"], ["record", "Record deployment"], ["cicd", "CI/CD integration"]] as const).map(([k, l]) => (k !== "record" || can("write")) && <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "history" && appId && !id && <TimingCard appId={appId} />}
      {tab === "history" && <div className={id ? "grid deployment-history" : "grid"}>
        <Card pad={false} title="Releases" actions={id && <Link className="btn sm" href="/deployments">Clear selection</Link>}>{rows === null ? <Empty title={error ? "Could not load deployments" : "Loading deployments…"} /> : rows.length === 0 ? <Empty title="No deployments recorded">Add the CI/CD step so your pipeline reports deployments, or record one manually.</Empty> : (
          <div className="list deployment-list">{rows.map((d) => <Link key={d.id} href={`/deployments?id=${d.id}`} aria-current={id === d.id ? "page" : undefined} className={`list-item click ${id === d.id ? "selected" : ""}`}>
            <div style={{ flex: 1 }}><div className="row wrap"><span className="strong">{d.version}</span><Badge tone="neutral">{d.environment}</Badge>{d.strategy && <span className="tiny faint">{d.strategy}</span>}</div><div className="tiny faint">{ago(d.started_at)} · {d.source}{d.change_analysis_id ? " · linked PR" : ""}</div></div>
            <div className="stack" style={{ alignItems: "flex-end", gap: 4 }}><Badge>{d.status}</Badge>{d.verdict && <Badge>{d.verdict.replace("_", " ")}</Badge>}</div></Link>)}</div>)}
        </Card>
        {id && !detail && <Card title="Release details"><div role="status">{detailError || "Loading release…"}</div></Card>}
        {detail && <div className="stack deployment-detail">
          <Card title={`${detail.version} → ${detail.environment}`} sub={`${detail.repository ?? ""} · started ${new Date(detail.started_at).toLocaleString()}`} actions={<>{detail.change_analysis_id && <Link className="btn sm" href={`/pull-requests?id=${detail.change_analysis_id}`}>Shipped PR</Link>}{can("write") && <button className="btn sm primary" onClick={evaluate} disabled={busy}>{busy ? "Evaluating…" : "Evaluate health impact"}</button>}</>}>
            {ai.run && <div style={{ marginBottom: 12 }}><AIProgress run={ai.run} compact recovering={ai.recovering} onClose={ai.clear} /></div>}<div className="row wrap"><Badge>{detail.status}</Badge>{detail.verdict ? <Badge>{`verdict: ${detail.verdict.replace("_", " ")}`}</Badge> : <span className="muted small">Not evaluated yet — compares each service before and after the deployment.</span>}{detail.verdict_details?.window_minutes && <span className="tiny faint">{detail.verdict_details.window_minutes}-min windows{detail.verdict_details.complete ? "" : " (after-window still filling)"}</span>}</div>
            {detail.verdict_details?.decided_by !== "ai" && detail.verdict_details?.findings?.length ? <ul className="small" style={{ paddingLeft: 18 }}>{detail.verdict_details.findings.map((f, i) => <li key={i} className="tone-bad">{f}</li>)}</ul> : null}
            {detail.verdict && <div style={{ marginTop: 8 }}><DecidedBy by={detail.verdict_details?.decided_by} meta={detail.verdict_details?.ai_meta ?? (aiNote ? { reason: aiNote } : null)} /></div>}
          </Card>
          <DeploymentIssues detail={detail} />
          {detail.verdict_details?.ai && <ReleaseVerdict v={detail.verdict_details.ai} rules={detail.verdict_details.rules_verdict} />}
          <GatesCard key={detail.id} deploymentId={detail.id} gates={detail.verdict_details?.gates} canWrite={can("write")} onDone={async () => refreshDetail()} />
          {detail.verdict_details?.comparisons?.length ? <Card title="Before vs after" pad={false}><div className="table-wrap" tabIndex={0} role="region" aria-label="Before and after service metrics"><table className="table"><thead><tr><th>Service</th><th>Watched because</th><th>5xx before → after</th><th>4xx before → after</th><th>p95 before → after</th><th>Result</th></tr></thead><tbody>
            {detail.verdict_details.comparisons.map((c) => <tr key={c.service}><td>{c.service}</td><td className="tiny faint">{detail.verdict_details.watched?.[c.service] ?? ""}</td><td>{fmt(c.before?.error_rate, 1)}% → {fmt(c.after?.error_rate, 1)}%</td><td>{fmt(c.before?.client_error_rate, 1)}% → {fmt(c.after?.client_error_rate, 1)}%</td><td>{fmt(c.before?.p95_ms, 0)} → {fmt(c.after?.p95_ms, 0)} ms</td><td><Badge>{c.status.replace("_", " ")}</Badge></td></tr>)}
          </tbody></table></div></Card> : null}
        </div>}
      </div>}
      {tab === "record" && <Card title="Record a deployment" sub="Normally your pipeline does this (see CI/CD integration). Linking the PR lets incidents and verdicts point at the change.">
        <div className="form cols">
          <label className="field">Environment<select className="select" value={form.environment} onChange={(e) => setForm({ ...form, environment: e.target.value })}>{["development", "staging", "production"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="field">Version<input className="input" value={form.version} onChange={(e) => setForm({ ...form, version: e.target.value })} placeholder="v1.4.2" /></label>
          <label className="field">Status<select className="select" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>{["succeeded", "failed", "rolled_back", "started"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="field">Strategy<select className="select" value={form.strategy} onChange={(e) => setForm({ ...form, strategy: e.target.value })}>{["rolling", "canary", "blue_green"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="field">Repository<input className="input" value={form.repository} onChange={(e) => setForm({ ...form, repository: e.target.value })} placeholder="owner/repo" /></label>
          <label className="field">PR number<input className="input" value={form.pr_number} onChange={(e) => setForm({ ...form, pr_number: e.target.value })} placeholder="102" /></label>
          <button className="btn primary" disabled={busy || !form.version} onClick={record}>Record</button>
        </div></Card>}
      {tab === "cicd" && <Card title="Connect your pipeline" sub="Two steps: a release gate that fails the pipeline when ChangeRadar says the PR is blocked, and a call that records the deployment. Create an API token in Settings and store it as CHANGERADAR_TOKEN.">
        <div className="seg" style={{ marginBottom: 12 }}>{Object.keys(snips ?? {}).map((k) => <button key={k} className={snip === k ? "active" : ""} onClick={() => setSnip(k)}>{k.replace("_", " ")}</button>)}</div>
        {snips ? <pre className="code">{snips[snip]}</pre> : <Empty title="Loading…" />}
      </Card>}
    </NeedApp>
  );
}

function DeploymentIssues({ detail }: { detail: Detail }) {
  const failed = ["failed", "rolled_back"].includes(detail.status.toLowerCase());
  const insufficient = detail.verdict === "insufficient_data";
  if (!failed && !insufficient) return null;

  const { complete, comparisons = [], window_minutes: window, ai_explanation, explanation_meta } = detail.verdict_details ?? {};
  const lowTraffic = comparisons.filter((entry) => entry.status === "insufficient_data");
  const runUrl = detail.metadata?.run_url;
  const pipeline = detail.metadata?.pipeline_id;

  return (
    <Card title="Deployment issues">
      <div className="stack small">
        {failed && <div className="stack">
          <strong>{detail.status.toLowerCase() === "rolled_back" ? "Deployment rolled back" : "Deployment failed"}</strong>
          {detail.pipeline_error
            ? <pre className="code" style={{ whiteSpace: "pre-wrap" }}>{detail.pipeline_error}</pre>
            : <div>The deployment record has no failure reason. Check the CI/CD run logs for the failing step.</div>}
          {(typeof pipeline === "string" && pipeline.trim() || typeof pipeline === "number") && <div className="muted">Pipeline run {pipeline}</div>}
          {typeof runUrl === "string" && /^https:\/\/[^\s/]+/i.test(runUrl) && <a href={runUrl} target="_blank" rel="noreferrer">Open pipeline run logs</a>}
        </div>}
        {ai_explanation && <div className="stack">
          <strong>AI explanation</strong>
          <div>{ai_explanation.headline}</div>
          <PointList points={ai_explanation.points} />
          {explanation_meta?.model && <span className="tiny faint">{explanation_meta.model}{explanation_meta.reused ? " · saved explanation" : ""}</span>}
        </div>}
        {!ai_explanation && explanation_meta?.reason && <div className="muted">AI explanation unavailable. {explanation_meta.reason}</div>}
        {(insufficient || lowTraffic.length > 0) && <div className="stack">
          <strong>Too little post-deployment traffic</strong>
          <div>{comparisons.length === 0
            ? "No service request telemetry was found for this evaluation."
            : `Each service needs at least 5 post-deployment requests in the ${window ? `${window}-minute ` : ""}evaluation window.`}</div>
          {lowTraffic.length > 0 && <ul style={{ margin: 0, paddingLeft: 20 }}>
            {lowTraffic.map((entry) => <li key={entry.service}>{entry.service} · {entry.after?.requests ?? 0} of 5 requests</li>)}
          </ul>}
          {complete === false && <div className="muted">The post-deployment window is still open. Evaluate again after more requests are recorded.</div>}
          {complete === true && <div className="muted">The evaluation window has closed. Check telemetry ingestion and service traffic for that window.</div>}
        </div>}
      </div>
    </Card>
  );
}

function ReleaseVerdict({ v, rules }: { v: AiVerdict; rules?: string }) {
  const pred: Record<string, string> = { matched: "matched the PR analysis", partly_matched: "partly matched the PR analysis", missed: "was not predicted by the PR analysis", no_prediction: "no PR prediction to compare" };
  return (
    <Card title={<span className="row" style={{ gap: 8 }}><span>AI release verdict</span><StateBadge state={v.verdict} />{v.needs_human && <Badge tone="warn">needs a human check</Badge>}</span>}
      sub={v.headline ?? undefined}>
      <div className="stack" style={{ gap: 12 }}>
        <SafetyNotes notes={v.safety_notes} />
        <PointList points={v.points} />
        {v.rollback?.recommended && <div className="warnbox small"><span className="strong">Roll back recommended.</span> {v.rollback.why}</div>}
        <ProofList title="Regressions (proven from telemetry)" items={v.regressions} label={(p) => <><span className="strong">{p.service}</span> — {p.what}</>} />
        {(v.prediction || v.caused_by_release) && <div className="small"><span className="faint">Caused by this release:</span> {v.caused_by_release ?? "–"} · <span className="faint">Breakage {pred[v.prediction ?? ""] ?? v.prediction}</span>{v.prediction_note ? ` — ${v.prediction_note}` : ""}</div>}
        {v.new_errors?.length ? <div className="stack" style={{ gap: 4 }}><div className="tiny faint" style={{ textTransform: "uppercase", letterSpacing: ".06em" }}>New errors after the release</div>
          {v.new_errors.map((e, i) => <div key={i} className="tiny mono">{e.service}: {e.message} <span className="faint">×{e.count}</span></div>)}</div> : null}
        <Unproven items={v.unproven} />
        {rules && rules !== v.verdict && <div className="tiny faint">ChangeRadar&apos;s checks alone said: {rules.replace("_", " ")}</div>}
      </div>
    </Card>
  );
}
