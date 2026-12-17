from typing import TypedDict


class ChangeAnalysisState(TypedDict, total=False):
    change_id: str
    change_context: str
    coding_analysis: str
    reasoning_analysis: str
    analysis: str
    risk_score: int
    requires_human_approval: bool
