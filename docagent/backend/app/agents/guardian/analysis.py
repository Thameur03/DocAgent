from app.agents.shared.base import Specialist


class AnalysisAgent(Specialist):
    name = "analysis"
    instruction = "Extract facts, entities, dates, quantities and structure into facts with evidence. Other fields empty."
