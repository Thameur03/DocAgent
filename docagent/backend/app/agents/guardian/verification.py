import re
from collections import Counter

from app.models.schemas import AIOutput, Evidence, Summary


def numbers(text):
    return Counter(re.findall(r"\d+(?:[.,]\d+)?", text))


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
            if source.count(item.original_text) != 1 or item.original_text == item.replacement_text:
                rejected.append("invalid_or_ambiguous_anchor")
                continue
            if numbers(item.original_text) != numbers(item.replacement_text):
                rejected.append("changed_numeric_facts")
                continue
            start = source.index(item.original_text)
            end = start + len(item.original_text)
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
        result.facts = [f for f in output.facts if all(self.valid(e) for e in f.evidence)]
        if len(result.facts) != len(output.facts):
            rejected.append("unsupported_fact_evidence")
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
