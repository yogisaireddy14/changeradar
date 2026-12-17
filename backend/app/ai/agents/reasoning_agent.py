from langgraph.prebuilt import create_react_agent

from app.ai.models.model_factory import get_reasoning_model
from app.ai.tools.registry import CHANGE_RADAR_TOOLS


def build_reasoning_agent():
    """Agent for multi-factor engineering impact and release-risk reasoning."""
    return create_react_agent(
        model=get_reasoning_model(),
        tools=CHANGE_RADAR_TOOLS,
        prompt=(
            "You are ChangeRadar's engineering risk reasoning specialist. "
            "Assess change context, dependencies, historical evidence, "
            "operational impact and uncertainty. Separate verified facts "
            "from assumptions. Do not invent dependencies, incidents, "
            "metrics or test results. Treat deterministic risk scores as "
            "inputs, not as proof that a failure will occur. Recommend "
            "release safeguards and explain the evidence for each."
        ),
    )
