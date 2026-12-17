"use client";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { AppProvider } from "@/components/app-context";
import { Shell } from "@/components/shell";

export function Providers({ children }: { children: ReactNode }) {
  const path = usePathname();
  if (path === "/login" || path === "/setup") return <>{children}</>;
  return <AppProvider><Shell>{children}</Shell></AppProvider>;
}
