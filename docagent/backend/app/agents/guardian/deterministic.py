import operator
import re
from decimal import Decimal, InvalidOperation

from app.models.schemas import Evidence, FindingDraft

NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?"
MONEY = re.compile(rf"({NUMBER})\s*(euros?\b|€|USD\b|dollars?\b)", re.I)
VISITORS = re.compile(rf"({NUMBER})\s*(?:visiteurs?|visitors?)\b", re.I)


def decimal(text):
    return Decimal(re.sub(r"[ \u00a0\u202f]", "", text).replace(",", "."))


def check_document(document):
    """Conservative, evidence-backed checks; no arbitrary prose arithmetic guessing."""
    findings = []

    def add(category, title, explanation, parts):
        findings.append(
            FindingDraft(
                category=category,
                severity="medium",
                title=title,
                explanation=explanation,
                evidence=[Evidence(paragraph_id=p.id, quote=p.text[:10_000]) for p in parts],
                suggested_question="Please confirm the intended values or missing information.",
            )
        )

    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text
        if re.search(
            r"(?:responsable|owner|manager|date|deadline|échéance|contact)\b.*:\s*$", text, re.I
        ) or re.search(r"\b(?:TODO|TBD|à compléter|à préciser)\b", text, re.I):
            add(
                "missing_information",
                "Missing information",
                "A required field or explicit placeholder is incomplete.",
                [paragraph],
            )
        for match in re.finditer(
            r"(?<![\d.,])(-?\d+(?:[.,]\d+)?)\s*([+*×/−-])\s*(-?\d+(?:[.,]\d+)?)\s*=\s*(-?\d+(?:[.,]\d+)?)(?![\d.,])",
            text,
        ):
            a, symbol, b, expected = match.groups()
            try:
                actual = {
                    "+": operator.add,
                    "-": operator.sub,
                    "−": operator.sub,
                    "*": operator.mul,
                    "×": operator.mul,
                    "/": operator.truediv,
                }[symbol](decimal(a), decimal(b))
                if abs(actual - decimal(expected)) > Decimal("0.005"):
                    add(
                        "numerical",
                        "Incorrect arithmetic",
                        f"The expression {match.group()} evaluates to {actual} on the left.",
                        [paragraph],
                    )
            except (InvalidOperation, ZeroDivisionError):
                add(
                    "numerical",
                    "Undefined arithmetic",
                    "The expression contains an undefined operation.",
                    [paragraph],
                )

        # Explicit itemized costs followed directly by a total, with the same currency.
        if re.search(r"\btotal\b", text, re.I):
            totals = MONEY.findall(text)
            previous = document.paragraphs[max(0, index - 3) : index]
            for start, part in enumerate(previous):
                if not re.search(
                    r"(?:dépenses|depenses|coûts|couts|costs|expenses).*(?:comprennent|include|sont|are|:)",
                    part.text,
                    re.I,
                ):
                    continue
                items = previous[start:]
                amounts = [amount for item in items for amount in MONEY.findall(item.text)]
                if len(totals) == 1 and len(amounts) >= 2:
                    currencies = {
                        "EUR" if unit.lower().startswith("euro") or unit == "€" else "USD"
                        for _, unit in amounts + totals
                    }
                    if len(currencies) == 1:
                        total = sum(decimal(amount) for amount, _ in amounts)
                        if abs(total - decimal(totals[0][0])) > Decimal("0.005"):
                            add(
                                "numerical",
                                "Inconsistent expense total",
                                f"The listed amounts sum to {total}, but the stated total is {totals[0][0]}.",
                                [*items, paragraph],
                            )
                break
        # Visitor percentage changes: explicit prior count and increase/decrease plus new count.
        if index:
            rate = re.search(
                rf"(?:augment\w*|increas\w*|hausse|baiss\w*|decreas\w*)[^%\d]{{0,35}}({NUMBER})\s*%",
                text,
                re.I,
            )
            old = VISITORS.findall(document.paragraphs[index - 1].text)
            new = VISITORS.findall(text)
            if rate and len(old) == len(new) == 1:
                sign = -1 if re.search(r"baiss|decreas", rate.group(), re.I) else 1
                expected = decimal(old[0]) * (1 + sign * decimal(rate[1]) / 100)
                if abs(expected - decimal(new[0])) > Decimal("0.5"):
                    add(
                        "numerical",
                        "Inconsistent percentage change",
                        f"Applying {rate[1]}% to {old[0]} gives {expected}, not {new[0]}.",
                        [document.paragraphs[index - 1], paragraph],
                    )
    return findings
