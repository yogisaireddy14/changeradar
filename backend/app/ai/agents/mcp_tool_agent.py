"""Bounded LangGraph agent that can use only an MCP server's allowlisted tools."""
from langgraph.prebuilt import create_react_agent
from app.ai.models.model_factory import get_general_model
from app.services.mcp_service import build_langchain_tools

async def run_mcp_tool_agent(server, prompt: str) -> str:
    tools = await build_langchain_tools(server)
    if not tools:
        raise ValueError("No allowlisted MCP tools are available for this server.")
    agent = create_react_agent(get_general_model(), tools)
    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": prompt}]},
        config={"recursion_limit": 8},
    )
    messages = result.get("messages", [])
    if not messages:
        return "The MCP agent returned no message."
    content = messages[-1].content
    from app.ai.llm_gateway import message_text
    return message_text(content)
