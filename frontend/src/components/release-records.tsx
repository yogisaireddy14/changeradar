"use client";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, errorText, patch, post } from "@/lib/api";
import { useApp } from "./app-context";
import { Badge, Card, Empty, ErrorBox, Markdown, ago } from "./ui";

export type ReleaseRecord = {
  id: string; analysis_id: string; status: "pending_approval" | "approved" | "rejected"; outcome: "success" | "degraded" | "failed" | "not_deployed";
  title: string; content_md: string; confirmed_impacted: string[]; root_cause: string | null; lessons: string | null;
  facts: { pr?: string; changed_services?: string[]; blast_radius?: string[]; risk?: { score: number; level: string }; decision?: string;
    deployment?: { version: string; verdict: string | null } | null; incidents?: { id: string; title: string; severity: string }[] };
  reviewed_by: string | null; review_comment: string | null; reviewed_at: string | null; knowledge_document_id: string | null; golden_case_id: string | null; created_at: string;
};
const TONE: Record<string, string> = { success: "good", degraded: "warn", failed: "bad", not_deployed: "neutral", pending_approval: "warn", approved: "good", rejected: "neutral" };

/** Release records: drafted from change intelligence (+ deployment metrics and incidents), reviewed by a person, then written to the knowledge base. */
export function ReleaseRecords({ focusId }: { focusId?: string | null }) {
  const { appId } = useApp();
  return <ReleaseRecordsView key={`${appId}:${focusId ?? ""}`} focusId={focusId} />;
}

function ReleaseRecordsView({ focusId }: { focusId?: string | null }) {
  const { appId, can } = useApp();
  const [rows, setRows] = useState<ReleaseRecord[]>([]), [open, setOpen] = useState<ReleaseRecord | null>(null), [error, setError] = useState("");
  const [form, setForm] = useState({ outcome: "", root_cause: "", lessons: "", impacted: "", comment: "" }), [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    if (!appId) return;
    api<ReleaseRecord[]>(`/knowledge/outcomes?application_id=${appId}`).then((r) => {
      setRows(r);
      if (focusId) { const f = r.find((x) => x.id === focusId); if (f) select(f); }
    }).catch((e) => setError(errorText(e)));
  }, [appId, focusId]);
  useEffect(() => { load(); }, [load]);
  function select(r: ReleaseRecord) {
    setOpen(r);
    setForm({ outcome: r.outcome, root_cause: r.root_cause ?? "", lessons: r.lessons ?? "", impacted: r.confirmed_impacted.join(", "), comment: "" });
  }
  const saveEdits = (id: string) => patch<ReleaseRecord>(`/knowledge/outcomes/${id}`, {
    outcome: form.outcome, root_cause: form.root_cause || null, lessons: form.lessons || null,
    confirmed_impacted: form.impacted.split(",").map((s) => s.trim()).filter(Boolean),
  });
  function updateRecord(record: ReleaseRecord) {
    setOpen(record);
    setRows((current) => current.map((row) => row.id === record.id ? record : row));
  }
  const save = async () => {
    if (!open) return; setBusy(true); setError("");
    try {
      updateRecord(await saveEdits(open.id));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const decide = async (decision: "approve" | "reject") => {
    if (!open) return; setBusy(true); setError("");
    try {
      updateRecord(await saveEdits(open.id));
      const record = await post<ReleaseRecord>(`/knowledge/outcomes/${open.id}/decision`, { decision, comment: form.comment.trim() || null });
      updateRecord(record);
    }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const pending = rows.filter((r) => r.status === "pending_approval");
  return (
    <Card title="Release records" sub="What each release actually did — drafted by ChangeRadar from the PR analysis, deployment metrics and incidents. Nothing is added to the knowledge base until a person approves it; approved records also become golden PR cases."
      actions={pending.length > 0 && <Badge tone="warn">{pending.length} awaiting review</Badge>} pad={false}>
      <ErrorBox error={error} />
      {rows.length === 0 ? <div className="card-body"><Empty title="No release records yet">They are drafted automatically when a deployed PR&apos;s health verdict is ready, or with “Record outcome” on a pull request.</Empty></div> : (
        <div className="grid g2" style={{ gap: 0, alignItems: "start" }}>
          <div className="list" style={{ borderRight: "1px solid var(--border)" }}>
            {rows.slice(0, 20).map((r) => (
              <button key={r.id} className="list-item click" disabled={busy} aria-pressed={open?.id === r.id} onClick={() => select(r)} style={{ background: open?.id === r.id ? "var(--panel-2)" : "transparent", border: 0, textAlign: "left", width: "100%", color: "inherit", display: "block" }}>
                <div className="row between" style={{ gap: 8 }}><span className="small strong">{r.facts.pr ?? "PR"}</span><span className="row" style={{ gap: 4 }}><Badge tone={TONE[r.outcome]}>{r.outcome.replace("_", " ")}</Badge><Badge tone={TONE[r.status]}>{r.status.replace("_", " ")}</Badge></span></div>
                <div className="tiny muted" style={{ marginTop: 4 }}>{r.facts.deployment ? `${r.facts.deployment.version} · verdict ${r.facts.deployment.verdict ?? "–"}` : "not deployed"} · {(r.facts.incidents ?? []).length} incident(s) · {ago(r.created_at)}</div>
              </button>))}
          </div>
          <div className="card-body">
            {!open ? <Empty title="Select a record" /> : (
              <div className="stack" style={{ gap: 12 }}>
                <div className="row wrap" style={{ gap: 6 }}><span className="strong">{open.facts.pr}</span><Badge tone={TONE[open.status]}>{open.status.replace("_", " ")}</Badge>
                  {open.knowledge_document_id && <span className="tiny muted">in knowledge base as <code>{open.knowledge_document_id}</code> · golden case <code>{open.golden_case_id}</code></span>}</div>
                <div className="tiny muted">Changed: {(open.facts.changed_services ?? []).join(", ") || "–"} · blast radius: {(open.facts.blast_radius ?? []).join(", ") || "–"} · risk {open.facts.risk?.score}/100 · decision {open.facts.decision}</div>
                {open.status === "pending_approval" && can("write") ? (
                  <div className="form cols">
                    <label className="field">Outcome<select className="select" value={form.outcome} onChange={(e) => setForm({ ...form, outcome: e.target.value })}>
                      <option value="success">success</option><option value="degraded">degraded</option><option value="failed">failed</option><option value="not_deployed">not deployed</option></select></label>
                    <label className="field">Services actually affected<input className="input" value={form.impacted} onChange={(e) => setForm({ ...form, impacted: e.target.value })} placeholder="comma-separated, e.g. order-service" /></label>
                    <label className="field span2">Root cause<textarea className="textarea" rows={2} value={form.root_cause} onChange={(e) => setForm({ ...form, root_cause: e.target.value })} /></label>
                    <label className="field span2">Lessons learned<textarea className="textarea" rows={2} value={form.lessons} onChange={(e) => setForm({ ...form, lessons: e.target.value })} /></label>
                    <label className="field span2">Review note (required to reject)<input className="input" value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} /></label>
                    <div className="row wrap span2" style={{ gap: 8 }}>
                      <button className="btn" disabled={busy} onClick={save}>Save edits</button>
                      <button className="btn primary" disabled={busy} onClick={() => decide("approve")}>Approve → add to knowledge base</button>
                      <button className="btn ghost" disabled={busy || !form.comment.trim()} onClick={() => decide("reject")}>Reject</button>
                    </div>
                  </div>
                ) : open.reviewed_by && <div className="note small">{open.status === "approved" ? "Approved" : "Rejected"} by {open.reviewed_by} {ago(open.reviewed_at)}{open.review_comment ? ` — ${open.review_comment}` : ""}</div>}
                <div style={{ maxHeight: 420, overflow: "auto", borderTop: "1px solid var(--border)", paddingTop: 10 }}><Markdown text={open.content_md} /></div>
              </div>)}
          </div>
        </div>)}
    </Card>
  );
}

/** Button on a PR: draft (or refresh) its release record and open it on the Knowledge page. */
export function RecordOutcomeButton({ analysisId }: { analysisId: string }) {
  const { can } = useApp();
  const router = useRouter();
  const [state, setState] = useState<"idle" | "busy" | "error">("idle"), [err, setErr] = useState("");
  if (!can("write")) return null;
  return (
    <button className="btn sm" disabled={state === "busy"} title={state === "error" ? err : "Draft a release record from this PR's analysis, deployment metrics and incidents; it reaches the knowledge base only after approval"}
      onClick={async () => { setState("busy"); try { const r = await post<ReleaseRecord>("/knowledge/outcomes", { analysis_id: analysisId }); router.push(`/knowledge?record=${r.id}`); } catch (e) { setErr(errorText(e)); setState("error"); } }}>
      {state === "busy" ? "Drafting…" : state === "error" ? "Retry record" : "Record outcome"}
    </button>
  );
}
