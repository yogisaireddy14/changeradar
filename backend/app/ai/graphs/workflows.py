from langgraph.graph import END, START, StateGraph

from app.ai.agents.coding_agent import build_coding_agent
from app.ai.agents.reasoning_agent import build_reasoning_agent
from app.ai.graphs.state import ChangeAnalysisState
from app.ai.prompts.prompt_registry import CODING_ANALYSIS_PROMPT, RISK_ANALYSIS_PROMPT


def _last_message_text(result) -> str:
    messages = result.get("messages", [])
    if not messages:
        return "The agent returned no message."
    content = messages[-1].content
    from app.ai.llm_gateway import message_text
    return message_text(content)


def build_change_analysis_graph():
    """Run specialist code analysis, followed by cross-cutting risk reasoning."""
    coding_agent = build_coding_agent()
    reasoning_agent = build_reasoning_agent()

    def analyze_code(state: ChangeAnalysisState):
        context = state.get("change_context", "")
        prompt = CODING_ANALYSIS_PROMPT.invoke({"context": context})
        result = coding_agent.invoke({"messages": prompt.to_messages()})
        return {"coding_analysis": _last_message_text(result)}

    def assess_risk(state: ChangeAnalysisState):
        context = state.get("change_context", "")
        code_analysis = state.get("coding_analysis", "")
        prompt = RISK_ANALYSIS_PROMPT.invoke({
            "context": context,
            "code_analysis": code_analysis,
        })
        result = reasoning_agent.invoke({"messages": prompt.to_messages()})
        final_text = _last_message_text(result)
        return {
            "reasoning_analysis": final_text,
            "analysis": final_text,
        }

    graph = StateGraph(ChangeAnalysisState)
    graph.add_node("coding_analysis", analyze_code)
    graph.add_node("reasoning_analysis", assess_risk)
    graph.add_edge(START, "coding_analysis")
    graph.add_edge("coding_analysis", "reasoning_analysis")
    graph.add_edge("reasoning_analysis", END)
    return graph.compile()
