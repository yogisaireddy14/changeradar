"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { API, api, del, errorText, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, ago } from "@/components/ui";

type Integration = { id: string; provider: string; name: string; base_url: string | null; status: string; last_sync_at: string | null };
type Server = { id: string; name: string; url: string; allowed_tools: string[]; last_status: string; last_error: string | null };
type Cap = { capability: string; label: string; used_by: string; context: string[]; binding: { id: string; server: string; tool_name: string; last_status: string; last_used_at: string | null } | null };
type Tool = { name: string; description: string };
type Source = { id: string; kind: string; name: string; config: Record<string, unknown>; slo_availability: number; slo_latency_ms: number; last_status: string; last_error: string | null };

export default function Page() { return <Suspense><Integrations /></Suspense>; }

function Integrations() {
  const initial = useSearchParams().get("tab") ?? "source";
  const [tab, setTab] = useState(initial);
  const tabs: [string, string][] = [["source", "Source control"], ["observability", "Observability"], ["mcp", "Tools (MCP)"], ["enterprise", "SAP & Pega"]];
  return (
    <>
      <PageHead title="Integrations" sub="Where ChangeRadar reads code, telemetry and enterprise systems from, and which external tools (tickets, chat, metrics) its features use through MCP." />
      <div className="tabs">{tabs.map(([k, l]) => <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "source" && <SourceControl />}{tab === "observability" && <Observability />}{tab === "mcp" && <Mcp />}{tab === "enterprise" && <Enterprise />}
    </>
  );
}

function SourceControl() {
  const { can, reloadApps } = useApp();
  const [rows, setRows] = useState<Integration[]>([]), [form, setForm] = useState({ provider: "github", name: "", base_url: "" }), [error, setError] = useState(""), [msg, setMsg] = useState("");
  const load = () => api<Integration[]>("/integrations").then(setRows).catch((e) => setError(errorText(e)));
  useEffect(() => { void load(); }, []);
  const act = async (fn: () => Promise<unknown>, ok: string) => { setError(""); setMsg(""); try { const r = await fn(); setMsg(ok + (r && typeof r === "object" && "message" in r ? ` — ${(r as { message: string }).message}` : "")); await load(); } catch (e) { setError(errorText(e)); } };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <Card className="span2" title="Connections" pad={false}>{rows.length === 0 ? <Empty title="No repository connected" /> :
        <table className="table"><thead><tr><th>Name</th><th>Provider</th><th>Status</th><th>Last sync</th><th /></tr></thead><tbody>{rows.map((r) => <tr key={r.id}><td className="strong">{r.name}</td><td><Badge tone="neutral">{r.provider}</Badge></td><td><Badge>{r.status}</Badge></td><td className="tiny muted">{ago(r.last_sync_at)}</td>
          <td>{can("admin") && <div className="row"><button className="btn sm" onClick={() => act(() => post(`/integrations/${r.id}/test`), "Connection tested")}>Test</button><button className="btn sm" onClick={() => act(async () => { const result = await post(`/integrations/${r.id}/sync`); await reloadApps(); return result; }, "Repositories synced")}>Sync repositories</button></div>}</td></tr>)}</tbody></table>}
        <div className="card-body"><ErrorBox error={error} />{msg && <div className="note">{msg}</div>}</div>
      </Card>
      {can("admin") && <Card title="Connect" sub="Tokens are read from the backend .env (GITHUB_TOKEN, GITLAB_TOKEN…), never entered here.">
        <div className="form">
          <label className="field">Provider<select className="select" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>{[["github", "GitHub"], ["gitlab", "GitLab"], ["bitbucket", "Bitbucket"], ["azure_repos", "Azure Repos"], ["local_git", "Local git clones (read-only)"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <label className="field">Name<input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Engineering GitHub" /></label>
          {form.provider !== "local_git" && <label className="field">API URL (optional, for self-hosted)<input className="input" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} /></label>}
          <button className="btn primary" disabled={form.name.length < 2} onClick={() => act(async () => { const connection = await post<Integration>("/integrations", { ...form, base_url: form.base_url || null }); await load(); if (connection.provider === "github") { try { await post(`/integrations/${connection.id}/sync`); await reloadApps(); } catch (e) { throw new Error(`Connection saved, but repository sync failed: ${errorText(e)}. Use Sync repositories to retry.`); } } return connection; }, form.provider === "github" ? "Connected and repositories synced" : "Connected")}>Connect</button>
        </div></Card>}
    </div>
  );
}

function Observability() {
  const { appId, can } = useApp();
  const [rows, setRows] = useState<Source[]>([]), [error, setError] = useState(""), [msg, setMsg] = useState(""), [kind, setKind] = useState("otlp");
  const [f, setF] = useState({ name: "", targets: "order-service=http://127.0.0.1:8203/metrics", url: "", namespace: "", environment: "local", slo_availability: 99.5, slo_latency_ms: 500 });
  const [collector, setCollector] = useState("");
  const load = useCallback(() => { if (appId) api<Source[]>(`/observability/applications/${appId}/sources`).then(setRows).catch((e) => setError(errorText(e))); }, [appId]);
  useEffect(() => { load(); if (appId) api<Record<string, string>>(`/operations/cicd?application_id=${appId}`).then((s) => setCollector(s.otel_collector)).catch(() => undefined); }, [load, appId]);
  const add = async () => {
    const config = kind === "grafana_cloud" ? { namespace: f.namespace, environment: f.environment } : kind === "scrape" ? { targets: f.targets.split(/[\n,]/).map((t) => t.trim()).filter(Boolean).map((t) => { const [service, url] = t.split("="); return { service, url }; }) } : kind === "prometheus" ? { url: f.url } : {};
    try { await post(`/observability/applications/${appId}/sources`, { kind, name: f.name || kind, config, slo_availability: Number(f.slo_availability), slo_latency_ms: Number(f.slo_latency_ms) }); setMsg("Source added"); load(); } catch (e) { setError(errorText(e)); }
  };
  const refresh = async (id: string) => { try { const r = await post<{ stored?: number; error?: string; message?: string }>(`/observability/sources/${id}/refresh`); setMsg(r.error ?? r.message ?? `Stored ${r.stored ?? 0} samples`); load(); } catch (e) { setError(errorText(e)); } };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <div className="span2 stack" style={{ gap: 16 }}>
        <Card title="Telemetry sources for this application" pad={false}>{rows.length === 0 ? <Empty title="No source configured">Add Grafana Cloud to read metrics, logs and traces, or connect an OTLP or Prometheus source.</Empty> :
          <table className="table"><thead><tr><th>Name</th><th>Kind</th><th>SLO</th><th>Status</th><th /></tr></thead><tbody>{rows.map((s) => <tr key={s.id}><td className="strong">{s.name}{s.kind === "grafana_cloud" && <div className="tiny muted">Namespace: {String(s.config.namespace ?? "")} · Environment: {String(s.config.environment ?? "")}</div>}</td><td><Badge tone="neutral">{s.kind}</Badge></td><td className="small">{s.slo_availability}% · p95 {s.slo_latency_ms} ms</td><td><Badge>{s.last_status}</Badge>{s.last_error && <div className="tiny tone-bad">{s.last_error}</div>}</td>
            <td><div className="row">{s.kind !== "otlp" && can("write") && <button className="btn sm" onClick={() => refresh(s.id)}>Pull now</button>}{can("write") && <button className="btn ghost sm" onClick={async () => { await del(`/observability/sources/${s.id}`); load(); }}>Remove</button>}</div></td></tr>)}</tbody></table>}
          <div className="card-body"><ErrorBox error={error} />{msg && <div className="note">{msg}</div>}{rows.length > 0 && <Link className="btn sm" href="/observability">View telemetry</Link>}</div></Card>
        <Card title="Send OpenTelemetry data (free, vendor-neutral)" sub="Run the OpenTelemetry Collector next to your application with this config, or point your SDK's OTLP/HTTP exporter at the endpoint. Use an ingestion token from Settings → API tokens.">
          <div className="small">OTLP/HTTP endpoint: <code>{API}/operations/otlp</code> (traces, metrics, logs)</div>
          <pre className="code" style={{ marginTop: 10 }}>{collector || "Loading…"}</pre>
        </Card>
      </div>
      {can("write") && <Card title="Add a source">
        <div className="form">
          <label className="field">Kind<select className="select" value={kind} onChange={(e) => setKind(e.target.value)}><option value="grafana_cloud">Grafana Cloud (metrics, logs, traces)</option><option value="otlp">OpenTelemetry (push)</option><option value="scrape">Prometheus /metrics endpoints (pull)</option><option value="prometheus">Prometheus server (PromQL)</option><option value="mcp">MCP metrics tool</option></select></label>
          {kind === "grafana_cloud" && <>
            <label className="field">Service namespace<input className="input" value={f.namespace} onChange={(e) => setF({ ...f, namespace: e.target.value })} placeholder="Exact service.namespace from your collector" /></label>
            <label className="field">Environment<input className="input" value={f.environment} onChange={(e) => setF({ ...f, environment: e.target.value })} /></label>
            <div className="tiny muted">Namespace and environment must exactly match the application&apos;s telemetry attributes. Configure read credentials in the backend environment. Pull now imports evidence; background pulls run every minute by default.</div>
          </>}
          <label className="field">Name<input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          {kind === "scrape" && <label className="field">Targets — service=url, one per line<textarea className="textarea" value={f.targets} onChange={(e) => setF({ ...f, targets: e.target.value })} /></label>}
          {kind === "prometheus" && <label className="field">Prometheus URL<input className="input" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} placeholder="https://prometheus.internal:9090" /></label>}
          {kind === "mcp" && <div className="tiny muted">Uses the tool bound to <b>observability.query_metrics</b> on the Tools (MCP) tab.</div>}
          <div className="grid g2" style={{ gap: 10 }}><label className="field">Availability SLO %<input className="input" type="number" step="0.1" value={f.slo_availability} onChange={(e) => setF({ ...f, slo_availability: Number(e.target.value) })} /></label><label className="field">p95 latency SLO ms<input className="input" type="number" value={f.slo_latency_ms} onChange={(e) => setF({ ...f, slo_latency_ms: Number(e.target.value) })} /></label></div>
          <button className="btn primary" disabled={kind === "grafana_cloud" && (!f.namespace.trim() || !f.environment.trim())} onClick={add}>Add source</button>
        </div></Card>}
    </div>
  );
}

function Mcp() {
  const { can } = useApp();
  const [caps, setCaps] = useState<Cap[]>([]), [servers, setServers] = useState<Server[]>([]), [tools, setTools] = useState<Record<string, Tool[]>>({}), [error, setError] = useState(""), [msg, setMsg] = useState("");
  const [form, setForm] = useState({ name: "", url: "", header: "", env: "" }), [bind, setBind] = useState<{ capability: string; server_id: string; tool_name: string; argument_map: string } | null>(null);
  const load = () => { api<Cap[]>("/mcp/capabilities").then(setCaps).catch((e) => setError(errorText(e))); api<Server[]>("/mcp/servers").then(setServers).catch(() => undefined); };
  useEffect(() => { load(); }, []);
  const act = async (fn: () => Promise<unknown>, ok?: string) => { setError(""); setMsg(""); try { const r = await fn(); if (ok) setMsg(ok); load(); return r; } catch (e) { setError(errorText(e)); } };
  const discover = async (s: Server) => { const r = await act(() => post<{ tools: Tool[] }>(`/mcp/servers/${s.id}/discover`)) as { tools: Tool[] } | undefined; if (r) setTools((t) => ({ ...t, [s.id]: r.tools })); };
  const allow = (s: Server, name: string, on: boolean) => act(() => api(`/mcp/servers/${s.id}/allowlist`, { method: "PUT", body: JSON.stringify(on ? [...s.allowed_tools, name] : s.allowed_tools.filter((t) => t !== name)) }));
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="note small">MCP connects ChangeRadar to the tools your team already uses. Each <b>capability</b> below is used by a ChangeRadar feature; bind it to a tool on any MCP server (Jira, GitHub Issues, Slack, Teams, Grafana, Confluence…). ChangeRadar itself is also available to IDEs and agents as an MCP server: <code>python backend/scripts/changeradar_mcp_server.py</code>.</div>
      <ErrorBox error={error} />{msg && <div className="note">{msg}</div>}
      <Card title="Capabilities" sub="What ChangeRadar features can do through MCP" pad={false}>
        <table className="table"><thead><tr><th>Capability</th><th>Used by</th><th>Bound tool</th><th>Status</th><th /></tr></thead><tbody>{caps.map((c) => <tr key={c.capability}>
          <td><div className="strong small">{c.label}</div><div className="tiny faint mono">{c.capability}</div></td><td className="small">{c.used_by}</td>
          <td className="small">{c.binding ? `${c.binding.server} / ${c.binding.tool_name}` : <span className="faint">not bound</span>}</td>
          <td>{c.binding ? <><Badge>{c.binding.last_status.split(":")[0]}</Badge><div className="tiny faint">{c.binding.last_used_at ? ago(c.binding.last_used_at) : "never used"}</div></> : "–"}</td>
          <td>{can("admin") && <div className="row">{c.binding && <button className="btn sm" onClick={() => act(() => post(`/mcp/bindings/${c.binding!.id}/test`), "Test call succeeded")}>Test</button>}<button className="btn sm" onClick={() => setBind({ capability: c.capability, server_id: servers[0]?.id ?? "", tool_name: "", argument_map: "" })}>{c.binding ? "Rebind" : "Bind"}</button>{c.binding && <button className="btn ghost sm" onClick={() => act(() => del(`/mcp/bindings/${c.binding!.id}`))}>Unbind</button>}</div>}</td></tr>)}</tbody></table>
        {bind && <div className="card-body" style={{ borderTop: "1px solid var(--border)" }}><div className="form cols">
          <label className="field">Server<select className="select" value={bind.server_id} onChange={(e) => setBind({ ...bind, server_id: e.target.value })}>{servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          <label className="field">Allowlisted tool<select className="select" value={bind.tool_name} onChange={(e) => setBind({ ...bind, tool_name: e.target.value })}><option value="">Select</option>{servers.find((s) => s.id === bind.server_id)?.allowed_tools.map((t) => <option key={t}>{t}</option>)}</select></label>
          <label className="field">Argument map (JSON, optional)<input className="input mono" value={bind.argument_map} onChange={(e) => setBind({ ...bind, argument_map: e.target.value })} placeholder={`{"summary": "{title}", "project": "OPS"}`} /></label>
          <div className="row"><button className="btn primary" disabled={!bind.tool_name} onClick={async () => { let map = {}; try { map = bind.argument_map ? JSON.parse(bind.argument_map) : {}; } catch { setError("Argument map must be JSON"); return; } await act(() => post("/mcp/bindings", { ...bind, argument_map: map }), "Bound"); setBind(null); }}>Save</button><button className="btn ghost" onClick={() => setBind(null)}>Cancel</button></div>
        </div><div className="tiny faint">Context available to templates: {caps.find((c) => c.capability === bind.capability)?.context.map((x) => `{${x}}`).join(", ")}</div></div>}
      </Card>
      <div className="grid g3" style={{ alignItems: "start" }}>
        <Card className="span2" title="MCP servers" sub="Only allowlisted tools can be called." pad={false}>{servers.length === 0 ? <Empty title="No MCP servers" /> : <div className="list">{servers.map((s) => (
          <div key={s.id} className="list-item" style={{ display: "block" }}>
            <div className="row between"><div><span className="strong">{s.name}</span> <span className="tiny faint mono">{s.url}</span></div><div className="row"><Badge>{s.last_status}</Badge>{can("admin") && <button className="btn sm" onClick={() => discover(s)}>Discover tools</button>}</div></div>
            {(tools[s.id] ?? s.allowed_tools.map((n) => ({ name: n, description: "" }))).map((t) => <label key={t.name} className="row small" style={{ marginTop: 6 }}><input type="checkbox" disabled={!can("admin")} checked={s.allowed_tools.includes(t.name)} onChange={(e) => allow(s, t.name, e.target.checked)} /><span className="mono">{t.name}</span><span className="tiny faint">{t.description.slice(0, 90)}</span></label>)}
          </div>))}</div>}</Card>
        {can("admin") && <Card title="Register MCP server" sub="Streamable HTTP. Secrets go in the backend environment and are referenced as env:NAME.">
          <div className="form">
            <label className="field">Name<input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field">URL<input className="input" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} placeholder="https://mcp.example.com/mcp" /></label>
            <label className="field">Auth header (optional)<input className="input" value={form.header} onChange={(e) => setForm({ ...form, header: e.target.value })} placeholder="Authorization" /></label>
            {form.header && <label className="field">Environment variable<input className="input" value={form.env} onChange={(e) => setForm({ ...form, env: e.target.value })} placeholder="JIRA_MCP_TOKEN" /></label>}
            <button className="btn primary" disabled={!form.name || !form.url} onClick={() => act(() => post("/mcp/servers", { name: form.name, url: form.url, headers: form.header ? { [form.header]: `env:${form.env}` } : {}, allowed_tools: [] }), "Registered — discover its tools next")}>Register</button>
          </div></Card>}
      </div>
    </div>
  );
}

function Enterprise() {
  const { appId, can } = useApp();
  const [f, setF] = useState({ kind: "sap_odata", base_url: "", application: "", transports_path: "" }), [result, setResult] = useState<Record<string, unknown> | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const body = () => ({ kind: f.kind, base_url: f.base_url, application_id: appId, options: f.kind === "pega_dx" ? { application: f.application || undefined } : { transports_path: f.transports_path || undefined } });
  const go = async (path: string) => { setBusy(true); setError(""); try { setResult(await post(`/enterprise/connectors/${path}`, body())); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  return (
    <div className="grid g3" style={{ alignItems: "start" }}>
      <Card title="SAP and Pega" sub="Imports SAP OData services / Pega case types into the Digital Twin and Pega Deployment Manager deployments into Deployments. Read-only; credentials come from the backend environment (SAP_USERNAME/SAP_PASSWORD, PEGA_CLIENT_ID/PEGA_CLIENT_SECRET).">
        <div className="form">
          <label className="field">System<select className="select" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="sap_odata">SAP Gateway (OData)</option><option value="pega_dx">Pega (DX API v2 + Deployment Manager)</option></select></label>
          <label className="field">Base URL<input className="input" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value })} placeholder={f.kind === "sap_odata" ? "https://sap-gw.example.com" : "https://pega.example.com/prweb"} /></label>
          {f.kind === "pega_dx" ? <label className="field">Pega application (optional)<input className="input" value={f.application} onChange={(e) => setF({ ...f, application: e.target.value })} /></label> : <label className="field">Transport entity set (optional)<input className="input" value={f.transports_path} onChange={(e) => setF({ ...f, transports_path: e.target.value })} placeholder="/sap/opu/odata/sap/ZCR_TRANSPORTS_SRV/Transports" /></label>}
          {can("admin") && <div className="row"><button className="btn" disabled={busy || !f.base_url} onClick={() => go("test")}>Test</button><button className="btn primary" disabled={busy || !f.base_url} onClick={() => go("sync")}>Import into this application</button></div>}
        </div>
      </Card>
      <Card className="span2" title="Result">{error ? <ErrorBox error={error} /> : result ? <pre className="code">{JSON.stringify(result, null, 2)}</pre> : <span className="muted small">Validated against local SAP/Pega simulators only (backend/scripts/enterprise_simulators.py); not yet against a real SAP or Pega system.</span>}</Card>
    </div>
  );
}
