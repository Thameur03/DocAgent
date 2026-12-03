from app.agents.shared.base import Specialist


class CorrectionAgent(Specialist):
    name = "correction"
    instruction = "Propose grammar, spelling and clarity corrections. For a targeted request, only change target_paragraph_id. Preserve all factual claims. Return suggestions; other fields empty."
