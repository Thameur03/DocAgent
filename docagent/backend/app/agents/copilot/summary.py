import re

from app.agents.copilot.research import STOP_WORDS_EN, STOP_WORDS_FR
from app.agents.shared.base import Specialist
from app.models.schemas import Summary

_WORD = re.compile(r"[^\W_]+")
_MAX_ITEMS = 30  # Summary.key_points / unresolved_issues schema bound
# "a" is also French ("il a") and "an" a French noun ("un an"): no language signal.
_AMBIGUOUS = frozenset({"a", "an"})


def document_language(document):
    """'fr' or 'en' by function-word counts, or None when the text gives no clear signal."""
    words = [
        w.lower() for p in document.get("paragraphs", []) for w in _WORD.findall(p.get("text", ""))
    ]
    words = [w for w in words if w not in _AMBIGUOUS]
    french = sum(w in STOP_WORDS_FR and w not in STOP_WORDS_EN for w in words)
    english = sum(w in STOP_WORDS_EN and w not in STOP_WORDS_FR for w in words)
    if french > english:
        return "fr"
    if english > french:
        return "en"
    return None


def _unique(items):
    result, seen = [], set()
    for item in items:
        key = " ".join(item.split()).casefold()
        if key and key not in seen:
            seen.add(key)
            result.append(item.strip())
    return result


def _mentions(text, title):
    """Whole-word, case-insensitive: "Date" is not mentioned by "Update pending"."""
    return re.search(rf"(?<!\w){re.escape(title)}(?!\w)", text, re.I) is not None


def _finalize(summary: Summary, findings) -> Summary:
    """Remove blank/duplicate entries and make sure verified findings stay visible: titles of
    findings the model did not mention come first, so the item limit can never drop them."""
    if not (summary.overview or summary.key_points or summary.unresolved_issues):
        return summary  # never pad an empty (failed or abstaining) summary
    model_issues = _unique(summary.unresolved_issues)
    mentioned = "\n".join(model_issues)
    missing = []
    for finding in findings:
        title = " ".join(str(finding.get("title", "")).split())
        if title and not _mentions(mentioned, title):
            missing.append(title)
            mentioned += "\n" + title
    citations = list(
        {(c.reference_document_id, c.paragraph_id, c.quote): c for c in summary.citations}.values()
    )
    return summary.model_copy(
        update={
            "key_points": _unique(summary.key_points)[:_MAX_ITEMS],
            "unresolved_issues": (missing + model_issues)[:_MAX_ITEMS],
            "citations": citations,
        }
    )


class SummaryAgent(Specialist):
    name = "summary"
    instruction = (
        "Return only a structured summary; leave suggestions, findings, facts, answer and "
        "citations outside the summary empty. Write in document_language when it is given, "
        "otherwise in the document's language. overview: two to four sentences on the "
        "document's purpose and main content, without outside knowledge. key_points: at most "
        "seven of the most important facts, decisions, dates and figures, each traceable to a "
        "citation; keep numbers, units, names and hedging exactly as written. "
        "unresolved_issues: every contradiction (state both claims, never pick one), missing "
        "information, open question or uncertainty; for each supplied finding, start its entry "
        "with the finding's title copied verbatim; an empty list only if there is genuinely "
        "none. citations: exact substrings supporting the "
        "overview and key points, using reference_document_id only for reference passages. "
        "Do not present conflicting or uncertain claims as settled, and do not imply the "
        "document is complete or correct when issues remain. When target_paragraph_id is "
        "set, the supplied document holds only that paragraph: summarize that paragraph only, "
        "using reference passages only to support claims about it."
    )

    async def run(self, payload):
        document = payload.get("document", {})
        language = document_language(document)  # from the whole document, not the target
        request = payload | ({"document_language": language} if language else {})
        target = payload.get("target_paragraph_id")
        scoped = [p for p in document.get("paragraphs", []) if p.get("id") == target]
        if scoped:
            # "Summarize paragraph 2": the model only sees that paragraph, so the scope is
            # guaranteed rather than requested.
            request["document"] = document | {"paragraphs": scoped}
        generation = await super().run(request)
        generation.data.summary = _finalize(generation.data.summary, payload.get("findings", []))
        return generation
