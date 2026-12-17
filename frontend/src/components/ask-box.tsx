"use client";
import { useState, type FormEvent } from "react";
import { errorText, post, type Answer } from "@/lib/api";
import { AIProgress, useAIRun } from "./ai-run";
import { Badge, ErrorBox } from "./ui";
import { Icon } from "./icons";

function AnswerText({ answer, onCite }: { answer: Answer; onCite: (id: string) => void }) {
  const parts = answer.answer.split(/(\[S\d+\])/g);
  return <>{parts.map((p, i) => /^\[S\d+\]$/.test(p) ? <span key={i} className="cite" onClick={() => onCite(p.slice(1, -1))}>{p.slice(1, -1)}</span> : <span key={i}>{p}</span>)}</>;
}

export function AskBox({ applicationId, analysisId, suggestions = [], compact = false }: { applicationId?: string; analysisId?: string; suggestions?: string[]; compact?: boolean }) {
  const [q, setQ] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const ai = useAIRun();
  const [thread, setThread] = useState<Answer[]>([]), [focus, setFocus] = useState<string | null>(null);
  const ask = async (question: string) => {
    if (!question.trim()) return;
    setBusy(true); setError(""); setQ("");
    try {
      const history = thread.flatMap((t) => [{ role: "user", content: t.question }, { role: "assistant", content: t.answer }]);
      const request = (headers?: Record<string, string>) => post<Answer>(
        `/assistant/ask${applicationId ? `?application_id=${applicationId}` : ""}`,
        { question, application_id: applicationId || null, analysis_id: analysisId || null, history },
        headers,
      );
      const a = await ai.track((h) => request(h), async () => request());
      setThread((t) => [...t, a]); setFocus(null);
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void ask(q); };
  const last = thread[thread.length - 1];
  return (
    <div className={compact ? "stack" : "grid g3"} style={{ alignItems: "start" }}>
      <div className={`stack ${compact ? "" : "span2"}`} style={{ gap: 14 }}>
        <div className="chat">
          {thread.length === 0 && <div className="muted small">Ask about this application&apos;s pull requests, deployments, incidents, architecture or runbooks. Answers cite where each statement comes from.</div>}
          {thread.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 8 }}>
              <div className="bubble user">{t.question}</div>
              <div className="bubble bot"><AnswerText answer={t} onCite={setFocus} />
                <div className="row tiny faint" style={{ marginTop: 8, alignItems: "center" }}>
                  <Badge tone={t.mode === "llm" ? "accent" : "neutral"}>{t.mode === "llm" ? `LLM · ${t.model}` : t.mode === "guardrail" ? "Safety check" : "Evidence extract (no LLM)"}</Badge>
                  {t.fallback_reason && <span>{t.fallback_reason}</span>}
                  {t.intent === "telemetry" && <span>investigated live telemetry · {t.tool_calls ?? 1} quer{(t.tool_calls ?? 1) === 1 ? "y" : "ies"}</span>}
                </div>
              </div>
            </div>
          ))}
          {busy && <div className="bubble bot" style={{ padding: 0, background: "none", border: 0 }}><AIProgress run={ai.run} recovering={ai.recovering} /></div>}
        </div>
        <ErrorBox error={error} />
        <div className="row wrap">{(last?.follow_ups.length ? last.follow_ups : suggestions).map((s) => <button key={s} className="btn sm" onClick={() => ask(s)} disabled={busy}>{s}</button>)}</div>
        <form className="row" onSubmit={submit}>
          <input className="input" placeholder="e.g. How should we deploy PR #102? What happened in the last payment incident?" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn primary" disabled={busy || !q.trim()}><Icon name="send" width={14} />Ask</button>
        </form>
      </div>
      {!compact && (
        <div className="card" style={{ position: "sticky", top: 76 }}>
          <div className="card-head"><div><h2>Sources</h2><p>Evidence behind the latest answer</p></div></div>
          {!last ? <div className="empty small">Sources appear here.</div> : <div className="list">{last.sources.map((s) => (
            <div key={s.id} className={`list-item ${focus === s.id ? "selected" : ""}`}>
              <span className="cite">{s.id}</span>
              <div style={{ flex: 1, minWidth: 0 }}><div className="row"><Badge>{s.type.replace("_", " ")}</Badge></div><div className="strong small" style={{ marginTop: 4 }}>{s.title}</div><div className="muted tiny" style={{ marginTop: 2 }}>{s.excerpt.slice(0, focus === s.id ? 600 : 180)}{s.excerpt.length > 180 && focus !== s.id ? "…" : ""}</div></div>
            </div>))}</div>}
        </div>
      )}
    </div>
  );
}
