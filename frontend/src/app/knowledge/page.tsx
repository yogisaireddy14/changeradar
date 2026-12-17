"use client";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { API, api, del, errorText, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { ReleaseRecords } from "@/components/release-records";
import { NeedApp, PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, fmt } from "@/components/ui";

type Doc = { id: string; title: string; source: string; source_type: string; application_id: string | null; version: number; indexing_status?: string; chunks?: number; created_at?: string; updated_at?: string; metadata?: Record<string, unknown> };
type Match = { document_id: string; title: string; source: string; source_type: string; application_id: string | null; version: number; chunk_index: number; rrf_score: number; vector_rank: number | null; keyword_rank: number | null; text: string };

export default function KnowledgePage() {
  const { appId, can } = useApp();
  const currentApp = useRef(appId);
  useEffect(() => { currentApp.current = appId; }, [appId]);
  const [docs, setDocs] = useState<Doc[]>([]), [error, setError] = useState(""), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);
  const [q, setQ] = useState(""), [searchLimit, setSearchLimit] = useState(20), [searching, setSearching] = useState(false), [matches, setMatches] = useState<Match[] | null>(null), [scope, setScope] = useState<"app" | "global">("app"), [type, setType] = useState("all");
  const [paste, setPaste] = useState({ id: "", title: "", text: "", source_type: "runbook" });
  const [category, setCategory] = useState("all"), [filter, setFilter] = useState(""), [limit, setLimit] = useState(40);
  const [documentMatches, setDocumentMatches] = useState<Match[] | null>(null), [documentSearching, setDocumentSearching] = useState(false), [documentSearchError, setDocumentSearchError] = useState("");
  const [focus] = useState<string | null>(() => (typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("record") : null));
  const load = useCallback(() => {
    const params = new URLSearchParams({ limit: "500" });
    if (appId) params.set("application_id", appId);
    api<Doc[]>("/knowledge/documents?" + params.toString()).then((rows) => { if (currentApp.current === appId) setDocs(rows); }).catch((e) => { if (currentApp.current === appId) setError(errorText(e)); });
  }, [appId]);
  useEffect(() => { setMatches(null); setDocs([]); setSearching(false); load(); }, [load]);
  const upload = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault(); const el = e.currentTarget; const fd = new FormData(el);
    if (scope === "app" && appId) fd.set("application_id", appId);
    setBusy(true); setError(""); setMsg("");
    try { const r = await api<{ id: string; chunks: number; metadata: { file_type: string } }>("/knowledge/documents/upload", { method: "POST", body: fd }); setMsg(`Indexed ${r.id} (${r.metadata.file_type}, ${r.chunks} chunks)`); el.reset(); load(); }
    catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  const addText = async () => {
    setBusy(true); setError("");
    try { await post("/knowledge/documents", { ...paste, source: "manual", application_id: scope === "app" ? appId : null }); setPaste({ id: "", title: "", text: "", source_type: "runbook" }); setMsg("Indexed."); load(); }
    catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  const search = async (e: FormEvent) => {
    e.preventDefault(); setSearching(true); setError("");
    try {
      const result = await post<{ matches: Match[] }>("/knowledge/search", {
        query: q, top_k: searchLimit, unique_documents: true, application_id: appId || null,
      });
      if (currentApp.current === appId) setMatches(result.matches);
    } catch (err) {
      if (currentApp.current === appId) { setMatches(null); setError(errorText(err)); }
    } finally { if (currentApp.current === appId) setSearching(false); }
  };
  useEffect(() => {
    let cancelled = false;
    const query = filter.trim();
    if (!query) { setDocumentMatches(null); setDocumentSearching(false); setDocumentSearchError(""); return; }
    setDocumentMatches(null); setDocumentSearching(true); setDocumentSearchError("");
    const timer = setTimeout(() => {
      post<{ matches: Match[] }>("/knowledge/search", { query, top_k: 50, unique_documents: true, application_id: appId || null })
        .then((result) => { if (!cancelled) setDocumentMatches(result.matches); })
        .catch((e) => { if (!cancelled) setDocumentSearchError(errorText(e)); })
        .finally(() => { if (!cancelled) setDocumentSearching(false); });
    }, 400);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [filter, appId]);
  const categoryOf = (d: Doc) => String((d.metadata?.category as string) ?? (d.id.startsWith("release-") ? "incidents" : d.id.startsWith("generated-") ? "generated" : d.source_type));
  const categories = Array.from(new Set(docs.map(categoryOf))).sort();
  const matchesById = new Map((documentMatches ?? []).map((m) => [m.document_id, m]));
  const candidates: Doc[] = filter.trim()
    ? (documentMatches ?? []).map((m) => docs.find((d) => d.id === m.document_id) ?? {
        id: m.document_id, title: m.title, source: m.source, source_type: m.source_type,
        application_id: m.application_id, version: m.version, indexing_status: "indexed",
      })
    : docs;
  const shown = candidates.filter((d) => (type === "all" || d.source_type === type || (type === "generated" && d.id.startsWith("generated-")))
    && (category === "all" || categoryOf(d) === category));
  return (
    <NeedApp>
      <div className="knowledge-page">
      <PageHead title="Knowledge" sub="Runbooks, postmortems, architecture decisions and API contracts that ChangeRadar retrieves when it plans releases, investigates incidents and answers questions. Generated documents are added here automatically." />
      <ErrorBox error={error} />{msg && <div className="note">{msg}</div>}
      <ReleaseRecords focusId={focus} />
      <div className="grid g3" style={{ alignItems: "start" }}>
        <div className="span2 stack" style={{ gap: 16 }}>
          <Card title="Search" sub="Search indexed documents for the selected application and documents shared across applications.">
            <form className="row wrap" onSubmit={search}>
              <input className="input" placeholder="e.g. what to check when payment latency is high" value={q} onChange={(e) => setQ(e.target.value)} />
              <select className="select" style={{ width: 120 }} value={searchLimit} onChange={(e) => setSearchLimit(Number(e.target.value))} aria-label="Maximum search results">
                <option value={10}>10 results</option><option value={20}>20 results</option><option value={50}>50 results</option>
              </select>
              <button className="btn primary" disabled={!q.trim() || searching}>{searching ? "Searching…" : "Search"}</button>
            </form>
            <div className="tiny muted" style={{ marginTop: 8 }}>
              {docs.filter((d) => d.indexing_status === "indexed").length}{docs.length === 500 ? "+" : ""} indexed documents loaded for this scope.
              Results show the best matching excerpt per document, up to the selected limit.
            </div>
            {matches && (matches.length === 0 ? <Empty title="No matches">Check the selected application and whether its documents are indexed.</Empty> : <div className="stack" style={{ marginTop: 14 }}>
              <div className="tiny muted">{matches.length} distinct document{matches.length === 1 ? "" : "s"} returned{matches.length === searchLimit ? " · result limit reached" : ""}</div>
              {matches.map((m) => <div key={m.document_id} className="card card-pad" style={{ padding: 12 }}>
                <div className="row between"><span className="strong small">{m.title}</span><span className="row"><Badge tone="neutral">{m.source_type}</Badge><span className="tiny faint">score {fmt(m.rrf_score * 1000, 1)} · vec #{m.vector_rank ?? "–"} · kw #{m.keyword_rank ?? "–"}</span></span></div>
                <div className="small muted" style={{ marginTop: 6 }}>{m.text.slice(0, 360)}{m.text.length > 360 ? "…" : ""}</div>
              </div>)}</div>)}
          </Card>
          <Card title={filter.trim() ? "Documents (" + shown.length + " search results)" : "Documents (" + shown.length + " of " + docs.length + ")"} pad={false} actions={<>
            <input className="input" style={{ width: 210 }} placeholder="Search content or meaning" value={filter} onChange={(e) => { setFilter(e.target.value); setLimit(40); }} aria-label="Search documents by content or meaning" />
            <select className="select" style={{ width: 150 }} value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Knowledge category"><option value="all">All categories</option>{categories.map((c) => <option key={c} value={c}>{c}</option>)}</select>
            <select className="select" style={{ width: 130 }} value={type} onChange={(e) => setType(e.target.value)} aria-label="Source type">{["all", "runbook", "incident", "architecture", "document", "code", "change_analysis", "generated"].map((t) => <option key={t}>{t}</option>)}</select></>}>
            {filter.trim() && <div className="card-body tiny muted">Searching indexed application and shared documents by content and meaning; up to 50 ranked documents are returned.</div>}
            {documentSearchError && <div className="card-body"><ErrorBox error={documentSearchError} /></div>}
            {documentSearching ? <div className="card-body small muted">Searching Knowledge…</div> : documentSearchError ? null : shown.length === 0 ? <Empty title={filter.trim() ? "No matching documents" : "No documents"} /> : <><table className="table"><thead><tr><th>Title</th><th>Type</th><th>Scope</th><th>Version</th><th /></tr></thead><tbody>{shown.slice(0, limit).map((d) => (
              <tr key={d.id}><td><div className="small strong">{d.title}</div><div className="tiny faint mono">{d.id}</div>{filter.trim() && matchesById.get(d.id) && <div className="tiny muted">{matchesById.get(d.id)?.text.slice(0, 200)}</div>}</td><td><Badge tone={d.id.startsWith("generated-") ? "accent" : "neutral"}>{d.id.startsWith("generated-") ? "generated" : d.source_type}</Badge></td><td className="tiny muted">{d.application_id ? "this app" : "all apps"}</td><td className="tiny">v{d.version}</td>
                <td>{can("write") && <button className="btn ghost sm" onClick={async () => { await del("/knowledge/documents/" + encodeURIComponent(d.id)); load(); }}>Delete</button>}</td></tr>))}</tbody></table>{shown.length > limit && <div className="card-body"><button className="btn sm" onClick={() => setLimit((n) => n + 60)}>Show more ({shown.length - limit} more)</button></div>}</>}
          </Card>
        </div>
        {can("write") && <div className="stack" style={{ gap: 16 }}>
          <Card title="Add documents" actions={<div className="seg"><button className={scope === "app" ? "active" : ""} onClick={() => setScope("app")}>This app</button><button className={scope === "global" ? "active" : ""} onClick={() => setScope("global")}>All apps</button></div>}>
            <form className="form" onSubmit={upload}>
              <label className="field">File — PDF, Word, Markdown, text or code (max 20 MB)<input className="input" type="file" name="file" required accept=".pdf,.docx,.md,.txt,.rst,.py,.js,.ts,.java,.go,.yaml,.yml,.json" /></label>
              <label className="field">Type<select className="select" name="source_type" defaultValue="runbook">{["runbook", "incident", "architecture", "document", "code"].map((t) => <option key={t}>{t}</option>)}</select></label>
              <button className="btn primary" disabled={busy}>{busy ? "Indexing…" : "Upload and index"}</button>
            </form>
            <div className="divider" style={{ margin: "14px 0" }} />
            <div className="form">
              <label className="field">Or paste text — ID<input className="input" value={paste.id} onChange={(e) => setPaste({ ...paste, id: e.target.value })} placeholder="payment-runbook" /></label>
              <label className="field">Title<input className="input" value={paste.title} onChange={(e) => setPaste({ ...paste, title: e.target.value })} /></label>
              <textarea className="textarea" rows={5} value={paste.text} onChange={(e) => setPaste({ ...paste, text: e.target.value })} placeholder="Runbook, postmortem or decision record…" />
              <button className="btn" disabled={busy || !paste.id || !paste.text} onClick={addText}>Index text</button>
            </div>
          </Card>
          <Card title="Retrieval quality"><p className="small muted">Measured against labelled questions on the Quality page.</p><a className="btn sm" href="/quality" style={{ marginTop: 8 }}>Open Quality</a></Card>
        </div>}
      </div>
      <div className="tiny faint">API: {API}/knowledge</div>
      </div>
    </NeedApp>
  );
}
