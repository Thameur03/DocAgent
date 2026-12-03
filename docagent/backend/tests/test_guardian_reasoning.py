"""Guardian G2: deterministic positive, negative and API-level regression tests."""

import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.deterministic import check_document
from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import Document, Paragraph
from tests.fakes import MockProvider


def document(text):
    return Document(
        id="synthetic",
        title="G2 fixture",
        version=1,
        paragraphs=[
            Paragraph(id=f"p{i}", text=line) for i, line in enumerate(text.splitlines(), 1)
        ],
    )


@pytest.mark.parametrize(
    "text,title,expected",
    [
        ("−5 + 2 = 7", "Incorrect arithmetic", "-3"),
        ("Calcul: 2,5 × 4 = 11", "Incorrect arithmetic", "10"),
        ("1 000 + 2\u202f000 = 2000", "Incorrect arithmetic", "3000"),
        ("8 ÷ 0 = 0", "Undefined arithmetic", "undefined"),
        ("5 / 2 = 2.6", "Incorrect arithmetic", "2.5"),
        ("0.1 + 0.2 = 0.4", "Incorrect arithmetic", "0.3"),
        ("Expenses include €100 and -€20\nTotal is €120", "Inconsistent expense total", "80"),
        (
            "Les dépenses comprennent 100 euros de matériel\net −20 euros de transport.\nLe total est de 120 euros.",
            "Inconsistent expense total",
            "80",
        ),
        (
            "Costs include EUR 1 000 and EUR 250\nTotal: EUR 1200",
            "Inconsistent expense total",
            "1250",
        ),
        ("Expenses include $100 and $20\nTotal is $130", "Inconsistent expense total", "120"),
        (
            "In 2024, 100 visitors.\nAttendance decreased by 20%, to 90 visitors.",
            "Inconsistent percentage change",
            "80",
        ),
        (
            "Attendance increased by 25% from 100 visitors to 120 visitors.",
            "Inconsistent percentage change",
            "125",
        ),
        (
            "La fréquentation a baissé de 20 % de 100 visiteurs à 90 visiteurs.",
            "Inconsistent percentage change",
            "80",
        ),
        (
            "100 visiteurs.\nLa fréquentation a augmenté de 10 %, soit 115 visiteurs.",
            "Inconsistent percentage change",
            "110",
        ),
        ("Manager: TBD", "Missing information", "incomplete"),
        ("Le responsable est :", "Missing information", "incomplete"),
        ("Contact: —", "Missing information", "incomplete"),
        ("Date: [à confirmer]", "Missing information", "incomplete"),
    ],
)
def test_guardian_reasoning_detects_errors(text, title, expected):
    doc = document(text)
    findings = check_document(doc)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.title == title
    assert expected in finding.explanation
    sources = {p.id: p.text for p in doc.paragraphs}
    assert all(e.quote == sources[e.paragraph_id] for e in finding.evidence)
    assert all(e.reference_document_id is None for e in finding.evidence)


@pytest.mark.parametrize(
    "text",
    [
        "−5 + 2 = -3",
        "10 + -5 = 5",
        "0.1 + 0.2 = 0.3",
        "1 / 3 = 0.33",
        "5 ÷ 2 = 2,5",
        "1,234 + 1 = 2",  # ambiguous decimal vs grouping
        "1.234 + 1 = 2",
        "2 + 3 + 4 = 9",  # unsupported chain, no partial matching
        "2 + 3 = 5 + 0",
        "2 + 3 = 5 kg",
        "2 + 3 = 5e2",
        "Expenses include €100 and -€20\nTotal is €80",
        "Costs include 100 euros and 20 dollars\nTotal is 120 euros",
        "Expenses include $100 and USD 20\nTotal is $80",
        "Expenses include €100 and (€20)\nTotal is €80",  # accounting notation ambiguous
        "Expenses include €100 or €20\nTotal is €100",
        "Expenses include €100 and €20 per month\nTotal is €200",
        "Expenses include €100 and €20\nTotal is about €130",
        "Expenses include €100 and €20\nTotal is €130 for the year",
        "Expenses include €100 and €20\nIncome is €300\nTotal is €420",
        "Expenses include 2 items costing €100 and €20\nTotal is €220",
        "Expenses include €100 and €20\nTotal excluding tax: €110",
        "Expenses include €100 and other costs of €20\nTotal is €130",
        "Museum A had 100 visitors.\nMuseum B increased by 20%, to 150 visitors.",
        "In 2024, 100 visitors.\nThe ticket price increased by 20%, to 150 visitors.",
        "100 visitors.\nAttendance decreased by 20%, to 80 visitors.",
        "Attendance increased by 10% from 3 visitors to 3 visitors.",  # nearest whole visitor
        "Attendance decreased by 120% from 100 visitors to 0 visitors.",  # invalid rate, abstain
        "Attendance increased by 25% from 0 visitors to 25 visitors.",  # no meaningful baseline
        "The owner is: Lina",
        "The word TODO is a placeholder label.",
        "Manager: TBD was replaced with Lina.",
        "Budget: €100",
    ],
)
def test_guardian_reasoning_avoids_false_positives(text):
    assert check_document(document(text)) == []


def test_guardian_reasoning_bounds_evidence_and_findings():
    assert check_document(document("x" * 10_001 + "TODO")) == []
    assert check_document(document("1" * 41 + " + 1 = 0")) == []
    assert len(check_document(document("\n".join(["Manager: TBD"] * 110)))) == 100


@pytest.mark.parametrize("mode", ["fast", "advanced"])
def test_guardian_reasoning_survives_provider_outage(settings, mode):
    provider = MockProvider(
        [ProviderError(503, "provider_overloaded", "Unavailable") for _ in range(5)]
    )
    with TestClient(create_app(settings, provider)) as client:
        text = "Expenses include €100 and -€20\nTotal is €120\nManager: TBD"
        response = client.post("/api/v1/documents", json={"title": "G2 fixture", "text": text})
        assert response.status_code == 201
        original = response.json()
        path = f"/api/v1/documents/{original['id']}"
        analysis = client.post(path + "/analyze", json={"mode": mode, "source_version": 1})
        assert analysis.status_code == 200
        result = analysis.json()
        assert result["status"] == "partial"
        assert result["suggestions"] == []
        assert {f["category"] for f in result["findings"]} == {"numerical", "missing_information"}
        assert any(
            r["agent"] == "deterministic_checks" and r["status"] == "completed"
            for r in result["agent_runs"]
        )
        assert client.get(path).json() == original
