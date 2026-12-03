from app.agents.shared.base import Specialist


class CoherenceAgent(Specialist):
    name = "coherence"
    instruction = "Detect semantic/temporal contradictions, numerical inconsistencies and missing information. Return findings with exact evidence and clarification questions. Do not rewrite factual claims. Other fields empty."
