import re
from collections import Counter

STOP_WORDS_EN = frozenset(
    """a about above after again against all also am an and any are as at be because been
    before being below between both but by can could did do does doing done down during each
    few for from further had has have having he her here hers herself him himself his how if
    in into is it its itself just many me might more most much must my myself no nor not
    now of off on once only or other our ours out over own same shall she should so some such
    than that the their theirs them then there these they this those through to too under
    until up very was we were what when where which while who whom whose why will with would
    you your yours yourself""".split()
)
STOP_WORDS_FR = frozenset(
    """à ai ainsi alors au aussi autre aux avait avec avoir ce ceci cela celle celui ces cet
    cette chaque comme comment dans de des donc dont du elle elles en encore entre est et
    était étaient être eux fait faire ici il ils je la le les leur leurs lui ma mais me même
    mes moi mon ne nos notre nous on ont ou où par pas peu peut plus pour pourquoi quand que
    quel quelle quelles quels qui quoi sa sans se ses si son sont sur ta te tes toi ton
    toujours tous tout toute toutes très tu un une vos votre vous été""".split()
)
# Discourse markers connect sentences but never identify a passage.
DISCOURSE_MARKERS = frozenset(
    """however furthermore moreover additionally overall meanwhile finally nevertheless
    nonetheless consequently therefore indeed similarly notably importantly accordingly
    ultimately specifically hence thus besides likewise instead afterwards subsequently
    firstly secondly thirdly initially previously cependant toutefois néanmoins pourtant
    ensuite enfin également notamment désormais auparavant outre puis""".split()
)
STOP_WORDS = STOP_WORDS_EN | STOP_WORDS_FR | DISCOURSE_MARKERS

# Function words that are also ordinary nouns or names ("the will", "WHO", "région Est",
# "en été"): kept when written as a name/acronym or right after a determiner.
_HOMOGRAPHS = frozenset({"will", "can", "must", "who", "est", "été", "fait", "pas", "plus"})
_DETERMINERS = frozenset(
    {"the", "a", "an", "this", "that", "his", "her", "their", "its", "our", "your", "my"}
    | {"le", "la", "les", "l", "un", "une", "ce", "cet", "cette", "son", "sa", "ses", "en"}
)

# The database keeps at most 32 distinct terms of three or more characters: real terms are
# ranked most distinctive first, and singular/plural variants only use leftover slots.
_MAX_TERMS = 32
_MAX_PASSAGES = 8  # passages sent to the model, as before
_WORD = re.compile(r"[^\W_]+")
_SENTENCE_START = re.compile(r"(?:^|[.!?;:\n])[\s\"'«“(\-–—]*$")


def _variants(term):
    """Singular/plural counterpart (EN/FR) so "visitor" also finds "visitors"."""
    if len(term) < 3 or term.endswith(("ss", "us", "is", "x", "ly", "ed")):
        return []
    if term.endswith("ies"):
        return [term[:-3] + "y"]
    if term.endswith("ys") and term[-3] in "aeiou":
        return [term[:-1]]
    if term.endswith("y"):
        return [term + "s"] if term[-2] in "aeiou" else [term[:-1] + "ies"]
    if term.endswith("s"):
        return [term[:-1]]
    return [term + "s"]


def focus_terms(query):
    """Content terms of a query, most distinctive first: stop words removed, then ranked by
    frequency, with mid-sentence names, acronyms and numbers boosted, ties in reading order."""
    counts, first_seen, distinctive = Counter(), {}, set()
    shouting = query.upper() == query  # an all-caps query has no reliable name signal
    previous = ""
    for position, match in enumerate(_WORD.finditer(query)):
        word, term = match.group(), match.group().lower()
        sentence_start = bool(_SENTENCE_START.search(query, 0, match.start()))
        acronym = not shouting and len(word) > 1 and word.isupper()
        name = not shouting and word[0].isupper() and not sentence_start
        after_determiner = previous in _DETERMINERS
        previous = term
        if len(term) < 3:
            continue
        if term in STOP_WORDS and not (
            term in _HOMOGRAPHS and (acronym or name or after_determiner)
        ):
            continue
        counts[term] += 1
        first_seen.setdefault(term, position)
        if acronym or name or any(c.isdigit() for c in word):
            distinctive.add(term)
    ranked = sorted(counts, key=lambda t: (-(counts[t] + 3 * (t in distinctive)), first_seen[t]))
    terms = ranked[:_MAX_TERMS]
    for term in terms[:]:
        if term not in distinctive:
            terms.extend(v for v in _variants(term) if v not in counts)
    return list(dict.fromkeys(terms))[:_MAX_TERMS]


class ResearchAgent:
    """Local retrieval only; no browsing, fabricated sources, or extra LLM call."""

    name = "research"

    def __init__(self, database):
        self.database = database

    def run(self, owner, document_id, query):
        # An empty query still goes through the database so ownership is always enforced.
        # Over-fetch so duplicates cannot crowd out other relevant passages.
        results = self.database.search(
            owner, document_id, " ".join(focus_terms(query)), limit=2 * _MAX_PASSAGES
        )
        # Identical text from two references is sent once (token budget); the first, best
        # ranked source is the one the model can cite.
        unique, seen = [], set()
        for record in results:
            key = " ".join(record["text"].split()).casefold()
            if key not in seen:
                seen.add(key)
                unique.append(record)
        return unique[:_MAX_PASSAGES]
