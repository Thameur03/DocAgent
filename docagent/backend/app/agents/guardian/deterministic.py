import operator
import re
from decimal import Decimal
from fractions import Fraction

from app.agents.guardian.business_arithmetic import check_business_arithmetic
from app.models.schemas import Evidence, FindingDraft

# Keep these public constants and the decimal helper compatible with older imports.
NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?"
MONEY = re.compile(rf"({NUMBER})\s*(euros?\b|€|USD\b|dollars?\b)", re.I)
VISITORS = re.compile(rf"({NUMBER})\s*(?:visiteurs?|visitors?)\b", re.I)

SIGNED = rf"[+\-−]?\s*{NUMBER}"
EQUATION = re.compile(
    rf"\s*(?:(?:calcul|calculation)\s*:\s*)?({SIGNED})\s*([+*×/÷−-])\s*"
    rf"({SIGNED})\s*=\s*({SIGNED})\s*[.!]?\s*",
    re.I,
)
# Only recognize explicit total statements with a complete binary equation.
# Avoid arbitrary embedded matches (e.g. quoted expressions or chained arithmetic).
TOTAL_EQUATION = re.compile(
    rf"\s*(?:our total (?:was|is)|le total (?:était|est)(?: de)?)\s+"
    rf"({SIGNED})\s*([+*×/÷−-])\s*({SIGNED})\s*=\s*({SIGNED})"
    rf"(?:\s+(?:euros?|dollars?|dinars?))?\s*[.!]?\s*",
    re.I,
)
SUBSET = re.compile(
    r"\b(?:of that amount|of which|included in|including|part of|subset|dont|y compris|"
    r"inclus(?:e|es|s)? dans|compris(?:e|es|s)? dans)\b",
    re.I,
)
CURRENCY = r"(?:euros?\b|EUR\b|€|USD\b|dollars?\b|\$)"
AMOUNT = re.compile(
    rf"(?<![\w.,+\-−])(?:([+\-−]?)\s*({CURRENCY})\s*({SIGNED})|"
    rf"({SIGNED})\s*({CURRENCY}))(?![\w.,]\d|\w)",
    re.I,
)
EXPENSE_START = re.compile(
    r"^\s*(?:(?:les|the)\s+)?(?:dépenses|depenses|coûts|couts|costs|expenses)"
    r"\s*(?:comprennent\b|include\b|sont\b|are\b|:)",
    re.I,
)
CONTINUATION = re.compile(r"^\s*(?:et\b|and\b)", re.I)
TOTAL = re.compile(
    r"^\s*(?:(?:le|the)\s+)?total(?:\s+(?:cost|expenses|des dépenses|des depenses))?"
    r"\s*(?:est de\b|is\b|:|=)\s*",
    re.I,
)
QUALIFIER = re.compile(
    r"\b(?:excluding|includes? tax|except|before|after|estimated|forecast|budget|tax|"
    r"discount|hors|sauf|avant|après|apres|prévision|prevision|estim\w*|remise|"
    r"TVA|TTC|HT|net|gross|brut|subtotal|sous-total|per|each|par|chacun|"
    r"or|ou|not|non|other|autres|etc|approximately|about|environ|at least|au moins|"
    r"up to|jusqu’à|jusqu'à|optional|facultatif)\b|[()%×*/]",
    re.I,
)
OLD_VISITORS = re.compile(
    rf"\s*(?:(?:en|in)\s+\d{{4}}\s*,\s*|(?:last year|l'année dernière)\s*,?\s*)?"
    rf"({NUMBER})\s*(?:visiteurs?|visitors?)\s*[.!]?\s*",
    re.I,
)
CHANGE = r"(?P<direction>augmenté|augmente|increased|increases|baissé|baisse|decreased|decreases)"
NEW_VISITORS = re.compile(
    rf"\s*(?:la fréquentation a|la frequentation a|attendance has|attendance|visitor count has|"
    rf"visitor count)\s+{CHANGE}\s+(?:de|by)\s+(?P<rate>{NUMBER})\s*%\s*,\s*"
    rf"(?:soit|to|reaching)\s+(?P<new>{NUMBER})\s*(?:visiteurs?|visitors?)\s*[.!]?\s*",
    re.I,
)
EXPLICIT_CHANGE = re.compile(
    rf"\s*(?:attendance|visitor count|la fréquentation|la frequentation)\s+(?:has\s+|a\s+)?"
    rf"{CHANGE}\s+(?:de|by)\s+(?P<rate>{NUMBER})\s*%\s*,?\s*(?:from|de)\s+"
    rf"(?P<old>{NUMBER})\s*(?:visiteurs?|visitors?)\s+(?:to|à)\s+"
    rf"(?P<new>{NUMBER})\s*(?:visiteurs?|visitors?)\s*[.!]?\s*",
    re.I,
)
PLACEHOLDER = r"(?:TODO|TBD|à compléter|à préciser|à confirmer|to be determined|to be confirmed)"
FIELD = re.compile(
    r"\s*(?:(?:le|la|the)\s+)?(?:responsable|owner|manager|date|deadline|échéance|"
    r"contact)\s*(?:est|is)?\s*:\s*(?:[-—…?]+\s*)?",
    re.I,
)
MARKER = re.compile(rf"\s*(?:[^:\n]{{1,100}}:\s*)?\[?{PLACEHOLDER}\]?\s*[.]?\s*", re.I)


def decimal(text):
    return Decimal(re.sub(r"[ \u00a0\u202f]", "", text).replace("−", "-").replace(",", "."))


def _value(text):
    """Return an exact rational for an unambiguous, bounded decimal token."""
    token = re.sub(r"\s", "", text).replace("−", "-")
    # 1,234 and 1.234 can mean a decimal or a grouped integer. Do not guess.
    if re.fullmatch(r"[+-]?[1-9]\d{0,2}[.,]\d{3}", token):
        return None
    if sum(c.isdigit() for c in token) > 40:
        return None
    return Fraction(decimal(token))


def _show(value):
    # Fixed decimal output where possible; otherwise an exact fraction.
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        twos += 1
        denominator //= 2
    while denominator % 5 == 0:
        fives += 1
        denominator //= 5
    if denominator != 1:
        return str(value)
    digits = max(twos, fives)
    scaled = abs(value.numerator) * (2 ** (digits - twos)) * (5 ** (digits - fives))
    result = str(scaled).zfill(digits + 1)
    if digits:
        result = result[:-digits] + "." + result[-digits:]
    return ("-" if value < 0 else "") + result


def _amounts(text):
    """Only accept monetary tokens when no unexplained digits remain."""
    matches = list(AMOUNT.finditer(text))
    remainder = AMOUNT.sub("", text)
    if not matches or re.search(rf"\d|{CURRENCY}|[+−]", remainder, re.I):
        return None
    amounts = []
    for match in matches:
        sign, prefix, prefixed, suffixed, suffix = match.groups()
        if prefix:
            if sign and prefixed.strip().startswith(("+", "-", "−")):
                return None
            token, unit = sign + prefixed, prefix
        else:
            token, unit = suffixed, suffix
        value = _value(token)
        if value is None:
            return None
        unit = unit.lower()
        currency = (
            "EUR"
            if unit.startswith("eur") or unit == "€"
            else ("USD" if unit == "usd" else "DOLLAR")
        )
        amounts.append((value, currency))
    return amounts


def check_document(document):
    """Conservative, evidence-backed checks; abstain on unsupported or ambiguous syntax."""
    findings = []

    def add(category, title, explanation, parts):
        if len(findings) >= 100 or any(not p.text.strip() or len(p.text) > 10_000 for p in parts):
            return
        findings.append(
            FindingDraft(
                category=category,
                severity="medium",
                title=title,
                explanation=explanation,
                evidence=[Evidence(paragraph_id=p.id, quote=p.text) for p in parts],
                suggested_question="Please confirm the intended values or missing information.",
            )
        )

    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text
        if len(text) > 10_000:
            continue
        if FIELD.fullmatch(text) or MARKER.fullmatch(text):
            add(
                "missing_information",
                "Missing information",
                "A named field or explicit placeholder is incomplete.",
                [paragraph],
            )
        business_issue = check_business_arithmetic(text)
        if business_issue:
            title, explanation = business_issue
            add("numerical", title, explanation, [paragraph])
        match = EQUATION.fullmatch(text) or TOTAL_EQUATION.fullmatch(text)
        if match:
            a, symbol, b, expected = match.groups()
            left, right, claimed = map(_value, (a, b, expected))
            if left is not None and right is not None and claimed is not None:
                if symbol in ("/", "÷") and right == 0:
                    add(
                        "numerical",
                        "Undefined arithmetic",
                        "Division by zero is undefined.",
                        [paragraph],
                    )
                else:
                    actual = {
                        "+": operator.add,
                        "-": operator.sub,
                        "−": operator.sub,
                        "*": operator.mul,
                        "×": operator.mul,
                        "/": operator.truediv,
                        "÷": operator.truediv,
                    }[symbol](left, right)
                    # Allow explicitly rounded decimal division; exact for +, - and multiplication.
                    precision = (
                        len(re.split(r"[.,]", expected.strip())[-1])
                        if re.search(r"[.,]", expected)
                        else 0
                    )
                    tolerance = (
                        Fraction(1, 2 * 10**precision) if symbol in ("/", "÷") and precision else 0
                    )
                    if abs(actual - claimed) > tolerance:
                        add(
                            "numerical",
                            "Incorrect arithmetic",
                            f"The left side evaluates to {_show(actual)}.",
                            [paragraph],
                        )

        total_match = TOTAL.match(text)
        if total_match and not QUALIFIER.search(text):
            total_text = text[total_match.end() :].strip()
            total_text = total_text.removesuffix(".").strip()
            totals = _amounts(total_text) if AMOUNT.fullmatch(total_text) else None
            # Only adjacent explicit lists, with up to two 'and/et' continuations.
            previous = document.paragraphs[max(0, index - 3) : index]
            for start, part in enumerate(previous):
                if not EXPENSE_START.match(part.text):
                    continue
                items = previous[start:]
                if any(not CONTINUATION.match(p.text) for p in items[1:]):
                    continue
                if any(
                    len(p.text) > 10_000 or QUALIFIER.search(p.text) or SUBSET.search(p.text)
                    for p in items
                ):
                    continue
                amounts_by_line = [_amounts(p.text) for p in items]
                if not totals or len(totals) != 1 or any(a is None for a in amounts_by_line):
                    continue
                amounts = [a for group in amounts_by_line for a in group]
                if len(amounts) >= 2 and len({u for _, u in amounts + totals}) == 1:
                    total = sum(v for v, _ in amounts)
                    claimed = totals[0][0]
                    if abs(total - claimed) > Fraction(1, 200):
                        add(
                            "numerical",
                            "Inconsistent expense total",
                            f"The listed amounts sum to {_show(total)}, but the stated total is {_show(claimed)}. "
                            "Confirm whether the list includes every expense.",
                            [*items, paragraph],
                        )
                break

        # Recognize only explicit visitor-count changes with a clear baseline and direction.
        change = EXPLICIT_CHANGE.fullmatch(text)
        old = None
        parts = [paragraph]
        if change:
            old = _value(change["old"])
        elif index:
            change = NEW_VISITORS.fullmatch(text)
            previous = document.paragraphs[index - 1]
            prior = OLD_VISITORS.fullmatch(previous.text) if len(previous.text) <= 10_000 else None
            if prior:
                old = _value(prior[1])
                parts = [previous, paragraph]
        if change and old is not None:
            rate, new = _value(change["rate"]), _value(change["new"])
            if (
                rate is None
                or new is None
                or old <= 0
                or old.denominator != 1
                or new.denominator != 1
            ):
                continue
            decreasing = change["direction"].lower().startswith(("baiss", "decreas"))
            if decreasing and rate > 100:
                continue
            expected = old * (1 + (-rate if decreasing else rate) / 100)
            if abs(expected - new) > Fraction(1, 2):
                add(
                    "numerical",
                    "Inconsistent percentage change",
                    f"The stated change gives {_show(expected)} visitors, not {_show(new)}.",
                    parts,
                )
    return findings
