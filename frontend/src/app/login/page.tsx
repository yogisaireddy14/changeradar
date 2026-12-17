"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api, errorText, post } from "@/lib/api";

export default function LoginPage() {
  const [email, setEmail] = useState(""), [password, setPassword] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const router = useRouter();
  useEffect(() => {
    document.documentElement.dataset.theme = localStorage.getItem("cr.theme") ?? "dark";
    api<{ auth_enabled: boolean; needs_setup: boolean }>("/auth/status").then((s) => {
      if (!s.auth_enabled) router.replace("/");
      else if (s.needs_setup) router.replace("/setup");
    }).catch(() => undefined);
  }, [router]);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError("");
    try { await post("/auth/login", { email, password }); router.replace("/"); } catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  return (
    <div className="login-wrap"><form className="card card-pad login-card stack" onSubmit={submit} style={{ padding: 28, gap: 16 }}>
      <div className="brand" style={{ padding: 0 }}><span className="brand-mark">◎</span>ChangeRadar</div>
      <div><h1>Sign in</h1><p className="muted small">Release, change and production intelligence for your applications.</p></div>
      {error && <div className="error">{error}</div>}
      <label className="field">Email<input className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
      <label className="field">Password<input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
      <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
    </form></div>
  );
}
