"""Bounded, source-only arithmetic for explicit English report templates.

No inferred operands, external facts, eval, or LLM calls. Unsupported grammar
abstains. Currency codes and English comma grouping are deliberately explicit.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

_COUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})"
_MONEY = rf"{_COUNT}(?:\.[0-9]{{1,4}})?"
_UNIT = r"(?:TND|EUR|USD|GBP)"
_LABEL = r"[A-Za-z]+(?:[ -][A-Za-z]+){0,3}"
# Restrict non-numeric text to explicit templates, and exclude qualifiers even
# when they appear in a label. Unknown scope must not become a calculation.
_AMBIGUOUS = re.compile(
    r"\b(?:approximately|about|estimated|forecast|expected|projected|target|"
    r"excluding|including|included|except|subset|other|additional|remaining|"
    r"overlapping|shared|before|after|tax|taxes|discount|gross|net|not|or|"
    r"combined|subtotal|partial|some|at least|up to|per|each|of which|all|total|same)\b",
    re.I,
)
_BRANCH = re.compile(rf"the ({_LABEL}) branch installed ({_COUNT}) (solar panels|panels)", re.I)
_BRANCH_TOTAL = re.compile(
    rf"(?:During the (?:first|second|third|fourth) quarter, )?(.+)\. "
    rf"The company therefore installed a total of ({_COUNT}) solar panels\.",
    re.I,
)
_GALLERY = re.compile(
    rf"the (first|second|third|fourth|fifth|sixth)(?: gallery)? displays ({_COUNT}) objects",
    re.I,
)
_GALLERY_TOTAL = re.compile(rf"(.+)\. The exhibition therefore contains ({_COUNT}) objects\.", re.I)
_EXPENSE = re.compile(rf"({_LABEL}) expenses of ({_MONEY}) ({_UNIT})", re.I)
_EXPENSE_TOTAL = re.compile(
    rf"The financial department recorded (.+)\. "
    rf"Total expenses (?:amounted to|were|are) ({_MONEY}) ({_UNIT})\.",
    re.I,
)
_BUDGET = re.compile(rf"({_MONEY}) ({_UNIT}) for ({_LABEL})", re.I)
_BUDGET_TOTAL = re.compile(
    rf"The exhibition budget (?:consists of|includes only) (.+)\. "
    rf"The total is ({_MONEY}) ({_UNIT})\.",
    re.I,
)
_PROFIT = re.compile(
    rf"The company generated revenue of ({_MONEY}) ({_UNIT})(?: during this period)?, "
    rf"with total expenses of ({_MONEY}) ({_UNIT})\. "
    rf"Its net profit was therefore ({_MONEY}) ({_UNIT})\.",
    re.I,
)
_MAINTENANCE = re.compile(
    rf"The maintenance department reported that ({_COUNT}) out of ({_COUNT}) installed systems "
    rf"required additional maintenance, representing a maintenance rate of ({_MONEY})%\.",
    re.I,
)
_VISITOR_RATE = re.compile(
    rf"Of the ({_COUNT}) pilot visitors, ({_COUNT}) requested a large-print guide\. "
    rf"This represents ({_MONEY})% of pilot visitors\.",
    re.I,
)


def _value(token):
    """Parse only tokens captured by the bounded English number grammar."""
    if len(token) > 32:
        return None
    return Fraction(Decimal(token.replace(",", "")))


def _show(value):
    # All recognized monetary inputs use at most four decimal places.
    if value.denominator == 1:
        return f"{value.numerator:,}"
    if (value * 10_000).denominator == 1:
        scaled = abs((value * 10_000).numerator)
        whole, fraction = divmod(scaled, 10_000)
        return ("-" if value < 0 else "") + f"{whole:,}.{fraction:04d}".rstrip("0").rstrip(".")
    return str(value)


def _items(text, pattern):
    # A comma followed by whitespace is a list separator, never a digit separator.
    parts = re.split(r",\s+(?:and\s+)?|\s+and\s+", text, flags=re.I)
    if not 2 <= len(parts) <= 12 or any(_AMBIGUOUS.search(p) for p in parts):
        return None
    matches = [pattern.fullmatch(p.strip()) for p in parts]
    return [m.groups() for m in matches] if all(matches) else None


def _distinct(labels):
    normalized = [label.casefold() for label in labels]
    return len(set(normalized)) == len(normalized)


@dataclass(frozen=True)
class BusinessCalculation:
    kind: str
    title: str
    actual: Fraction
    reported: Fraction
    unit: str
    expression: str
    tolerance: Fraction = Fraction(0)

    @property
    def inconsistent(self):
        return abs(self.actual - self.reported) > self.tolerance

    def explanation(self):
        if self.kind == "profit":
            return f"Revenue minus total expenses is {_show(self.actual)} {self.unit}, not the stated {_show(self.reported)} {self.unit}."
        if self.kind in {"maintenance_rate", "visitor_rate"}:
            return f"{self.expression} represents {_show(self.actual)}%, not the stated {_show(self.reported)}%."
        return f"The listed amounts sum to {_show(self.actual)} {self.unit}, not the stated {_show(self.reported)} {self.unit}."

    def answer(self):
        separator = "" if self.unit == "%" else " "
        value = f"{_show(self.actual)}{separator}{self.unit}"
        stated = f"{_show(self.reported)}{separator}{self.unit}"
        expression = self.expression.replace(" out of ", " / ") + " × 100" if self.unit == "%" else self.expression
        if self.inconsistent:
            return f"Calculated from the document: {expression} = {value}. The document reports {stated}, which is inconsistent."
        return f"Calculated from the document: {expression} = {value}. The reported value of {stated} is consistent with this calculation (at its stated precision)."


def _sum_result(values, stated, unit, title, kind):
    numbers = [_value(n) for n in [*values, stated]]
    if any(n is None for n in numbers):
        return None
    return BusinessCalculation(kind, title, sum(numbers[:-1]), numbers[-1], unit, " + ".join(_show(n) for n in numbers[:-1]))


def check_business_arithmetic(text):
    """Return only proven mismatches for Guardian; share the same proof with chat."""
    result = calculate_business_arithmetic(text)
    return (result.title, result.explanation()) if result and result.inconsistent else None


def calculate_business_arithmetic(text):
    """Return a bounded calculation, including correct totals, or abstain."""
    if len(text) > 10_000:
        return None
    text = " ".join(text.split())
    if match := _BRANCH_TOTAL.fullmatch(text):
        rows = _items(match[1], _BRANCH)
        if rows and _distinct([r[0] for r in rows]) and rows[0][2].lower() == "solar panels":
            return _sum_result([r[1] for r in rows], match[2], "solar panels", "Inconsistent panel total", "panels")
    if match := _GALLERY_TOTAL.fullmatch(text):
        rows = _items(match[1], _GALLERY)
        if (
            rows
            and re.match(r"the \w+ gallery displays ", match[1], re.I)
            and _distinct([r[0] for r in rows])
        ):
            return _sum_result([r[1] for r in rows], match[2], "objects", "Inconsistent object total", "objects")
    if match := _EXPENSE_TOTAL.fullmatch(text):
        rows = _items(match[1], _EXPENSE)
        if (
            rows
            and _distinct([r[0] for r in rows])
            and all(r[2].upper() == match[3].upper() for r in rows)
        ):
            return _sum_result([r[1] for r in rows], match[2], match[3].upper(), "Inconsistent expense total", "expenses")
    if match := _BUDGET_TOTAL.fullmatch(text):
        rows = _items(match[1], _BUDGET)
        if (
            rows
            and _distinct([r[2] for r in rows])
            and all(r[1].upper() == match[3].upper() for r in rows)
        ):
            return _sum_result([r[0] for r in rows], match[2], match[3].upper(), "Inconsistent budget total", "budget")
    if match := _PROFIT.fullmatch(text):
        revenue, currency1, expenses, currency2, profit, currency3 = match.groups()
        if len({currency1.upper(), currency2.upper(), currency3.upper()}) == 1:
            r, e, p = map(_value, (revenue, expenses, profit))
            if None not in (r, e, p):
                return BusinessCalculation("profit", "Inconsistent net profit", r - e, p, currency1.upper(), f"{_show(r)} - {_show(e)}")
    match = _MAINTENANCE.fullmatch(text)
    if match:
        numerator, denominator, percent = match.groups()
        kind = "maintenance_rate"
    elif match := _VISITOR_RATE.fullmatch(text):
        denominator, numerator, percent = match.groups()
        kind = "visitor_rate"
    else:
        return None
    n, d, p = map(_value, (numerator, denominator, percent))
    if None in (n, d, p) or d <= 0 or n > d or p > 100:
        return None
    actual = n * 100 / d
    precision = len(percent.split(".")[1]) if "." in percent else 0
    return BusinessCalculation(kind, "Inconsistent percentage", actual, p, "%", f"{_show(n)} out of {_show(d)}", Fraction(1, 2 * 10**precision))
