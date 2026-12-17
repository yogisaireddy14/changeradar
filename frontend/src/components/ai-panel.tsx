"use client";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui";

export type AiMeta = { model?: string | null; calls?: number; est_tokens?: number; reused?: boolean; reason?: string | null; at?: number };
export type Proof = { service?: string | null; path?: string; claim?: string; what?: string; why?: string; finding?: string; evidence?: string; quote?: string };

const TONE: Record<string, string> = { healthy: "good", watch: "warn", degraded: "bad", critical: "bad", failed: "bad", insufficient_data: "", no_data: "" };

export function stateTone(state?: string | null) { return TONE[state ?? ""] ?? ""; }

/** Who decided: the model (with name and cost) or ChangeRadar's checks (no model / AI evidence did not hold up). */
export function DecidedBy({ by, meta }: { by?: string | null; meta?: AiMeta | null }) {
  if (by === "ai") {
    const cost = meta?.reused ? "reused, 0 model calls" : meta?.calls ? `${meta.calls} model call${meta.calls > 1 ? "s" : ""}${meta.est_tokens ? ` · ~${meta.est_tokens.toLocaleString()} tokens` : ""}` : "";
    return <span className="tiny faint">decided by AI{meta?.model ? ` · ${meta.model}` : ""}{cost ? ` · ${cost}` : ""}</span>;
  }
  return <span className="tiny faint">decided by ChangeRadar&apos;s checks{meta?.reason ? ` · ${meta.reason}` : ""}</span>;
}

export function PointList({ points, className = "small" }: { points?: string[] | null; className?: string }) {
  if (!points?.length) return null;
  return <ul className={className} style={{ margin: 0, paddingLeft: 18 }}>{points.map((p, i) => <li key={i} style={{ marginBottom: 4 }}>{p}</li>)}</ul>;
}

/** Claims the AI proved by quoting the telemetry / evidence. */
export function ProofList({ title, items, label }: { title: string; items?: Proof[] | null; label: (p: Proof) => ReactNode }) {
  if (!items?.length) return null;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="tiny faint" style={{ textTransform: "uppercase", letterSpacing: ".06em" }}>{title}</div>
      {items.map((p, i) => (
        <div key={i} className="small">
          <div>{label(p)}</div>
          {(p.evidence || p.quote) && <div className="tiny faint mono" style={{ marginTop: 2 }}>“{p.evidence || p.quote}”</div>}
        </div>))}
    </div>
  );
}

export function Unproven({ items }: { items?: Proof[] | null }) {
  if (!items?.length) return null;
  return (
    <details className="tiny faint">
      <summary>{items.length} AI claim{items.length > 1 ? "s" : ""} not proven by the evidence (not used)</summary>
      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{items.map((p, i) => <li key={i}>{p.service || p.path || ""} {p.what || p.why || p.finding || p.claim} — “{p.evidence || p.quote}”</li>)}</ul>
    </details>
  );
}

export function SafetyNotes({ notes }: { notes?: string[] | null }) {
  if (!notes?.length) return null;
  return <div className="warnbox small">{notes.map((n, i) => <div key={i}>{n}</div>)}</div>;
}

export function StateBadge({ state }: { state?: string | null }) {
  if (!state) return null;
  return <Badge tone={stateTone(state)}>{state.replace("_", " ")}</Badge>;
}
