"use client";
import { useId, type ReactNode } from "react";

export function Card({ title, sub, actions, children, pad = true, className = "" }: { title?: ReactNode; sub?: ReactNode; actions?: ReactNode; children?: ReactNode; pad?: boolean; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && <div className="card-head"><div><h2>{title}</h2>{sub && <p>{sub}</p>}</div>{actions && <div className="row">{actions}</div>}</div>}
      {pad ? <div className="card-body">{children}</div> : children}
    </section>
  );
}

export function Stat({ label, value, sub, tone, children }: { label: ReactNode; value: ReactNode; sub?: ReactNode; tone?: "good" | "warn" | "bad" | "accent"; children?: ReactNode }) {
  return <div className="card stat"><div className="stat-label">{label}</div><div className={`stat-value ${tone ? `tone-${tone}` : ""}`}>{value}</div>{sub && <div className="stat-sub">{sub}</div>}{children}</div>;
}

const toneFor: Record<string, string> = {
  blocked: "bad", ready: "good", ready_with_prerequisites: "warn", critical: "bad", high: "bad", medium: "warn", low: "good",
  healthy: "good", breaching: "bad", at_risk: "warn", degraded: "bad", failed: "bad", succeeded: "good", success: "good", insufficient_data: "neutral",
  supported: "good", contradicted: "bad", inconclusive: "warn", open: "bad", acknowledged: "warn", investigating: "warn", mitigated: "accent", resolved: "good",
  sev1: "bad", sev2: "bad", sev3: "warn", sev4: "neutral", approved: "good", rejected: "bad", executed: "good", pending_approval: "warn", tests_failed: "bad",
  awaiting_approval: "warn", not_needed: "neutral", watch: "warn", completed: "good", changes_requested: "warn", interrupted: "warn", running: "accent", ok: "good", connected: "good",
};
export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  const key = String(tone ?? children).toLowerCase().replace(/ /g, "_");
  return <span className={`badge ${tone && ["good", "warn", "bad", "accent", "neutral"].includes(tone) ? tone : toneFor[key] ?? "neutral"}`}>{children}</span>;
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty"><div className="strong" style={{ color: "var(--text)" }}>{title}</div>{children && <div className="small">{children}</div>}{action}</div>;
}

export function ErrorBox({ error }: { error?: string }) {
  return error ? <div className="error">{error}</div> : null;
}

export function Spinner() { return <span className="spin" />; }

export function Ring({ value, size = 72, stroke = 8, tone = "accent", label }: { value: number | null | undefined; size?: number; stroke?: number; tone?: string; label?: ReactNode }) {
  const v = Math.max(0, Math.min(100, value ?? 0));
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const color = tone === "good" ? "var(--good)" : tone === "warn" ? "var(--warn)" : tone === "bad" ? "var(--bad)" : "var(--accent)";
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--panel-2)" strokeWidth={stroke} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={stroke} strokeLinecap="round" strokeDasharray={`${(v / 100) * c} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text x="50%" y="52%" textAnchor="middle" dominantBaseline="middle" fill="var(--text)" fontSize={size / 5} fontWeight={650}>{label ?? (value == null ? "–" : `${Math.round(v)}%`)}</text>
    </svg>
  );
}

export function Sparkline({ values, width = 120, height = 32, color = "var(--accent)" }: { values: (number | null)[]; width?: number; height?: number; color?: string }) {
  const vals = values.map((v) => v ?? 0);
  if (vals.length < 2) return <svg width={width} height={height} />;
  const max = Math.max(...vals, 1e-9), min = Math.min(...vals, 0);
  const pts = vals.map((v, i) => `${(i / (vals.length - 1)) * width},${height - 2 - ((v - min) / (max - min || 1)) * (height - 4)}`).join(" ");
  return <svg width={width} height={height}><polyline points={pts} fill="none" stroke={color} strokeWidth={1.6} /></svg>;
}

export function AreaChart({ series, height = 180, yLabel, markers = [], color = "var(--accent)", format = (v: number) => String(Math.round(v)) }: {
  series: { t: string; v: number | null }[]; height?: number; yLabel?: string; markers?: { t: string; label: string; tone?: string }[]; color?: string; format?: (v: number) => string;
}) {
  const width = 640, padL = 40, padB = 22, padT = 10;
  const vals = series.map((p) => p.v ?? 0);
  const max = Math.max(...vals, 1);
  const t0 = series.length ? new Date(series[0].t).getTime() : 0, t1 = series.length ? new Date(series[series.length - 1].t).getTime() : 1;
  const x = (t: string) => padL + ((new Date(t).getTime() - t0) / (t1 - t0 || 1)) * (width - padL - 8);
  const y = (v: number) => padT + (1 - v / max) * (height - padT - padB);
  const line = series.map((p) => `${x(p.t)},${y(p.v ?? 0)}`).join(" ");
  const id = `g${useId().replace(/:/g, "")}`;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} preserveAspectRatio="none">
      <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={color} stopOpacity="0.28" /><stop offset="1" stopColor={color} stopOpacity="0" /></linearGradient></defs>
      {[0, 0.5, 1].map((f) => <g key={f}><line x1={padL} x2={width - 8} y1={y(max * f)} y2={y(max * f)} stroke="var(--border)" strokeDasharray="3 4" /><text x={padL - 6} y={y(max * f) + 4} textAnchor="end" fontSize="10" fill="var(--faint)">{format(max * f)}</text></g>)}
      {series.length > 1 && <><polygon points={`${padL},${y(0)} ${line} ${x(series[series.length - 1].t)},${y(0)}`} fill={`url(#${id})`} /><polyline points={line} fill="none" stroke={color} strokeWidth="2" /></>}
      {markers.map((m) => new Date(m.t).getTime() >= t0 && <g key={m.t + m.label}><line x1={x(m.t)} x2={x(m.t)} y1={padT} y2={height - padB} stroke={m.tone === "bad" ? "var(--bad)" : "var(--warn)"} strokeDasharray="4 3" /><text x={x(m.t) + 4} y={padT + 10} fontSize="10" fill="var(--muted)">{m.label}</text></g>)}
      {series.length > 1 && [series[0], series[series.length - 1]].map((p, i) => <text key={i} x={i ? width - 8 : padL} y={height - 6} fontSize="10" fill="var(--faint)" textAnchor={i ? "end" : "start"}>{new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</text>)}
      {yLabel && <text x={4} y={12} fontSize="10" fill="var(--faint)">{yLabel}</text>}
    </svg>
  );
}

export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  let list: string[] = [], table: string[][] = [], ordered = false;
  const inline = (s: string, k: number) => {
    const parts = s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    return <span key={k}>{parts.map((p, i) => p.startsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong> : p.startsWith("`") ? <code key={i}>{p.slice(1, -1)}</code> : p)}</span>;
  };
  const flush = () => {
    if (list.length) { const L = ordered ? "ol" : "ul"; out.push(<L key={out.length}>{list.map((l, i) => <li key={i}>{inline(l, i)}</li>)}</L>); list = []; }
    if (table.length) { out.push(<table key={out.length}><tbody>{table.filter((r) => !r.every((c) => /^-+$/.test(c.trim()))).map((r, i) => <tr key={i}>{r.map((c, j) => i === 0 ? <th key={j}>{inline(c.replace(/<br>/g, " · "), j)}</th> : <td key={j}>{inline(c.replace(/<br>/g, " · "), j)}</td>)}</tr>)}</tbody></table>); table = []; }
  };
  lines.forEach((raw) => {
    const l = raw.trimEnd();
    if (/^\s*[-*] /.test(l)) { if (table.length) flush(); ordered = false; list.push(l.replace(/^\s*[-*] /, "")); return; }
    if (/^\d+\. /.test(l)) { if (table.length) flush(); ordered = true; list.push(l.replace(/^\d+\. /, "")); return; }
    if (l.startsWith("|")) { if (list.length) flush(); table.push(l.replace(/^\||\|$/g, "").split("|").map((c) => c.trim())); return; }
    flush();
    if (l.startsWith("### ")) out.push(<h3 key={out.length}>{l.slice(4)}</h3>);
    else if (l.startsWith("## ")) out.push(<h2 key={out.length}>{l.slice(3)}</h2>);
    else if (l.startsWith("# ")) out.push(<h1 key={out.length}>{l.slice(2)}</h1>);
    else if (l.trim()) out.push(<p key={out.length}>{inline(l, 0)}</p>);
  });
  flush();
  return <div className="md">{out}</div>;
}

export function Diff({ text }: { text: string }) {
  return <pre className="diff">{text.split("\n").map((l, i) => <div key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : ""}>{l || " "}</div>)}</pre>;
}

export function ago(iso?: string | null) {
  if (!iso) return "–";
  const s = (Date.now() - new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z").getTime()) / 1000;
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export const fmt = (v: number | null | undefined, digits = 1, unit = "") => (v == null ? "–" : `${Number(v).toFixed(digits)}${unit}`);
