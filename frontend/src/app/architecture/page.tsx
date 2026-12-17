"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { AIProgress, useAIRun } from "@/components/ai-run";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, Stat, fmt } from "@/components/ui";
import { GraphViewport } from "@/components/graph-viewport";

type Node = { id: string; name: string; type?: string; component_type?: string; technology?: string; engineReference?: DataAsset };
type DataAsset = { id: string; component_id: string; component: string; asset_type: string; name: string; source_file: string };
type Edge = { source: string; target: string; label?: string; discovery_method?: string; runtime_verified?: boolean; runtime?: { observations: number; errors: number; routes: string[] } | null };
type Twin = { nodes: Node[]; edges: Edge[]; apis: { component: string; method: string; path: string; source_file: string }[]; data_assets: DataAsset[] };
type Integration = { id: string; name: string; provider: string };

function layout(nodes: Node[], edges: Edge[]) {
  // layered layout: callers left, callees right (longest path from sources)
  const incoming = new Map(nodes.map((n) => [n.id, 0]));
  edges.forEach((e) => incoming.set(e.target, (incoming.get(e.target) ?? 0) + 1));
  const level = new Map<string, number>();
  const visit = (id: string, d: number, seen: Set<string>) => {
    if (seen.has(id)) return;
    if ((level.get(id) ?? -1) >= d) return;
    level.set(id, d); seen.add(id);
    edges.filter((e) => e.source === id).forEach((e) => visit(e.target, d + 1, new Set(seen)));
  };
  nodes.filter((n) => !incoming.get(n.id)).forEach((n) => visit(n.id, 0, new Set()));
  nodes.forEach((n) => { if (!level.has(n.id)) level.set(n.id, 0); });
  const cols = new Map<number, Node[]>();
  nodes.forEach((n) => { const l = Math.min(level.get(n.id)!, 6); cols.set(l, [...(cols.get(l) ?? []), n]); });
  const pos = new Map<string, { x: number; y: number }>();
  const maxRows = Math.max(...[...cols.values()].map((c) => c.length), 1);
  [...cols.entries()].forEach(([l, col]) => col.forEach((n, i) => pos.set(n.id, { x: 90 + l * 210, y: 50 + (i + (maxRows - col.length) / 2) * 86 })));
  return { pos, width: 180 + (Math.max(...cols.keys(), 0) + 1) * 210, height: 60 + maxRows * 86 };
}

export default function ArchitecturePage() {
  const { appId, can } = useApp();
  const [twin, setTwin] = useState<Twin | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(false), [selected, setSelected] = useState<string | null>(null);
  const [integrations, setIntegrations] = useState<Integration[]>([]), [form, setForm] = useState({ integration_id: "", repository: "", branch: "" });
  const load = useCallback(() => { if (appId) api<Twin>(`/discovery/applications/${appId}/digital-twin`).then(setTwin).catch((e) => setError(errorText(e))); }, [appId]);
  useEffect(() => { load(); api<Integration[]>("/integrations").then((r) => { setIntegrations(r); setForm((f) => ({ ...f, integration_id: f.integration_id || r[0]?.id || "" })); }).catch(() => undefined); }, [load]);
  const ai = useAIRun({ kinds: ["discovery"], applicationId: appId, onFinished: () => { void load(); } });
  const discover = async () => { setBusy(true); setError(""); try { await ai.track((h) => post("/discovery/repositories", { ...form, application_id: appId, branch: form.branch || null }, h), async () => undefined); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const verify = async () => { setBusy(true); setError(""); try { await post(`/discovery/applications/${appId}/runtime-topology/refresh`); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); } };
  const displayGraph = useMemo(() => {
    if (!twin) return null;
    const knownComponents = new Set(twin.nodes.map((node) => node.id));
    // Engine references come from source files; they are not verified database instances.
    const references = twin.data_assets.filter((asset) => asset.asset_type === "database_or_cache_engine" && knownComponents.has(asset.component_id));
    const nodes: Node[] = references.map((asset) => ({ id: `engine-reference:${asset.id}`, name: asset.name, type: "engine_reference", technology: "Engine reference", engineReference: asset }));
    const edges: Edge[] = references.map((asset) => ({ source: asset.component_id, target: `engine-reference:${asset.id}`, label: "REFERENCES_ENGINE", discovery_method: "engine_reference" }));
    return { nodes: [...twin.nodes, ...nodes], edges: [...twin.edges, ...edges] };
  }, [twin]);
  const g = useMemo(() => displayGraph ? layout(displayGraph.nodes, displayGraph.edges) : null, [displayGraph]);
  const names = new Map(displayGraph?.nodes.map((n) => [n.id, n.name]));
  const sel = displayGraph?.nodes.find((n) => n.id === selected);
  const isDatabase = Boolean(sel?.engineReference || ["database", "datastore", "data_store"].includes((sel?.type || sel?.component_type || "").toLowerCase()));
  const tableComponentId = sel?.engineReference?.component_id ?? sel?.id;
  const tableComponentName = sel?.engineReference?.component ?? sel?.name;
  const verified = twin?.edges.filter((e) => e.runtime_verified).length ?? 0;
  return (
    <NeedApp>
      <PageHead title="Architecture" sub="The Digital Twin: services, their dependencies, APIs and data stores — discovered from source code and confirmed with runtime traces." actions={can("write") && <button className="btn" onClick={verify} disabled={busy}>Verify with runtime traces</button>} />
      <ErrorBox error={error} />
      {ai.run && <AIProgress run={ai.run} recovering={ai.recovering} onClose={ai.clear} />}
      <div className="grid g4">
        <Stat label="Components" value={twin?.nodes.length ?? "–"} /><Stat label="Dependencies" value={twin?.edges.length ?? "–"} />
        <Stat label="Runtime-verified" value={verified} tone={verified ? "good" : undefined} sub="edges seen in traces" /><Stat label="APIs" value={twin?.apis.length ?? "–"} sub={`${twin?.data_assets.length ?? 0} data assets`} />
      </div>
      <div className="grid g3" style={{ alignItems: "start" }}>
        <Card className="span2" title="Dependency map" sub="Arrows show dependencies. Dashed database-engine references are source evidence, not confirmed database instances. Green edges were observed at runtime." pad={false}>
          {!displayGraph || displayGraph.nodes.length === 0 ? <Empty title="Not discovered yet">Run discovery on the application&apos;s repository.</Empty> : g && (
            <GraphViewport width={g.width} height={g.height} label="Architecture dependency graph">{(zoom) => <svg width={g.width * zoom} height={g.height * zoom} viewBox={`0 0 ${g.width} ${g.height}`} style={{ display: "block" }}>
              <defs><marker id="arr" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="var(--faint)" /></marker></defs>
              {displayGraph.edges.map((e, i) => { const a = g.pos.get(e.source), b = g.pos.get(e.target); if (!a || !b) return null;
                const color = e.runtime?.errors ? "var(--bad)" : e.runtime_verified ? "var(--good)" : "var(--border-2)";
                const dim = selected && e.source !== selected && e.target !== selected;
                return <path key={i} d={`M${a.x + 70},${a.y} C${a.x + 140},${a.y} ${b.x - 140},${b.y} ${b.x - 72},${b.y}`} fill="none" stroke={color} strokeWidth={e.runtime_verified ? 2 : 1.4} strokeDasharray={(e.discovery_method === "documented_architecture" || e.discovery_method === "engine_reference") && !e.runtime_verified ? "5 4" : undefined} markerEnd="url(#arr)" opacity={dim ? 0.15 : 1} />; })}
              {displayGraph.nodes.map((n) => { const p = g.pos.get(n.id)!; const on = selected === n.id; return (
                <g key={n.id} transform={`translate(${p.x - 70},${p.y - 24})`} role="button" tabIndex={0} aria-label={`${n.name}${n.engineReference ? " engine reference" : " component"}`} aria-pressed={on} onClick={() => setSelected(on ? null : n.id)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelected(on ? null : n.id); } }} style={{ cursor: "pointer" }}>
                  <title>{n.engineReference ? `${n.name}: engine reference in ${n.engineReference.source_file}` : n.name}</title>
                  <rect width="140" height="48" rx="10" fill={n.engineReference ? "var(--accent-soft)" : "var(--panel-2)"} stroke={on || n.engineReference ? "var(--accent)" : "var(--border-2)"} strokeWidth={on ? 2 : 1} strokeDasharray={n.engineReference ? "4 3" : undefined} />
                  <text x="12" y="21" fontSize="12.5" fontWeight="600" fill="var(--text)">{n.name.length > 17 ? n.name.slice(0, 16) + "…" : n.name}</text>
                  <text x="12" y="37" fontSize="10.5" fill="var(--faint)">{(n.technology || n.component_type || "").slice(0, 22)}</text>
                </g>); })}
            </svg>}</GraphViewport>)}
        </Card>
        <div className="stack" style={{ gap: 16 }}>
          <div className="architecture-details" role="region" aria-label="Selected component details" tabIndex={0}>
          {sel && isDatabase ? <Card title={sel.name} sub={sel.engineReference ? "Database or cache engine reference" : "Database component"}>
            {sel.engineReference && <><p className="small muted">Found in {sel.engineReference.component}. This identifies an engine mentioned in source code, not a confirmed database instance or connection.</p>
            <div className="tiny faint strong" style={{ marginTop: 12 }}>SOURCE FILE</div><div className="mono tiny" style={{ overflowWrap: "anywhere" }}>{sel.engineReference.source_file}</div></>}
            <div className="tiny faint strong" style={{ marginTop: 12 }}>DISCOVERED TABLES</div>
            <p className="tiny muted">Tables are grouped by their source component. Their database association has not been verified.</p>
            {twin!.data_assets.filter((a) => a.asset_type === "table").length === 0 ? <p className="small muted" style={{ marginTop: 6 }}>No tables were found in the scanned source. Run discovery on the repository containing the schema or migrations.</p> : <>
              {twin!.data_assets.some((a) => a.component_id === tableComponentId && a.asset_type === "table") && <>
                <div className="small strong" style={{ marginTop: 10 }}>Found in {tableComponentName}</div>
                <ul className="small" style={{ paddingLeft: 18 }}>{twin!.data_assets.filter((a) => a.component_id === tableComponentId && a.asset_type === "table").map((a) => <li key={a.id}><span className="mono">{a.name}</span><div className="tiny faint">{a.source_file}</div></li>)}</ul>
              </>}
              {twin!.data_assets.some((a) => a.component_id !== tableComponentId && a.asset_type === "table") && <>
                <div className="small strong" style={{ marginTop: 10 }}>Found in other components</div>
                <p className="tiny muted">These may belong to a different database.</p>
                <ul className="small" style={{ paddingLeft: 18 }}>{twin!.data_assets.filter((a) => a.component_id !== tableComponentId && a.asset_type === "table").map((a) => <li key={a.id}><span className="mono">{a.name}</span><div className="tiny faint">{a.component}: {a.source_file}</div></li>)}</ul>
              </>}
            </>}
          </Card> : sel ? <Card title={sel.name} sub={sel.technology}>
            <div className="tiny faint strong">DEPENDENCIES</div>{displayGraph!.edges.filter((e) => e.source === sel.id).map((e, i) => <div key={i} className="row small between"><span>{names.get(e.target)}</span>{e.discovery_method === "engine_reference" ? <Badge tone="neutral">engine reference</Badge> : e.runtime_verified ? <Badge tone="good">{`${e.runtime?.observations ?? 0} calls`}</Badge> : <Badge tone="neutral">static</Badge>}</div>)}
            <div className="tiny faint strong" style={{ marginTop: 10 }}>USED BY</div>{displayGraph!.edges.filter((e) => e.target === sel.id).map((e, i) => <div key={i} className="small">{names.get(e.source)}</div>)}
            <div className="tiny faint strong" style={{ marginTop: 10 }}>APIS</div>{twin!.apis.filter((a) => a.component === sel.name).map((a, i) => <div key={i} className="mono tiny">{a.method} {a.path}</div>)}
          </Card> : <Card title="Details"><span className="muted small">Select a component or database engine reference to see its evidence.</span></Card>}
          </div>
          {can("write") && <Card title="Discover from repository">
            <div className="form">
              <label className="field">Connection<select className="select" value={form.integration_id} onChange={(e) => setForm({ ...form, integration_id: e.target.value })}>{integrations.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</select></label>
              <label className="field">Repository<input className="input" placeholder="owner/repo" value={form.repository} onChange={(e) => setForm({ ...form, repository: e.target.value })} /></label>
              <label className="field">Branch<input className="input" placeholder="default branch" value={form.branch} onChange={(e) => setForm({ ...form, branch: e.target.value })} /></label>
              <button className="btn primary" disabled={busy || !form.repository || !form.integration_id} onClick={discover}>{busy ? "Working…" : "Run discovery"}</button>
            </div></Card>}
        </div>
      </div>
      {twin && twin.data_assets.length > 0 && <Card title="Data assets" pad={false}><table className="table"><thead><tr><th>Component</th><th>Type</th><th>Name</th></tr></thead><tbody>{twin.data_assets.slice(0, 30).map((d, i) => <tr key={i}><td>{d.component}</td><td><Badge tone="neutral">{d.asset_type}</Badge></td><td className="mono">{d.name}</td></tr>)}</tbody></table></Card>}
      {twin && <div className="tiny faint">{fmt(twin.edges.length ? (100 * verified) / twin.edges.length : 0, 0)}% of dependencies confirmed by runtime traces.</div>}
    </NeedApp>
  );
}
