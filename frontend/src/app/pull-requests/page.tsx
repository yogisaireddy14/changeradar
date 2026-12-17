"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { API, api, errorText, post, type Analysis, type DocRow, type Plan, type PlanItem } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { AddTaskButton } from "@/components/add-task";
import { TimingCard } from "@/components/ops-ai";
import { AIProgress, useAIRun } from "@/components/ai-run";
import { AskBox } from "@/components/ask-box";
import { BlastRadius } from "@/components/blast-radius";
import { RecordOutcomeButton } from "@/components/release-records";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, Markdown, Ring, ago, fmt } from "@/components/ui";

type Integration = { id: string; name: string; provider: string };
type Repo = { full_name: string };
type PR = { number: number; title: string; author?: string; source_branch?: string };

export default function Page() { return <Suspense><PullRequests /></Suspense>; }

function PullRequests() {
  const id = useSearchParams().get("id");
  return <NeedApp>{id ? <PrDetail id={id} /> : <PrList />}</NeedApp>;
}

// ------------------------------------------------------------------------------------------------ list + analyse
function PrList() {
  const { appId, app, apps, can } = useApp();
  const router = useRouter();
  const [rows, setRows] = useState<Analysis[]>([]), [error, setError] = useState("");
  const [integrations, setIntegrations] = useState<Integration[]>([]), [integration, setIntegration] = useState("");
  const [repos, setRepos] = useState<Repo[]>([]), [repo, setRepo] = useState(""), [prs, setPrs] = useState<PR[]>([]), [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false), [showingGlobalRows, setShowingGlobalRows] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const ai = useAIRun({ kinds: ["pr_analysis"], applicationId: appId, onFinished: () => setReloadKey((k) => k + 1) });
  useEffect(() => {
    if (!appId) return;
    api<Analysis[]>(`/change-intelligence?application_id=${appId}&limit=100`).then(async (scoped) => {
      if (scoped.length) { setRows(scoped); setShowingGlobalRows(false); return; }
      const recent = await api<Analysis[]>(`/change-intelligence?limit=100`);
      setRows(recent);
      setShowingGlobalRows(recent.length > 0);
    }).catch((e) => setError(errorText(e)));
    api<Integration[]>("/integrations").then((r) => { setIntegrations(r); setIntegration((c) => c || r[0]?.id || ""); }).catch(() => undefined);
  }, [appId, reloadKey]);
  useEffect(() => {
    if (!integration) return;
    setRepos([]); setPrs([]);
    api<{ repositories: Repo[] }>(`/integrations/${integration}/repositories?limit=100`).then((r) => { setRepos(r.repositories); setRepo(r.repositories[0]?.full_name ?? ""); }).catch((e) => setError(errorText(e)));
  }, [integration]);
  useEffect(() => {
    if (!integration || !repo) return;
    api<{ pull_requests: PR[] }>(`/integrations/${integration}/pull-requests?repository=${encodeURIComponent(repo)}&state=open&limit=100`)
      .then((r) => { setPrs(r.pull_requests); setNumber(String(r.pull_requests[0]?.number ?? "")); }).catch((e) => setError(errorText(e)));
  }, [integration, repo]);
  const analyse = async () => {
    setBusy(true); setError("");
    try {
      const a = await ai.track(
        (h) => post<Analysis>(`/change-intelligence/analyze?application_id=${appId}`, { integration_id: integration, repository: repo, number: Number(number), application_id: appId }, h),
        async () => {
          const repositoryKey = (value: string) => value.trim().replace(/\\/g, "/").replace(/\.git$/i, "").toLowerCase();
          let saved: Analysis[] = [];
          // The POST may finish after its response connection is lost. Give the
          // committed result a short window to appear in the list endpoint.
          for (let attempt = 0; attempt < 6; attempt += 1) {
            saved = await api<Analysis[]>(`/change-intelligence?application_id=${appId}&limit=100`);
            let completed = saved.find((row) => repositoryKey(row.repository) === repositoryKey(repo) && row.external_number === Number(number));
            if (!completed) {
              // Some older records may not be linked to the currently selected
              // application. Search the global recent list before declaring loss.
              const allSaved = await api<Analysis[]>(`/change-intelligence?limit=100`);
              completed = allSaved.find((row) => repositoryKey(row.repository) === repositoryKey(repo) && row.external_number === Number(number));
              if (completed) saved = allSaved;
            }
            if (completed) {
              setRows(saved);
              setShowingGlobalRows(completed.application_id !== appId);
              return completed;
            }
            if (attempt < 5) await new Promise((resolve) => setTimeout(resolve, 1000));
          }
          throw new Error("The analysis run completed, but no saved PR result appeared after checking the selected application and recent analyses. Refresh the page to check the latest analyses.");
        },
      );
      router.push(`/pull-requests?id=${a.id}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <PageHead title="Pull requests" sub="ChangeRadar reads each PR's diff and the code around it, then tells you what it changes, what it can break, and how — and whether — to release it." />
      {ai.recovering ? <p className="tiny muted" role="status">The request connection was interrupted. Checking analysis progress and waiting for the saved result…</p> : <ErrorBox error={error} />}
      {can("write") && (
        <Card title="Analyse a pull request" sub="Pick an open PR/MR from a connected repository.">
          {integrations.length === 0 ? <Empty title="No repository connected" action={<Link className="btn primary" href="/integrations">Connect a repository</Link>} /> : (
            <div className="form cols">
              <label className="field">Connection<select className="select" value={integration} onChange={(e) => setIntegration(e.target.value)}>{integrations.map((i) => <option key={i.id} value={i.id}>{i.name} ({i.provider})</option>)}</select></label>
              <label className="field">Repository<select className="select" value={repo} onChange={(e) => setRepo(e.target.value)}>{repos.map((r) => <option key={r.full_name}>{r.full_name}</option>)}</select></label>
              <label className="field">Open pull request<select className="select" value={number} onChange={(e) => setNumber(e.target.value)}>{prs.length === 0 && <option value="">No open PRs</option>}{prs.map((p) => <option key={p.number} value={p.number}>#{p.number} {p.title}</option>)}</select></label>
              <button className="btn primary" disabled={busy || !number} onClick={analyse}>{busy ? "Analysing…" : "Analyse"}</button>
            </div>)}
          {ai.run && <div style={{ marginTop: 14 }}><AIProgress run={ai.run} recovering={ai.recovering} onClose={ai.clear} /></div>}
        </Card>)}
      {showingGlobalRows && <p className="tiny muted">No PR analyses are linked to {app?.name ?? "the selected application"}; showing recent analyses across applications. Each report keeps its original application context for risk and follow-up work.</p>}
      <Card title="Analysed pull requests" pad={false}>
        {rows.length === 0 ? <Empty title="No analyses yet" /> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>Pull request</th><th>Application</th><th>Summary</th><th>Risk</th><th>Analysed by</th><th>When</th></tr></thead><tbody>
            {rows.map((a) => <tr key={a.id} className="click" onClick={() => router.push(`/pull-requests?id=${a.id}`)}>
              <td><div className="strong">#{a.external_number}</div><div className="faint tiny">{a.repository}</div></td>
              <td className="tiny muted">{apps.find((candidate) => candidate.id === a.application_id)?.name ?? "Unlinked"}</td>
              <td className="small" style={{ maxWidth: 520 }}>{firstPoint(a.summary).slice(0, 160)}</td>
              <td><Badge>{a.heuristic_risk_level}</Badge> <span className="faint tiny">{a.heuristic_risk_score}/100</span></td>
              <td className="tiny muted">{a.model_provider === "deterministic" ? "PR facts (no LLM)" : `${a.model_provider}`}</td>
              <td className="tiny muted">{ago(a.created_at)}</td></tr>)}
          </tbody></table></div>)}
      </Card>
    </>
  );
}

// ------------------------------------------------------------------------------------------------ detail
const TABS = ["Release plan", "What changed", "Risk & blast radius", "Agent review", "Documents", "Ask"] as const;

function PrDetail({ id }: { id: string }) {
  const { appId } = useApp();
  const [a, setA] = useState<Analysis | null>(null), [plan, setPlan] = useState<Plan | null>(null), [error, setError] = useState("");
  const [tab, setTab] = useState<(typeof TABS)[number]>(() => {
    const t = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("tab") : null;
    return ({ plan: "Release plan", changes: "What changed", risk: "Risk & blast radius", agents: "Agent review", documents: "Documents", ask: "Ask" } as Record<string, (typeof TABS)[number]>)[t ?? ""] ?? "Release plan";
  });
  const planRun = useAIRun();
  const { track } = planRun;
  const loadPlan = useCallback(() => {
    const path = `/assistant/deployment-plan/${id}?application_id=${appId}`;
    return track((h) => api<Plan>(path, { headers: h }), async () => api<Plan>(path)).then(setPlan).catch((e) => setError(errorText(e)));
  }, [id, appId, track]);
  useEffect(() => { api<Analysis>(`/change-intelligence/${id}`).then(setA).catch((e) => setError(errorText(e))); void loadPlan(); }, [id, loadPlan]);
  if (!a) return <><ErrorBox error={error} /><Empty title="Loading pull request…" /></>;
  return (
    <>
      <div className="row tiny"><Link href="/pull-requests">Pull requests</Link><span className="faint">/</span><span className="muted">#{a.external_number}</span></div>
      <PageHead title={`#${a.external_number} · ${a.repository}`} sub={firstPoint(a.summary)}
        actions={<>{plan && <Badge>{plan.decision.replace(/_/g, " ")}</Badge>}<Badge>{`${plan?.risk.level ?? a.heuristic_risk_level} risk`}</Badge><a className="btn sm" href={a.external_url} target="_blank" rel="noreferrer">Open PR</a></>} />
      <ErrorBox error={error} />
      <div className="tabs">{TABS.map((t) => <button key={t} className={`tab ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>{t}</button>)}</div>
      {tab === "Release plan" && (plan ? <ReleasePlan plan={plan} reload={loadPlan} analysisId={id} /> : <AIProgress run={planRun.run} recovering={planRun.recovering} />)}
      {tab === "What changed" && <WhatChanged a={a} />}
      {tab === "Risk & blast radius" && <Risk analysisId={id} applicationId={a.application_id ?? appId} analysis={a} plan={plan} />}
      {tab === "Agent review" && <AgentReview analysisId={id} />}
      {tab === "Documents" && <Documents analysisId={id} applicationId={a.application_id ?? null} plan={plan} reload={loadPlan} />}
      {tab === "Ask" && <Card><AskBox applicationId={a.application_id ?? appId} analysisId={id} compact suggestions={[`How should we deploy PR #${a.external_number}?`, `What must be fixed in PR #${a.external_number}?`, `What could PR #${a.external_number} break?`, "Have we had incidents in these services before?"]} /></Card>}
    </>
  );
}

function Item({ s, analysisId, pr, generated = false }: { s: PlanItem; analysisId: string; pr: string; generated?: boolean }) {
  return (
    <>
      <div className="list-item" style={{ display: "block" }}>
        <div className="row between"><span className="strong">{s.title}</span><div className="row" style={{ gap: 6 }}>
          {!generated && (s.severity === "warning" ? <AddTaskButton draft={{ title: "Address: " + s.title, detail: [s.problem, "How to fix: " + s.fix.join(" Or: "), "Verify: " + s.verify.join("; ")].join("\n"), source_kind: "release_plan", source_id: analysisId, source_label: pr + " release plan", link: "/pull-requests?id=" + analysisId + "&tab=plan", priority: "P2" }} label="Track" /> : <span className="tiny faint">tracked as task</span>)}
          <Badge tone={generated || s.source === "ai" || s.ai_reviewed ? "accent" : "neutral"}>{generated ? "AI summary" : s.source === "ai" ? "found by AI" : s.ai_reviewed ? "PR fact · AI reviewed" : "rule"}</Badge>
          <Badge tone={s.severity === "blocker" ? "bad" : s.severity === "prerequisite" ? "warn" : "neutral"}>{s.severity}</Badge></div></div>
        <div className="muted small" style={{ marginTop: 4 }}>{s.problem}</div>
        <div className="grid g2" style={{ marginTop: 10, gap: 12 }}>
          <div><div className="tiny faint strong">HOW TO FIX</div><ul className="small" style={{ margin: "4px 0", paddingLeft: 18 }}>{s.fix.map((f, i) => <li key={i}>{f}</li>)}</ul></div>
          <div><div className="tiny faint strong">HOW TO VERIFY</div><ul className="small" style={{ margin: "4px 0", paddingLeft: 18 }}>{s.verify.map((f, i) => <li key={i}>{f}</li>)}</ul></div>
        </div>
        <div className="tiny faint mono" style={{ marginTop: 6 }}>{generated ? s.ai_explanation_model : s.file}{!generated && s.fact ? " · fact " + s.fact : ""}</div>
      </div>
      {!generated && s.ai_explanation && <Item generated analysisId={analysisId} pr={pr} s={{ ...s, title: "AI review: " + s.title, problem: s.ai_explanation, fix: s.ai_fix ?? [], verify: s.ai_verify ?? [] }} />}
    </>
  );
}

type Sim = { baseline_rpm: number; gates: { service: string; baseline: { error_rate: number; p95_ms: number | null; rpm: number } | null; thresholds?: { error_rate_max: number; p95_ms_max: number; client_error_rate_max: number }; note?: string }[]; stages: { step: number; traffic_percent: number; hold_minutes: number; requests_exposed: number; worst_case_failed_requests: number; note: string }[] };

function ReleasePlan({ plan, reload, analysisId }: { plan: Plan; reload: () => void; analysisId: string }) {
  const { can, appId } = useApp();
  const [sim, setSim] = useState<Sim | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const ai = useAIRun();
  const tone = plan.decision === "blocked" ? "bad" : plan.decision === "ready" ? "good" : "warn";
  const simulate = async () => { setBusy(true); try { setSim(await ai.track((h) => post<Sim>(`/operations/simulate/${analysisId}`, undefined, h), async () => post<Sim>(`/operations/simulate/${analysisId}`))); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const generate = async () => { setBusy(true); try { await ai.track((h) => post(`/assistant/documents/required/${analysisId}`, undefined, h), async () => undefined); reload(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const tasks = (plan as Plan & { tasks?: { open: number; auto_closed: number } }).tasks;
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className={`card card-pad`} style={{ borderColor: `var(--${tone})`, background: `var(--${tone}-soft)` }}>
        <div className="row between wrap"><div><div className="tiny strong" style={{ color: `var(--${tone})` }}>RELEASE DECISION · {plan.decision.replace(/_/g, " ").toUpperCase()}</div><div style={{ fontSize: 16, fontWeight: 600, marginTop: 4 }}>{plan.summary}</div>
          {plan.ai_summary?.text && <div style={{ marginTop: 8, maxWidth: 860 }}><Points text={plan.ai_summary.text} /><div className="tiny faint" style={{ marginTop: 4 }}>{plan.ai_summary.note}</div></div>}
          <div className="row wrap" style={{ gap: 6, marginTop: 8 }}><Badge tone={plan.decided_by === "ai" ? "accent" : "neutral"}>{plan.decided_by === "ai" ? "decided by AI investigation" : "decided by ChangeRadar's checks"}</Badge>
            {plan.verdict?.needs_human && <Badge tone="warn">needs a human check</Badge>}
            {plan.investigation && <span className="tiny faint">{plan.investigation.reused ? "reused for this PR version · 0 model calls" : `${plan.investigation.model} · ${plan.investigation.calls} call(s), ${plan.investigation.steps} tool call(s), ~${plan.investigation.est_tokens ?? 0} tokens`}</span>}</div>
          {plan.verdict?.safety_notes?.map((n, i) => <div key={i} className="tiny" style={{ marginTop: 4, color: "var(--warn)" }}>{n}</div>)}</div>
          <div className="row"><Badge tone="accent">{plan.strategy.replace("_", "/")}{plan.feature_flag ? " + feature flag" : ""}</Badge><Badge tone="neutral">{`risk ${plan.risk.score}/100`}</Badge></div></div>
      </div>
      <Card title="AI review" sub={plan.investigation?.model ? "PR investigation by " + plan.investigation.model : "PR investigation status"}>
        {plan.verdict ? <div className="stack" style={{ gap: 8 }}>
          <div className="small"><b>Decision:</b> {plan.verdict.decision_reason}</div>
          {plan.ai_summary?.text && <Points text={plan.ai_summary.text} />}
          <div className="small"><b>Confidence:</b> {fmt(plan.verdict.confidence * 100, 0, "%")} {plan.verdict.needs_human ? "· human review needed" : ""}</div>
          {plan.verdict.unproven && plan.verdict.unproven.length > 0 && <div className="small"><b>Unverified concerns</b><ul style={{ margin: "4px 0", paddingLeft: 18 }}>{plan.verdict.unproven.map((u, i) => <li key={i}>{u.what} ({u.why})</li>)}</ul></div>}
          <div className="tiny muted">See “Fix before releasing” below for the actions and verification steps.</div>
        </div> : <div className="small muted">No AI investigation verdict is available for this analysis. {plan.ai_review?.unavailable_reason || "The release plan uses the available checks."}</div>}
      </Card>
      <ErrorBox error={error} />
      {ai.run && <AIProgress run={ai.run} recovering={ai.recovering} onClose={ai.clear} />}
      {tasks && (tasks.open > 0 || tasks.auto_closed > 0) && <div className="note small row between wrap"><span>{tasks.open} open task{tasks.open === 1 ? "" : "s"} track this plan&apos;s blockers, prerequisites and missing documents{tasks.auto_closed ? ` · ${tasks.auto_closed} closed because the latest analysis no longer reports them` : ""}.</span><Link className="btn sm" href={`/tasks?source_id=${encodeURIComponent(analysisId)}`}>Open tasks</Link></div>}
      <div className="row" style={{ justifyContent: "flex-end" }}><RecordOutcomeButton analysisId={analysisId} /></div>
      <div className="grid g3">
        <Card className="span2" title="Fix before releasing" sub={<>Issues found in this PR, each with a fix and a way to verify it. {plan.decided_by === "ai" && plan.investigation
            ? `Found by the AI investigation (${plan.investigation.model ?? "model"}) and checked against ChangeRadar's facts.`
            : plan.ai_review?.ran
            ? `AI review (${plan.ai_review.model}): ${plan.ai_review.model_findings ?? 0} model finding(s), ${plan.ai_review.verified} verified, ${plan.ai_review.unconfirmed} unproven, ${plan.ai_review.rejected} rejected, ${plan.ai_review.duplicate_rule_findings ?? 0} already covered by rules, ${plan.ai_review.parse_failures ?? 0} parse failure(s). ${plan.ai_review.response_status === "no_findings" ? "The model returned a valid empty findings list." : plan.ai_review.response_status === "parse_failed" ? "The model response could not be parsed; zero findings is inconclusive." : plan.ai_review.response_status === "partial_parse_failure" ? "Some batch responses could not be parsed; the result is incomplete." : ""}`
            : `AI review did not run (${plan.ai_review?.unavailable_reason ?? "model unavailable"}) - rule-based checks only.`}
          {plan.ai_review?.candidate_files
            ? ` Reviewed ${plan.ai_review.reviewed_files ?? 0}/${plan.ai_review.candidate_files} dependent files${plan.ai_review.failed_batches ? `; ${plan.ai_review.failed_batches} batch(es) failed` : ""}.`
            : ""}</>} pad={false}>
          {plan.blockers.length + plan.prerequisites.length + plan.solutions.length === 0 ? <Empty title="Nothing to fix">No blocking issue, prerequisite or warning was found in this PR&apos;s facts.</Empty> :
            <div className="list">{[...plan.blockers, ...plan.prerequisites, ...plan.solutions].map((s, i) => <Item key={i} s={s} analysisId={analysisId} pr={plan.pr} />)}</div>}
        </Card>
        <div className="stack" style={{ gap: 16 }}>
          {plan.verdict && <Card title={`Risk · ${plan.risk.level}`} sub={plan.risk.rules_level && plan.risk.rules_level !== plan.risk.level ? `ChangeRadar's checks rate it ${plan.risk.rules_level}` : undefined}>
            <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{(plan.risk.reasons ?? []).map((r, i) => <li key={i}>{r}</li>)}</ul></Card>}
          {plan.verdict && plan.verdict.blast_radius.length > 0 && <Card title="Blast radius" sub="Who is affected, and the line that proves it.">
            {plan.verdict.blast_radius.map((b, i) => <div key={i} className="small" style={{ marginBottom: 8 }}>
              <div className="row" style={{ gap: 6 }}><span className="strong">{b.service}</span><Badge tone={b.impact === "breaks" ? "bad" : b.impact === "degraded" ? "warn" : "good"}>{b.impact}</Badge></div>
              <div className="muted tiny">{b.reason}</div>{b.file && <div className="tiny faint mono">{b.file}{b.line ? `:${b.line}` : ""}</div>}</div>)}</Card>}
          {appId && <TimingCard appId={appId} analysisId={analysisId} />}
          {plan.verdict?.rollout?.watch && plan.verdict.rollout.watch.length > 0 && <Card title="Watch during rollout"><ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{plan.verdict.rollout.watch.map((w, i) => <li key={i}>{w}</li>)}</ul></Card>}
          {plan.verdict?.unproven && plan.verdict.unproven.length > 0 && <Card title="Not proven — please check" sub="The analysis raised these but could not show the proof in the code."><ul className="tiny" style={{ margin: 0, paddingLeft: 18 }}>{plan.verdict.unproven.map((u, i) => <li key={i}>{u.what} <span className="faint">({u.why})</span></li>)}</ul></Card>}
          <Card title="Why this strategy"><ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{plan.reasons.map((r, i) => <li key={i}>{r.reason} <span className="faint tiny">({r.evidence})</span></li>)}</ul></Card>
          <Card title="Deploy order"><div className="steps">{plan.deploy_order.map((o) => <div key={o.step} className="step"><span className="step-dot">{o.step}</span><span className="small">{o.action}</span></div>)}</div></Card>
        </div>
      </div>
      <div className="grid g2">
        <Card title="Rollout and gates" sub="Advance only when every gate holds." actions={<button className="btn sm" onClick={simulate} disabled={busy}>Simulate with live baseline</button>} pad={false}>
          <table className="table"><thead><tr><th>Step</th><th>Traffic</th><th>Hold</th><th>Gates</th></tr></thead><tbody>
            {plan.rollout.map((s) => <tr key={s.step}><td>{s.step}</td><td className="strong">{s.traffic_percent}%</td><td>{s.hold_minutes} min</td><td className="small">{s.gates.map((g, i) => <div key={i}>{g}</div>)}</td></tr>)}
          </tbody></table>
          {sim && <div className="card-body" style={{ borderTop: "1px solid var(--border)" }}>
            <div className="strong small">Simulation · baseline {fmt(sim.baseline_rpm, 1)} requests/min</div>
            <table className="table" style={{ marginTop: 8 }}><thead><tr><th>Service</th><th>Baseline</th><th>Gate thresholds</th></tr></thead><tbody>
              {sim.gates.map((g) => <tr key={g.service}><td>{g.service}</td><td className="small">{g.baseline ? `${g.baseline.error_rate}% errors · p95 ${fmt(g.baseline.p95_ms, 0)} ms` : "—"}</td><td className="small">{g.thresholds ? `errors ≤ ${g.thresholds.error_rate_max}% · p95 ≤ ${g.thresholds.p95_ms_max} ms · 4xx ≤ ${g.thresholds.client_error_rate_max}%` : g.note}</td></tr>)}
            </tbody></table>
            <table className="table"><thead><tr><th>Stage</th><th>Requests exposed</th><th>Worst case failing</th></tr></thead><tbody>
              {sim.stages.map((s) => <tr key={s.step}><td>{s.traffic_percent}% for {s.hold_minutes} min</td><td>{s.requests_exposed}</td><td className={s.worst_case_failed_requests ? "tone-bad" : ""}>{s.worst_case_failed_requests}</td></tr>)}
            </tbody></table>
            <div className="tiny faint">{sim.stages[0]?.note}</div>
          </div>}
        </Card>
        <div className="stack" style={{ gap: 16 }}>
          <Card title="Rollback plan"><dl className="kv"><dt>Trigger</dt><dd>{plan.rollback.trigger}</dd><dt>Roll back to</dt><dd>{plan.rollback.target_version}</dd><dt>Steps</dt><dd>{[...plan.rollback.steps, ...plan.rollback.data].map((s, i) => <div key={i}>{s}</div>)}</dd></dl></Card>
          <Card title="Documents this release needs" actions={can("write") && plan.documents_required.some((d) => !d.document_id) && <button className="btn sm primary" onClick={generate} disabled={busy}>Generate missing</button>} pad={false}>
            <div className="list">{plan.documents_required.map((d) => <div key={d.doc_type} className="list-item"><div style={{ flex: 1 }}><div className="strong small">{d.doc_type.replace(/_/g, " ")}</div><div className="tiny muted">{d.reason}</div></div>{d.document_id ? <Badge tone="good">ready</Badge> : <Badge tone="warn">missing</Badge>}</div>)}</div>
          </Card>
          <Card title="Relevant history">{plan.history.length === 0 ? <span className="muted small">No previous incidents, failed deployments or matching runbooks for these services.</span> :
            <div className="stack small">{plan.history.map((h, i) => <div key={i} className="row" style={{ alignItems: "flex-start" }}><Badge>{h.type}</Badge><span>{h.text}</span></div>)}</div>}</Card>
        </div>
      </div>
      <Card title="Pre-deployment checklist" sub="Blockers and prerequisites are already tracked as tasks; add any other check you want to track." pad={false}>
        <div className="list">{plan.pre_deploy_checks.map((c, i) => <div key={i} className="list-item"><span className="small" style={{ flex: 1 }}>{c}</span>
          <AddTaskButton draft={{ title: c, source_kind: "release_plan", source_id: analysisId, source_label: `${plan.pr} checklist`, link: `/pull-requests?id=${analysisId}&tab=plan`, priority: "P2" }} label="Track" /></div>)}</div>
      </Card>
    </div>
  );
}

/** Model text arrives as "- point" lines: show those as a list, anything else as a paragraph. */
export function Points({ text, className = "small" }: { text?: string | null; className?: string }) {
  if (!text) return null;
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (lines.length && lines.every((l) => l.startsWith("- "))) return <ul className={className} style={{ margin: 0, paddingLeft: 18 }}>{lines.map((l, i) => <li key={i} style={{ marginBottom: 3 }}>{l.slice(2)}</li>)}</ul>;
  return <p className={className} style={{ margin: 0, whiteSpace: "pre-line" }}>{text}</p>;
}

const firstPoint = (text?: string | null) => (text ?? "").split("\n").map((l) => l.replace(/^- /, "").trim()).find(Boolean) ?? "";

function WhatChanged({ a }: { a: Analysis }) {
  const facts = a.evidence.filter((e) => e.type === "pr_fact") as { kind: string; file: string; detail: string; id?: string }[];
  const fileAccounting = a.evidence.find((e) => e.type === "file_accounting") as {
    breakage_files_fetched?: number; breakage_files_considered?: number; breakage_files_attempted?: number;
    ai_review_files_submitted?: number; ai_review_files_reviewed?: number;
    main_prompt_unique_files?: number; main_prompt_changed_files?: number;
    main_prompt_dependent_files?: number; main_prompt_test_files?: number; main_prompt_calls?: number; main_llm_call_succeeded?: boolean;
  } | undefined;
  const groups = facts.reduce<Record<string, typeof facts>>((acc, f) => { (acc[f.kind] ??= []).push(f); return acc; }, {});
  const investigationMeta = (a.evidence.find((e) => e.type === "ai_verdict") as { meta?: { triage?: string; calls?: number; steps?: number; est_tokens?: number; reused?: boolean } } | undefined)?.meta;
  return (
    <div className="grid g3">
      <div className="stack span2" style={{ gap: 16 }}>
        <Card title="Summary"><Points text={a.summary} className="" />{a.semantic_change && <div style={{ marginTop: 10 }}><div className="tiny strong faint" style={{ marginBottom: 4 }}>WHAT CHANGED</div><Points text={a.semantic_change} /></div>}</Card>
        <Card title={`Facts extracted from this PR (${facts.length})`} sub="Every statement ChangeRadar makes about this PR is based on one of these." pad={false}>
          {Object.entries(groups).map(([kind, rows]) => <div key={kind} style={{ borderBottom: "1px solid var(--border)" }}>
            <div className="card-body" style={{ paddingBottom: 4 }}><Badge tone="accent">{kind.replace(/_/g, " ")}</Badge></div>
            <div className="list">{rows.map((f, i) => <div key={i} className="list-item"><div style={{ flex: 1 }}><div className="small">{f.detail}</div><div className="tiny faint mono">{f.file}{f.id ? ` · ${f.id}` : ""}</div></div></div>)}</div>
          </div>)}
        </Card>
      </div>
      <div className="stack" style={{ gap: 16 }}>
        <Card title="Affected components">{a.affected_components.map((c, i) => <div key={i} className="small" style={{ marginBottom: 6 }}><span className="strong">{c.component_name}</span><div className="muted tiny">{c.reason}</div></div>)}</Card>
        <Card title="Tests to add"><ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{a.test_recommendations.map((t, i) => <li key={i}>{t}</li>)}</ul></Card>
        {a.open_questions.length > 0 && <Card title="Open questions"><ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{a.open_questions.map((t, i) => <li key={i}>{t}</li>)}</ul></Card>}
        <Card title="How this was analysed"><dl className="kv small"><dt>Engine</dt><dd>{a.model_provider === "deterministic" ? "PR facts (model unavailable)" : a.model_provider === "investigator" ? `AI investigation · ${a.model_name}` : `${a.model_provider} · ${a.model_name}`}</dd>{investigationMeta && <><dt>Investigation</dt><dd>{investigationMeta.reused ? "reused for this PR version (0 model calls)" : `${investigationMeta.triage} · ${investigationMeta.calls} model call(s), ${investigationMeta.steps} tool call(s), ~${investigationMeta.est_tokens ?? 0} tokens`}</dd></>}<dt>Confidence</dt><dd>{fmt(a.confidence * 100, 0, "%")}</dd>{fileAccounting && <><dt>Breakage files fetched</dt><dd>{fileAccounting.breakage_files_fetched ?? 0} source files ({fileAccounting.breakage_files_attempted ?? 0} fetch attempts, {fileAccounting.breakage_files_considered ?? 0} candidates found)</dd><dt>Dependent files sent to AI review</dt><dd>{fileAccounting.ai_review_files_submitted ?? 0} ({fileAccounting.ai_review_files_reviewed ?? 0} reviewed successfully)</dd><dt>Files in main PR analysis prompt</dt><dd>{fileAccounting.main_prompt_unique_files ?? 0} unique across {fileAccounting.main_prompt_calls ?? 1} main call(s) ({fileAccounting.main_llm_call_succeeded === false ? "LLM call failed; deterministic fallback used" : "LLM call succeeded"}) · {fileAccounting.main_prompt_changed_files ?? 0} changed, {fileAccounting.main_prompt_dependent_files ?? 0} dependent, {fileAccounting.main_prompt_test_files ?? 0} test files</dd></>}</dl>{a.limitations.length > 0 && <ul className="tiny muted" style={{ paddingLeft: 16 }}>{a.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>}</Card>
      </div>
    </div>
  );
}

type Assessment = { id: string; change_analysis_id: string; risk_score: number; risk_level: string; confidence: number; dimensions: Record<string, { score: number; explanation?: string; rationale?: string; source?: string; weight?: number; available?: boolean } | number>; affected_components: { component_name?: string; name?: string; depth?: number; relationship?: string; confidence?: number }[]; evidence?: Record<string, unknown>[]; limitations: string[]; created_at: string };

function Risk({ analysisId, applicationId, analysis, plan }: { analysisId: string; applicationId?: string | null; analysis: Analysis; plan: Plan | null }) {
  const { can } = useApp();
  const [r, setR] = useState<Assessment | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState(""), [loaded, setLoaded] = useState(false);
  const ai = useAIRun();
  const assessmentQuery = applicationId ? `/risk-intelligence/assessments?application_id=${applicationId}&limit=100` : "/risk-intelligence/assessments?limit=100";
  useEffect(() => { api<Assessment[]>(assessmentQuery).then((rows) => { setR(rows.find((x) => x.change_analysis_id === analysisId) ?? null); setLoaded(true); }).catch((e) => { setError(errorText(e)); setLoaded(true); }); }, [analysisId, assessmentQuery]);
  const run = async () => {
    setBusy(true);
    try {
      setR(await ai.track(
        (h) => post<Assessment>("/risk-intelligence/assessments", { change_analysis_id: analysisId }, h),
        async () => {
          const rows = await api<Assessment[]>(assessmentQuery);
          const saved = rows.find((row) => row.change_analysis_id === analysisId);
          if (!saved) throw new Error("Risk assessment completed, but its saved result could not be found.");
          return saved;
        },
      ));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  if (!loaded) return <Empty title="Loading…" />;
  if (!r) return <Card><Empty title="Not assessed yet">Traverses the dependency graph from the changed components and scores risk dimensions.{can("write") && <div style={{ marginTop: 10 }}><button className="btn primary" onClick={run} disabled={busy}>{busy ? "Assessing…" : "Run risk assessment"}</button></div>}</Empty>{ai.run && <AIProgress run={ai.run} recovering={ai.recovering} />}<ErrorBox error={error} /></Card>;
  const tone = r.risk_level === "Low" ? "good" : (r.risk_level === "Medium" || r.risk_level === "Moderate") ? "warn" : "bad";
  const aiRisk = r.evidence?.find((item) => item.type === "ai_assessment" && item.section === "risk_blast_radius") as { mode?: string; model?: string | null; summary?: string } | undefined;
  return (
    <div className="grid g3">
      <Card title="Risk index" sub="An index, not a failure probability. Re-assess uses the saved PR analysis; analyse the PR again to fetch its latest diff." actions={can("write") && <button className="btn sm" onClick={run} disabled={busy}>Re-assess</button>}>
        <div className="row" style={{ gap: 18 }}><Ring value={r.risk_score} tone={tone} size={96} label={String(r.risk_score)} /><div><Badge>{r.risk_level}</Badge><div className="muted small" style={{ marginTop: 6 }}>confidence {fmt(r.confidence * 100, 0, "%")}</div><div className="faint tiny">{ago(r.created_at)}</div></div></div>
      </Card>
      <Card className="span2" title="Dimensions">
        <div className="stack">{Object.entries(r.dimensions).map(([k, v]) => { const d = typeof v === "number" ? { score: v, explanation: "", rationale: "", source: "", available: true, weight: undefined } : v; return (
          <div key={k}><div className="row between small"><span className="strong">{k.replace(/_/g, " ")}</span><span>{d.available === false ? "Unavailable (neutral 50 used)" : d.score}</span></div>{d.available !== false && <div className="bar"><i style={{ width: `${Math.min(100, d.score)}%`, background: d.score >= 70 ? "var(--bad)" : d.score >= 40 ? "var(--warn)" : "var(--good)" }} /></div>}{(d.rationale || d.explanation) && <div className="tiny muted" style={{ marginTop: 3 }}>{d.rationale || d.explanation}</div>}{d.source && <div className="tiny faint">Source: {d.source}{d.weight != null ? ` ? Weight: ${Math.round(d.weight * 100)}%` : ""}</div>}</div>); })}</div>
      </Card>
      <Card className="span3" title="AI risk interpretation" sub={aiRisk?.mode === "llm" ? `Generated by ${aiRisk.model ?? "the configured model"}; score remains a deterministic index.` : "The AI explanation was unavailable for this assessment."}>
        <p className="small">{aiRisk?.summary ?? "Re-run the assessment to request an AI interpretation of the graph, PR facts, and risk dimensions."}</p>
      </Card>
      {r.limitations?.length > 0 && <Card className="span3" title="Assessment limitations"><ul className="small muted">{r.limitations.map((item, i) => <li key={i}>{item}</li>)}</ul></Card>}
      <Card className="span3" title="Blast radius" sub="PR-mapped components and downstream dependents, with available AI impact assessments.">
        <BlastRadius analysis={analysis} applicationId={applicationId} dependents={r.affected_components} verdict={plan?.verdict?.blast_radius} evidence={r.evidence} />
        {r.affected_components.length > 0 && <details style={{ marginTop: 18 }}><summary className="small strong" style={{ cursor: "pointer" }}>Dependency details ({r.affected_components.length})</summary>
          <div className="table-wrap"><table className="table"><thead><tr><th>Component</th><th>Depth</th><th>Relationship</th><th>Confidence</th></tr></thead><tbody>{r.affected_components.map((c, i) => <tr key={i}><td>{c.component_name ?? c.name}</td><td>{c.depth ?? "?"}</td><td className="small muted">{c.relationship ?? "?"}</td><td>{c.confidence != null ? fmt(c.confidence * 100, 0, "%") : "?"}</td></tr>)}</tbody></table></div></details>}
      </Card>
    </div>
  );
}

type Run = { id: string; status: string; mode: string; overall_summary: string; specialist_results: Record<string, { summary: string; findings: string[]; recommendations: string[]; confidence: number }>; recommendations: { specialist: string; recommendation: string }[]; decision: string | null; decided_by: string | null; decision_comment: string | null; error: string | null; change_analysis_id: string; created_at: string; completed_specialists: string[]; checkpoint?: { completed_specialists: string[]; pending_nodes: string[] } };

function AgentReview({ analysisId }: { analysisId: string }) {
  const { can, user } = useApp();
  const [run, setRun] = useState<Run | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState(""), [comment, setComment] = useState("");
  useEffect(() => {
    let cancelled = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    setRun(null);
    setError("");
    const load = async () => {
      try {
        const rows = await api<Run[]>(`/release-intelligence/runs?change_analysis_id=${encodeURIComponent(analysisId)}`);
        if (cancelled) return;
        if (rows.length === 0) { setRun(null); return; }
        const latest = await api<Run>(`/release-intelligence/runs/${rows[0].id}`);
        if (!cancelled) { setRun(latest); setError(""); }
      } catch (e) {
        if (!cancelled) { setError(errorText(e)); retry = setTimeout(load, 1500); }
      }
    };
    void load();
    return () => { cancelled = true; if (retry) clearTimeout(retry); };
  }, [analysisId]);
  const runId = run?.id;
  const isRunning = run?.status === "running";
  useEffect(() => {
    if (!runId || !isRunning) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const latest = await api<Run>(`/release-intelligence/runs/${runId}`);
        if (cancelled) return;
        setRun(latest);
        setError("");
        if (latest.status === "running") timer = setTimeout(refresh, 1000);
      } catch (e) {
        if (!cancelled) { setError(errorText(e)); timer = setTimeout(refresh, 2000); }
      }
    };
    timer = setTimeout(refresh, 1000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [runId, isRunning]);
  const act = async (fn: () => Promise<Run>) => {
    const previous = run;
    setBusy(true); setError("");
    try {
      setRun(await fn());
    } catch (e) {
      try {
        const rows = await api<Run[]>(`/release-intelligence/runs?change_analysis_id=${encodeURIComponent(analysisId)}`);
        const latest = rows[0] ? await api<Run>(`/release-intelligence/runs/${rows[0].id}`) : null;
        const changed = latest && (!previous || latest.id !== previous.id || latest.status !== previous.status
          || latest.decision !== previous.decision || latest.created_at !== previous.created_at);
        if (latest && changed) {
          setRun(latest);
          setError(latest.error ?? "");
          return;
        }
        setError(errorText(e));
      } catch (recoveryError) {
        setError(`${errorText(e)} Could not refresh the review status: ${errorText(recoveryError)}`);
      }
    } finally { setBusy(false); }
  };
  return (
    <div className="stack" style={{ gap: 16 }}>
      <Card title="Multi-agent release review" sub="Six specialists (code, dependency, history, risk, testing, release strategy) review this PR in parallel; the run then waits for a human decision. Runs survive restarts."
        actions={can("write") && <button className="btn primary sm" disabled={busy || run?.status === "running"} onClick={() => act(() => post<Run>(`/release-intelligence/analyze/${analysisId}`, { require_approval: true }))}>{run?.status === "running" ? "Review running…" : run ? "Run again" : "Start review"}</button>}>
        {!run ? <span className="muted small">No review yet.</span> : <div className="stack">
          <div className="row wrap"><Badge>{run.status.replace(/_/g, " ")}</Badge><span className="tiny faint">{run.mode} · {ago(run.created_at)}</span>{run.checkpoint && <span className="tiny faint">checkpoint: {run.checkpoint.completed_specialists.length}/6 specialists</span>}</div>
          {run.overall_summary && <p className="small" style={{ whiteSpace: "pre-line" }}>{run.overall_summary}</p>}
          {run.error && <div className="error">{run.error}</div>}
          {(run.status === "failed" || run.status === "interrupted") && can("write") && <button className="btn" onClick={() => act(() => post<Run>(`/release-intelligence/runs/${run.id}/resume`))}>Resume from checkpoint</button>}
          {run.status === "awaiting_approval" && can("write") && <div className="stack"><textarea className="textarea" placeholder="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} />
            <div className="row">{["approved", "changes_requested", "rejected"].map((d) => <button key={d} className={`btn ${d === "approved" ? "primary" : d === "rejected" ? "danger" : ""}`} disabled={busy} onClick={() => act(() => post<Run>(`/release-intelligence/runs/${run.id}/decision`, { decision: d, reviewer: user?.email ?? "local", comment }))}>{d.replace("_", " ")}</button>)}</div></div>}
          {run.decision && <div className="note small">Decision: <b>{run.decision.replace("_", " ")}</b> by {run.decided_by}{run.decision_comment ? ` — “${run.decision_comment}”` : ""}</div>}
        </div>}
        <ErrorBox error={error} />
      </Card>
      {run && <div className="grid g3">{Object.entries(run.specialist_results ?? {}).map(([k, v]) => (
        <Card key={k} title={`${k} specialist`} sub={`confidence ${fmt(v.confidence * 100, 0, "%")}`}><p className="small">{v.summary}</p>
          {v.findings?.length > 0 && <><div className="tiny faint strong" style={{ marginTop: 8 }}>FINDINGS</div><ul className="small" style={{ paddingLeft: 16, margin: "4px 0" }}>{v.findings.slice(0, 5).map((f, i) => <li key={i}>{f}</li>)}</ul></>}
          {v.recommendations?.length > 0 && <><div className="tiny faint strong">RECOMMENDATIONS</div><div className="stack" style={{ gap: 6, marginTop: 4 }}>{v.recommendations.slice(0, 4).map((f, i) => <div key={i} className="row between" style={{ alignItems: "flex-start", gap: 8 }}><span className="small">{f}</span>
            <AddTaskButton draft={{ title: f, source_kind: "agent_review", source_id: analysisId, source_label: `${k} specialist`, link: `/pull-requests?id=${analysisId}&tab=agents`, priority: "P2" }} label="Track" /></div>)}</div></>}
        </Card>))}</div>}
    </div>
  );
}

type KnowledgeDocument = { id: string; title: string; source_type: string; application_id: string | null; indexing_status: string; content?: string };

function Documents({ analysisId, applicationId, plan, reload }: { analysisId: string; applicationId: string | null; plan: Plan | null; reload: () => void }) {
  const { can } = useApp();
  const [docs, setDocs] = useState<DocRow[]>([]), [open, setOpen] = useState<DocRow | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const load = useCallback(() => api<DocRow[]>(`/assistant/documents?analysis_id=${analysisId}`).then(setDocs).catch((e) => setError(errorText(e))), [analysisId]);
  const [knowledge, setKnowledge] = useState<KnowledgeDocument[]>([]);
  const [knowledgeOpen, setKnowledgeOpen] = useState<KnowledgeDocument | null>(null);
  const [knowledgeFilter, setKnowledgeFilter] = useState("");
  const [knowledgeLimit, setKnowledgeLimit] = useState(20);
  const [knowledgeLoading, setKnowledgeLoading] = useState(true);
  const [knowledgeError, setKnowledgeError] = useState("");
  const loadKnowledge = useCallback(async () => {
    const params = new URLSearchParams({ limit: "500" });
    if (applicationId) params.set("application_id", applicationId);
    setKnowledgeLoading(true); setKnowledgeError("");
    try { setKnowledge(await api<KnowledgeDocument[]>("/knowledge/documents?" + params.toString())); }
    catch (e) { setKnowledgeError(errorText(e)); }
    finally { setKnowledgeLoading(false); }
  }, [applicationId]);
  const ai = useAIRun({ kinds: ["document"], applicationId: applicationId, onFinished: () => { void load(); void loadKnowledge(); reload(); } });
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setKnowledge([]); setKnowledgeOpen(null); void loadKnowledge(); }, [loadKnowledge]);
  const make = async (doc_type: string) => {
    setBusy(true);
    const existingIds = new Set(docs.filter((doc) => doc.doc_type === doc_type).map((doc) => doc.id));
    try {
      const d = await ai.track(
        (h) => post<DocRow>("/assistant/documents", { doc_type, analysis_id: analysisId }, h),
        async () => {
          const saved = await api<DocRow[]>(`/assistant/documents?analysis_id=${analysisId}`);
          const created = saved.find((doc) => doc.doc_type === doc_type && !existingIds.has(doc.id));
          if (!created) throw new Error("Document generation completed, but the new document could not be found.");
          return api<DocRow>(`/assistant/documents/${created.id}`);
        },
      );
      setKnowledgeOpen(null); setOpen(d); await Promise.all([load(), loadKnowledge()]); reload();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const view = async (d: DocRow) => { setKnowledgeOpen(null); setOpen(await api<DocRow>(`/assistant/documents/${d.id}`)); };
  const generatedKnowledgeIds = new Set(docs.map((d) => d.knowledge_document_id).filter(Boolean));
  const visibleKnowledge = knowledge.filter((d) => !generatedKnowledgeIds.has(d.id) &&
    (d.title + " " + d.id).toLowerCase().includes(knowledgeFilter.toLowerCase()));
  const viewKnowledge = async (d: KnowledgeDocument) => {
    setKnowledgeError("");
    try {
      const params = new URLSearchParams();
      if (applicationId) params.set("application_id", applicationId);
      const suffix = params.toString() ? "?" + params.toString() : "";
      const item = await api<KnowledgeDocument>("/knowledge/documents/" + encodeURIComponent(d.id) + suffix);
      setOpen(null); setKnowledgeOpen(item);
    } catch (e) { setKnowledgeError(errorText(e)); }
  };
  const downloadKnowledge = () => {
    if (!knowledgeOpen?.content) return;
    const url = URL.createObjectURL(new Blob([knowledgeOpen.content], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url;
    link.download = (knowledgeOpen.title.replace(/[^a-z0-9_-]+/gi, "-").slice(0, 80) || "knowledge-document") + ".txt";
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <div className="stack" style={{ gap: 16 }}>
        {can("write") && <Card title="Generate" sub="Built from this PR's facts, plan and history; added to Knowledge.">
          <div className="stack">{["deployment_plan", "release_notes", "rollback_runbook", "test_plan", "risk_report"].map((t) => <button key={t} className="btn" disabled={busy} onClick={() => make(t)}>{t.replace(/_/g, " ")}{plan?.documents_required.some((d) => d.doc_type === t) ? " · required" : ""}</button>)}</div>
        </Card>}
        {ai.run && <AIProgress run={ai.run} compact recovering={ai.recovering} onClose={ai.clear} />}
        <Card title="Documents" pad={false}>{docs.length === 0 ? <Empty title="None yet" /> : <div className="list">{docs.map((d) => <div key={d.id} className={`list-item click ${open?.id === d.id ? "selected" : ""}`} onClick={() => view(d)}><div style={{ flex: 1 }}><div className="small strong">{d.doc_type.replace(/_/g, " ")}</div><div className="tiny faint">{ago(d.created_at)} · {d.created_by}</div></div></div>)}</div>}</Card>
        <Card title="Knowledge documents" sub="Documents for this PR's application and shared documents. Browse by title; inclusion does not imply relevance." pad={false}>
          <div className="card-body"><input className="input" placeholder="Filter Knowledge documents" value={knowledgeFilter} onChange={(e) => { setKnowledgeFilter(e.target.value); setKnowledgeLimit(20); }} aria-label="Filter Knowledge documents" /></div>
          {knowledgeLoading ? <div className="card-body small muted">Loading Knowledge documents…</div>
            : visibleKnowledge.length === 0 ? <Empty title="No Knowledge documents">Add documents in Knowledge or change the filter.</Empty>
            : <div className="list">{visibleKnowledge.slice(0, knowledgeLimit).map((d) => <button key={d.id} type="button" className="list-item click" style={{ width: "100%", textAlign: "left", border: 0 }} onClick={() => void viewKnowledge(d)}>
                <div><div className="small strong">{d.title}</div><div className="tiny muted">{d.source_type} · {d.application_id ? "this application" : "shared"} · {d.indexing_status}</div></div>
              </button>)}
              {visibleKnowledge.length > knowledgeLimit && <div className="card-body"><button className="btn sm" onClick={() => setKnowledgeLimit((n) => n + 20)}>Show more ({visibleKnowledge.length - knowledgeLimit})</button></div>}
            </div>}
          {knowledge.length === 500 && <div className="card-body tiny muted">Showing up to 500 most recently updated Knowledge documents.</div>}
        </Card>
        <ErrorBox error={knowledgeError} />
        <ErrorBox error={error} />
      </div>
      <Card className="span2" title={knowledgeOpen?.title ?? open?.title ?? "Preview"} actions={knowledgeOpen ? <button className="btn sm" onClick={downloadKnowledge}>Download text</button> : open && <><a className="btn sm" href={`${API}/assistant/documents/${open.id}/download?format=md`}>Markdown</a><a className="btn sm" href={`${API}/assistant/documents/${open.id}/download?format=docx`}>Word</a></>}>
        {knowledgeOpen?.content ? <Markdown text={knowledgeOpen.content} /> : open?.content_md ? <Markdown text={open.content_md} /> : <span className="muted small">Select or generate a document.</span>}
      </Card>
    </div>
  );
}
