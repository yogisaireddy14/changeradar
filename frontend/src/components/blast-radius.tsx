"use client";
import { useEffect, useId, useMemo, useState } from "react";
import { api, errorText, type Analysis, type Plan } from "@/lib/api";
import { GraphViewport } from "@/components/graph-viewport";

type Dependent = { component_id?: string; component_name?: string; name?: string; depth?: number; relationship?: string; confidence?: number };
type Finding = NonNullable<Plan["verdict"]>["blast_radius"][number];
type GraphNode = { id: string; name: string; type?: string };
type GraphEdge = { source: string; target: string; label?: string; evidence?: string; runtime_verified?: boolean; discovery_method?: string };
type Graph = { nodes: GraphNode[]; edges: GraphEdge[] };
type ViewNode = GraphNode & { depth: number; changed: boolean; pathOnly?: boolean; confidence?: number; finding?: Finding };
// Ignore separators in service names while retaining unambiguous matching below.
const key = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/g, "");
const status = (node: ViewNode) => node.changed ? "changed" : node.pathOnly ? "unknown" : node.depth === 1 ? "direct" : node.depth === 2 ? "second" : "distant";
const labels = { changed: "Changed component", direct: "1 hop away", second: "2 hops away", distant: "3+ hops away", unknown: "Distance unknown" };
// These colors encode dependency distance only; they are not measured impact severity.
const colors = { changed: "#e44953", direct: "#ee882f", second: "#d9ad38", distant: "#a89b67", unknown: "var(--muted)" };
const fills = { changed: "color-mix(in srgb, #e44953 20%, var(--panel))", direct: "color-mix(in srgb, #ee882f 17%, var(--panel))", second: "color-mix(in srgb, #d9ad38 14%, var(--panel))", distant: "color-mix(in srgb, #a89b67 10%, var(--panel))", unknown: "var(--panel-2)" };
const aiLabels = { breaks: "AI: may break", degraded: "AI: may degrade", safe: "AI: assessed safe" };

export function BlastRadius({ analysis, applicationId, dependents, verdict, evidence }: { analysis: Analysis; applicationId?: string | null; dependents: Dependent[]; verdict?: Finding[]; evidence?: Record<string, unknown>[] }) {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const marker = `blast-arrow-${useId().replace(/:/g, "")}`;
  useEffect(() => {
    let live = true;
    setGraph(null); setError(""); setSelected(null);
    if (!applicationId) { setError("No application is linked to this assessment."); return; }
    api<Graph>(`/discovery/applications/${encodeURIComponent(applicationId)}/dependency-graph`)
      .then((data) => { if (live) setGraph(data); })
      .catch((err) => { if (live) setError(errorText(err)); });
    return () => { live = false; };
  }, [applicationId]);

  const view = useMemo(() => {
    const nodes = graph?.nodes ?? [];
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const uniqueByName = (name: string) => {
      const hits = nodes.filter((n) => key(n.name) === key(name));
      return hits.length === 1 ? hits[0] : undefined;
    };
    const included = new Map<string, ViewNode>();
    const resolve = (id: string | undefined, name: string | undefined) => (id ? byId.get(id) : undefined) ?? (name ? uniqueByName(name) : undefined);
    for (const item of dependents) {
      const node = resolve(item.component_id, item.component_name || item.name);
      if (node) included.set(node.id, { ...node, depth: item.depth ?? 0, changed: false, pathOnly: item.depth == null, confidence: item.confidence });
    }
    for (const component of analysis.affected_components) {
      const node = resolve(component.component_id, component.component_name);
      if (node) included.set(node.id, { ...node, depth: 0, changed: true });
    }
    // A risk assessment can map a changed component from file paths even if it was absent from the analysis summary.
    // Its saved path evidence can identify that graph node only when the name is unique.
    const evidenceEdges = (evidence ?? []).filter((e) => e.type === "dependency_edge");
    for (const edge of evidenceEdges) {
      for (const field of ["component", "changed_component"]) {
        const name = typeof edge[field] === "string" ? edge[field] as string : "";
        const node = name ? uniqueByName(name) : undefined;
        if (node && !included.has(node.id)) included.set(node.id, { ...node, depth: 0, changed: false, pathOnly: true });
      }
    }
    const findings = (verdict ?? []).filter((f) => f.service?.trim());
    for (const node of included.values()) {
      const matches = findings.filter((f) => key(f.service) === key(node.name));
      if (matches.length === 1 && nodes.filter((n) => key(n.name) === key(node.name)).length === 1) node.finding = matches[0];
    }
    const unmatched = findings.filter((f) => ![...included.values()].some((n) => n.finding === f));
    const visible = [...included.values()];
    const levels = [...new Set(visible.map((n) => n.depth))].sort((a, b) => b - a);
    const columns = levels.map((depth) => visible.filter((n) => n.depth === depth).sort((a, b) => a.name.localeCompare(b.name)));
    const maxRows = Math.max(1, ...columns.map((col) => col.length));
    const pos = new Map<string, { x: number; y: number }>();
    columns.forEach((column, col) => column.forEach((node, row) => pos.set(node.id, { x: 30 + col * 270, y: 32 + (row + (maxRows - column.length) / 2) * 105 })));
    const edges = (graph?.edges ?? []).filter((e) => included.has(e.source) && included.has(e.target));
    return { nodes: visible, edges, pos, unmatched, width: Math.max(270, columns.length * 270), height: Math.max(130, 72 + maxRows * 105) };
  }, [graph, analysis.affected_components, dependents, verdict, evidence]);
  const selectedNode = view.nodes.find((n) => n.id === selected);
  return <div className="blast-view">
    <div className="blast-legend" aria-label="Dependency distance colour legend"><span><i className="blast-dot grade-changed" />Changed component</span><span><i className="blast-dot grade-direct" />1 hop</span><span><i className="blast-dot grade-second" />2 hops</span><span><i className="blast-dot grade-distant" />3+ hops</span><span><i className="blast-dot unknown" />Distance unknown</span></div>
    <p className="tiny muted">Colors fade with dependency distance from the changed component; they do not measure actual impact severity. Arrows point from a dependent to its dependency. Select a node to see any AI assessment. The graph uses current discovered connections and the saved risk assessment; re-assess after discovery changes.</p>
    {error ? <div className="error">Could not load the dependency graph: {error}</div> : !graph ? <div className="small muted">Loading dependency graph...</div> : !view.nodes.length ? <div className="empty small">No components in this assessment match the discovered graph. Run architecture discovery and re-assess this PR.</div> : <>
      <GraphViewport width={view.width} height={view.height} label="Blast radius dependency graph">{(zoom) =>
        <svg width={view.width * zoom} height={view.height * zoom} viewBox={`0 0 ${view.width} ${view.height}`} role="group" aria-label="Select a component to see its impact details">
          <defs><marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 Z" fill="var(--muted)" /></marker></defs>
          {view.edges.map((edge, i) => { const from = view.pos.get(edge.source), to = view.pos.get(edge.target); if (!from || !to) return null;
            const left = from.x < to.x;
            const x1 = left ? from.x + 200 : from.x, x2 = left ? to.x : to.x + 200;
            const y1 = from.y + 36, y2 = to.y + 36;
            const curve = Math.max(45, Math.abs(x2 - x1) / 2);
            const d = from.x === to.x ? `M${from.x + 200},${y1} C${from.x + 245},${y1} ${to.x + 245},${y2} ${to.x + 200},${y2}` : `M${x1},${y1} C${x1 + (left ? curve : -curve)},${y1} ${x2 + (left ? -curve : curve)},${y2} ${x2},${y2}`;
            return <path key={`${edge.source}-${edge.target}-${i}`} d={d} fill="none" stroke="var(--muted)" strokeWidth="1.5" strokeDasharray={edge.discovery_method === "documented_architecture" && !edge.runtime_verified ? "5 4" : undefined} markerEnd={`url(#${marker})`}><title>{edge.label ?? "Dependency"}{edge.runtime_verified ? " (observed in runtime traces)" : ""}{edge.evidence ? `: ${edge.evidence}` : ""}</title></path>;
          })}
          {view.nodes.map((node) => { const p = view.pos.get(node.id); if (!p) return null; const color = status(node); const active = selected === node.id;
            return <g key={node.id} transform={`translate(${p.x},${p.y})`} role="button" tabIndex={0} aria-label={`${node.name}, ${node.changed ? "PR-mapped, " : node.pathOnly ? "dependency path, " : ""}${labels[color]}`} aria-pressed={active} onClick={() => setSelected(active ? null : node.id)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelected(active ? null : node.id); } }} className="blast-graph-node">
              <title>{node.name} - {labels[color]}</title><rect width="200" height="72" rx="10" fill={fills[color]} stroke={active ? "var(--accent)" : colors[color]} strokeWidth={active ? 3 : 2} />
              <text x="12" y="23" fill="var(--text)" fontWeight="600" fontSize="13">{node.name.length > 25 ? `${node.name.slice(0, 24)}...` : node.name}</text>
              <text x="12" y="42" fill="var(--muted)" fontSize="11">{node.changed ? "PR-mapped component" : node.pathOnly ? "Dependency path component" : `Dependent: ${node.depth} hop${node.depth === 1 ? "" : "s"}`}</text>
              <text x="12" y="59" fill={colors[color]} fontSize="11">{labels[color]}</text>
            </g>;
          })}
        </svg>}
      </GraphViewport>
      {view.edges.length === 0 && <p className="tiny muted">No recorded connections were found between the displayed components.</p>}
      {selectedNode && <div className="blast-detail" role="region" aria-label={`Details for ${selectedNode.name}`}><div className="strong">{selectedNode.name}</div><div className="tiny muted">{selectedNode.changed ? "PR-mapped component" : selectedNode.pathOnly ? "Dependency path component" : `${selectedNode.depth} dependency hop(s)`}{selectedNode.confidence != null ? ` - Graph path confidence ${Math.round(selectedNode.confidence * 100)}%` : ""}</div>
        {selectedNode.finding ? <><div className="small" style={{ marginTop: 8 }}><strong>{aiLabels[selectedNode.finding.impact]}:</strong> {selectedNode.finding.reason || "No explanation was supplied."}</div>{selectedNode.finding.file && <div className="tiny mono muted" style={{ marginTop: 6 }}>{selectedNode.finding.file}{selectedNode.finding.line ? `:${selectedNode.finding.line}` : ""}</div>}{selectedNode.finding.quote && <div className="tiny muted" style={{ marginTop: 6 }}>Evidence: {selectedNode.finding.quote}</div>}</> : <div className="small muted" style={{ marginTop: 8 }}>No AI impact classification is available; the node colour shows its relationship to the change, not confirmed impact severity.</div>}</div>}
    </>}
    {view.unmatched.length > 0 && <div className="blast-detail"><div className="strong small">AI findings not matched to graph nodes</div>{view.unmatched.map((finding, i) => <div className="small muted" key={`${finding.service}-${i}`}>{finding.service}: {aiLabels[finding.impact]} - {finding.reason}</div>)}</div>}
  </div>;
}
