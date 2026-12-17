from langchain_core.tools import tool

@tool
def get_change_risk_guidance(risk_score: int) -> str:
    """Explain the provisional ChangeRadar risk band for a score from 0 to 100."""
    if not 0 <= risk_score <= 100:
        return "Risk score must be between 0 and 100."
    if risk_score < 30:
        return "Low risk: standard review and validation."
    if risk_score < 50:
        return "Moderate risk: review dependencies and test evidence."
    if risk_score < 75:
        return "High risk: focused testing and release review are required."
    return "Critical risk: require explicit human release approval."

CHANGE_RADAR_TOOLS = [get_change_risk_guidance]
