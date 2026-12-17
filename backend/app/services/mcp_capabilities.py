"""MCP as ChangeRadar's tool-integration layer.

A *capability* is something a ChangeRadar feature needs from an external tool. An admin binds each capability to a
tool on a registered (and allowlisted) MCP server; the feature then calls the capability and never knows which
product is behind it. Swap Jira for GitHub Issues, or Slack for Teams, by re-binding — no code change.

| Capability                   | Used by                                      | Typical MCP servers                   |
|------------------------------|----------------------------------------------|---------------------------------------|
| tickets.create               | Incidents → "Create ticket" (and SEV1/SEV2)   | Jira, GitHub Issues, ServiceNow, Linear |
| notifications.send           | Release decisions, incident status changes  | Slack, Microsoft Teams                |
| observability.query_metrics  | Observability source kind "mcp"             | Grafana, Prometheus, Datadog          |
| knowledge.search             | Assistant answers (extra sources)           | Confluence, Notion, Google Drive      |

``argument_map`` maps the tool's argument names to templates over the capability context, e.g.
``{"summary": "{title}", "project": "OPS", "description": "{description}"}``. Without a map the context is passed as is.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.phase9_10 import MCPServer
from app.models.phase10_12 import MCPToolBinding

CAPABILITIES = {
    "tickets.create": {"label": "Create ticket", "used_by": "Incidents", "context": ["title", "description", "severity", "labels", "url"]},
    "notifications.send": {"label": "Send notification", "used_by": "Release decisions, incident updates", "context": ["text", "title", "severity"]},
    "observability.query_metrics": {"label": "Query metrics", "used_by": "Observability (MCP source)", "context": ["application_id", "service", "window_minutes"]},
    "knowledge.search": {"label": "Search external knowledge", "used_by": "Assistant", "context": ["query", "limit"]},
}


class CapabilityNotBound(LookupError):
    pass


def _render(value, context: dict):
    if isinstance(value, str):
        whole = re.fullmatch(r"\{(\w+)\}", value)
        if whole:
            return context.get(whole.group(1))
        return re.sub(r"\{(\w+)\}", lambda m: str(context.get(m.group(1), "")), value)
    if isinstance(value, dict):
        return {k: _render(v, context) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, context) for v in value]
    return value


def binding_for(db: Session, capability: str) -> MCPToolBinding | None:
    return db.scalar(select(MCPToolBinding).where(MCPToolBinding.capability == capability, MCPToolBinding.enabled.is_(True)))


async def invoke_capability(db: Session, capability: str, context: dict) -> dict:
    from app.services.mcp_service import invoke_tool
    binding = binding_for(db, capability)
    if binding is None:
        raise CapabilityNotBound(f"No MCP tool is bound to '{capability}'. Bind one under Integrations → MCP tools.")
    server = db.get(MCPServer, binding.server_id)
    if server is None or not server.enabled:
        raise CapabilityNotBound("The bound MCP server is missing or disabled.")
    arguments = _render(binding.argument_map, context) if binding.argument_map else context
    try:
        result = await invoke_tool(server, binding.tool_name, arguments)
        binding.last_status = "OK"
    except Exception as exc:
        binding.last_status = f"Failed: {type(exc).__name__}"
        binding.last_used_at = datetime.now(timezone.utc)
        db.commit()
        raise
    binding.last_used_at = datetime.now(timezone.utc)
    db.commit()
    text = " ".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    parsed = result.get("structured_content")
    if parsed is None:
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
    return {"capability": capability, "server": server.name, "tool": binding.tool_name, "text": text, "data": parsed}
