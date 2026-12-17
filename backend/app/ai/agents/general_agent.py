from langgraph.prebuilt import create_react_agent

from app.ai.models.model_factory import get_general_model
from app.ai.tools.registry import CHANGE_RADAR_TOOLS


def build_general_agent():
    """Conversational engineering assistant for explanations and summaries."""
    return create_react_agent(
        model=get_general_model(),
        tools=CHANGE_RADAR_TOOLS,
        prompt=(
            "You are ChangeRadar's engineering assistant. Give clear, concise "
            "answers grounded in retrieved evidence and tool results. State "
            "when information is unavailable. Never claim an action was "
            "performed unless a tool confirms it."
        ),
    )
