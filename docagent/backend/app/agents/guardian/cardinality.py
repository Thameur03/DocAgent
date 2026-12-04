"""Bounded lexical safeguards for entity number, not a full grammar parser."""

import re
from difflib import SequenceMatcher

_TOKEN = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?|\d+|[^\w\s]", re.UNICODE)
_IRREGULAR = {
    "people": "person", "children": "child", "men": "man", "women": "woman",
    "teeth": "tooth", "feet": "foot", "mice": "mouse", "geese": "goose",
    "leaves": "leaf", "lives": "life", "knives": "knife", "wives": "wife",
    "wolves": "wolf", "shelves": "shelf", "halves": "half", "loaves": "loaf",
    "indices": "index", "matrices": "matrix", "criteria": "criterion",
    "analyses": "analysis", "buses": "bus", "axes": "axis",
}
_QUANTIFIERS = frozenset(
    "all both each every some several many few fewer most multiple numerous single only "
    "one two three four five six seven eight nine ten "
    "tous toutes chaque certains certaines plusieurs beaucoup peu nombreux nombreuses "
    "seul seule deux trois quatre cinq six sept huit neuf dix".split()
)
_QUANTIFIER_ALIASES = {"toutes": "tous", "certaines": "certains", "seule": "seul", "nombreuses": "nombreux"}
_SINGULAR = frozenset("a an one single each every this that un une le la ce cet cette chaque".split())
_PLURAL = frozenset(
    "both several many few multiple numerous these those two three four five six seven eight nine ten "
    "les des ces plusieurs deux trois quatre cinq six sept huit neuf dix".split()
)
_NOUN_PREFIX = _SINGULAR | _PLURAL | frozenset(
    "the its his her their our your my some all le la son sa ses leur leurs nos vos mes tes".split()
)
_AGREEMENT = frozenset("is are was were has have does do est sont était étaient a ont".split())
_NON_NOUN = _AGREEMENT | _NOUN_PREFIX | _QUANTIFIERS | frozenset(
    "as us yes no news series species means always sometimes perhaps this thus less more "
    "his hers ours yours theirs".split()
)


def _plural_of(plural, singular):
    if plural in _NON_NOUN or singular in _NON_NOUN or len(singular) < 2:
        return False
    if not plural.isalpha() or not singular.isalpha():
        return False
    if _IRREGULAR.get(plural) == singular:
        return True
    return (
        plural == singular + "s" and not singular.endswith(("s", "x"))
        or plural == singular + "es" and singular.endswith(("s", "x", "z", "ch", "sh"))
        or singular.endswith("y") and plural == singular[:-1] + "ies"
    )


def _explicit_number(tokens, index):
    if index == 0:
        return None
    word = tokens[index - 1]
    if word in _SINGULAR:
        return 1
    if word in _PLURAL:
        return 2
    if word.isdecimal() and len(word) <= 9:
        # A decimal/grouped-number fragment is not an unambiguous determiner.
        if index >= 2 and tokens[index - 2] in {".", ","}:
            return None
        return 1 if int(word) == 1 else 2
    return None


def _noun_context(tokens, index):
    previous = tokens[index - 1] if index else ""
    following = tokens[index + 1] if index + 1 < len(tokens) else ""
    return (
        previous in _NOUN_PREFIX
        or previous.endswith(("'s", "’s"))
        or _explicit_number(tokens, index) is not None
        or following in _AGREEMENT
    )


def _quantifier_signature(tokens):
    return tuple(_QUANTIFIER_ALIASES.get(w, w) for w in tokens if w in _QUANTIFIERS)


def cardinality_changed(before, after):
    """Block recognized noun-number/quantifier changes even after AI approval.

    An unchanged explicit number immediately before a noun may justify a genuine
    agreement repair ('two box' -> 'two boxes'). Otherwise prefer fixing verbs.
    Complex reformulations outside these patterns still require semantic review.
    """
    old = _TOKEN.findall(before.casefold())
    new = _TOKEN.findall(after.casefold())
    if _quantifier_signature(old) != _quantifier_signature(new):
        return True
    # Trim unchanged context so small edits in long paragraphs remain inexpensive.
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    old_end, new_end = len(old), len(new)
    while old_end > start and new_end > start and old[old_end - 1] == new[new_end - 1]:
        old_end -= 1
        new_end -= 1
    if max(old_end - start, new_end - start) > 512:
        return True  # Bound quadratic alignment; withhold oversized changed spans.
    for tag, i1, i2, j1, j2 in SequenceMatcher(
        None, old[start:old_end], new[start:new_end], autojunk=False
    ).get_opcodes():
        if tag != "replace":
            continue
        for i in range(start + i1, start + i2):
            matches = []
            for j in range(start + j1, start + j2):
                if _plural_of(old[i], new[j]):
                    matches.append((j, 1))
                elif _plural_of(new[j], old[i]):
                    matches.append((j, 2))
            if len(matches) != 1:
                continue
            j, intended = matches[0]
            if not (_noun_context(old, i) or _noun_context(new, j)):
                continue
            if _explicit_number(old, i) == _explicit_number(new, j) == intended:
                continue
            return True
    return False
