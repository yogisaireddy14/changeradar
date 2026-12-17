"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, del, errorText, patch, post, type App } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, ago } from "@/components/ui";

type UserRow = { id: string; email: string; name: string; role: string; active: boolean; last_login_at: string | null };
type Token = { id: string; name: string; scope: string; role: string; prefix: string; revoked: boolean; last_used_at: string | null; created_at: string };
type Check = { check: string; ok: boolean; detail: string; severity: string };
type Backup = { file: string; bytes: number; created_at: string };
type Audit = { id: string; actor: string; action: string; resource: string; status_code: number; created_at: string };

export default function Page() { return <Suspense><Settings /></Suspense>; }

function Settings() {
  const { can, authEnabled } = useApp();
  const [tab, setTab] = useState(useSearchParams().get("tab") ?? "applications");
  const tabs: [string, string, boolean][] = [["applications", "Applications", true], ["users", "Users & roles", can("admin") && authEnabled], ["tokens", "API tokens", can("admin") && authEnabled], ["operations", "Backup & readiness", can("admin")], ["audit", "Audit log", can("admin") && authEnabled]];
  return (
    <>
      <PageHead title="Settings" sub={authEnabled ? "Applications, people and roles, machine tokens, backups, production readiness and the audit trail." : "Authentication is off (AUTH_ENABLED=false): single-user local mode. Enable it for users, roles and per-organization isolation."} />
      <div className="tabs">{tabs.filter((t) => t[2]).map(([k, l]) => <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "applications" && <Applications />}{tab === "users" && <Users />}{tab === "tokens" && <Tokens />}{tab === "operations" && <Operations />}{tab === "audit" && <AuditLog />}
    </>
  );
}

function Applications() {
  const { apps, reloadApps, can, setAppId } = useApp();
  const [f, setF] = useState({ name: "", slug: "", technology: "", environment: "Production", criticality: "High", owner: "", description: "" }), [error, setError] = useState("");
  const create = async () => { setError(""); try { const a = await post<App>("/applications", f); await reloadApps(); setAppId(a.id); setF({ ...f, name: "", slug: "", description: "" }); } catch (e) { setError(errorText(e)); } };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <Card className="span2" title="Applications" pad={false}>{apps.length === 0 ? <Empty title="No applications" /> : <table className="table"><thead><tr><th>Name</th><th>Technology</th><th>Criticality</th><th>Owner</th></tr></thead><tbody>{apps.map((a) => <tr key={a.id}><td><div className="strong">{a.name}</div><div className="tiny faint">{a.slug}</div><div className="tiny faint" style={{ fontFamily: "var(--mono, monospace)", userSelect: "all" }} title="Application id: used by OpenTelemetry and CI/CD">id {a.id}</div></td><td className="small">{a.technology}</td><td><Badge>{a.criticality}</Badge></td><td className="small">{a.owner}</td></tr>)}</tbody></table>}</Card>
      {can("write") && <Card title="Add application">
        <div className="form">
          <label className="field">Name<input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value, slug: e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") })} /></label>
          <label className="field">Slug<input className="input" value={f.slug} onChange={(e) => setF({ ...f, slug: e.target.value })} /></label>
          <label className="field">Technology<input className="input" value={f.technology} onChange={(e) => setF({ ...f, technology: e.target.value })} placeholder="Java, Node.js, Python" /></label>
          <div className="grid g2" style={{ gap: 10 }}><label className="field">Criticality<select className="select" value={f.criticality} onChange={(e) => setF({ ...f, criticality: e.target.value })}>{["Critical", "High", "Medium", "Low"].map((x) => <option key={x}>{x}</option>)}</select></label><label className="field">Owner<input className="input" value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} /></label></div>
          <ErrorBox error={error} /><button className="btn primary" disabled={f.name.length < 2 || f.slug.length < 2} onClick={create}>Add</button>
        </div></Card>}
    </div>
  );
}

function Users() {
  const { user } = useApp();
  const [rows, setRows] = useState<UserRow[]>([]), [f, setF] = useState({ name: "", email: "", role: "engineer", password: "" }), [error, setError] = useState("");
  const load = () => api<UserRow[]>("/auth/users").then(setRows).catch((e) => setError(errorText(e)));
  useEffect(() => { void load(); }, []);
  const act = async (fn: () => Promise<unknown>) => { setError(""); try { await fn(); await load(); } catch (e) { setError(errorText(e)); } };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <Card className="span2" title="People" sub="Viewer: read only · Engineer: analyse, plan, deploy, handle incidents · Admin: also users, tokens, integrations, MCP, backups" pad={false}>
        <table className="table"><thead><tr><th>User</th><th>Role</th><th>Last sign-in</th><th /></tr></thead><tbody>{rows.map((u) => <tr key={u.id}><td><div className="strong">{u.name}</div><div className="tiny faint">{u.email}</div></td>
          <td><select className="select" style={{ width: 130 }} value={u.role} disabled={u.id === user?.id} onChange={(e) => act(() => patch(`/auth/users/${u.id}`, { role: e.target.value }))}>{["viewer", "engineer", "admin"].map((r) => <option key={r}>{r}</option>)}</select></td>
          <td className="tiny muted">{ago(u.last_login_at)}</td><td>{u.id !== user?.id && <button className="btn sm" onClick={() => act(() => patch(`/auth/users/${u.id}`, { active: !u.active }))}>{u.active ? "Disable" : "Enable"}</button>}</td></tr>)}</tbody></table>
        <div className="card-body"><ErrorBox error={error} /></div></Card>
      <Card title="Invite user" sub="Share the initial password securely; they can be given a new one here later.">
        <div className="form">
          <label className="field">Name<input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          <label className="field">Email<input className="input" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label className="field">Role<select className="select" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{["viewer", "engineer", "admin"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <label className="field">Initial password<input className="input" type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          <button className="btn primary" onClick={() => act(async () => { await post("/auth/users", f); setF({ name: "", email: "", role: "engineer", password: "" }); })}>Add user</button>
        </div></Card>
    </div>
  );
}

function Tokens() {
  const [rows, setRows] = useState<Token[]>([]), [f, setF] = useState({ name: "", scope: "ingest", role: "viewer" }), [created, setCreated] = useState(""), [error, setError] = useState("");
  const load = () => api<Token[]>("/auth/tokens").then(setRows).catch((e) => setError(errorText(e)));
  useEffect(() => { void load(); }, []);
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <Card className="span2" title="API tokens" sub="ingest: OpenTelemetry/CI deployment events only · api: REST and the ChangeRadar MCP server, limited to the token's role" pad={false}>
        {rows.length === 0 ? <Empty title="No tokens" /> : <table className="table"><thead><tr><th>Name</th><th>Scope</th><th>Prefix</th><th>Last used</th><th /></tr></thead><tbody>{rows.map((t) => <tr key={t.id}><td className="strong">{t.name}</td><td><Badge tone="neutral">{t.scope === "api" ? `api · ${t.role}` : "ingest"}</Badge></td><td className="mono tiny">{t.prefix}…</td><td className="tiny muted">{ago(t.last_used_at)}</td><td>{t.revoked ? <Badge tone="bad">revoked</Badge> : <button className="btn sm danger" onClick={async () => { await del(`/auth/tokens/${t.id}`); load(); }}>Revoke</button>}</td></tr>)}</tbody></table>}
      </Card>
      <Card title="Create token">
        <div className="form">
          <label className="field">Name<input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="otel-collector-prod" /></label>
          <label className="field">Scope<select className="select" value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })}><option value="ingest">ingest (telemetry, deployments)</option><option value="api">api (REST / MCP)</option></select></label>
          {f.scope === "api" && <label className="field">Role<select className="select" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{["viewer", "engineer"].map((r) => <option key={r}>{r}</option>)}</select></label>}
          <button className="btn primary" disabled={f.name.length < 2} onClick={async () => { setError(""); try { const r = await post<{ token: string }>("/auth/tokens", f); setCreated(r.token); load(); } catch (e) { setError(errorText(e)); } }}>Create</button>
          {created && <div className="warnbox small">Copy now — it will not be shown again:<pre className="code" style={{ marginTop: 6, whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{created}</pre></div>}
          <ErrorBox error={error} />
        </div></Card>
    </div>
  );
}

function Operations() {
  const [checks, setChecks] = useState<{ ready: boolean; checks: Check[] } | null>(null), [backups, setBackups] = useState<Backup[]>([]), [msg, setMsg] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const load = useCallback(() => { api<{ ready: boolean; checks: Check[] }>("/admin/readiness").then(setChecks).catch((e) => setError(errorText(e))); api<Backup[]>("/admin/backups").then(setBackups).catch(() => undefined); }, []);
  useEffect(() => { load(); }, [load]);
  const backup = async () => { setBusy(true); try { const r = await post<{ file: string; bytes: number }>("/admin/backups"); setMsg(`Backup created (${Math.round(r.bytes / 1024)} KB)`); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const verify = async (file: string) => { try { const r = await post<{ valid: boolean }>(`/admin/backups/${encodeURIComponent(file)}/verify`); setMsg(`${file}: ${r.valid ? "valid (checksums and integrity OK)" : "INVALID"}`); } catch (e) { setError(errorText(e)); } };
  return (
    <div className="grid g2" style={{ alignItems: "start" }}>
      <Card title="Production readiness" sub="Computed from the running configuration." actions={checks && <Badge tone={checks.ready ? "good" : "bad"}>{checks.ready ? "required checks pass" : "not ready"}</Badge>} pad={false}>
        <div className="list">{checks?.checks.map((c) => <div key={c.check} className="list-item"><span className={`dot ${c.ok ? "good" : c.severity === "required" ? "bad" : "warn"}`} style={{ marginTop: 6 }} /><div style={{ flex: 1 }}><div className="small strong">{c.check}</div><div className="tiny muted">{c.detail}</div></div><Badge tone="neutral">{c.severity}</Badge></div>)}</div>
      </Card>
      <Card title="Backups" sub="Consistent copies of every store (database, graph, checkpoints, vectors). Restore with the API stopped: python scripts/backup_restore.py restore <file>" actions={<button className="btn sm primary" onClick={backup} disabled={busy}>Back up now</button>} pad={false}>
        {backups.length === 0 ? <Empty title="No backups yet" /> : <div className="list">{backups.map((b) => <div key={b.file} className="list-item"><div style={{ flex: 1 }}><div className="mono tiny">{b.file}</div><div className="tiny faint">{Math.round(b.bytes / 1024)} KB · {ago(b.created_at)}</div></div><button className="btn sm" onClick={() => verify(b.file)}>Verify</button></div>)}</div>}
        <div className="card-body">{msg && <div className="note">{msg}</div>}<ErrorBox error={error} /></div>
      </Card>
    </div>
  );
}

function AuditLog() {
  const [rows, setRows] = useState<Audit[]>([]);
  useEffect(() => { api<Audit[]>("/audit?limit=200").then(setRows).catch(() => undefined); }, []);
  return <Card title="Audit log" sub="Every write and sign-in, newest first." pad={false}>{rows.length === 0 ? <Empty title="No entries" /> : <table className="table"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Result</th></tr></thead><tbody>{rows.map((r) => <tr key={r.id}><td className="tiny muted">{new Date(r.created_at).toLocaleString()}</td><td className="small">{r.actor}</td><td className="mono tiny">{r.action}</td><td><Badge tone={r.status_code < 400 ? "good" : "bad"}>{String(r.status_code)}</Badge></td></tr>)}</tbody></table>}</Card>;
}
