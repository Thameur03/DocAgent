import re
from collections import Counter

from app.models.schemas import AIOutput, Evidence, Summary

# Keep signs, order, separators and explicit percentage/currency symbols.
# Do not guess whether a comma or dot is decimal or thousands punctuation.
_NUMERIC = re.compile(r"(?:[+\-−][ \t\u00a0\u202f]*)?\d+(?:[.,]\d+|[ \u00a0\u202f]\d{3}(?!\d))*")
_NUMERIC_OR_SYMBOL = re.compile(_NUMERIC.pattern + r"|[%‰€$£¥]")


def _normalize_token(token):
    token = token.replace("−", "-").replace("\u00a0", " ").replace("\u202f", " ")
    if token.startswith(("+", "-")):
        return token[0] + token[1:].lstrip(" \t")
    return token


def numbers(text):
    """Legacy numeric multiset helper; validation also checks order and context."""
    return Counter(_normalize_token(m.group()) for m in _NUMERIC.finditer(text))


def numeric_signature(text):
    """Conservative ordered signature, not a proof of semantic equivalence."""
    return tuple(_normalize_token(m.group()) for m in _NUMERIC_OR_SYMBOL.finditer(text))


# Explicit English/French polarity and qualification markers. This is a
# conservative lexical guard, not a parser or a semantic-equivalence proof.
# Optional French ne/n’ is deliberately excluded: adding it may fix grammar.
_MEANING_MARKERS = re.compile(
    r"n't\b|\b(?:not|never|no|without|cannot|might|may|perhaps|possibly|probably|"
    r"approximately|estimated|expected|allegedly|must|should|could|"
    r"pas|jamais|sans|aucun(?:e|es|s)?|peut[- ]être|probablement|possiblement|"
    r"environ|approximativement|estimé(?:e|es|s)?|prévu(?:e|es|s)?|"
    r"pourrait|pourraient|devrait|devraient|doit|doivent)\b",
    re.IGNORECASE,
)


def meaning_signature(text):
    """Preserve explicit polarity/modality markers in their original order."""
    normalized = text.replace("’", "'").casefold()
    aliases = {"n't": "not", "cannot": "not", "peut être": "peut-être"}
    return tuple(
        aliases.get(match.group(), match.group()) for match in _MEANING_MARKERS.finditer(normalized)
    )


def _has_distinct_claim_evidence(evidence, sources):
    """Require two different quotations with independent source spans.

    This checks provenance, not whether the quoted claims actually conflict.
    For a shared paragraph, first/last occurrences suffice to test whether any
    pair of non-overlapping spans exists, without enumerating all matches.
    """
    for i, first in enumerate(evidence):
        first_key = (first.reference_document_id, first.paragraph_id)
        first_text = " ".join(first.quote.split())
        for second in evidence[i + 1 :]:
            if first_text == " ".join(second.quote.split()):
                continue
            second_key = (second.reference_document_id, second.paragraph_id)
            if first_key != second_key:
                return True
            source = sources[first_key]
            if source.find(first.quote) + len(first.quote) <= source.rfind(
                second.quote
            ) or source.find(second.quote) + len(second.quote) <= source.rfind(first.quote):
                return True
    return False


class EvidenceVerifier:
    def __init__(self, document, references):
        self.paragraphs = {p.id: p.text for p in document.paragraphs}
        self.sources = {(None, p.id): p.text for p in document.paragraphs}
        self.sources.update(
            {(r["reference_document_id"], r["paragraph_id"]): r["text"] for r in references}
        )

    def valid(self, evidence: Evidence):
        source = self.sources.get((evidence.reference_document_id, evidence.paragraph_id))
        return source is not None and bool(evidence.quote.strip()) and evidence.quote in source

    def filter(self, output: AIOutput, target=None):
        result = output.model_copy(deep=True)
        rejected = []
        spans = {}
        result.suggestions = []
        for item in output.suggestions:
            source = self.paragraphs.get(item.paragraph_id, "")
            if target and item.paragraph_id != target:
                rejected.append("out_of_scope_edit")
                continue
            start = source.find(item.original_text)
            if (
                start < 0
                or source.find(item.original_text, start + 1) >= 0
                or item.original_text == item.replacement_text
            ):
                rejected.append("invalid_or_ambiguous_anchor")
                continue
            end = start + len(item.original_text)
            # Inspect the entire resulting paragraph. An edit can add/remove a sign
            # or join numeric tokens at the boundary of the selected substring.
            proposed = source[:start] + item.replacement_text + source[end:]
            if numeric_signature(source) != numeric_signature(proposed):
                rejected.append("changed_numeric_facts")
                continue
            if meaning_signature(source) != meaning_signature(proposed):
                rejected.append("changed_meaning_markers")
                continue
            if any(
                start < old_end and old_start < end
                for old_start, old_end in spans.get(item.paragraph_id, [])
            ):
                rejected.append("overlapping_edit")
                continue
            spans.setdefault(item.paragraph_id, []).append((start, end))
            result.suggestions.append(item)
        result.findings = []
        seen = set()
        for finding in output.findings:
            if not all(self.valid(e) for e in finding.evidence):
                rejected.append("unsupported_finding_evidence")
                continue
            if finding.category == "contradiction" and not _has_distinct_claim_evidence(
                finding.evidence, self.sources
            ):
                rejected.append("insufficient_contradiction_evidence")
                continue
            key = (
                finding.category,
                tuple(
                    sorted(
                        (e.reference_document_id or "", e.paragraph_id, e.quote)
                        for e in finding.evidence
                    )
                ),
            )
            if key not in seen:
                result.findings.append(finding)
                seen.add(key)
        # Facts are internal inputs to downstream agents. Exact quotation checks
        # establish provenance, not entailment. Also reject explicit numeric tokens
        # that are absent from the cited text, rather than pass invented values on.
        result.facts = []
        seen_facts = set()
        for fact in output.facts:
            if not fact.statement.strip() or not all(self.valid(e) for e in fact.evidence):
                rejected.append("unsupported_fact_evidence")
                continue
            cited_tokens = {token for e in fact.evidence for token in numeric_signature(e.quote)}
            if not set(numeric_signature(fact.statement)).issubset(cited_tokens):
                rejected.append("unsupported_fact_numeric_claim")
                continue
            key = (
                fact.statement.strip(),
                frozenset(
                    (e.reference_document_id, e.paragraph_id, e.quote) for e in fact.evidence
                ),
            )
            if key not in seen_facts:
                result.facts.append(fact)
                seen_facts.add(key)
        summary = output.summary
        if summary.overview or summary.key_points or summary.unresolved_issues or summary.citations:
            if not summary.citations or not all(self.valid(e) for e in summary.citations):
                result.summary = Summary()
                rejected.append("unsupported_summary_evidence")
        if output.insufficient_evidence:
            # Do not pass an unsupported factual claim through an abstention flag.
            result.answer = "The supplied document and references do not contain enough evidence to answer this question."
            result.citations = []
            return result, rejected
        if output.answer:
            if (not output.citations and not output.insufficient_evidence) or not all(
                self.valid(e) for e in output.citations
            ):
                result.answer = ""
                result.citations = []
                rejected.append("unsupported_answer_evidence")
        elif output.citations and not all(self.valid(e) for e in output.citations):
            result.citations = []
            rejected.append("unsupported_answer_evidence")
        return result, rejected
