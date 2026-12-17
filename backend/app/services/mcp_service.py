"""Remote MCP server registry and guarded tool execution (Streamable HTTP only)."""
from __future__ import annotations
from urllib.parse import urlparse
from contextlib import asynccontextmanager
from datetime import timedelta
import os
from app.core.config import settings
from app.models.phase9_10 import MCPServer

def validate_mcp_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ({"https", "http"} if settings.mcp_allow_insecure_http else {"https"}):
        raise ValueError("MCP server URL must use HTTPS. HTTP is disabled unless MCP_ALLOW_INSECURE_HTTP=true.")
    if not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("MCP server URL must be an absolute URL without embedded credentials.")
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"} and not settings.mcp_allow_insecure_http:
        raise ValueError("Local HTTP MCP endpoints require MCP_ALLOW_INSECURE_HTTP=true.")
    return url.rstrip("/")

def _resolve_headers(server: MCPServer) -> dict[str, str]:
    headers = {}
    for key, value in (server.headers_json or {}).items():
        value = str(value)
        if value.startswith("env:"):
            variable = value[4:]
            resolved = os.getenv(variable)
            if not resolved:
                raise ValueError(f"Required MCP header environment variable '{variable}' is not set.")
            value = resolved
        elif key.lower() in {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key", "x-auth-token", "x-access-token"}:
            raise ValueError(f"Sensitive header '{key}' must use env:VARIABLE syntax; raw secrets are not accepted.")
        headers[str(key)] = value
    return headers

@asynccontextmanager
async def _session(server: MCPServer):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(
        server.url, headers=_resolve_headers(server),
        timeout=timedelta(seconds=settings.mcp_request_timeout_seconds),
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session

async def discover_tools(server: MCPServer) -> list[dict]:
    async with _session(server) as session:
        result = await session.list_tools()
        return [{"name": tool.name, "description": tool.description or "", "input_schema": tool.inputSchema}
                for tool in result.tools]

async def invoke_tool(server: MCPServer, tool_name: str, arguments: dict) -> dict:
    allowed = set(server.allowed_tools or [])
    if tool_name not in allowed:
        raise PermissionError(f"Tool '{tool_name}' is not allowlisted for this MCP server.")
    async with _session(server) as session:
        result = await session.call_tool(tool_name, arguments)
        if getattr(result, "isError", False):
            raise RuntimeError(f"MCP tool '{tool_name}' returned an error.")
        content = []
        for item in (result.content or []):
            if hasattr(item, "text"):
                content.append({"type": "text", "text": item.text})
            elif hasattr(item, "data"):
                content.append({"type": "binary", "mimeType": getattr(item, "mimeType", None)})
            else:
                content.append({"type": item.__class__.__name__})
        return {"content": content, "structured_content": getattr(result, "structuredContent", None)}

async def build_langchain_tools(server: MCPServer):
    """Adapt allowlisted MCP tools to LangChain StructuredTool objects."""
    from typing import Any
    from pydantic import Field, create_model
    from langchain_core.tools import StructuredTool

    async with _session(server) as session:
        discovered = await session.list_tools()
        allowlist = set(server.allowed_tools or [])
        selected = [tool for tool in discovered.tools if tool.name in allowlist]

    type_map = {"string": str, "integer": int, "number": float, "boolean": bool, "object": dict, "array": list}
    langchain_tools = []
    for tool in selected:
        schema = tool.inputSchema or {}
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        fields = {}
        for field_name, field_schema in properties.items():
            annotation = type_map.get(field_schema.get("type"), Any)
            description = field_schema.get("description", "")
            default = ... if field_name in required else None
            fields[field_name] = (annotation, Field(default=default, description=description))
        args_model = create_model(
            "MCPArgs_" + "".join(ch if ch.isalnum() else "_" for ch in tool.name),
            **fields,
        )

        async def call_mcp_tool(_tool_name=tool.name, **kwargs):
            import json
            result = await invoke_tool(server, _tool_name, kwargs)
            return json.dumps(result, ensure_ascii=False, default=str)

        langchain_tools.append(StructuredTool(
            name=tool.name,
            description=tool.description or f"Call MCP tool {tool.name}",
            args_schema=args_model,
            coroutine=call_mcp_tool,
        ))
    return langchain_tools
