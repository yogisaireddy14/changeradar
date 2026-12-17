"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorText, patch, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { Icon } from "@/components/icons";
import { PageHead } from "@/components/shell";
import { Card, Empty, ErrorBox, Stat, ago } from "@/components/ui";

type Task = {
  id: string; title: string; detail: string; source_kind: string; source_label: string | null; link: string | null; priority: "P1" | "P2" | "P3";
  status: "todo" | "in_progress" | "done" | "dismissed"; assignee: string | null; resolution: string | null; created_at: string; completed_at: string | null; automatic: boolean;
};
type Summary = { open: number; p1: number; in_progress: number; mine: number; unassigned: number };
const SOURCE: Record<string, string> = { release_plan: "Release plan", incident: "Incident", remediation: "Remediation", agent_review: "Agent review", manual: "Manual", quality: "Quality", assistant: "Ask ChangeRadar", deployment: "Deployment" };

export default function TasksPage() { return <Suspense><TasksContent /></Suspense>; }

function TasksContent() {
  const sourceId = useSearchParams().get("source_id");
  const { appId, app, user, can } = useApp();
  const [view, setView] = useState<"open" | "done" | "all">("open");
  const [source, setSource] = useState("");
  const [tasks, setTasks] = useState<Task[]>([]), [summary, setSummary] = useState<Summary | null>(null), [showingGlobalTasks, setShowingGlobalTasks] = useState(false);
  const [error, setError] = useState(""), [expanded, setExpanded] = useState<string | null>(null), [adding, setAdding] = useState(false);
  const userEmail = user?.email;
  const load = useCallback(() => {
    if (!sourceId && !appId) return;
    const status = view === "open" ? "&status=open" : view === "done" ? "&status=done" : "";
    if (sourceId) {
      setShowingGlobalTasks(false);
      const base = `/tasks?source_id=${encodeURIComponent(sourceId)}`;
      Promise.all([api<Task[]>(`${base}${status}`), api<Task[]>(base)]).then(([visible, all]) => {
        setTasks(visible);
        setSummary({
          open: all.filter((t) => t.status === "todo" || t.status === "in_progress").length,
          p1: all.filter((t) => t.priority === "P1" && (t.status === "todo" || t.status === "in_progress")).length,
          in_progress: all.filter((t) => t.status === "in_progress").length,
          mine: all.filter((t) => userEmail && t.assignee === userEmail && (t.status === "todo" || t.status === "in_progress")).length,
          unassigned: all.filter((t) => (t.status === "todo" || t.status === "in_progress") && !t.assignee).length,
        });
      }).catch((e) => setError(errorText(e)));
      return;
    }
    setShowingGlobalTasks(false);
    api<Task[]>(`/tasks?application_id=${appId}${status}`).then(async (scoped) => {
      if (scoped.length) {
        setTasks(scoped);
        setShowingGlobalTasks(false);
        api<Summary>(`/tasks/summary?application_id=${appId}`).then(setSummary).catch(() => undefined);
        return;
      }
      const viewQuery = status.replace("&", "?");
      const [recent, globalSummary] = await Promise.all([
        api<Task[]>(`/tasks${viewQuery}`),
        api<Summary>("/tasks/summary"),
      ]);
      setTasks(recent);
      setSummary(globalSummary);
      setShowingGlobalTasks(recent.length > 0);
    }).catch((e) => setError(errorText(e)));
  }, [appId, sourceId, userEmail, view]);
  useEffect(() => { load(); }, [load]);
  const update = async (id: string, body: Partial<Task>) => {
    setError("");
    try { await patch(`/tasks/${id}`, body); load(); } catch (e) { setError(errorText(e)); }
  };
  const create = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      await post("/tasks", { title: f.get("title"), detail: f.get("detail") || "", priority: f.get("priority"), assignee: f.get("assignee") || null, application_id: appId });
      setAdding(false); load();
    } catch (err) { setError(errorText(err)); }
  };
  const shown = tasks.filter((t) => !source || t.source_kind === source);
  const me = user?.email ?? null;
  return (
    <>
      <PageHead title={sourceId ? "PR follow-up tasks" : "Tasks"} sub={sourceId ? "Tasks saved for this pull request analysis, across its application context." : "Follow-up work from ChangeRadar: fixes that block a release, release prerequisites and documents, incident actions and recommendations you chose to track. Tasks created automatically close themselves when the latest analysis or incident no longer needs them."}
        actions={can("write") && !sourceId && <button className="btn primary" onClick={() => setAdding((v) => !v)}><Icon name="plus" width={14} /> New task</button>} />
      {sourceId && <Link className="tiny" href={`/pull-requests?id=${encodeURIComponent(sourceId)}`}>Back to pull request analysis</Link>}
      {showingGlobalTasks && <p className="tiny muted">No tasks match {app?.name ?? "the selected application"} and this filter; showing tasks across applications.</p>}
      <ErrorBox error={error} />
      {summary && (
        <div className="grid g4">
          <Stat label="Open tasks" value={summary.open} sub={`${summary.in_progress} in progress`} />
          <Stat label="P1 — blocks a release or incident" value={summary.p1} tone={summary.p1 ? "bad" : "good"} sub={summary.p1 ? "do these first" : "nothing urgent"} />
          <Stat label="Unassigned" value={summary.unassigned} tone={summary.unassigned ? "warn" : undefined} sub="open tasks without an owner" />
          <Stat label="Assigned to you" value={me ? summary.mine : "–"} sub={me ?? "sign in to see your tasks"} />
        </div>
      )}
      {adding && (
        <Card title="New task">
          <form className="form cols" onSubmit={create}>
            <label className="field span2">Title<input className="input" name="title" required minLength={3} maxLength={300} placeholder="e.g. Add contract test for POST /api/payments/charge" /></label>
            <label className="field">Priority<select className="select" name="priority" defaultValue="P2"><option value="P1">P1 — blocks release / incident</option><option value="P2">P2 — before next release</option><option value="P3">P3 — improvement</option></select></label>
            <label className="field">Assignee<input className="input" name="assignee" placeholder="email" defaultValue={me ?? ""} /></label>
            <label className="field span2">Details<textarea className="textarea" name="detail" rows={3} /></label>
            <div className="row"><button className="btn primary">Create task</button><button type="button" className="btn ghost" onClick={() => setAdding(false)}>Cancel</button></div>
          </form>
        </Card>
      )}
      <Card pad={false} title="Task list" actions={<>
        <div className="seg">{(["open", "done", "all"] as const).map((v) => <button key={v} className={view === v ? "active" : ""} onClick={() => setView(v)}>{v === "open" ? "Open" : v === "done" ? "Done" : "All"}</button>)}</div>
        <select className="select" style={{ width: 170 }} value={source} onChange={(e) => setSource(e.target.value)} aria-label="Filter by source">
          <option value="">All sources</option>{Object.entries(SOURCE).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></>}>
        {shown.length === 0 ? (
          <div className="card-body"><Empty title={view === "open" ? "No open tasks" : "No tasks here"}>Tasks appear when a release plan finds something to fix, an incident needs action, or you add an item with “Add to tasks”.</Empty></div>
        ) : shown.map((t) => {
          const finished = t.status === "done" || t.status === "dismissed";
          return (
            <div key={t.id} className={`task-row ${finished ? "done" : ""}`}>
              <button className={`task-check ${finished ? "on" : ""}`} disabled={!can("write")} aria-label={finished ? "Reopen task" : "Mark task done"}
                onClick={() => update(t.id, { status: finished ? "todo" : "done" })}>{finished && <Icon name="check" width={12} />}</button>
              <div style={{ minWidth: 0 }}>
                <div className="row wrap" style={{ gap: 8 }}>
                  <span className={`prio ${t.priority}`}>{t.priority}</span>
                  <button className="task-title" style={{ background: "none", border: 0, padding: 0, color: "inherit", textAlign: "left", cursor: "pointer", font: "inherit" }} onClick={() => setExpanded(expanded === t.id ? null : t.id)}>{t.title}</button>
                </div>
                <div className="tiny muted" style={{ marginTop: 4 }}>
                  {SOURCE[t.source_kind] ?? t.source_kind}{t.source_label && <> · {t.link ? <Link href={t.link}>{t.source_label}</Link> : t.source_label}</>}
                  {" · "}{t.automatic ? "automatic" : "added"} {ago(t.created_at)}{t.assignee && <> · {t.assignee}</>}
                </div>
                {expanded === t.id && t.detail && <div className="small" style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>{t.detail}</div>}
                {finished && t.resolution && <div className="tiny faint" style={{ marginTop: 4 }}>{t.resolution}</div>}
              </div>
              {can("write") && !finished && (
                <div className="row" style={{ gap: 6 }}>
                  {me && t.assignee !== me && <button className="btn ghost sm" onClick={() => update(t.id, { assignee: me })}>Assign to me</button>}
                  <select className="select" style={{ width: 140 }} value={t.status} aria-label="Task status" onChange={(e) => update(t.id, { status: e.target.value as Task["status"] })}>
                    <option value="todo">To do</option><option value="in_progress">In progress</option><option value="done">Done</option><option value="dismissed">Dismiss</option>
                  </select>
                </div>
              )}
            </div>
          );
        })}
      </Card>
    </>
  );
}
