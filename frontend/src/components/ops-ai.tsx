"use client";
import { useCallback, useEffect, useState } from "react";
import { api, errorText, post } from "@/lib/api";
import { Badge, Card, Empty, ErrorBox, ago, fmt } from "@/components/ui";
import { DecidedBy, PointList, SafetyNotes, type AiMeta, type Proof } from "@/components/ai-panel";

// ------------------------------------------------------------------ traces
type TraceRow = { trace_id: string; root: string; spans: number; services: number; duration_ms: number; errors: number; status: number; at: string; kind: string };
type Span = { ref: string; parent: string | null; service: string; kind: string; name: string; peer?: string | null; status: number; duration_ms: number | null; start_ms: number };
type Explained = { trace_id: string; spans: Span[]; decided_by: string; headline?: string; points?: string[]; note?: string; meta?: AiMeta;
  bottleneck?: { span: string; service: string; why: string } | null; error_origin?: { span: string; service: string; why: string } | null; rules?: { bottleneck: string | null; error_origin: string | null } };

export function TracesCard({ appId, win }: { appId: string; win: number }) {
  const [rows, setRows] = useState<TraceRow[] | null>(null), [open, setOpen] = useState<Explained | null>(null), [busy, setBusy] = useState(""), [error, setError] = useState("");
  useEffect(() => { api<TraceRow[]>(`/observability/applications/${appId}/traces?window_minutes=${win}`).then(setRows).catch(() => setRows([])); }, [appId, win]);
  const explain = async (id: string) => {
    setBusy(id); setError("");
    try { setOpen(await post<Explained>(`/observability/traces/${id}/explain?application_id=${appId}`)); } catch (e) { setError(errorText(e)); } finally { setBusy(""); }
  };
  return (
    <Card title="Traces" sub="Failing and slow requests across services. Explain one to see where the time went and where an error started." pad={false}>
      <ErrorBox error={error} />
      {!rows ? <Empty title="Loading…" /> : rows.length === 0 ? <Empty title="No traces in this window" /> : (
        <div className="list">{rows.map((t) => (
          <div key={t.trace_id} className="list-item" style={{ display: "block" }}>
            <div className="row between">
              <div className="row" style={{ gap: 8, minWidth: 0 }}><Badge tone={t.kind === "failing" ? "bad" : "warn"}>{t.kind}</Badge><span className="small mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{t.root}</span></div>
              <div className="row" style={{ gap: 10 }}><span className="tiny faint">{t.spans} spans · {t.services} services · {fmt(t.duration_ms, 0, " ms")}{t.errors ? ` · ${t.errors} errors` : ""} · {ago(t.at)}</span>
                <button className="btn sm" onClick={() => open?.trace_id === t.trace_id ? setOpen(null) : explain(t.trace_id)} disabled={!!busy}>{busy === t.trace_id ? "Explaining…" : open?.trace_id === t.trace_id ? "Hide" : "Explain"}</button></div>
            </div>
            {open?.trace_id === t.trace_id && <TraceView x={open} />}
          </div>))}</div>)}
    </Card>
  );
}

function TraceView({ x }: { x: Explained }) {
  const total = Math.max(1, ...x.spans.map((s) => s.start_ms + (s.duration_ms ?? 0)));
  const depth = (s: Span): number => { let d = 0, p = s.parent; while (p && d < 12) { const parent = x.spans.find((y) => y.ref === p); p = parent?.parent ?? null; d++; } return d; };
  const mark = (ref: string) => ref === x.bottleneck?.span ? "bottleneck" : ref === x.error_origin?.span ? "error origin" : "";
  return (
    <div className="stack" style={{ gap: 10, marginTop: 10 }}>
      {x.decided_by === "ai" ? <>
        {x.headline && <div className="strong small">{x.headline}</div>}
        <PointList points={x.points} />
        <div className="row wrap small" style={{ gap: 14 }}>
          {x.bottleneck && <span><Badge tone="warn">bottleneck</Badge> {x.bottleneck.span} {x.bottleneck.service} — {x.bottleneck.why}</span>}
          {x.error_origin && <span><Badge tone="bad">error starts</Badge> {x.error_origin.span} {x.error_origin.service} — {x.error_origin.why}</span>}
        </div></> : <div className="small faint">ChangeRadar&apos;s checks: bottleneck {x.rules?.bottleneck ?? "–"}, error starts at {x.rules?.error_origin ?? "–"}.</div>}
      <div className="stack" style={{ gap: 3 }}>
        {x.spans.slice(0, 60).map((s) => (
          <div key={s.ref} className="row tiny" style={{ gap: 8 }}>
            <span className="mono faint" style={{ width: 30 }}>{s.ref}</span>
            <span style={{ width: 280, paddingLeft: depth(s) * 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={s.name}>
              <span className="strong">{s.service}</span> <span className="faint">{s.kind === "client" ? `→ ${s.peer ?? ""}` : s.name}</span></span>
            <div style={{ flex: 1, position: "relative", height: 10, background: "var(--line, rgba(127,127,127,.15))", borderRadius: 3 }}>
              <div style={{ position: "absolute", left: `${(100 * s.start_ms) / total}%`, width: `${Math.max(0.6, (100 * (s.duration_ms ?? 0)) / total)}%`, top: 0, bottom: 0, borderRadius: 3,
                background: s.status >= 500 ? "var(--bad)" : mark(s.ref) === "bottleneck" ? "var(--warn)" : "var(--accent)" }} /></div>
            <span style={{ width: 70, textAlign: "right" }} className={s.status >= 500 ? "tone-bad" : "faint"}>{s.status || "–"} · {fmt(s.duration_ms, 0)}ms</span>
            <span style={{ width: 80 }} className="faint">{mark(s.ref)}</span>
          </div>))}
      </div>
      <DecidedBy by={x.decided_by} meta={x.meta ?? (x.note ? { reason: x.note } : null)} />
    </div>
  );
}

// ------------------------------------------------------------------ error signatures
type Pattern = { id: string; signature: string; count: number; services: string[]; first_seen: string; last_seen: string; new_since_release: boolean; sample: string;
  ai?: { label: string; meaning: string; likely_cause: string; related_release: string | null } };
type Sigs = { patterns: Pattern[]; release: { version: string; started_at: string } | null; decided_by: string; meta?: AiMeta };

export function SignaturesCard({ appId, win }: { appId: string; win: number }) {
  const [d, setD] = useState<Sigs | null>(null);
  const load = useCallback(() => { api<Sigs>(`/observability/applications/${appId}/error-signatures?window_minutes=${win}`).then(setD).catch(() => undefined); }, [appId, win]);
  useEffect(() => { load(); const t = setInterval(load, 120000); return () => clearInterval(t); }, [load]);
  return (
    <Card title="Error signatures" sub={d?.release ? `Error patterns; "new" = first seen after release ${d.release.version}` : "Error patterns in this window"} pad={false}>
      {!d ? <Empty title="Loading…" /> : d.patterns.length === 0 ? <Empty title="No errors in this window" /> : <>
        <div className="list">{d.patterns.slice(0, 10).map((p) => (
          <div key={p.id} className="list-item" style={{ display: "block" }}>
            <div className="row between"><div className="row" style={{ gap: 8 }}>{p.new_since_release && <Badge tone="bad">new</Badge>}<span className="strong small">{p.ai?.label ?? p.signature.slice(0, 80)}</span></div>
              <span className="tiny faint">×{p.count} · {p.services.join(", ")}</span></div>
            {p.ai && <div className="tiny" style={{ marginTop: 3 }}>{p.ai.meaning} <span className="faint">Likely cause:</span> {p.ai.likely_cause}{p.ai.related_release ? <span className="faint"> (release {p.ai.related_release})</span> : null}</div>}
            <div className="tiny faint mono" style={{ marginTop: 3, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.signature}</div>
          </div>))}</div>
        <div style={{ padding: "8px 16px" }}><DecidedBy by={d.decided_by} meta={d.meta} /></div></>}
    </Card>
  );
}

// ------------------------------------------------------------------ rollout gates
type Gate = { stage: string | null; at: string; minutes_since_release: number; decision: string; decided_by: string; headline?: string; points?: string[];
  regressions?: Proof[]; safety_notes?: string[]; wait_minutes?: number | null; meta?: AiMeta; note?: string };

export function GatesCard({ deploymentId, gates, canWrite, onDone }: { deploymentId: string; gates?: Gate[]; canWrite: boolean; onDone: () => void }) {
  const [stage, setStage] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const check = async () => { setBusy(true); setError(""); try { await post(`/operations/deployments/${deploymentId}/gate${stage ? `?stage=${encodeURIComponent(stage)}` : ""}`); onDone(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const tone: Record<string, string> = { continue: "good", pause: "warn", rollback: "bad" };
  return (
    <Card title="Rollout stage gates" sub="During a canary or staged rollout the AI judges each stage: continue, pause or roll back. Your pipeline can call this after each stage (see CI/CD integration)."
      actions={canWrite && <div className="row" style={{ gap: 6 }}><input className="input" style={{ width: 110 }} placeholder="stage e.g. 10%" value={stage} onChange={(e) => setStage(e.target.value)} />
        <button className="btn sm primary" onClick={check} disabled={busy}>{busy ? "Checking…" : "Check stage now"}</button></div>}>
      <ErrorBox error={error} />
      {!gates?.length ? <div className="small faint">No stage checked yet.</div> : <div className="stack" style={{ gap: 12 }}>{[...gates].reverse().map((g, i) => (
        <div key={i} className="stack" style={{ gap: 4 }}>
          <div className="row" style={{ gap: 8 }}><Badge tone={tone[g.decision]}>{g.decision}</Badge><span className="strong small">{g.stage ? `stage ${g.stage}` : "stage"}</span><span className="tiny faint">{g.minutes_since_release} min after release · {ago(g.at)}{g.wait_minutes ? ` · check again in ${g.wait_minutes} min` : ""}</span></div>
          {g.headline && <div className="small">{g.headline}</div>}
          <SafetyNotes notes={g.safety_notes} /><PointList points={g.points} />
          <DecidedBy by={g.decided_by} meta={g.meta ?? (g.note ? { reason: g.note } : null)} />
        </div>))}</div>}
    </Card>
  );
}

// ------------------------------------------------------------------ release timing
type Timing = { advice: string; decided_by: string; headline?: string; points?: string[]; best_window_utc?: string; conditions?: string[]; safety_notes?: string[]; meta?: AiMeta; note?: string;
  facts?: { traffic_rpm_by_hour_utc: Record<string, number>; days_of_data: number } };

export function TimingCard({ appId, analysisId }: { appId: string; analysisId?: string | null }) {
  const [t, setT] = useState<Timing | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const ask = async () => { setBusy(true); setError(""); try { setT(await post<Timing>("/operations/release-timing", { application_id: appId, analysis_id: analysisId ?? null })); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const tone: Record<string, string> = { release_now: "good", wait: "warn", avoid_today: "bad" };
  const hours = t?.facts?.traffic_rpm_by_hour_utc ?? {}, max = Math.max(1, ...Object.values(hours));
  return (
    <Card title="When to release" sub="The AI weighs traffic by hour, current health, open incidents, today's releases and the PR's risk." actions={<button className="btn sm" onClick={ask} disabled={busy}>{busy ? "Thinking…" : t ? "Ask again" : "Ask the AI"}</button>}>
      <ErrorBox error={error} />
      {!t ? <div className="small faint">Ask before you merge or deploy.</div> : <div className="stack" style={{ gap: 10 }}>
        <div className="row" style={{ gap: 8 }}><Badge tone={tone[t.advice]}>{t.advice.replace("_", " ")}</Badge>{t.best_window_utc && <span className="small">best window: <span className="strong">{t.best_window_utc}</span></span>}</div>
        {t.headline && <div className="small">{t.headline}</div>}
        <SafetyNotes notes={t.safety_notes} /><PointList points={t.points} />
        {t.conditions?.length ? <div className="stack" style={{ gap: 2 }}><div className="tiny faint">WHEN YOU RELEASE</div><PointList points={t.conditions} /></div> : null}
        {Object.keys(hours).length > 0 && <div className="stack" style={{ gap: 2 }}><div className="tiny faint">TRAFFIC BY HOUR (UTC, req/min, {t.facts?.days_of_data} day(s) of data)</div>
          <div className="row" style={{ gap: 2, alignItems: "flex-end", height: 40 }}>{Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0")).map((h) => (
            <div key={h} title={`${h}:00 · ${hours[h] ?? 0}`} style={{ flex: 1, height: `${(100 * (hours[h] ?? 0)) / max}%`, minHeight: 1, background: "var(--accent)", opacity: 0.7, borderRadius: 2 }} />))}</div></div>}
        <DecidedBy by={t.decided_by} meta={t.meta ?? (t.note ? { reason: t.note } : null)} />
      </div>}
    </Card>
  );
}
