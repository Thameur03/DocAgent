import re

from app.agents.shared.base import Specialist


class InteractionAgent(Specialist):
    name = "interaction"
    instruction = "Answer the user's document question using supplied passages and exact citations. If the user requests edits, propose suggestions for approval, honoring target_paragraph_id when present. For an unsupported question abstain explicitly with insufficient_evidence=true."


class InteractionRouter:
    """Cheap intent routing, with a general language model fallback for other languages."""

    def route(self, message, paragraph_id=None):
        target = paragraph_id
        if not target:
            match = re.search(r"\b(?:paragraph|paragraphe)\s*([1-9]\d*)\b", message, re.I)
            if match:
                target = "p" + match[1]
        if re.search(r"\b(?:summari[sz]e|summary|résum\w*|synthèse)\b", message, re.I):
            return "summary", target
        if re.search(r"\b(?:analy[sz]e|analyse\w*|audit)\b", message, re.I):
            return "analysis", target
        if target and re.search(
            r"\b(?:correct\w*|corrig\w*|rewrite|réécri\w*|reformul\w*|improve|amélior\w*)\b",
            message,
            re.I,
        ):
            return "rewrite", target
        return "interaction", target
