"""Guardian G1: conservative numeric preservation and citation checks."""

import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.verification import EvidenceVerifier
from app.main import create_app
from app.models.schemas import (
    AIOutput,
    Document,
    Evidence,
    FindingDraft,
    Paragraph,
    SuggestionDraft,
    VerificationOutput,
)
from tests.fakes import MockProvider


def document(*texts):
    return Document(
        id="guardian-test",
        title="Synthetic test",
        version=1,
        paragraphs=[Paragraph(id=f"p{i}", text=text) for i, text in enumerate(texts, 1)],
    )


def edit(original, replacement):
    return SuggestionDraft(
        paragraph_id="p1",
        original_text=original,
        replacement_text=replacement,
        reason="Test suggestion",
        category="grammar",
    )


@pytest.mark.parametrize(
    ("source", "original", "replacement"),
    [
        ("Profit: -500 euros", "-500", "500"),
        ("Profit: −500 euros", "−500", "+500"),
        (
            "10 visitors and 20 employees",
            "10 visitors and 20 employees",
            "20 visitors and 10 employees",
        ),
        ("Growth: 20%", "20%", "20"),
        ("Cost: €500", "€", "$"),
        ("Value is 500", "Value is ", "Value is -"),
        ("Value is -500", "Value is -", "Value is "),
        ("Amount: 1,500", "1,500", "1.500"),
        ("Amount: 10 units", " units", "0 units"),
        ("Amount: 10.5", "10.5", "105"),
        ("Amount: 5 000", "5 000", "50 000"),
        ("10 and 10 visitors", "10 and 10", "10"),
    ],
)
def test_guardian_rejects_numeric_changes(source, original, replacement):
    output, rejected = EvidenceVerifier(document(source), []).filter(
        AIOutput(suggestions=[edit(original, replacement)])
    )
    assert output.suggestions == []
    assert rejected == ["changed_numeric_facts"]


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("We has 10 visitors", "We have 10 visitors"),
        ("Les 20 visiteurs est satisfaits", "Les 20 visiteurs sont satisfaits"),
        ("Profit was −500 euros", "Profit was -500 euros"),
        ("Il y a 5\u00a0000 visiteurs", "Il y a 5\u202f000 visiteurs"),
        ("A increase of 20%", "An increase of 20%"),
        ("Loss were - 500 euros", "Loss was -500 euros"),
        ("A cost of €500 were recorded", "A cost of €500 was recorded"),
    ],
)
def test_guardian_allows_safe_numeric_edits(original, replacement):
    suggestion = edit(original, replacement)
    output, rejected = EvidenceVerifier(document(original), []).filter(
        AIOutput(suggestions=[suggestion])
    )
    assert output.suggestions == [suggestion]
    assert rejected == []


def test_guardian_rejects_overlapping_occurrences_of_anchor():
    output, rejected = EvidenceVerifier(document("aaa"), []).filter(
        AIOutput(suggestions=[edit("aa", "b")])
    )
    assert output.suggestions == []
    assert rejected == ["invalid_or_ambiguous_anchor"]


@pytest.mark.parametrize("duplicate", [False, True])
def test_guardian_requires_distinct_contradiction_evidence(duplicate):
    evidence = Evidence(paragraph_id="p1", quote="Opened in January")
    finding = FindingDraft(
        category="contradiction",
        severity="high",
        title="Opening dates",
        explanation="Two dates conflict.",
        evidence=[evidence, evidence] if duplicate else [evidence],
    )
    output, rejected = EvidenceVerifier(
        document("Opened in January", "Opened in March"), []
    ).filter(AIOutput(findings=[finding]))
    assert output.findings == []
    assert rejected == ["insufficient_contradiction_evidence"]


def test_guardian_preserves_two_cited_claims():
    finding = FindingDraft(
        category="contradiction",
        severity="high",
        title="Opening dates",
        explanation="Two dates conflict.",
        evidence=[
            Evidence(paragraph_id="p1", quote="Opened in January"),
            Evidence(paragraph_id="p2", quote="Opened in March"),
        ],
    )
    output, rejected = EvidenceVerifier(
        document("Opened in January", "Opened in March"), []
    ).filter(AIOutput(findings=[finding]))
    assert output.findings == [finding]
    assert rejected == []


@pytest.mark.parametrize("mode", ["fast", "advanced"])
def test_guardian_filters_provider_output_in_both_modes(settings, mode):
    candidate = AIOutput(suggestions=[edit("-500", "500"), edit("We has", "We have")])
    outputs = (
        [candidate]
        if mode == "fast"
        else [AIOutput(), candidate, AIOutput(), VerificationOutput(), AIOutput()]
    )
    provider = MockProvider(outputs)
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={"title": "Synthetic report", "text": "We has a profit of -500 euros."},
        )
        assert created.status_code == 201
        original = created.json()
        path = f"/api/v1/documents/{original['id']}"
        response = client.post(path + "/analyze", json={"mode": mode, "source_version": 1})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        [suggestion] = result["suggestions"]
        source = original["paragraphs"][0]["text"]
        assert suggestion["paragraph_id"] == "p1" and suggestion["status"] == "pending"
        assert source.count(suggestion["original_text"]) == 1
        assert (
            source.replace(suggestion["original_text"], suggestion["replacement_text"], 1)
            == "We have a profit of -500 euros."
        )
        assert any(
            "changed_numeric_facts" in (run.get("details") or "") for run in result["agent_runs"]
        )
        assert client.get(path).json() == original
        assert len(provider.calls) == (1 if mode == "fast" else 5)
