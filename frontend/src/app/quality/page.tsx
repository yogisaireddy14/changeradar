"use client";
import { useCallback, useEffect, useState } from "react";
import { api, errorText, post } from "@/lib/api";
import { useApp } from "@/components/app-context";
import { AIProgress, useAIRun } from "@/components/ai-run";
import { PageHead } from "@/components/shell";
import { Badge, Card, Empty, ErrorBox, Ring, Sparkline, ago } from "@/components/ui";


type CaseResult = { id: string; category?: string; question: string; ground_truth?: string; answer?: string; mode?: string; metrics: Record<string, number | null>; passed: boolean;
  fallback_reason?: string | null; missing_facts?: string[]; expected?: Record<string, unknown>; got?: Record<string, unknown>; error?: string };
type Category = { cases: number; passed: number; pass_rate: number; ci95: [number, number] | null };
type RunRow = { run_id: string; created_at: string; mode: string; pass_rate: number | null; ci95: [number, number] | null; dataset: string; summary: Record<string, number | null>;
  categories: Record<string, Category>; failing: CaseResult[]; cases: number; deepeval_errors?: string[]; metric_sources?: Record<string, Record<string, number>> };
type Dataset = { dataset: string; qa: number; pr: number };
type Readiness = { checked_cases: number; missing_cases: number; missing: { id: string; sources: string[] }[] };
type Suite = "qa" | "pr" | "pr_oracle";

const LABELS: Record<string, [string, string]> = {
  deepeval_relevancy: ["Answer relevance (DeepEval)", "How closely the answer addresses the question"], deepeval_faithfulness: ["Faithfulness (DeepEval)", "How well the answer agrees with retrieved sources"],
  answer_correctness: ["Correctness", "answer compared with the reference"], semantic_similarity: ["Semantic similarity", "embedding cosine vs reference"],
  fact_recall: ["Fact recall", "required facts conveyed in the answer"], faithfulness: ["Faithfulness", "answer compared with cited sources"],
  context_recall: ["Context recall", "retrieved context compared with the reference answer"], judge_score: ["LLM judge", "1–5, only when an LLM is reachable"],
  abstained: ["Says “not documented”", "unanswerable questions answered honestly"],
  changed_f1: ["Changed services", "F1 vs expected changed services"], impacted_recall: ["Impact recall", "consumers that must be checked were found"],
  impacted_precision: ["Impact precision", "blast radius not over-stated"], blocked_correct: ["Block decision", "blocked exactly when it should be"],
  risk_band_correct: ["Risk band", "Low / Medium / High vs expected"], decision: ["Decision accuracy", "blocked / ready vs expected"], strategy: ["Strategy accuracy", ""],
  risk_level: ["Risk level accuracy", ""], blocker_recall: ["Blocker recall", ""], service_f1: ["Service F1", ""], mention_recall: ["Specificity", "PR-specific fields/routes mentioned"],
};
const pct = (v: number) => `${Math.round(v * 100)}%`;
const SUITES: [Suite, string, string][] = [
  ["qa", "Assistant answers", "Questions with reference answers, scored on correctness, facts, faithfulness and retrieval."],
  ["pr", "PR impact (labelled)", "Labelled PR scenarios: changed services, consumers to check, block decision, risk band."],

];

export default function QualityPage() {
  const { appId, can } = useApp();
  const [evaluationMode, setEvaluationMode] = useState<"online" | "offline">("offline");
  const [suite, setSuite] = useState<Suite>("qa"), [dataset, setDataset] = useState(""), [split, setSplit] = useState(""), [datasets, setDatasets] = useState<Dataset[]>([]);
  const [runs, setRuns] = useState<RunRow[]>([]), [busy, setBusy] = useState(false), [error, setError] = useState(""), [catFilter, setCatFilter] = useState("");
  useEffect(() => { api<Dataset[]>("/quality/datasets").then((d) => { setDatasets(d); setDataset((cur) => cur || (d.find((x) => x.dataset === "omnicommerce") ? "omnicommerce" : d[0]?.dataset ?? "")); }).catch((e) => setError(errorText(e))); }, []);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [readinessError, setReadinessError] = useState("");
  useEffect(() => {
    let cancelled = false;
    setReadiness(null); setReadinessError("");
    if (suite !== "qa" || !dataset || !appId) return;
    const params = new URLSearchParams({ application_id: appId, dataset });
    if (split) params.set("split", split);
    api<Readiness>("/quality/readiness?" + params.toString())
      .then((value) => { if (!cancelled) setReadiness(value); })
      .catch((e) => { if (!cancelled) setReadinessError(errorText(e)); });
    return () => { cancelled = true; };
  }, [appId, dataset, split, suite]);
  const runKey = suite === "pr_oracle" ? appId : dataset;
  const historyPath = useCallback((key: string) => {
    const params = new URLSearchParams({ suite, dataset: key });
    if (suite === "qa") {
      if (appId) params.set("application_id", appId);
      if (split) params.set("split", split);
    }
    return "/quality/runs?" + params.toString();
  }, [suite, appId, split]);
  const load = useCallback(() => {
    setRuns([]);
    if (!runKey) return;
    api<RunRow[]>(historyPath(runKey)).then(setRuns).catch((e) => setError(errorText(e)));
  }, [runKey, historyPath]);
  useEffect(() => { load(); setCatFilter(""); }, [load]);
  const ai = useAIRun({ kinds: ["quality_eval"], applicationId: appId, onFinished: () => { void load(); } });
  const run = async () => {
    setBusy(true); setError("");
    try {
      let selectedDataset = dataset;
      if (!datasets.length && suite !== "pr_oracle") {
        await post("/quality/seed");
        const available = await api<Dataset[]>("/quality/datasets");
        setDatasets(available);
        const selected = available.find((d) => d.dataset === "omnicommerce")?.dataset ?? available[0]?.dataset;
        if (!selected) throw new Error("No golden datasets were found to seed.");
        selectedDataset = selected;
        setDataset(selected);
      }
      await ai.track((h) => post("/quality/evaluate", { suite, application_id: appId || null, dataset: suite === "pr_oracle" ? null : selectedDataset || null, split: suite === "qa" && split ? split : null }, h), async () => undefined);
      const completedKey = suite === "pr_oracle" ? appId : selectedDataset;
      if (completedKey) setRuns(await api<RunRow[]>(historyPath(completedKey)));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const latest = runs[0];
  const count = suite === "pr_oracle" ? null : datasets.find((d) => d.dataset === dataset)?.[suite === "qa" ? "qa" : "pr"] ?? 0;
  const failing = (latest?.failing ?? []).filter((c) => !catFilter || c.category === catFilter);
  return (
    <>
      <PageHead title="Quality" sub="ChangeRadar's real outputs — from whatever model or fallback is active — compared with labels or inferred expectations. Only scores, confidence ranges and failing cases are shown; the dataset itself is not."
        actions={evaluationMode === "offline" && can("write") && <button className="btn primary" disabled={busy || (suite === "pr_oracle" ? !appId : (!dataset && datasets.length > 0))} onClick={run}>{busy ? "Evaluating…" : "Run evaluation"}</button>} />
      <div className="seg" style={{ marginBottom: 16 }}><button className={evaluationMode === "online" ? "active" : ""} onClick={() => setEvaluationMode("online")}>Online evaluation</button><button className={evaluationMode === "offline" ? "active" : ""} onClick={() => setEvaluationMode("offline")}>Offline evaluation</button></div>
      {evaluationMode === "online" ? <Card title="Online evaluation"><Empty title="Online evaluation is not available yet">Evaluation of selected assistant answers and release decisions is not yet implemented.</Empty></Card> : <>
      <div className="row wrap" style={{ gap: 10 }}>
        <div className="seg">{SUITES.map(([k, l]) => <button key={k} className={suite === k ? "active" : ""} onClick={() => setSuite(k)}>{l}</button>)}</div>
        {suite !== "pr_oracle" && <select className="select" style={{ width: 230 }} value={dataset} onChange={(e) => setDataset(e.target.value)} aria-label="Golden dataset">
          {datasets.map((d) => <option key={d.dataset} value={d.dataset}>{d.dataset.startsWith("app:") ? "Approved real releases" : d.dataset} · {d.qa} questions · {d.pr} PRs</option>)}</select>}
        {suite === "qa" && <select className="select" style={{ width: 170 }} value={split} onChange={(e) => setSplit(e.target.value)} aria-label="Split">
          <option value="">All cases</option><option value="dev">Dev split</option><option value="holdout">Held-out split</option></select>}
        <span className="tiny muted">{SUITES.find((s) => s[0] === suite)?.[2]}</span>
      </div>
      {suite === "qa" && readinessError && <div className="error">Could not check dataset sources: {readinessError}</div>}
      {suite === "qa" && readiness && readiness.missing_cases > 0 && <div className="note" role="status">
        {readiness.missing_cases} of {readiness.checked_cases} cases with labelled sources have missing indexed documents for this application. Results may be misleading.
        <div className="tiny">Examples: {readiness.missing.slice(0, 3).map((item) => item.id + ": " + item.sources.join(", ")).join("; ")}</div>
      </div>}
      <ErrorBox error={error} />
      {ai.run && <AIProgress run={ai.run} compact recovering={ai.recovering} onClose={ai.clear} />}
      {latest?.metric_sources && Object.entries(latest.metric_sources).map(([metric, sources]) => Object.keys(sources).length > 0 && <div className="tiny muted" key={metric}>{LABELS[metric]?.[0] ?? metric}: {Object.entries(sources).map(([source, count]) => `${source} (${count})`).join(", ")}</div>)}
      {latest?.deepeval_errors?.map((message) => <div className="small muted" key={message}>DeepEval: {message}</div>)}
      {!latest ? <Card><Empty title="No evaluation yet">{suite === "pr_oracle" ? "Analyse some PRs for this application, then run the evaluation." : `${count} golden cases in this dataset.`}</Empty></Card> : <>
        <div className="grid g4">
          <div className="card stat" style={{ flexDirection: "row", alignItems: "center", gap: 16 }}>
            {latest.pass_rate != null ? <Ring value={latest.pass_rate * 100} size={84} tone={latest.pass_rate >= 0.8 ? "good" : latest.pass_rate >= 0.5 ? "warn" : "bad"} /> : <span className="muted small">No score</span>}
            <div><div className="stat-label">Cases passing</div><div className="strong">{latest.cases - latest.failing.length} of {latest.cases}</div>
              {latest.ci95 && <div className="tiny muted" title="95% Wilson interval for the observed pass rate under the sampling assumptions">95% range {pct(latest.ci95[0])}–{pct(latest.ci95[1])}</div>}
              <div className="tiny faint">{ago(latest.created_at)} · {latest.mode.split(",").map((m) => { const [k, v] = m.split(":"); return `${v ?? ""} ${k === "llm" ? "model-written" : k === "extractive" ? "evidence-extract" : k}`.trim(); }).join(", ")}</div></div>
          </div>
          {Object.entries(latest.summary).filter(([k, v]) => v != null && k !== "deepeval_faithfulness").slice(0, 3).map(([k, v]) => (
            <div key={k} className="card stat"><div className="stat-label">{LABELS[k]?.[0] ?? k}</div><div className="stat-value">{(v as number) <= 1 ? pct(v as number) : v}</div><div className="stat-sub">{LABELS[k]?.[1]}</div></div>))}
        </div>
        <div className="grid g3" style={{ alignItems: "start" }}>
          <div className="stack" style={{ gap: 16 }}>
            {Object.keys(latest.categories ?? {}).length > 0 && (
              <Card title="By category" sub="Pass rate with 95% range — a wide range means too few cases to be sure." pad={false}>
                <div className="list">{Object.entries(latest.categories).sort((a, b) => a[1].pass_rate - b[1].pass_rate).map(([c, m]) => (
                  <button key={c} className="list-item click" onClick={() => setCatFilter(catFilter === c ? "" : c)} style={{ display: "block", width: "100%", textAlign: "left", border: 0, color: "inherit", background: catFilter === c ? "var(--panel-2)" : "transparent" }}>
                    <div className="row between"><span className="small strong">{c.replace(/_/g, " ")}</span><span className="small">{m.passed}/{m.cases} · {pct(m.pass_rate)}</span></div>
                    {m.ci95 && <div style={{ position: "relative", height: 6, background: "var(--border)", borderRadius: 3, marginTop: 6 }} title={`95% range ${pct(m.ci95[0])}–${pct(m.ci95[1])}`}>
                      <div style={{ position: "absolute", left: `${m.ci95[0] * 100}%`, width: `${Math.max((m.ci95[1] - m.ci95[0]) * 100, 1)}%`, top: 0, bottom: 0, background: "color-mix(in srgb, var(--accent) 35%, transparent)", borderRadius: 3 }} />
                      <div style={{ position: "absolute", left: `calc(${m.pass_rate * 100}% - 1px)`, width: 2, top: -2, bottom: -2, background: "var(--accent)" }} /></div>}
                  </button>))}</div>
              </Card>)}
            <Card title="All metrics" sub="Average over cases · trend across runs">
              <div className="stack">{Object.entries(latest.summary).filter(([k]) => k !== "deepeval_faithfulness").map(([k, v]) => (
                <div key={k} className="row between"><div><div className="small strong">{LABELS[k]?.[0] ?? k}</div><div className="tiny faint">{LABELS[k]?.[1]}</div></div>
                  <div className="row">{runs.length > 1 && <Sparkline values={runs.slice().reverse().map((r) => (r.summary[k] as number) ?? 0)} width={70} height={20} />}<span className="strong small">{v == null ? "–" : (v as number) <= 1 ? pct(v as number) : v}</span></div></div>))}</div>
            </Card>
          </div>
          <Card className="span2" title={`Failing cases${catFilter ? ` · ${catFilter.replace(/_/g, " ")}` : ""} (${failing.length})`} sub="Only cases below a threshold are shown; click a category to filter." pad={false}>
            {failing.length === 0 ? <Empty title={latest.cases === 0 ? "No cases evaluated" : catFilter ? "No failing cases in this category" : "All cases pass"} /> : <div className="list">{failing.slice(0, 60).map((c) => (
              <div key={c.id} className="list-item" style={{ display: "block" }}>
                <div className="row between" style={{ gap: 8 }}><span className="strong small">{c.question}</span><span className="row" style={{ gap: 6 }}>{c.category && <Badge>{c.category.replace(/_/g, " ")}</Badge>}<span className="tiny faint mono">{c.id}</span></span></div>
                {c.fallback_reason && <div className="tiny muted">Fallback: {c.fallback_reason}</div>}
                {c.error && <div className="error" style={{ marginTop: 6 }}>{c.error}</div>}
                {c.ground_truth && <div className="grid g2" style={{ marginTop: 8, gap: 10 }}><div><div className="tiny faint strong">EXPECTED</div><div className="small">{c.ground_truth}</div></div>
                  <div><div className="tiny faint strong">CHANGERADAR ANSWERED</div><div className="small" style={{ whiteSpace: "pre-wrap", maxHeight: 140, overflow: "auto" }}>{c.answer}</div></div></div>}
                {c.missing_facts && c.missing_facts.length > 0 && <div className="tiny" style={{ marginTop: 6 }}>Missing facts: {c.missing_facts.join(", ")}</div>}
                {c.expected && <div className="grid g2 small" style={{ marginTop: 8, gap: 10 }}>
                  <div><div className="tiny faint strong">EXPECTED</div>{Object.entries(c.expected).filter(([k]) => k !== "must_mention").map(([k, v]) => <div key={k}><span className="faint">{k.replace(/_/g, " ")}:</span> {Array.isArray(v) ? v.join(", ") || "–" : String(v)}</div>)}</div>
                  <div><div className="tiny faint strong">CHANGERADAR</div>{Object.entries(c.got ?? {}).map(([k, v]) => <div key={k}><span className="faint">{k.replace(/_/g, " ")}:</span> {Array.isArray(v) ? v.join(", ") || "–" : String(v)}</div>)}</div></div>}
                <div className="row wrap" style={{ marginTop: 8 }}>{Object.entries(c.metrics).filter(([k, v]) => v != null && k !== "deepeval_faithfulness").map(([k, v]) => <Badge key={k} tone={(v as number) >= 0.67 ? "good" : "bad"}>{`${LABELS[k]?.[0] ?? k} ${(v as number) <= 1 ? pct(v as number) : v}`}</Badge>)}</div>
              </div>))}
              {failing.length > 60 && <div className="card-body tiny muted">Showing 60 of {failing.length} failing cases.</div>}</div>}
          </Card>
        </div>
      </>}
      </>}
    </>
  );
}
