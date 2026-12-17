"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api";
import { Icon } from "./icons";

export type RunStep = { name: string; status: "running" | "done" | "failed" | "fallback" | "waiting"; detail?: string; duration_ms?: number | null; inference?: boolean };
export type AIRun = {
  id: string; kind: string; title: string; status: "running" | "succeeded" | "failed" | "unconfirmed"; steps: RunStep[]; model: string | null;
  inference_calls: number; error: string | null; started_at: string; finished_at: string | null; duration_ms: number | null; created_by?: string;
};

const newId = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`);

/**
 * Runs an AI request with live progress. `track(fn)` passes `{ "X-Run-Id": id }` headers to `fn`; while the request is
 * in flight the run's steps are polled from GET /ai-runs/{id}. If the response connection fails, the saved run decides
 * whether to recover the result or report a real failure.
 */
type ResumeOptions = { kinds: string[]; applicationId?: string | null; onFinished?: (run: AIRun) => void };

/** With `resume`, a run of those kinds still in progress (e.g. after a page reload) is picked up and followed to the end,
 * and `onFinished` lets the page reload its data. After a successful request the status is followed until the server
 * confirms the run finished (it can record that a moment after responding), so the panel never stays on "Running". */
export function useAIRun(resume?: ResumeOptions) {
  const [run, setRun] = useState<AIRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [recovering, setRecovering] = useState(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (timer.current) clearInterval(timer.current);
    };
  }, []);
  const waitForCompletion = useCallback(async (id: string, timeoutMs = 5 * 60 * 1000): Promise<AIRun | null> => {
    const deadline = Date.now() + timeoutMs;
    let latest: AIRun | null = null;
    let statusFailures = 0;
    while (Date.now() < deadline && mounted.current) {
      try {
        latest = await api<AIRun>(`/ai-runs/${id}`);
        statusFailures = 0;
        if (mounted.current) setRun((current) => current?.id === id ? latest : current);
        if (latest.status !== "running") return latest;
      } catch (error) {
        if (error instanceof ApiError && error.status < 500 && error.status !== 404) throw error;
        statusFailures += 1;
        if (statusFailures >= 5) throw error;
      }
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    return !mounted.current || !latest || latest.status === "running" ? null : latest;
  }, []);
  const track = useCallback(async <T,>(
    fn: (headers: Record<string, string>, runId: string) => Promise<T>,
    recover?: (run: AIRun) => Promise<T>,
  ): Promise<T> => {
    const id = newId();
    if (mounted.current) {
      setBusy(true);
      setRecovering(false);
      setRun({ id, kind: "", title: "Starting…", status: "running", steps: [], model: null, inference_calls: 0, error: null, started_at: new Date().toISOString(), finished_at: null, duration_ms: null });
    }
    const stopPolling = () => {
      if (timer.current) clearInterval(timer.current);
      timer.current = null;
    };
    const poll = () => mounted.current ? api<AIRun>(`/ai-runs/${id}`).then((latest) => {
      setRun((current) => current?.id === id && current.status !== "unconfirmed" ? latest : current);
    }).catch(() => undefined) : Promise.resolve();
    timer.current = setInterval(poll, 600);
    try {
      const result = await fn({ "X-Run-Id": id }, id);
      stopPolling();
      const done = await waitForCompletion(id, 15000).catch(() => null);
      if (!done && mounted.current) {  // the request succeeded: close the run even if the server's final status never arrives
        setRun((current) => current?.id === id && current.status === "running" ? { ...current, status: "succeeded", finished_at: new Date().toISOString(),
          steps: current.steps.map((s) => (s.status === "running" ? { ...s, status: "done" } : s)) } : current);
      }
      return result;
    } catch (requestError) {
      stopPolling();
      if (mounted.current) setRecovering(true);
      let completed: AIRun | null;
      try {
        completed = await waitForCompletion(id);
      } catch (statusError) {
        const message = `${errorText(requestError)} Unable to confirm the run status: ${errorText(statusError)}`;
        if (mounted.current) setRun((current) => current?.id === id ? { ...current, status: "unconfirmed", error: message, finished_at: new Date().toISOString() } : current);
        throw new Error(message);
      }
      if (!completed) {
        const message = "The run is still active, but completion could not be confirmed. Refresh this section before retrying.";
        if (mounted.current) setRun((current) => current?.id === id ? { ...current, status: "unconfirmed", error: message, finished_at: new Date().toISOString() } : current);
        throw new Error(message);
      }
      if (completed.status === "failed") {
        throw new Error(completed.error || errorText(requestError));
      }
      if (completed.status === "succeeded" && recover && mounted.current) {
        return await recover(completed);
      }
      const message = "The server completed the run, but its response was lost and this result could not be recovered. Refresh this section before retrying.";
      if (mounted.current) setRun((current) => current?.id === id ? { ...completed, error: message } : current);
      throw new Error(message);
    } finally {
      stopPolling();
      if (mounted.current) {
        setBusy(false);
        setRecovering(false);
      }
    }
  }, [waitForCompletion]);
  const resumeRef = useRef(resume);
  useEffect(() => { resumeRef.current = resume; });
  const kindsKey = resume?.kinds.join(",") ?? "";
  const appId = resume?.applicationId;
  useEffect(() => {
    if (!kindsKey) return;
    let cancelled = false;
    api<AIRun[]>(`/ai-runs?limit=10${appId ? `&application_id=${appId}` : ""}`).then(async (runs) => {
      const live = runs.find((r) => r.status === "running" && kindsKey.split(",").includes(r.kind));
      if (!live || cancelled || !mounted.current) return;
      setRun(live); setBusy(true);
      const done = await waitForCompletion(live.id).catch(() => null);
      if (cancelled || !mounted.current) return;
      setBusy(false);
      if (done) resumeRef.current?.onFinished?.(done);
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [kindsKey, appId, waitForCompletion]);
  const clear = useCallback(() => setRun(null), []);
  return { run, busy, recovering, track, clear, waitForCompletion };
}

function Elapsed({ since, until }: { since: string; until?: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (until) return;
    const t = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(t);
  }, [until]);
  const ms = (until ? new Date(until).getTime() : now) - new Date(since).getTime();
  return <>{ms < 1000 ? `${Math.max(ms, 0)} ms` : `${(ms / 1000).toFixed(1)} s`}</>;
}

const ms = (v?: number | null) => (v == null ? "" : v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(1)} s`);

function StepIcon({ status }: { status: RunStep["status"] }) {
  if (status === "running") return <span className="spin" style={{ width: 14, height: 14 }} />;
  const map: Record<string, [string, string]> = { done: ["quality", "var(--good)"], failed: ["incident", "var(--bad)"], fallback: ["bolt", "var(--warn)"], waiting: ["pause", "var(--warn)"] };
  const [icon, color] = map[status] ?? map.done;
  return <Icon name={icon} width={14} style={{ color }} />;
}

/** Live pipeline of an AI run: steps with state, outcome and duration, the model used and the number of model calls. */
export function AIProgress({ run, compact = false, recovering = false, onClose }: { run: AIRun | null; compact?: boolean; recovering?: boolean; onClose?: () => void }) {
  if (!run) return null;
  const model = run.model === "deterministic"
    ? run.kind === "deployment_verdict" && run.inference_calls === 0
      ? "Health checks only · 0 model calls"
      : "Evidence-based (no model)"
    : run.model;
  const status = run.status === "running" ? "Running" : run.status === "succeeded" ? "Completed" : run.status === "failed" ? "Failed" : "Status unconfirmed";
  return (
    <div className={`airun ${run.status}`} role="status" aria-live="polite">
      <div className="airun-head">
        <div className="row" style={{ gap: 10 }}>
          <span className={`airun-pulse ${run.status}`} />
          <div>
            <div className="strong">{run.title}</div>
            <div className="tiny muted">
              {status} · <Elapsed since={run.started_at} until={run.finished_at} />
              {run.inference_calls > 0 && <> · {run.inference_calls} model call{run.inference_calls === 1 ? "" : "s"}</>}
              {model && <> · {model}</>}
            </div>
          </div>
        </div>
        {onClose && run.status !== "running" && <button className="btn ghost sm" onClick={onClose} aria-label="Hide progress">Hide</button>}
      </div>
      {recovering && <div className="tiny muted" style={{ marginTop: 6 }}>The request connection was interrupted; checking the server-side run status…</div>}
      {!compact && run.steps.length > 0 && (
        <ol className="airun-steps">
          {run.steps.map((s, i) => (
            <li key={i} className={`airun-step ${s.status}${s.inference ? " inference" : ""}`}>
              <span className="airun-icon"><StepIcon status={s.status} /></span>
              <div className="airun-body">
                <div style={{ display: "flex", justifyContent: "space-between", gap: 12 }}><span className={s.status === "running" ? "strong" : ""}>{s.name}</span><span className="tiny faint" style={{ flex: "none" }}>{ms(s.duration_ms)}</span></div>
                {s.detail && <div className="tiny muted">{s.detail}</div>}
              </div>
            </li>
          ))}
        </ol>
      )}
      {compact && run.status === "running" && run.steps.length > 0 && <div className="tiny muted" style={{ marginTop: 6 }}>{run.steps[run.steps.length - 1].name}…</div>}
      {run.error && <div className="error" style={{ marginTop: 8 }}>{run.error}</div>}
    </div>
  );
}
