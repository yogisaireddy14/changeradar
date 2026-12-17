"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api, errorText, post } from "@/lib/api";

export default function SetupPage() {
  const [f, setF] = useState({ organization: "", name: "", email: "", password: "" });
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const router = useRouter();
  useEffect(() => {
    document.documentElement.dataset.theme = localStorage.getItem("cr.theme") ?? "dark";
    api<{ needs_setup: boolean }>("/auth/status").then((s) => { if (!s.needs_setup) router.replace("/login"); }).catch(() => undefined);
  }, [router]);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError("");
    try { await post("/auth/setup", f); router.replace("/"); } catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="login-wrap"><form className="card login-card stack" onSubmit={submit} style={{ padding: 28, gap: 14 }}>
      <div className="brand" style={{ padding: 0 }}><span className="brand-mark">◎</span>ChangeRadar</div>
      <div><h1>Create your organization</h1><p className="muted small">The first account is the administrator. Data that already exists in this installation is assigned to this organization.</p></div>
      {error && <div className="error">{error}</div>}
      <label className="field">Organization<input className="input" value={f.organization} onChange={set("organization")} required minLength={2} /></label>
      <label className="field">Your name<input className="input" value={f.name} onChange={set("name")} required minLength={2} /></label>
      <label className="field">Email<input className="input" type="email" value={f.email} onChange={set("email")} required /></label>
      <label className="field">Password <span className="faint tiny">12+ characters, upper and lower case, a digit</span><input className="input" type="password" value={f.password} onChange={set("password")} required minLength={12} /></label>
      <button className="btn primary" disabled={busy}>{busy ? "Creating…" : "Create organization"}</button>
    </form></div>
  );
}
