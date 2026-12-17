from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.phase9_10 import MCPServer
from app.services.mcp_service import validate_mcp_url, discover_tools, invoke_tool

router = APIRouter(prefix="/mcp", tags=["MCP integrations"])

class MCPServerCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    url: str = Field(min_length=8, max_length=1000)
    headers: dict[str, str] = Field(default_factory=dict)
    allowed_tools: list[str] = Field(default_factory=list)

class MCPToolCall(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    arguments: dict = Field(default_factory=dict)

@router.get("/servers")
def list_servers(db: Session = Depends(get_db)):
    rows = db.scalars(select(MCPServer).order_by(MCPServer.created_at.desc())).all()
    return [{"id": r.id, "name": r.name, "url": r.url, "enabled": r.enabled,
             "allowed_tools": r.allowed_tools, "last_status": r.last_status,
             "last_error": r.last_error} for r in rows]

@router.post("/servers", status_code=201)
def create_server(payload: MCPServerCreate, db: Session = Depends(get_db)):
    try:
        url = validate_mcp_url(payload.url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    for key, value in payload.headers.items():
        if key.lower() in {"authorization", "cookie", "proxy-authorization", "x-api-key", "api-key", "x-auth-token", "x-access-token"} and not str(value).startswith("env:"):
            raise HTTPException(400, f"Sensitive header '{key}' must use env:VARIABLE syntax.")
    row = MCPServer(name=payload.name, url=url, headers_json=payload.headers,
                    allowed_tools=payload.allowed_tools, enabled=True)
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "name": row.name, "url": row.url, "enabled": row.enabled,
            "allowed_tools": row.allowed_tools, "last_status": row.last_status}

@router.post("/servers/{server_id}/discover")
async def discover_server_tools(server_id: str, db: Session = Depends(get_db)):
    row = db.get(MCPServer, server_id)
    if not row or not row.enabled:
        raise HTTPException(404, "Enabled MCP server not found.")
    try:
        tools = await discover_tools(row)
        row.last_status, row.last_error = "Connected", None
        db.commit()
        return {"server_id": row.id, "tools": tools}
    except ImportError as exc:
        raise HTTPException(503, "Install the optional MCP dependencies from requirements.txt.") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        row.last_status, row.last_error = "Connection failed", type(exc).__name__
        db.commit()
        raise HTTPException(502, f"MCP discovery failed: {type(exc).__name__}") from exc

@router.put("/servers/{server_id}/allowlist")
def update_allowlist(server_id: str, tools: list[str], db: Session = Depends(get_db)):
    row = db.get(MCPServer, server_id)
    if not row:
        raise HTTPException(404, "MCP server not found.")
    row.allowed_tools = list(dict.fromkeys(str(t) for t in tools if str(t).strip()))
    db.commit()
    return {"server_id": row.id, "allowed_tools": row.allowed_tools}

@router.post("/servers/{server_id}/tools/call")
async def call_server_tool(server_id: str, payload: MCPToolCall, db: Session = Depends(get_db)):
    row = db.get(MCPServer, server_id)
    if not row or not row.enabled:
        raise HTTPException(404, "Enabled MCP server not found.")
    try:
        return await invoke_tool(row, payload.name, payload.arguments)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ImportError as exc:
        raise HTTPException(503, "Install the optional MCP dependencies from requirements.txt.") from exc
    except Exception as exc:
        raise HTTPException(502, f"MCP tool execution failed: {type(exc).__name__}") from exc

@router.delete("/servers/{server_id}", status_code=204)
def delete_server(server_id: str, db: Session = Depends(get_db)):
    row = db.get(MCPServer, server_id)
    if not row:
        raise HTTPException(404, "MCP server not found.")
    db.delete(row); db.commit()
    return None


class MCPAgentRequest(BaseModel):
    prompt: str = Field(min_length=5, max_length=12000)

@router.post("/servers/{server_id}/agent")
async def run_mcp_agent(server_id: str, payload: MCPAgentRequest, db: Session = Depends(get_db)):
    row = db.get(MCPServer, server_id)
    if not row or not row.enabled:
        raise HTTPException(404, "Enabled MCP server not found.")
    try:
        from app.ai.agents.mcp_tool_agent import run_mcp_tool_agent
        answer = await run_mcp_tool_agent(row, payload.prompt)
        return {"server_id": row.id, "answer": answer, "tool_allowlist": row.allowed_tools}
    except ImportError as exc:
        raise HTTPException(503, "Install MCP and LangChain MCP adapter dependencies.") from exc
    except Exception as exc:
        raise HTTPException(502, f"MCP agent failed: {type(exc).__name__}") from exc
