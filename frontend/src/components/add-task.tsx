"use client";
import { useState } from "react";
import { errorText, post } from "@/lib/api";
import { useApp } from "./app-context";
import { Icon } from "./icons";

export type TaskDraft = { title: string; detail?: string; priority?: "P1" | "P2" | "P3"; source_kind: string; source_id?: string | null; source_label?: string; link?: string };

/** Turns an item (agent recommendation, checklist step, test to write…) into a tracked task. */
export function AddTaskButton({ draft, label = "Add to tasks" }: { draft: TaskDraft; label?: string }) {
  const { appId, can } = useApp();
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [error, setError] = useState("");
  if (!can("write")) return null;
  const add = async () => {
    setState("busy");
    try {
      await post("/tasks", { priority: "P2", ...draft, title: draft.title.slice(0, 300), application_id: appId || null });
      setState("done");
    } catch (e) { setError(errorText(e)); setState("error"); }
  };
  return (
    <button className="btn ghost sm" onClick={add} disabled={state === "busy" || state === "done"} title={state === "error" ? error : "Track this as a task"}>
      <Icon name={state === "done" ? "check" : "plus"} width={13} /> {state === "done" ? "Added" : state === "error" ? "Retry" : label}
    </button>
  );
}
