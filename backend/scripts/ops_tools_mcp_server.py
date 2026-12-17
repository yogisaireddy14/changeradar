"""Local operations-tools MCP server (Streamable HTTP) for validating ChangeRadar's MCP capability bindings.

    python scripts/ops_tools_mcp_server.py --port 8770 --data ./data/ops-tools --metrics-targets order-service=http://127.0.0.1:8203/metrics

Tools: create_ticket (local ticket store, returns OPS-<n>), send_notification (local outbox), query_metrics (scrapes
Prometheus /metrics endpoints and returns request/error counters per service). In production bind the same
capabilities to real servers (Jira/GitHub Issues, Slack/Teams, Grafana/Prometheus MCP servers).
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

parser = argparse.ArgumentParser()
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8770)
parser.add_argument("--data", default="./data/ops-tools")
parser.add_argument("--metrics-targets", default="", help="comma-separated service=url pairs")
args = parser.parse_args()
DATA = Path(args.data)
DATA.mkdir(parents=True, exist_ok=True)
TARGETS = dict(pair.split("=", 1) for pair in args.metrics_targets.split(",") if "=" in pair)
mcp = FastMCP("changeradar-ops-tools", host=args.host, port=args.port)


def _append(name: str, record: dict) -> int:
    path = DATA / f"{name}.jsonl"
    count = sum(1 for _ in path.open()) if path.exists() else 0
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    return count + 1


@mcp.tool()
def create_ticket(title: str, description: str = "", severity: str = "SEV3", labels: list[str] | None = None) -> dict:
    """Create an incident ticket. Returns the ticket key."""
    n = _append("tickets", {"title": title, "description": description, "severity": severity, "labels": labels or [],
                            "created_at": datetime.now(timezone.utc).isoformat()})
    return {"key": f"OPS-{n}", "url": f"local://tickets/OPS-{n}"}


@mcp.tool()
def send_notification(text: str, channel: str = "#releases") -> dict:
    """Post a message to a channel."""
    n = _append("outbox", {"channel": channel, "text": text, "sent_at": datetime.now(timezone.utc).isoformat()})
    return {"delivered": True, "message_id": n, "channel": channel}


@mcp.tool()
def query_metrics(service: str = "", window_minutes: int = 60, application_id: str = "") -> dict:
    """Request and error counters per service from Prometheus /metrics endpoints."""
    out = {}
    for name, url in TARGETS.items():
        if service and service != name:
            continue
        try:
            text = urllib.request.urlopen(url, timeout=5).read().decode()
        except Exception as exc:
            out[name] = {"error": type(exc).__name__}
            continue
        total = errors = 0.0
        for line in text.splitlines():
            m = re.match(r'http_requests_total\{([^}]*)\}\s+([0-9.eE+-]+)', line)
            if m:
                value = float(m.group(2))
                total += value
                if re.search(r'status="5\d\d"', m.group(1)):
                    errors += value
        out[name] = {"requests_total": total, "errors_total": errors}
    return {"window_minutes": window_minutes, "services": out}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
