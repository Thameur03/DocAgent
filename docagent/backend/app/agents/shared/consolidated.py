from app.agents.shared.base import Specialist


class ConsolidatedAgent(Specialist):
    name = "consolidated_analysis"
    instruction = "In one pass analyze facts, grammar/spelling, semantic and temporal contradictions, missing information and numerical inconsistencies. Return safe suggestions, evidenced findings, facts and a structured summary. Recalculate totals and percentage changes."
