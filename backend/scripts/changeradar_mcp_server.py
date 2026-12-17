"""ChangeRadar as an MCP server: lets coding agents and IDEs (Claude Code, Cursor, VS Code Copilot, …) use ChangeRadar.

    set CHANGERADAR_TOKEN=crk_...           # Settings → API tokens, scope "api"
    python scripts/changeradar_mcp_server.py --api http://127.0.0.1:8000/api/v1 --port 8780            # streamable HTTP
    python scripts/changeradar_mcp_server.py --api http://127.0.0.1:8000/api/v1 --transport stdio      # for IDE config

Every tool calls the ChangeRadar REST API with the token, so roles and tenant isolation apply unchanged.
"""
from __future__ import annotations

import argparse
import os

import httpx
from mcp.server.fastmcp import FastMCP

parser = argparse.ArgumentParser()
parser.add_argument("--api", default=os.getenv("CHANGERADAR_API", "http://127.0.0.1:8000/api/v1"))
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8780)
parser.add_argument("--transport", choices=["streamable-http", "stdio"], default="streamable-http")
args = parser.parse_args()
mcp = FastMCP("changeradar", host=args.host, port=args.port)


def _client() -> httpx.Client:
    token = os.getenv("CHANGERADAR_TOKEN", "")
    return httpx.Client(base_url=args.api, timeout=300, headers={"Authorization": f"Bearer {token}"} if token else {})


def _get(path: str, **params):
    with _client() as c:
        r = c.get(path, params={k: v for k, v in params.items() if v is not None})
        r.raise_for_status()
        return r.json()


def _post(path: str, body: dict | None = None, **params):
    with _client() as c:
        r = c.post(path, json=body or {}, params={k: v for k, v in params.items() if v is not None})
        r.raise_for_status()
        return r.json()


@mcp.tool()
def list_applications() -> list:
    """Applications registered in ChangeRadar (id, name, technology, criticality)."""
    return [{k: a.get(k) for k in ("id", "name", "technology", "criticality", "environment")} for a in _get("/applications")]


@mcp.tool()
def analyze_pull_request(integration_id: str, application_id: str, repository: str, number: int) -> dict:
    """Run ChangeRadar's PR-specific change analysis and return summary, risk and facts."""
    a = _post("/change-intelligence/analyze", {"integration_id": integration_id, "application_id": application_id,
                                               "repository": repository, "number": number})
    return {k: a.get(k) for k in ("id", "summary", "heuristic_risk_score", "heuristic_risk_level", "risk_signals", "test_recommendations")}


@mcp.tool()
def deployment_plan(analysis_id: str) -> dict:
    """Deployment decision, strategy, blockers with fixes, deploy order, gates and rollback for an analysed PR."""
    return _get(f"/assistant/deployment-plan/{analysis_id}")


@mcp.tool()
def ask_changeradar(question: str, application_id: str | None = None) -> dict:
    """Ask about an application, a PR ("PR #102"), deployments or incidents. Answers cite their sources."""
    r = _post("/assistant/ask", {"question": question, "application_id": application_id})
    return {"answer": r["answer"], "mode": r["mode"], "sources": [{"id": s["id"], "type": s["type"], "title": s["title"]} for s in r["sources"]]}


@mcp.tool()
def open_incidents(application_id: str) -> list:
    """Open incidents with severity, classification and leading root-cause hypothesis."""
    return [{k: i.get(k) for k in ("id", "title", "severity", "status", "classification", "root_cause_hypothesis")}
            for i in _get("/incidents", application_id=application_id) if i.get("status") != "resolved"]


@mcp.tool()
def service_health(application_id: str, window_minutes: int = 60) -> dict:
    """RED metrics (rate, errors, p95) and SLO status per service from OpenTelemetry data."""
    o = _get(f"/observability/applications/{application_id}/overview", window_minutes=window_minutes)
    return {"totals": o["totals"], "services": [{k: s[k] for k in ("service", "rpm", "error_rate", "p95_ms", "status")} for s in o["services"]]}


if __name__ == "__main__":
    mcp.run(transport=args.transport)
