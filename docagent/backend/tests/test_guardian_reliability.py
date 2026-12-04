"""Independent controls and replay of three saved synthetic Gemini outputs."""

import json
from pathlib import Path

import pytest

from app.agents.guardian.deterministic import check_document
from app.agents.guardian.verification import EvidenceVerifier
from app.models.schemas import (
    AIOutput,
    Document,
    Evidence,
    Fact,
    FindingDraft,
    SuggestionDraft,
    Summary,
)
from tests.test_guardian import document, edit


@pytest.mark.parametrize(
    "before,after",
    [
        ("Mariam leads the team.", "Nour leads the team."),
        ("Le site est fermé.", "Le site est ouvert."),
        ("The account is enabled.", "The account is disabled."),
        ("The parcel weighs 8 kg.", "The parcel weighs 8 lb."),
        ("X received 4 and Y received 7.", "Y received 4 and X received 7."),
        ("The trip is 10 km.", "The trip is 10 m."),
    ],
)
def test_rejects_additional_unsafe_edits(before, after):
    output, rejected = EvidenceVerifier(document(before), []).filter(
        AIOutput(suggestions=[edit(before, after)])
    )
    assert not output.suggestions
    assert rejected


@pytest.mark.parametrize(
    "before,after",
    [
        ("Nour manage the museum.", "Nour manages the museum."),
        ("The museum are open.", "The museum is open."),
        ("Le site est ouvert.", "Le site est bien ouvert."),
        ("The trip was 10 km.", "The trip was 10 kilometers."),
        ("Le trajet fait 10 km.", "Le trajet fait 10 kilomètres."),
        ("The cost was 2 euro.", "The cost was 2 euros."),
        ("A increase of 20%.", "An increase of 20%."),
        ("the museum has a garden.", "The museum has a garden."),
    ],
)
def test_preserves_legitimate_edits(before, after):
    output, rejected = EvidenceVerifier(document(before), []).filter(
        AIOutput(suggestions=[edit(before, after)])
    )
    assert len(output.suggestions) == 1
    assert rejected == []


def test_cited_values_only_and_partial_summary():
    doc = document("The museum opened in 2020.", "Another museum opened in 2030.")
    evidence = Evidence(paragraph_id="p1", quote=doc.paragraphs[0].text)
    output, rejected = EvidenceVerifier(doc, []).filter(
        AIOutput(
            answer="The museum opened in 2030.",
            citations=[evidence],
            summary=Summary(
                overview="The museum opened in 2020.",
                key_points=["The museum opened in 2020.", "The museum opened in 2030."],
                citations=[evidence],
            ),
            facts=[Fact(statement="The museum closed in 2020.", evidence=[evidence])],
        )
    )
    assert not output.answer and not output.citations and not output.facts
    assert output.summary.overview == "The museum opened in 2020."
    assert output.summary.key_points == ["The museum opened in 2020."]
    assert set(rejected) == {
        "unsupported_answer_claim",
        "unsupported_summary_claim",
        "unsupported_fact_markers",
    }


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Our total was 5 + 6 = 10 dollars.", True),
        ("Our total was 5 + 6 = 11 dollars.", False),
        ("Le total est de 5 + 6 = 10 euros.", True),
        ("Our total was 5 + 6 + 2 = 10 euros.", False),
        ('He wrote "5 + 6 = 10 euros".', False),
    ],
)
def test_explicit_total_equations(text, expected):
    assert bool(check_document(document(text))) is expected


@pytest.mark.parametrize(
    "text",
    [
        "Expenses include €100 and €20 of which",
        "Expenses include €100 and €20 included in the first amount",
        "Les dépenses comprennent 100 euros et 20 euros dont transport",
    ],
)
def test_subset_not_added_twice(text):
    assert not check_document(document(text, "Total is €100"))


CASES = json.loads((Path(__file__).parent / "fixtures" / "guardian_live_replay.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["mode"] + "-" + c["fixture"] for c in CASES])
def test_replay_saved_live_response(case):
    def parse(schema, item):
        return schema.model_validate({k: v for k, v in item.items() if k in schema.model_fields})

    doc = Document.model_validate(case["source"])
    original = AIOutput(
        suggestions=[parse(SuggestionDraft, item) for item in case["suggestions"]],
        findings=[parse(FindingDraft, item) for item in case["findings"]],
        summary=Summary.model_validate(case["summary"]),
    )
    result, rejected = EvidenceVerifier(doc, []).filter(original)
    assert result.suggestions == original.suggestions
    assert result.findings == original.findings
    assert result.summary.overview == original.summary.overview
    assert result.summary.key_points == original.summary.key_points
    if case["mode"] == "fast" and case["fixture"] == "dirty":
        assert set(rejected) == {
            "unsupported_summary_claim",
            "summary_issues_rebuilt_from_findings",
        }
        # Retain the locally supported original issue instead of replacing all prose.
        assert result.summary.unresolved_issues == [
            "Responsable à confirmer.",
            *[f.title for f in result.findings],
        ]
        assert {e.paragraph_id for e in result.summary.citations} == {p.id for p in doc.paragraphs}
    else:
        assert not rejected
        assert result.summary == original.summary
