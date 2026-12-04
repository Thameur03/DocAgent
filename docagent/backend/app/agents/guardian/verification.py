import re
from collections import Counter

from pydantic import ValidationError

from app.agents.guardian.cardinality import cardinality_changed
from app.agents.guardian.deterministic import check_document
from app.agents.guardian.grounding import (
    currency_signature,
    entity_order_changed,
    state_signature,
    unit_signature,
    unsupported_markers,
)
from app.models.schemas import AIOutput, Evidence, SuggestionDraft, Summary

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


def _supported_claim(text, quotes, citations):
    # Source paragraph identifiers are metadata, not quantitative assertions.
    for citation in citations:
        if re.fullmatch(r"p\d+", citation.paragraph_id):
            text = re.sub(r"(?<!\w)" + re.escape(citation.paragraph_id) + r"(?!\w)", "", text)
    # Ordered-list prefixes are presentation metadata, not claim quantities.
    text = re.sub(r"(?m)^\s{0,3}(?:\*\*|__)?\d{1,3}[.)](?:\*\*|__)?\s+", "", text)
    cited_tokens = {token for quote in quotes for token in numeric_signature(quote)}
    return set(numeric_signature(text)).issubset(cited_tokens) and not unsupported_markers(
        text, quotes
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
        self.calculations = check_document(document)
        self.proven_numerical = {
            f.model_dump_json() for f in self.calculations if f.category == "numerical"
        }
        self.paragraphs = {p.id: p.text for p in document.paragraphs}
        self.sources = {(None, p.id): p.text for p in document.paragraphs}
        self.sources.update(
            {(r["reference_document_id"], r["paragraph_id"]): r["text"] for r in references}
        )

    def valid(self, evidence: Evidence):
        source = self.sources.get((evidence.reference_document_id, evidence.paragraph_id))
        return source is not None and bool(evidence.quote.strip()) and evidence.quote in source

    def filter(
        self,
        output: AIOutput,
        target=None,
        *,
        semantic_candidates=False,
        approved_suggestions=frozenset(),
        reviewed_claims=frozenset(),
        rebuild_summary=True,
    ):
        """Default remains conservative. Deferral is internal, never an approval.

        Only exact reviewed edits may bypass lexical heuristics on the final pass.
        Every invocation rechecks structure, scope, anchors, numbers, units and overlap.
        """
        result = output.model_copy(deep=True)
        rejected = []
        spans = {}
        result.suggestions = []
        paragraph_counts = Counter(s.paragraph_id for s in output.suggestions)
        for item in output.suggestions:
            try:
                item = SuggestionDraft.model_validate(item.model_dump())
            except ValidationError:
                rejected.append("invalid_replacement_structure")
                continue
            if semantic_candidates and paragraph_counts[item.paragraph_id] > 1:
                # Individual approval and arbitrary subsets cannot establish joint safety.
                # Ask generators for one self-contained edit per paragraph in strict mode.
                rejected.append("multiple_edits_require_single_candidate")
                continue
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
            if numeric_signature(source) != numeric_signature(proposed) or currency_signature(
                source
            ) != currency_signature(proposed):
                rejected.append("changed_numeric_facts")
                continue
            if unit_signature(source) != unit_signature(proposed):
                rejected.append("changed_unit_markers")
                continue
            if cardinality_changed(source, proposed):
                rejected.append(
                    "changed_meaning_markers"
                    if meaning_signature(source) != meaning_signature(proposed)
                    else "changed_entity_cardinality"
                )
                continue
            heuristics = []
            if meaning_signature(source) != meaning_signature(proposed):
                heuristics.append("changed_meaning_markers")
            if entity_order_changed(source, proposed):
                heuristics.append("changed_entity_markers")
            if state_signature(source) != state_signature(proposed):
                heuristics.append("changed_state_markers")
            if heuristics and item.model_dump_json() not in approved_suggestions:
                if not semantic_candidates:
                    rejected.append(heuristics[0])
                    continue
                rejected.extend("deferred_" + reason for reason in heuristics)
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
            # A model verdict cannot certify arithmetic. Only the exact, locally
            # produced finding is authoritative, including its explanation and question.
            # This also prevents a true discrepancy from laundering an invented value.
            if (
                finding.category == "numerical"
                and finding.model_dump_json() not in self.proven_numerical
            ):
                rejected.append("numerical_claim_not_independently_verified")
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
            if unsupported_markers(fact.statement, [e.quote for e in fact.evidence]):
                rejected.append("unsupported_fact_markers")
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
            else:
                # Keep independently supported fields instead of discarding an entire summary.
                quotes = [e.quote for e in summary.citations]

                def supported(text):
                    if _supported_claim(text, quotes, summary.citations):
                        return True
                    # A computed value is not necessarily a literal source token.
                    # Trust only Python findings whose complete evidence is cited.
                    derived = [
                        f.explanation
                        for f in self.calculations
                        if all(e in summary.citations for e in f.evidence)
                    ]
                    if text.strip() in derived:
                        return True
                    if semantic_candidates or text in reviewed_claims:
                        return _supported_claim(text, quotes + derived, summary.citations)
                    return False

                if not supported(summary.overview):
                    result.summary.overview = ""
                    rejected.append("unsupported_summary_claim")
                for field in ("key_points", "unresolved_issues"):
                    items = getattr(summary, field)
                    kept = [item for item in items if supported(item)]
                    if len(kept) != len(items):
                        rejected.append("unsupported_summary_claim")
                    setattr(result.summary, field, kept)
                # A summary can omit evidence for issues that the findings panel
                # already reports. Rebuild its issue list from validated findings,
                # rather than guessing which citations support a free-form claim.
                if (
                    rebuild_summary
                    and summary.unresolved_issues
                    and result.findings
                    and (len(result.summary.unresolved_issues) != len(summary.unresolved_issues))
                ):
                    issues = list(result.summary.unresolved_issues)
                    citations = list(summary.citations)
                    for finding in result.findings:
                        extra = [e for e in finding.evidence if e not in citations]
                        if not extra:
                            continue
                        if len(citations) + len(extra) > 50 or len(issues) >= 30:
                            continue
                        if not _supported_claim(
                            finding.title, [e.quote for e in finding.evidence], finding.evidence
                        ):
                            continue
                        if finding.title not in issues:
                            issues.append(finding.title)
                        citations.extend(e for e in extra if e not in citations)
                    result.summary.unresolved_issues = issues
                    result.summary.citations = citations
                    rejected.append("summary_issues_rebuilt_from_findings")
                if not (
                    result.summary.overview
                    or result.summary.key_points
                    or result.summary.unresolved_issues
                ):
                    result.summary = Summary()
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
            elif not _supported_claim(
                output.answer, [e.quote for e in output.citations], output.citations
            ):
                result.answer = ""
                result.citations = []
                rejected.append("unsupported_answer_claim")
        elif output.citations and not all(self.valid(e) for e in output.citations):
            result.citations = []
            rejected.append("unsupported_answer_evidence")
        return result, rejected
