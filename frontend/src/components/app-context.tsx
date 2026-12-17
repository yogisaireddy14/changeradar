"use client";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, type App, type User } from "@/lib/api";

type Ctx = {
  user: User | null; authEnabled: boolean; org: string | null; apps: App[]; appId: string; app: App | null;
  setAppId: (id: string) => void; reloadApps: () => Promise<void>; theme: string; toggleTheme: () => void; can: (action: "write" | "admin") => boolean;
};
const AppContext = createContext<Ctx | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [org, setOrg] = useState<string | null>(null);
  const [apps, setApps] = useState<App[]>([]);
  const [appId, setAppIdState] = useState("");
  const [theme, setTheme] = useState("dark");

  const reloadApps = useCallback(async () => {
    const rows = await api<App[]>("/applications");
    setApps(rows);
    setAppIdState((cur) => {
      const saved = cur || (typeof window !== "undefined" ? localStorage.getItem("cr.app") ?? "" : "");
      return rows.some((a) => a.id === saved) ? saved : rows[0]?.id ?? "";
    });
  }, []);

  useEffect(() => {
    const saved = localStorage.getItem("cr.theme") ?? "dark";
    setTheme(saved);
    document.documentElement.dataset.theme = saved;
    api<{ auth_enabled: boolean; user: User; organization: { name: string } | null }>("/auth/me").then((me) => {
      setUser(me.user); setAuthEnabled(me.auth_enabled); setOrg(me.organization?.name ?? null);
    }).catch(() => undefined);
    void reloadApps().catch(() => undefined);
  }, [reloadApps]);

  const setAppId = (id: string) => { setAppIdState(id); localStorage.setItem("cr.app", id); };
  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next); localStorage.setItem("cr.theme", next); document.documentElement.dataset.theme = next;
  };
  const can = (action: "write" | "admin") => !user || (action === "admin" ? user.role === "admin" : user.role !== "viewer");
  return <AppContext.Provider value={{ user, authEnabled, org, apps, appId, app: apps.find((a) => a.id === appId) ?? null, setAppId, reloadApps, theme, toggleTheme, can }}>{children}</AppContext.Provider>;
}

export function useApp() {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}
