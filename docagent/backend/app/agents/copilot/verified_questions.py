"""Narrow read-only local question routing. Never guess an operation or source scope."""
import re
from decimal import Decimal
from fractions import Fraction

from app.agents.guardian.business_arithmetic import calculate_business_arithmetic
from app.models.schemas import AIOutput, Evidence

# Closed single-purpose request patterns; compound questions, arbitrary operands,
# dates and custom filters remain with the ordinary interaction agent.
_QUARTER = r"(?:first|second|third|fourth)"
_PANELS = re.compile(
    rf"(?:calculate|compute|what is|what was|what's) (?:the )?(?:actual |correct )?total (?:number of )?(?:solar )?panels(?: installed)?(?: during the (?P<quarter>{_QUARTER}) quarter)?", re.I
)
_PROFIT = re.compile(r"(?:calculate|compute|what is|what was|what's) (?:the )?(?:company's )?(?:correct |actual )?net profit(?: based on (?:its|the) revenue and expenses)?", re.I)
_EXPENSES = re.compile(r"(?:calculate|compute|what is|what was|what's) (?:the )?(?:correct |actual )?total expenses", re.I)
_FALSE_PREMISE = re.compile(r"(?:explain why|why are|why is) (?:the )?total expenses(?: of (?P<amount>[0-9,]{1,24}(?:\.[0-9]{1,4})?) (?P<currency>TND|EUR|USD|GBP))? (?:are |is )?(?:mathematically )?incorrect", re.I)
_RATE = re.compile(r"(?:calculate|compute|what is|what was|what's) (?:the )?(?:correct |actual )?maintenance rate(?: percentage)?", re.I)


def verified_question(document, request, target):
    text = " ".join(request.replace("’", "'").strip().rstrip("? .!").split())
    for pattern, kind in ((_PANELS, "panels"), (_PROFIT, "profit"), (_EXPENSES, "expenses"), (_FALSE_PREMISE, "expenses"), (_RATE, "maintenance_rate")):
        match = pattern.fullmatch(text)
        if match:
            break
    else:
        return None
    scope = [p for p in document.paragraphs if not target or p.id == target]
    matches = []
    for paragraph in scope:
        calculation = calculate_business_arithmetic(paragraph.text)
        if not calculation or calculation.kind != kind:
            continue
        if kind == "panels" and match.groupdict().get("quarter"):
            if not re.search(r"\bduring the " + match["quarter"] + r" quarter\b", paragraph.text, re.I):
                continue
        if match.groupdict().get("currency"):
            if calculation.unit != match["currency"].upper():
                continue
            amount = match["amount"]
            if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,4})?", amount):
                continue
            if Fraction(Decimal(amount.replace(",", ""))) != calculation.reported:
                continue
        matches.append((paragraph, calculation))
    if len(matches) != 1:
        # Do not turn an ambiguous calculation into a confident LLM answer.
        return AIOutput(answer="I cannot establish a unique calculation from the supported source patterns. Please select the relevant paragraph or clarify the calculation.")
    paragraph, calculation = matches[0]
    return AIOutput(answer=calculation.answer(), citations=[Evidence(paragraph_id=paragraph.id, quote=paragraph.text)])


# Ordinary fact-only questions must not manufacture unsolicited edit proposals.
# Keep compound edit requests on the normal interaction path.
_READ_ONLY = re.compile(r"^(?:what|who|whom|whose|where|when|why|which|how|can|does|did|is|are|calculate|compute|explain)\b", re.I)
_EDIT = re.compile(r"\b(?:rewrite|rephrase|reformulate|edit|fix|correct(?:ing)?|simplify|improve|change|replace|revise|translate|summari[sz]e|proofread|polish|shorten|expand|add|remove|write|make)\b", re.I)


def is_read_only_question(request):
    return bool(_READ_ONLY.match(request.strip()) and not _EDIT.search(request))
