"""Task 1: source-only arithmetic and rejection of fabricated numerical claims."""

import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.deterministic import check_document
from app.agents.guardian.verification import EvidenceVerifier
from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import AIOutput, Evidence, FindingDraft
from evaluation.guardian_pipeline_audit import InjectedProvider
from tests.fakes import MockProvider
from tests.test_guardian import document

PANELS = (
    "During the first quarter, the Sfax branch installed 120 solar panels, "
    "the Tunis branch installed 85 panels, and the Sousse branch installed 45 panels. "
    "The company therefore installed a total of 270 solar panels."
)
EXPENSES = (
    "The financial department recorded equipment expenses of 18,000 TND, "
    "transportation expenses of 4,500 TND and personnel expenses of 12,500 TND. "
    "Total expenses amounted to 35,000 TND."
)
PROFIT = (
    "The company generated revenue of 50,000 TND during this period, "
    "with total expenses of 35,000 TND. Its net profit was therefore 20,000 TND."
)
RATE = (
    "The maintenance department reported that 15 out of 100 installed systems required "
    "additional maintenance, representing a maintenance rate of 10%."
)
GALLERY = (
    "The first gallery displays 18 objects, the second displays 24 objects, "
    "and the third displays 13 objects. The exhibition therefore contains 60 objects."
)
VISITOR = (
    "Of the 80 pilot visitors, 12 requested a large-print guide. "
    "This represents 10% of pilot visitors."
)
BUDGET = (
    "The exhibition budget consists of 1,250 TND for displays, 750 TND for printing "
    "and 500 TND for accessibility materials. The total is 2,700 TND."
)


@pytest.mark.parametrize(
    "source,expected",
    [
        (PANELS, "250 solar panels"),
        (EXPENSES.replace("35,000", "36,000"), "35,000 TND"),
        (PROFIT, "15,000 TND"),
        (RATE, "15%"),
        (GALLERY, "55 objects"),
        (VISITOR, "15%"),
        (BUDGET, "2,500 TND"),
        (PANELS.replace("120", "100").replace("270", "300"), "230 solar panels"),
        (PROFIT.replace("50,000", "60,000"), "25,000 TND"),
        (EXPENSES.replace("18,000", "18,000.25"), "35,000.25 TND"),
    ],
)
def test_explicit_prose_errors(source, expected):
    [finding] = check_document(document(source))
    assert finding.category == "numerical"
    assert expected in finding.explanation
    assert finding.evidence == [Evidence(paragraph_id="p1", quote=source)]


@pytest.mark.parametrize(
    "source",
    [
        EXPENSES,
        PANELS.replace("270", "250"),
        PROFIT.replace("20,000", "15,000"),
        RATE.replace("10%", "15%"),
        GALLERY.replace("60 objects", "55 objects"),
        VISITOR.replace("10%", "15%"),
        BUDGET.replace("2,700", "2,500"),
        # Different currencies, overlapping counts, qualifiers and missing scope.
        EXPENSES.replace("4,500 TND", "4,500 USD").replace("35,000", "36,000"),
        EXPENSES.replace("18,000", "18,00").replace("35,000", "36,000"),
        EXPENSES.replace("equipment expenses", "estimated equipment expenses").replace("35,000", "36,000"),
        EXPENSES.replace("transportation expenses", "equipment expenses").replace("35,000", "36,000"),
        PANELS.replace("Tunis branch", "Sfax branch"),
        PANELS.replace("45 panels", "45 batteries"),
        PANELS.replace("120 solar panels", "120 panels"),
        PANELS.replace("installed a total", "expects a total"),
        PROFIT.replace("35,000 TND", "35,000 EUR"),
        PROFIT.replace("total expenses", "estimated expenses"),
        RATE.replace("out of 100", "out of 0"),
        RATE.replace("15 out of", "150 out of"),
        RATE.replace("15 out of 100", "1 out of 3").replace("10%", "33%"),
        RATE.replace("10%", "15.0%"),
        GALLERY.replace("second displays", "first displays"),
        GALLERY.replace("first gallery displays", "first displays"),
        BUDGET.replace("consists of", "includes"),
        "1,234 + 1 = 2",
        "8 + 9 = 17",
        "We expect 200 visitors in 2027 and counted 100 in 2026.",
    ],
)
def test_correct_or_ambiguous_prose_is_not_flagged(source):
    assert check_document(document(source)) == []


def false_finding(source, paragraph_id="p1"):
    return FindingDraft(
        category="numerical",
        severity="high",
        title="Incorrect calculation",
        explanation="This is an incorrect total. The correct answer is 999999.",
        evidence=[Evidence(paragraph_id=paragraph_id, quote=source)],
    )


@pytest.mark.parametrize("source", ["8 + 9 = 17", EXPENSES, PANELS, PROFIT, "1,234 + 1 = 2"])
def test_even_reviewed_candidates_cannot_bypass_numerical_proof(source):
    verifier = EvidenceVerifier(document(source), [])
    fake = false_finding(source)
    for options in ({}, {"semantic_candidates": True}, {"reviewed_claims": {fake.explanation}}):
        checked, rejected = verifier.filter(AIOutput(findings=[fake]), **options)
        assert checked.findings == []
        assert "numerical_claim_not_independently_verified" in rejected
    # A real discrepancy cannot license an invented corrected total or question.
    proven = verifier.calculations
    checked, rejected = verifier.filter(AIOutput(findings=proven))
    assert checked.findings == proven and not rejected


@pytest.mark.parametrize("mode", ["fast", "advanced"])
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("outage", [False, True])
def test_api_numerical_findings_independent_of_model(settings, mode, strict, outage):
    settings.guardian_semantic_review = strict
    paragraphs = [PANELS, EXPENSES, PROFIT, RATE, "8 + 9 = 17", "Manager: TBD"]
    fake = AIOutput(findings=[false_finding(p, f"p{i}") for i, p in enumerate(paragraphs[:5], 1)])
    provider = (
        MockProvider([ProviderError(429, "provider_quota", "Quota exhausted")])
        if outage
        else InjectedProvider(fake, True, mode)
    )
    with TestClient(create_app(settings, provider)) as client:
        before = client.post("/api/v1/documents", json={"title": "Numerical proof", "text": "\n\n".join(paragraphs)}).json()
        path = "/api/v1/documents/" + before["id"]
        result = client.post(path + "/analyze", json={"mode": mode, "source_version": 1})
        assert result.status_code == 200, result.text
        body = result.json()
        numbers = [f for f in body["findings"] if f["category"] == "numerical"]
        assert [f["evidence"][0]["paragraph_id"] for f in numbers] == ["p1", "p3", "p4"]
        assert [f["title"] for f in numbers] == ["Inconsistent panel total", "Inconsistent net profit", "Inconsistent percentage"]
        assert len(body["findings"]) == 4
        assert client.get(path).json() == before
        assert len(client.get(path + "/findings").json()) == 4
        assert not body["suggestions"]
        assert body["status"] == "partial"
        if not outage:
            assert any("numerical_claim_not_independently_verified" in (r["details"] or "") for r in body["agent_runs"])
            # The reviewer never receives non-proven numerical findings.
            assert not any(i["kind"] == "finding" and i["candidate"].get("category") == "numerical" for c in provider.calls for i in c["payload"].get("review_items", []))
