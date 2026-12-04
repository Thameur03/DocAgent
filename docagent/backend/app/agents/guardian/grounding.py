"""Bounded lexical safeguards; these are not semantic entailment checks."""

import re

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
# Common sentence starters and articles are not reliable entity identifiers.
_NON_NAMES = frozenset(
    "a an the we i you he she it they this that these those our your their my "
    "le la les un une des du de il elle ils elles nous vous on ce cet cette ces "
    "l d en et and or ou not no ne pas has have is are was were".split()
)
_STATE = re.compile(
    r"\b(?:open(?:s|ed)?|clos(?:e|es|ed)|ouvert(?:e|es|s)?|"
    r"ferm(?:é|ée|és|ées|e|ent|er)|enabled|disabled|approved|denied|"
    r"autorisé(?:e|es|s)?|interdit(?:e|es|s)?)\b",
    re.I,
)
_UNIT = re.compile(
    r"(?<!\w)(\d+(?:[.,]\d+|[ \u00a0\u202f]\d{3})*)\s*"
    r"(km|kilom[eè]t(?:er|re)s?|mi|miles?|kg|kilogram(?:me)?s?|"
    r"g|grams?|grammes?|mg|lb|lbs|pounds?|litres?|liters?|ml|cm|mm|"
    r"m[eè]t(?:er|re)s?|m|seconds?|secondes?|minutes?|hours?|heures?|"
    r"euros?|dollars?|USD|EUR|TND|dinars?)\b",
    re.I,
)
_CURRENCY = re.compile(r"\b(?:USD|EUR|TND|euros?|dollars?|dinars?)\b", re.I)


def currency_signature(text):
    """Protect currency names/codes even when they precede the amount."""
    aliases = {"euro": "eur", "euros": "eur", "dollars": "dollar", "dinars": "dinar"}
    return tuple(aliases.get(m[0].casefold(), m[0].casefold()) for m in _CURRENCY.finditer(text))


def entity_order_changed(before, after):
    """Protect capitalized names/labels, ignoring pure capitalization changes.

    This heuristic may overblock new sentence starters and miss lowercase names.
    Single-letter A is protected only with another explicit letter label.
    """
    old, new = _WORD.findall(before), _WORD.findall(after)
    candidates = {w.casefold() for w in old + new if w[0].isupper()} - _NON_NAMES
    if any(w.isupper() and len(w) == 1 and w not in {"A", "I"} for w in old + new):
        candidates.add("a")
    return [w.casefold() for w in old if w.casefold() in candidates] != [
        w.casefold() for w in new if w.casefold() in candidates
    ]


def state_signature(text):
    states = []
    for match in _STATE.finditer(text):
        word = match.group().casefold()
        if word.startswith(("open", "ouvert")):
            word = "open"
        elif word.startswith(("clos", "ferm")):
            word = "closed"
        states.append(word)
    return tuple(states)


# Spelling and plural aliases are safe; conversions between units are not.
_UNIT_ALIASES = {
    alias: canonical
    for canonical, aliases in {
        "km": "km kilometer kilometers kilometre kilometres kilomètre kilomètres",
        "mile": "mi mile miles",
        "kg": "kg kilogram kilograms kilogramme kilogrammes",
        "g": "g gram grams gramme grammes",
        "lb": "lb lbs pound pounds",
        "litre": "litre litres liter liters",
        "m": "m meter meters metre metres mètre mètres",
        "second": "second seconds seconde secondes",
        "minute": "minute minutes",
        "hour": "hour hours heure heures",
        "eur": "eur euro euros",
        "dollar": "dollar dollars",
        "dinar": "dinar dinars",
    }.items()
    for alias in aliases.split()
}


def _unit(word):
    # Preserve case in scientific symbols: m and M need not be equivalent.
    if len(word) <= 2 and word != word.lower():
        return word
    return _UNIT_ALIASES.get(word.casefold(), word.casefold())


def unit_signature(text):
    return tuple(
        (m[1].replace("\u00a0", " ").replace("\u202f", " "), _unit(m[2]))
        for m in _UNIT.finditer(text)
    )


def unsupported_markers(claim, quotes):
    """Only check explicit states and number-unit pairs against cited text."""
    return not set(state_signature(claim)).issubset(
        {state for quote in quotes for state in state_signature(quote)}
    ) or not set(unit_signature(claim)).issubset(
        {unit for quote in quotes for unit in unit_signature(quote)}
    )
