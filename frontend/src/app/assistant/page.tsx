"use client";
import { useApp } from "@/components/app-context";
import { AskBox } from "@/components/ask-box";
import { NeedApp, PageHead } from "@/components/shell";

export default function AssistantPage() {
  const { appId, app } = useApp();
  return (
    <NeedApp>
      <PageHead title="Ask ChangeRadar" sub={`Questions about ${app?.name ?? "this application"}: release strategy for a PR, how to fix what a PR breaks, what happened in past incidents, which services depend on each other, and live telemetry (the AI queries health, errors, traces and releases itself). Every answer cites the PR facts, plans, incidents, deployments and documents it uses.`} />
      <AskBox key={appId} applicationId={appId} suggestions={["Which endpoints fail most right now?", "Did the last release change error rates?", "How should we deploy PR #102?", "What must be fixed in PR #102?", "Why did checkout return 502 when payments were slow?", "How do we roll back the payment service?", "Which services depend on payment?"]} />
    </NeedApp>
  );
}
