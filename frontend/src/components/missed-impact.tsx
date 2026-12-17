"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Badge, Card, Empty } from "@/components/ui";

type Item = { record_id: string; pr: string; title: string; outcome: string; confirmed: string[]; caught: string[]; missed: string[] };
type Report = { records: number; confirmed_services: number; caught: number; missed: number; catch_rate: number | null; ci95: [number, number] | null; items: Item[] };

/** Real outcomes vs what ChangeRadar said before release — the check that does not depend on ChangeRadar's own rules. */
export function MissedImpact({ appId }: { appId?: string | null }) {
  const [r, setR] = useState<Report | null>(null);
  useEffect(() => {
    api<Report>(`/quality/missed-impact${appId ? `?application_id=${appId}` : ""}`).then(setR).catch(() => setR(null));
  }, [appId]);
  return (
    <Card title="Missed impact (real outcomes)" sub="Services a reviewer confirmed were affected after release, compared with what ChangeRadar flagged before release.">
      {!r || r.records === 0 ? (
        <Empty title="No approved release records with confirmed impact yet">Record and approve release outcomes on pull requests; each one is checked here.</Empty>
      ) : (
        <>
          <div className="row wrap" style={{ gap: 8, marginBottom: 10 }}>
            <Badge tone={r.missed ? "bad" : "good"}>{`${r.caught}/${r.confirmed_services} affected services caught`}</Badge>
            {r.catch_rate != null && <span className="small muted">{Math.round(r.catch_rate * 100)}%{r.ci95 ? ` (95% CI ${Math.round(r.ci95[0] * 100)}–${Math.round(r.ci95[1] * 100)}%)` : ""} across {r.records} release record(s)</span>}
          </div>
          {r.items.filter((i) => i.missed.length).map((i) => (
            <div key={i.record_id} className="small" style={{ padding: "8px 0", borderTop: "1px solid var(--line)" }}>
              <div className="strong">{i.pr} · {i.outcome}</div>
              <div><span className="faint">Missed:</span> {i.missed.join(", ")} <span className="faint">· caught:</span> {i.caught.join(", ") || "–"}</div>
            </div>
          ))}
          {!r.missed && <div className="small muted">No blind spots found in the recorded releases.</div>}
        </>
      )}
    </Card>
  );
}
