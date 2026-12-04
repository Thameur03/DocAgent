import re
from difflib import SequenceMatcher

from app.agents.copilot.summary import document_language
from app.agents.shared.base import Specialist

_ALL = frozenset({"grammar", "spelling", "style", "rewrite"})
_ERRORS_ONLY = frozenset({"grammar", "spelling"})
_REWRITE_WORDS = re.compile(
    r"\b(?:rewrit\w*|rephras\w*|reword\w*|reformul\w*|réécri\w*|simplif\w*|shorten\w*"
    r"|raccourci\w*|condens\w*)",
    re.I,
)
_STYLE_WORDS = re.compile(
    r"\b(?:style|clarity|clarté|clearer|clarif\w*|clair|claire|clairs|claires|concis\w*"
    r"|wording|formulation|tone|improv\w*|amélior\w*|polish\w*|fluid\w*|fluen\w*|readab\w*"
    r"|lisib\w*)\b",
    re.I,
)
# A negation earlier in the same clause cancels a keyword ("don't rewrite", "sans reformuler").
_NEGATION = re.compile(
    r"\b(?:don't|dont|do\s+not|not|no|never|without|ne|pas|sans|jamais)\b|\bn'", re.I
)
_CLAUSE_START = re.compile(r"[,.;:!?\n]")
_ERROR_WORDS = re.compile(
    r"\b(?:grammar|grammaire|spelling|orthograph\w*|typos?|fautes?|errors?|erreurs?"
    r"|mistakes?|conjugaison|agreement|accords?|punctuation|ponctuation|proofread\w*|relis"
    r"|relire|correct\w*|corrig\w*|fix\w*)\b",
    re.I,
)
# A grammar or spelling fix changes little; a rewrite labelled as one is over-editing.
_MIN_ERROR_FIX_SIMILARITY = 0.5
_SHORT_FORM = 4  # characters


def _asks_for(pattern, request):
    """True when the request uses a keyword that is not negated within its clause."""
    for match in pattern.finditer(request):
        clause = _CLAUSE_START.split(request[: match.start()])[-1]
        if not _NEGATION.search(clause):
            return True
    return False


def allowed_categories(request):
    """Edit categories the request asks for. Without a request (advanced analysis) only
    errors are corrected; a clarity/style request may also reformulate; an instruction we
    cannot classify does not restrict the model."""
    request = request.replace("’", "'")
    if not request.strip():
        return _ERRORS_ONLY
    if _asks_for(_REWRITE_WORDS, request) or _asks_for(_STYLE_WORDS, request):
        return _ALL
    if _ERROR_WORDS.search(request):
        return _ERRORS_ONLY
    return _ALL


def _minimize(suggestion, paragraph):
    """Trim a correction to the changed words when the trimmed anchor is still unique.
    Rewrites are reviewed as whole reformulations and are left as proposed."""
    original, replacement = suggestion.original_text, suggestion.replacement_text
    if suggestion.category == "rewrite" or paragraph is None or paragraph.count(original) != 1:
        return suggestion  # the verifier rejects it anyway; do not guess
    limit = min(len(original), len(replacement))
    start = 0
    while start < limit and original[start] == replacement[start]:
        start += 1
    common_end = 0
    while common_end < limit - start and original[-1 - common_end] == replacement[-1 - common_end]:
        common_end += 1
    while start > 0 and original[start - 1].isalnum():  # never split a word
        start -= 1
    end = len(original) - common_end
    while end < len(original) and original[end].isalnum():
        end += 1
    trimmed_original = original[start:end]
    trimmed_replacement = replacement[start : len(replacement) - (len(original) - end)]
    if (
        not trimmed_original.strip()
        or not trimmed_replacement.strip()
        or trimmed_original == trimmed_replacement
        or _words_only(trimmed_original) == _words_only(trimmed_replacement)  # layout-only
        or paragraph.count(trimmed_original) != 1
    ):
        return suggestion
    return suggestion.model_copy(
        update={"original_text": trimmed_original, "replacement_text": trimmed_replacement}
    )


def _words_only(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def _reworded(old, new):
    """A changed word block that is not a near spelling of the original. Short forms swap
    whole words (was/were, is/are, a/an), so their similarity says nothing."""
    before, after = " ".join(old), " ".join(new)
    if max(len(before), len(after)) <= _SHORT_FORM:
        return False
    return SequenceMatcher(None, before.lower(), after.lower()).ratio() < _MIN_ERROR_FIX_SIMILARITY


def _sweeping(suggestion, category=None):
    """Grammar and spelling fixes adjust words ("Les nouvelle règle est entré" -> "Les
    nouvelles règles sont entrées"); they do not reword a passage. Spelling keeps every
    changed word recognisable ("recieve" -> "receive", "alot" -> "a lot")."""
    category = category or suggestion.category
    if category not in _ERRORS_ONLY:
        return False
    before, after = suggestion.original_text.split(), suggestion.replacement_text.split()
    reworded = [
        (before[i1:i2], after[j1:j2])
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, before, after).get_opcodes()
        if tag != "equal" and _reworded(before[i1:i2], after[j1:j2])
    ]
    if category == "spelling":
        return bool(reworded)
    return sum(max(len(old), len(new)) for old, new in reworded) > max(3, len(before) // 2)


def _in_scope(suggestion, allowed):
    """Keep in-scope edits; a small fix labelled "rewrite" under an errors-only request is
    relabelled grammar instead of being lost. An explicit "style" label stays out of scope."""
    if suggestion.category in allowed:
        return None if _sweeping(suggestion) else suggestion
    if suggestion.category == "rewrite" and not _sweeping(suggestion, "grammar"):
        return suggestion.model_copy(update={"category": "grammar"})
    return None


class CorrectionAgent(Specialist):
    name = "correction"
    instruction = (
        "Propose corrections as suggestions only; leave every other field empty. Use only "
        "the categories in allowed_categories: grammar and spelling fix real errors, style "
        "improves clarity or concision, rewrite reformulates or simplifies a passage. Write "
        "in document_language when given, otherwise the paragraph's language. For a targeted "
        "request change only target_paragraph_id and follow the request's kind of edit. Do "
        "not touch text that is already correct, and do not rephrase for taste. Each "
        "suggestion: the smallest exact original_text that is unique in its paragraph, a "
        "replacement in the same paragraph without line breaks, a specific reason naming the "
        "rule or problem; keep unrelated changes in separate suggestions and group adjacent "
        "related corrections into one so that anchors never overlap. Preserve meaning: "
        "facts, names, dates, numbers, units, negations, quantifiers and hedging must stay "
        "exactly as written; never add, remove or resolve information, never fill gaps. An "
        "empty list is correct when nothing needs fixing."
    )

    async def run(self, payload):
        allowed = allowed_categories(payload.get("request") or "")
        if (
            payload.get("strict_review")
            and not (payload.get("request") or "").strip()
            and not payload.get("target_paragraph_id")
        ):
            # Strict document analysis can defer a whole reformulation to Guardian.
            # Do not discard it using the errors-only size heuristic before review.
            # Explicit correction requests retain their narrower category scope;
            # rewrite candidates remain intact until the final semantic verdict.
            allowed = allowed | {"rewrite"}
        document = payload.get("document", {})
        language = document_language(document)
        request = payload | {"allowed_categories": sorted(allowed)}
        if language:
            request["document_language"] = language
        generation = await super().run(request)
        paragraphs = {p["id"]: p["text"] for p in document.get("paragraphs", [])}
        kept, seen = [], set()
        for proposed in generation.data.suggestions:
            scoped = _in_scope(proposed, allowed)
            if scoped is None:
                continue
            edit = _minimize(scoped, paragraphs.get(scoped.paragraph_id))
            key = (edit.paragraph_id, edit.original_text, edit.replacement_text)
            if key not in seen:  # two anchors can trim to the same edit
                seen.add(key)
                kept.append(edit)
        generation.data.suggestions = kept
        return generation


class NoteCorrectionAgent(CorrectionAgent):
    """A note has one approval decision; verify the combined edit, never its parts."""

    instruction = (
        "Correct all clear spelling, grammar and agreement errors in the visitor note, "
        "in its original language. Return at most ONE grammar or spelling suggestion "
        "whose original_text is the entire exact note and replacement_text the entire "
        "corrected note. Combine all corrections into that single candidate. "
        "Preserve facts, entity counts, names, dates, units, tense, negation and meaning. "
        "Fix grammatical inflections when unchanged unambiguous determiners establish "
        "the intended number (la sciences -> la science; les guide -> les guides). "
        "Never change les guides to le guide. Do not rewrite for style or fill gaps. "
        "Return no suggestions if the note is already correct. Leave other fields empty."
    )

    async def run(self, payload):
        generation = await super().run(payload)
        edits = generation.data.suggestions
        if len(edits) <= 1:
            return generation
        target = payload.get("target_paragraph_id")
        source = next((p["text"] for p in payload["document"]["paragraphs"] if p["id"] == target), None)
        spans = []
        if source is not None and len(edits) <= 64:
            for edit in edits:
                start = source.find(edit.original_text)
                if (edit.paragraph_id != target or start < 0 or
                    source.find(edit.original_text, start + 1) >= 0 or
                    edit.category not in _ERRORS_ONLY):
                    break
                spans.append((start, start + len(edit.original_text), edit.replacement_text))
        spans.sort()
        if (len(spans) != len(edits) or
            any(a[1] > b[0] for a, b in zip(spans, spans[1:]))):
            # Leave invalid or overlapping sets to the existing fail-closed verifier.
            return generation
        corrected = source
        for start, end, replacement in reversed(spans):
            corrected = corrected[:start] + replacement + corrected[end:]
        if not corrected.strip() or len(corrected) > 4000 or corrected == source:
            return generation
        generation.data.suggestions = [edits[0].model_copy(update={
            "original_text": source, "replacement_text": corrected,
            "reason": "Combined grammar and spelling corrections; independently reviewed as one edit.",
            "category": "grammar",
        })]
        return generation
