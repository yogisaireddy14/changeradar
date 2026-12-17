"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, errorText, post, type DocRow, type Incident, type IncidentDetail } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { AIProgress, useAIRun } from "@/components/ai-run";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Diff, Empty, ErrorBox, Markdown, Stat, ago, fmt } from "@/components/ui";
import { DecidedBy, PointList, ProofList, Unproven, type AiMeta, type Proof } from "@/components/ai-panel";

type AiInv = { type: "ai_investigation"; decided: boolean; root_cause?: string; category?: string | null; confidence?: number; note?: string | null; reason?: string;
  culprit?: { kind?: string; deployment_version?: string | null; service?: string | null; pr?: number | null }; points?: string[]; evidence?: Proof[]; unproven?: Proof[];
  actions?: { action: string; target: string; why: string }[]; agrees_with_rules?: boolean; meta?: AiMeta };

type Stats = { open: number; total: number; by_severity: Record<string, number>; by_classification: Record<string, number>; mttr_minutes: number | null; mtta_minutes: number | null };
const NEXT: Record<string, string[]> = { open: ["acknowledged", "investigating"], acknowledged: ["investigating", "mitigated"], investigating: ["acknowledged", "mitigated", "resolved"], mitigated: ["resolved", "investigating"], resolved: [] };

export default function Page() { return <Suspense><Incidents /></Suspense>; }

function Incidents() {
  const { appId, can } = useApp();
  const id = useSearchParams().get("id");
  const router = useRouter();
  const [rows, setRows] = useState<Incident[]>([]), [stats, setStats] = useState<Stats | null>(null), [filter, setFilter] = useState("active");
  const [error, setError] = useState(""), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    if (!appId) return;
    try { setRows(await api<Incident[]>(`/incidents?application_id=${appId}${filter === "all" ? "" : `&status=${filter}`}`)); }
    catch (e) { setError(errorText(e)); }
    try { setStats(await api<Stats>(`/incidents/stats?application_id=${appId}`)); }
    catch { /* Stats are supplementary; the incident list remains usable. */ }
  }, [appId, filter]);
  useEffect(() => { void load(); }, [load]);
  const ai = useAIRun({ kinds: ["incident_detection"], applicationId: appId, onFinished: () => { void load(); } });
  const detect = async () => {
    setBusy(true); setMsg(""); setError("");
    try {
      const before = await api<Incident[]>(`/incidents?application_id=${appId}`);
      const previousSeen = new Map(before.map((incident) => [incident.id, incident.last_seen_at]));
      const r = await ai.track(
        (h) => post<{ opened: string[]; updated: string[]; recovered?: boolean }>(`/incidents/detect?application_id=${appId}&window_minutes=15`, undefined, h),
        async () => {
          const current = await api<Incident[]>(`/incidents?application_id=${appId}`);
          return {
            opened: current.filter((incident) => !previousSeen.has(incident.id)).map((incident) => incident.id),
            updated: current.filter((incident) => previousSeen.has(incident.id) && previousSeen.get(incident.id) !== incident.last_seen_at).map((incident) => incident.id),
            recovered: true,
          };
        },
      );
      setMsg(r.recovered
        ? `Scan completed after a connection interruption. Opened ${r.opened.length} incident(s) and updated ${r.updated.length}.`
        : r.opened.length ? `Opened ${r.opened.length} incident(s).` : r.updated.length ? `Updated ${r.updated.length} incident(s).` : "No degradation detected in the last 15 minutes.");
      await load();
      if (r.opened[0]) router.push(`/incidents?id=${r.opened[0]}`);
    }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return (
    <NeedApp>
      <PageHead title="Incidents" sub="Detect degradations from telemetry, find the deployment and PR that caused them, validate root-cause hypotheses against evidence, and fix with an approved rollback or a generated patch."
        actions={can("write") && <button className="btn primary" onClick={detect} disabled={busy}>{busy ? "Scanning…" : "Scan telemetry now"}</button>} />
      <ErrorBox error={error} />{ai.run && <AIProgress run={ai.run} recovering={ai.recovering} onClose={ai.clear} />}{msg && <div className="note">{msg}</div>}
      <div className="grid g4">
        <Stat label="Open" value={stats?.open ?? "–"} tone={stats?.open ? "bad" : "good"} sub={Object.entries(stats?.by_severity ?? {}).map(([k, v]) => `${v} ${k}`).join(" · ") || "none"} />
        <Stat label="MTTA" value={fmt(stats?.mtta_minutes, 0, " min")} sub="first seen → acknowledged" />
        <Stat label="MTTR" value={fmt(stats?.mttr_minutes, 0, " min")} sub="first seen → resolved" />
        <Stat label="Most common cause" value={<span style={{ fontSize: 16 }}>{Object.entries(stats?.by_classification ?? {}).sort((a, b) => b[1] - a[1])[0]?.[0]?.replace(/_/g, " ") ?? "–"}</span>} sub={`${stats?.total ?? 0} incidents total`} />
      </div>
      <div className="grid g3" style={{ alignItems: "start" }}>
        <Card pad={false} title="Incidents" actions={<div className="seg">{["active", "resolved", "all"].map((f) => <button key={f} className={filter === f ? "active" : ""} onClick={() => setFilter(f)}>{f}</button>)}</div>}>
          {rows.length === 0 ? <Empty title={filter === "active" ? "No active incidents" : "None"} /> : <div className="list">{rows.map((i) => (
            <div key={i.id} className={`list-item click ${id === i.id ? "selected" : ""}`} onClick={() => router.push(`/incidents?id=${i.id}`)}>
              <Badge>{i.severity}</Badge><div style={{ flex: 1, minWidth: 0 }}><div className="small strong">{i.title}</div><div className="tiny faint">{i.classification?.replace(/_/g, " ") ?? "unclassified"} · {ago(i.first_seen_at)}</div></div><Badge>{i.status}</Badge>
            </div>))}</div>}
        </Card>
        <div className="span2">{id ? <IncidentView key={id} id={id} onChange={load} /> : <Card><Empty title="Select an incident" /></Card>}</div>
      </div>
    </NeedApp>
  );
}

function IncidentView({ id, onChange }: { id: string; onChange: () => void }) {
  const { can } = useApp();
  const [d, setD] = useState<IncidentDetail | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(""), [note, setNote] = useState(""), [doc, setDoc] = useState<DocRow | null>(null), [openRem, setOpenRem] = useState<string | null>(null);
  const load = useCallback(() => api<IncidentDetail>(`/incidents/${id}`).then(setD).catch((e) => setError(errorText(e))), [id]);
  useEffect(() => { void load(); }, [load]);
  const ai = useAIRun({ kinds: ["incident_investigation", "document", "remediation"], onFinished: () => { void load(); } });
  const act = async (label: string, fn: (h: Record<string, string>) => Promise<unknown>, tracked = false) => {
    setBusy(label); setError("");
    try {
      const existingDocs = new Set(d?.documents.map((item) => item.id) ?? []);
      const recover = async () => {
        if (label !== "pm") return undefined;
        const documents = await api<DocRow[]>(`/assistant/documents?incident_id=${id}`);
        const created = documents.find((item) => !existingDocs.has(item.id));
        if (!created) throw new Error("Postmortem generation completed, but the new document could not be found.");
        return api<DocRow>(`/assistant/documents/${created.id}`);
      };
      const r = tracked ? await ai.track(fn, recover) : await fn({});
      if (r && typeof r === "object" && "content_md" in r) setDoc(r as DocRow);
      await load(); onChange();
    } catch (e) { setError(errorText(e)); } finally { setBusy(""); }
  };
  if (!d) return <Card><Empty title="Loading…" /></Card>;
  return (
    <div className="stack" style={{ gap: 16 }}>
      {ai.run && <AIProgress run={ai.run} recovering={ai.recovering} onClose={ai.clear} />}
      <Card title={d.title} sub={`${d.classification?.replace(/_/g, " ") ?? "unclassified"} · first seen ${new Date(d.first_seen_at).toLocaleString()}${d.owner ? ` · owner ${d.owner}` : ""}`}
        actions={<><Badge>{d.severity}</Badge><Badge>{d.status}</Badge></>}>
        {d.summary?.trim().startsWith("- ") ? <PointList points={d.summary.split("\n").map((l) => l.replace(/^- /, "").trim()).filter(Boolean)} /> : <p className="small">{d.summary}</p>}
        <div className="row wrap" style={{ marginTop: 12 }}>
          {can("write") && NEXT[d.status]?.map((s) => <button key={s} className={`btn sm ${s === "resolved" ? "primary" : ""}`} disabled={!!busy} onClick={() => act(s, () => post(`/incidents/${id}/status`, { status: s }))}>{s === "acknowledged" ? "Acknowledge" : s === "investigating" ? "Re-investigate" : `Mark ${s}`}</button>)}
          {can("write") && <button className="btn sm" disabled={!!busy} onClick={() => act("inv", (h) => post(`/incidents/${id}/investigate`, undefined, h), true)}>{busy === "inv" ? "Investigating…" : "Run investigation"}</button>}
          {can("write") && (d.ticket_ref ? <Badge tone="accent">{`ticket ${d.ticket_ref}`}</Badge> : <button className="btn sm" disabled={!!busy} onClick={() => act("ticket", () => post(`/incidents/${id}/ticket`))}>Create ticket</button>)}
          {can("write") && <button className="btn sm" disabled={!!busy} onClick={() => act("pm", (h) => post(`/incidents/${id}/postmortem`, undefined, h), true)}>Generate postmortem</button>}
          {can("write") && d.change_analysis_id && <button className="btn sm" disabled={!!busy} onClick={() => act("fix", (h) => post(`/incidents/${id}/ai-fix`, undefined, h), true)}>{busy === "fix" ? "Writing fix…" : "Ask AI for a fix"}</button>}
          {d.deployment_id && <Link className="btn sm ghost" href={`/deployments?id=${d.deployment_id}`}>Deployment</Link>}
          {d.change_analysis_id && <Link className="btn sm ghost" href={`/pull-requests?id=${d.change_analysis_id}`}>Suspected PR</Link>}
        </div>
        <ErrorBox error={error} />
      </Card>
      <AiInvestigation inv={(d.evidence as unknown as AiInv[]).find((e) => e.type === "ai_investigation")} />
      <Card title="Root-cause hypotheses" sub="ChangeRadar's checks: each hypothesis is checked against the collected evidence. These are facts for the AI investigation and the fallback without a model." pad={false}>
        {d.hypotheses.length === 0 ? <Empty title="Not investigated yet" /> : <div className="list">{d.hypotheses.map((h) => (
          <div key={h.id} className="list-item" style={{ display: "block" }}>
            <div className="row between"><span className="strong small">{h.statement}</span><span className="row"><Badge>{h.status}</Badge><span className="tiny faint">{Math.round(h.confidence * 100)}%</span></span></div>
            {h.supporting.length > 0 && <div className="tiny" style={{ marginTop: 6 }}><span className="tone-good strong">Supports: </span>{h.supporting.join(" · ")}</div>}
            {h.contradicting.length > 0 && <div className="tiny"><span className="tone-bad strong">Contradicts: </span>{h.contradicting.join(" · ")}</div>}
          </div>))}</div>}
      </Card>
      <Card title="Remediation" sub="Nothing runs until a human approves. Patches are committed to a local branch with a regression test; nothing is pushed or deployed." pad={false}>
        {d.remediations.length === 0 ? <Empty title="No remediation proposed" /> : <div className="list">{d.remediations.map((r) => (
          <div key={r.id} className="list-item" style={{ display: "block" }}>
            <div className="row between"><div className="row"><Badge tone="accent">{r.kind === "ai_patch" ? "AI fix" : r.kind}</Badge><span className="strong small">{r.proposal.split("\n")[0]}</span></div><Badge>{r.status.replace("_", " ")}</Badge></div>
            <div className="tiny muted" style={{ marginTop: 4 }}>{r.rationale}</div>
            {r.patch_diff && <button className="btn ghost sm" style={{ paddingLeft: 0 }} onClick={() => setOpenRem(openRem === r.id ? null : r.id)}>{openRem === r.id ? "Hide patch" : "Show patch and test"}</button>}
            {openRem === r.id && r.patch_diff && <div className="stack"><Diff text={r.patch_diff} />{r.test_code && <><div className="tiny faint strong">GENERATED REGRESSION TEST · {String(r.target.test_path ?? "")}</div><pre className="code">{r.test_code}</pre></>}</div>}
            <div className="row" style={{ marginTop: 8 }}>
              {r.status === "pending_approval" && can("write") && <><button className="btn sm primary" disabled={!!busy} onClick={() => act("ap", () => post(`/incidents/remediations/${r.id}/decision`, { decision: "approve" }))}>Approve</button><button className="btn sm danger" disabled={!!busy} onClick={() => act("rj", () => post(`/incidents/remediations/${r.id}/decision`, { decision: "reject" }))}>Reject</button></>}
              {r.status === "approved" && can("write") && <button className="btn sm primary" disabled={!!busy} onClick={() => act("ex", (h) => post(`/incidents/remediations/${r.id}/execute`, undefined, h), true)}>{busy === "ex" ? "Executing…" : r.kind === "patch" ? "Create fix branch and run test" : r.kind === "ai_patch" ? "Create fix branch / hand over patch" : "Mark executed"}</button>}
              {r.approved_by && <span className="tiny faint">{r.status} by {r.approved_by}</span>}
            </div>
            {Object.keys(r.execution_result ?? {}).length > 0 && <div className="note small" style={{ marginTop: 8 }}>
              {"branch" in r.execution_result ? <>Branch <code>{String(r.execution_result.branch)}</code> at <code>{String(r.execution_result.commit).slice(0, 10)}</code> · {(r.execution_result.tests as { test: string; passed: boolean }[]).map((t) => `${t.test}: ${t.passed ? "passed" : "FAILED"}`).join(", ")}<div className="tiny faint">{String(r.execution_result.next_step)}</div></> : String(r.execution_result.message ?? "Recorded")}
            </div>}
          </div>))}</div>}
      </Card>
      <Lessons incidentId={id} canWrite={can("write")} resolved={d.status === "resolved"} />
      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card title="Evidence" pad={false}><div className="list">{d.evidence.filter((e) => !["ai_investigation", "ai_explanation"].includes(e.type)).slice(0, 20).map((e, i) => <div key={i} className="list-item"><Badge tone="neutral">{e.type.replace(/_/g, " ")}</Badge><div className="small" style={{ flex: 1 }}>{e.detail ?? e.service}</div></div>)}</div></Card>
        <Card title="Timeline">
          <div className="timeline">{d.timeline.map((t) => <div key={t.id} className="tl-item"><span className="tiny faint">{new Date(t.at).toLocaleTimeString()}</span><span className="tl-line"><i /><b /></span><span className="small">{t.message}<span className="tiny faint"> — {t.actor}</span></span></div>)}</div>
          {can("write") && <div className="row" style={{ marginTop: 10 }}><input className="input" placeholder="Add a note" value={note} onChange={(e) => setNote(e.target.value)} /><button className="btn" disabled={!note.trim()} onClick={() => act("note", async () => { await post(`/incidents/${id}/notes`, { message: note }); setNote(""); })}>Add</button></div>}
        </Card>
      </div>
      {(doc || d.documents.length > 0) && <Card title={doc?.title ?? "Documents"}>{doc?.content_md ? <Markdown text={doc.content_md} /> : d.documents.map((x) => <div key={x.id} className="small">{x.title}</div>)}</Card>}
    </div>
  );
}


function AiInvestigation({ inv }: { inv?: AiInv }) {
  if (!inv) return null;
  if (!inv.root_cause) return <Card title="AI investigation"><DecidedBy by="rules" meta={{ reason: inv.reason ?? inv.meta?.reason ?? "no AI answer" }} /></Card>;
  const c = inv.culprit ?? {};
  return (
    <Card title={<span className="row" style={{ gap: 8 }}><span>AI investigation</span>{inv.decided ? <Badge tone="good">root cause decided</Badge> : <Badge tone="warn">not proven</Badge>}
      {inv.confidence != null && <span className="tiny faint">confidence {Math.round(inv.confidence * 100)}%</span>}</span>}
      sub={inv.root_cause}>
      <div className="stack" style={{ gap: 12 }}>
        {inv.note && <div className="warnbox small">{inv.note}</div>}
        {c.kind && c.kind !== "unknown" && <div className="small"><span className="faint">Culprit:</span> {c.kind}{c.service ? ` · ${c.service}` : ""}{c.deployment_version ? ` · release ${c.deployment_version}` : ""}{c.pr ? ` · PR #${c.pr}` : ""}{inv.category ? <span className="faint"> · {inv.category.replace(/_/g, " ")}</span> : null}</div>}
        <PointList points={inv.points} />
        <ProofList title="Evidence (quoted from telemetry, deployments and PR facts)" items={inv.evidence} label={(p) => p.claim} />
        {inv.actions?.length ? <div className="stack" style={{ gap: 4 }}><div className="tiny faint" style={{ textTransform: "uppercase", letterSpacing: ".06em" }}>Recommended actions</div>
          {inv.actions.map((a, i) => <div key={i} className="small"><Badge tone="accent">{a.action.replace("_", " ")}</Badge> <span className="strong">{a.target}</span> — {a.why}</div>)}
          <div className="tiny faint">Rollbacks and patches still go through the approval below.</div></div> : null}
        <Unproven items={inv.unproven} />
        <DecidedBy by={inv.decided ? "ai" : "rules"} meta={inv.meta} />
      </div>
    </Card>
  );
}


type Lesson = { id: string; rule: string; check: string; applies_to: { services?: string[]; paths?: string[]; events?: string[]; change_kinds?: string[] }; evidence: string; status: string; created_by?: string; decided_by?: string; times_applied: number };

function Lessons({ incidentId, canWrite, resolved }: { incidentId: string; canWrite: boolean; resolved: boolean }) {
  const [rows, setRows] = useState<Lesson[]>([]), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const load = useCallback(() => api<Lesson[]>(`/lessons?incident_id=${incidentId}`).then(setRows).catch(() => undefined), [incidentId]);
  useEffect(() => { void load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [load]);
  const extract = async () => { setBusy(true); setError(""); try { await post(`/incidents/${incidentId}/lessons`); await load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const decide = async (l: Lesson, decision: string) => { try { await post(`/lessons/${l.id}/decision`, { decision }); await load(); } catch (e) { setError(errorText(e)); } };
  return (
    <Card title="Lessons for future PRs" sub="The AI turns the incident into checks; once approved, PR analysis applies them to every matching pull request. Proposed automatically when the incident is resolved."
      actions={canWrite && <button className="btn sm" onClick={extract} disabled={busy}>{busy ? "Extracting…" : "Extract lessons"}</button>} pad={false}>
      <ErrorBox error={error} />
      {rows.length === 0 ? <Empty title={resolved ? "No lessons yet" : "No lessons yet"}>Lessons come from the investigation, the PR facts and the release verdict.</Empty> : <div className="list">{rows.map((l) => (
        <div key={l.id} className="list-item" style={{ display: "block" }}>
          <div className="row between"><span className="strong small">{l.rule}</span><Badge>{l.status.replace("_", " ")}</Badge></div>
          <div className="tiny" style={{ marginTop: 4 }}><span className="faint">Check:</span> {l.check}</div>
          <div className="tiny faint" style={{ marginTop: 2 }}>Applies to {[...(l.applies_to.services ?? []), ...(l.applies_to.paths ?? []), ...(l.applies_to.events ?? []), ...(l.applies_to.change_kinds ?? [])].join(", ")}
            {l.times_applied ? ` · used in ${l.times_applied} PR analysis(es)` : ""} · “{l.evidence}”</div>
          {canWrite && l.status === "pending_approval" && <div className="row" style={{ marginTop: 6 }}><button className="btn sm primary" onClick={() => decide(l, "approve")}>Approve</button><button className="btn sm danger" onClick={() => decide(l, "reject")}>Reject</button></div>}
        </div>))}</div>}
    </Card>
  );
}
