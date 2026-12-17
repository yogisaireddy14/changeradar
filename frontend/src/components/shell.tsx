"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, post, reloadTo } from "@/lib/api";
import { useApp } from "./app-context";
import { Icon } from "./icons";

const NAV: { group?: string; href: string; label: string; icon: string }[] = [
  { href: "/", label: "Overview", icon: "overview" },
  { href: "/tasks", label: "Tasks", icon: "tasks" },
  { group: "Deliver", href: "/pull-requests", label: "Pull requests", icon: "pr" },
  { href: "/deployments", label: "Deployments", icon: "deploy" },
  { group: "Operate", href: "/observability", label: "Observability", icon: "observe" },
  { href: "/incidents", label: "Incidents", icon: "incident" },
  { group: "Understand", href: "/assistant", label: "Ask ChangeRadar", icon: "assistant" },
  { href: "/architecture", label: "Architecture", icon: "architecture" },
  { href: "/knowledge", label: "Knowledge", icon: "knowledge" },
  { href: "/quality", label: "Quality", icon: "quality" },
  { href: "/developer-tools", label: "Developer tools", icon: "settings" },
  { group: "Configure", href: "/integrations", label: "Integrations", icon: "integrations" },
  { href: "/settings", label: "Settings", icon: "settings" },
];

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { apps, appId, setAppId, user, authEnabled, org, theme, toggleTheme } = useApp();
  const [activeIncidents, setActiveIncidents] = useState(0);
  const [live, setLive] = useState<boolean | null>(null);
  const [urgentTasks, setUrgentTasks] = useState(0);
  useEffect(() => {
    if (!appId) return;
    const load = () => {
      api<{ open: number }>(`/incidents/stats?application_id=${appId}`).then((s) => setActiveIncidents(s.open)).catch(() => undefined);
      api<{ telemetry_receiving: boolean }>(`/overview?application_id=${appId}`).then((o) => setLive(o.telemetry_receiving)).catch(() => undefined);
      api<{ p1: number }>(`/tasks/summary?application_id=${appId}`).then((t) => setUrgentTasks(t.p1)).catch(() => undefined);
    };
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [appId]);
  const signOut = async () => { await post("/auth/logout").catch(() => undefined); reloadTo("/login"); };
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">◎</span>ChangeRadar</div>
        {NAV.map((n) => (
          <div key={n.href}>
            {n.group && <div className="nav-group">{n.group}</div>}
            <Link href={n.href} className={`nav-link ${(n.href === "/" ? path === "/" : path.startsWith(n.href)) ? "active" : ""}`}>
              <Icon name={n.icon} />{n.label}{n.href === "/incidents" && activeIncidents > 0 && <span className="nav-count">{activeIncidents}</span>}
              {n.href === "/tasks" && urgentTasks > 0 && <span className="nav-count" title="Open P1 tasks">{urgentTasks}</span>}
            </Link>
          </div>
        ))}
        <div style={{ flex: 1 }} />
        <div className="card card-pad small" style={{ padding: 12 }}>
          <div className="strong">{user?.name ?? user?.email ?? "Local user"}</div>
          <div className="faint tiny">{authEnabled ? `${user?.role} · ${org ?? ""}` : "Single-user mode (AUTH_ENABLED=false)"}</div>
          {authEnabled && <button className="btn ghost sm" style={{ marginTop: 6, paddingLeft: 0 }} onClick={signOut}><Icon name="logout" width={14} />Sign out</button>}
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="muted small">Application</span>
          <select className="select" style={{ width: 240 }} value={appId} onChange={(e) => setAppId(e.target.value)}>
            {apps.length === 0 && <option value="">No applications yet</option>}
            {apps.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          {live !== null && <span className="badge neutral"><span className={`dot ${live ? "good" : ""}`} />{live ? "Telemetry live" : "No telemetry"}</span>}
          <div className="spacer" />
          <Link href="/assistant" className="btn sm"><Icon name="assistant" width={14} />Ask</Link>
          <button className="btn ghost sm" onClick={toggleTheme} title="Toggle theme"><Icon name={theme === "dark" ? "sun" : "moon"} width={16} /></button>
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}

export function PageHead({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return <div className="page-head"><div><h1>{title}</h1>{sub && <p>{sub}</p>}</div>{actions && <div className="row wrap">{actions}</div>}</div>;
}

export function NeedApp({ children }: { children: ReactNode }) {
  const { apps } = useApp();
  if (apps.length) return <>{children}</>;
  return <div className="card"><div className="empty"><div className="strong" style={{ color: "var(--text)" }}>Register an application first</div><div className="small">ChangeRadar analyses one application at a time.</div><Link className="btn primary" href="/settings?tab=applications">Add application</Link></div></div>;
}
