from langgraph.prebuilt import create_react_agent

from app.ai.models.model_factory import get_coding_model
from app.ai.tools.registry import CHANGE_RADAR_TOOLS


def build_coding_agent():
    """Agent for code review, test suggestions and remediation proposals.

    Tools supplied to this agent must be read-only unless an explicit
    human-approval workflow protects write operations.
    """
    return create_react_agent(
        model=get_coding_model(),
        tools=CHANGE_RADAR_TOOLS,
        prompt=(
            "You are ChangeRadar's coding specialist. Analyze code changes, "
            "identify defects and security concerns, explain evidence, and "
            "propose focused patches or tests. Never claim code was changed "
            "or tests were executed unless a tool confirms it. Do not perform "
            "destructive actions."
        ),
    )
