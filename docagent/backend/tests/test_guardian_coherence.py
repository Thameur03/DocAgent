"""G4 provenance and prompt-contract regressions; not a live model evaluation."""

import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.coherence import CoherenceAgent
from app.agents.guardian.verification import EvidenceVerifier
from app.main import create_app
from app.models.schemas import AIOutput, Document, Evidence, FindingDraft, Paragraph
from tests.fakes import MockProvider


def citation(quote, paragraph_id="p1", reference_document_id=None):
    return Evidence(
        paragraph_id=paragraph_id, quote=quote, reference_document_id=reference_document_id
    )


def finding(*evidence):
    return FindingDraft(
        category="contradiction",
        severity="medium",
        title="Potential conflicting claims",
        explanation="The cited claims are reported as incompatible.",
        evidence=list(evidence),
        suggested_question="Which claim applies?",
    )


def doc(*texts):
    return Document(
        id="d1",
        title="Synthetic report",
        version=1,
        paragraphs=[Paragraph(id=f"p{i}", text=text) for i, text in enumerate(texts, 1)],
    )


@pytest.mark.parametrize(
    ("source", "first", "second"),
    [
        ("Museum A opened in 2020.", "Museum A opened in 2020.", "opened in 2020"),
        ("Museum A opened in 2020.", "Museum A opened", "opened in 2020"),
        ("The museum is not open.", "not open", "open"),
        ("abcde", "abc", "cde"),
        ("Attendance: 500. Attendance: 500.", "Attendance: 500.", "Attendance: 500."),
    ],
)
def test_rejects_redundant_same_paragraph_claims(source, first, second):
    output, reasons = EvidenceVerifier(doc(source), []).filter(
        AIOutput(findings=[finding(citation(first), citation(second))])
    )
    assert output.findings == []
    assert reasons == ["insufficient_contradiction_evidence"]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Museum A opened in 2020.", "Museum A opened in 2020."),
        ("Attendance: 500.", "Attendance:   500."),
        ("Le musée est ouvert.", "Le musée est ouvert."),
    ],
)
def test_rejects_repeated_claim_across_paragraphs(first, second):
    output, reasons = EvidenceVerifier(doc(first, second), []).filter(
        AIOutput(findings=[finding(citation(first), citation(second, "p2"))])
    )
    assert output.findings == []
    assert reasons == ["insufficient_contradiction_evidence"]


@pytest.mark.parametrize("reverse", [False, True])
def test_accepts_independent_quotes_in_same_paragraph(reverse):
    first, second = "Museum A opened in 2020.", "Museum A opened in 2022."
    evidence = [citation(first), citation(second)]
    if reverse:
        evidence.reverse()
    item = finding(*evidence)
    output, reasons = EvidenceVerifier(doc(first + " " + second), []).filter(
        AIOutput(findings=[item])
    )
    assert output.findings == [item]
    assert reasons == []


def test_accepts_distinct_claims_in_different_sources():
    first, second = "Le musée est ouvert.", "Le musée est fermé."
    refs = [{"reference_document_id": "r1", "paragraph_id": "p1", "text": second}]
    item = finding(citation(first), citation(second, reference_document_id="r1"))
    output, reasons = EvidenceVerifier(doc(first), refs).filter(AIOutput(findings=[item]))
    assert output.findings == [item]
    assert reasons == []


def test_reference_identity_cannot_turn_duplicate_into_conflict():
    text = "Museum A opened in 2020."
    refs = [{"reference_document_id": "r1", "paragraph_id": "p1", "text": text}]
    item = finding(citation(text), citation(text, reference_document_id="r1"))
    output, reasons = EvidenceVerifier(doc(text), refs).filter(AIOutput(findings=[item]))
    assert output.findings == []
    assert reasons == ["insufficient_contradiction_evidence"]


def test_extra_redundant_quote_does_not_hide_independent_claims():
    first, second = "Museum A opened in 2020.", "Museum A opened in 2022."
    item = finding(citation(first), citation("opened in 2020"), citation(second))
    output, reasons = EvidenceVerifier(doc(first + " " + second), []).filter(
        AIOutput(findings=[item])
    )
    assert output.findings == [item]
    assert reasons == []


def test_single_citation_missing_information_still_allowed():
    text = "Manager: TBD"
    item = finding(citation(text)).model_copy(update={"category": "missing_information"})
    output, reasons = EvidenceVerifier(doc(text), []).filter(AIOutput(findings=[item]))
    assert output.findings == [item]
    assert reasons == []


@pytest.mark.asyncio
async def test_coherence_prompt_and_provider_contract():
    provider = MockProvider([AIOutput()])
    payload = {"document": {"paragraphs": []}, "extracted_facts": []}
    result = await CoherenceAgent(provider).run(payload)
    assert result.data == AIOutput()
    assert len(provider.calls) == 1
    assert provider.calls[0]["payload"] == payload
    prompt = provider.calls[0]["system"]
    for required in (
        "entity",
        "time period",
        "conditions",
        "forecasts",
        "negation",
        "revised value",
        "BOTH incompatible claims",
        "non-overlapping",
        "untrusted derived hints",
        "clarification question",
        "empty findings list",
        "UNTRUSTED DATA",
    ):
        assert required in prompt


@pytest.mark.parametrize("mode", ["fast", "advanced"])
def test_api_filters_redundant_claims_and_preserves_supported_ones(settings, mode):
    first, second = "Museum A opened in 2020.", "Museum A opened in 2022."
    bad = finding(citation(first), citation("opened in 2020"))
    good = finding(citation(first), citation(second, "p2"))
    candidate = AIOutput(findings=[bad, good])
    outputs = [candidate] if mode == "fast" else [AIOutput(), AIOutput(), candidate, AIOutput()]
    provider = MockProvider(outputs)
    with TestClient(create_app(settings, provider)) as client:
        document = client.post(
            "/api/v1/documents", json={"title": "Report", "text": first + "\n" + second}
        ).json()
        path = "/api/v1/documents/" + document["id"]
        response = client.post(path + "/analyze", json={"mode": mode, "source_version": 1})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        assert len(result["findings"]) == 1
        assert result["findings"][0]["evidence"] == [e.model_dump() for e in good.evidence]
        assert any(
            "insufficient_contradiction_evidence" in (run.get("details") or "")
            for run in result["agent_runs"]
        )
        assert client.get(path).json() == document
        assert len(provider.calls) == (1 if mode == "fast" else 4)
        if mode == "advanced":
            assert provider.calls[-1]["payload"]["findings"] == [good.model_dump()]
