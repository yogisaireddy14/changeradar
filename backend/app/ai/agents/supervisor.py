from app.ai.agents.general_agent import build_general_agent


def build_supervisor_agent():
    """Backward-compatible name for the general-purpose assistant agent."""
    return build_general_agent()
