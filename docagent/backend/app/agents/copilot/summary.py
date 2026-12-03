from app.agents.shared.base import Specialist


class SummaryAgent(Specialist):
    name = "summary"
    instruction = "Return only a structured summary: overview, key_points, unresolved_issues and exact citations. Preserve uncertainty and mention unresolved contradictions. All other fields empty."
