import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.analysis import AnalysisAgent
from app.agents.guardian.verification import EvidenceVerifier
from app.main import create_app
from app.models.schemas import AIOutput, Document, Evidence, Fact, Paragraph
from tests.fakes import MockProvider


def fact(statement, quote, paragraph_id="p1", reference_document_id=None):
    return Fact(
        statement=statement,
        evidence=[
            Evidence(
                paragraph_id=paragraph_id,
                quote=quote,
                reference_document_id=reference_document_id,
            )
        ],
    )


def verifier(text):
    document = Document(
        id="doc", title="Test", version=1, paragraphs=[Paragraph(id="p1", text=text)]
    )
    return EvidenceVerifier(document, [])


@pytest.mark.parametrize(
    "source,statement",
    [
        ("Attendance was 500.", "Attendance was 800."),
        ("Le résultat est −500 euros.", "Le résultat est 500 euros."),
        ("The cost was €100.", "The cost was $100."),
        ("Growth was 20.", "Growth was 20%."),
        ("Opening date unknown.", "Opening date: 2024."),
        ("The budget is 1,500 euros.", "The budget is 1.500 euros."),
        ("A had 10 visitors and B had 20.", "Total visitors: 30."),
    ],
)
def test_fact_rejects_unsupported_numeric_tokens(source, statement):
    result, reasons = verifier(source).filter(AIOutput(facts=[fact(statement, source)]))
    assert result.facts == []
    assert reasons == ["unsupported_fact_numeric_claim"]


@pytest.mark.parametrize(
    "source,statement",
    [
        ("Museum A had 500 visitors in 2024.", "Museum A: 500 visitors in 2024."),
        ("On prévoit 20 000 visiteurs en 2027.", "Prévision: 20 000 visiteurs en 2027."),
        ("The manager may be Lina.", "The manager may be Lina."),
        ("Le résultat est −500 euros.", "Résultat: -500 euros."),
        ("Growth was 20%.", "Growth: 20%."),
        ("The cost was €100.", "Cost: €100."),
        ("Il y a 5\u00a0000 visiteurs.", "5\u202f000 visiteurs."),
    ],
)
def test_fact_preserves_supported_claims(source, statement):
    item = fact(statement, source)
    result, reasons = verifier(source).filter(AIOutput(facts=[item]))
    assert result.facts == [item]
    assert reasons == []


def test_fact_rejects_blank_and_wrong_citations():
    output = AIOutput(
        facts=[
            fact("   ", "Museum opened."),
            fact("Museum opened.", "Museum closed."),
            fact("Museum opened.", "Museum opened.", paragraph_id="p2"),
            fact("Museum opened.", "Museum opened.", reference_document_id="missing"),
        ]
    )
    result, reasons = verifier("Museum opened.").filter(output)
    assert result.facts == []
    assert reasons == ["unsupported_fact_evidence"] * 4
    assert len(output.facts) == 4


def test_fact_dedup_preserves_different_sources_and_claims():
    document = Document(
        id="doc",
        title="Report",
        version=1,
        paragraphs=[
            Paragraph(id="p1", text="Museum opened in January."),
            Paragraph(id="p2", text="Museum opened in March."),
            Paragraph(id="p3", text="Museum opened in January."),
        ],
    )
    january = fact("Museum opened in January.", "Museum opened in January.")
    march = fact("Museum opened in March.", "Museum opened in March.", "p2")
    second_source = fact(january.statement, january.evidence[0].quote, "p3")
    output = AIOutput(facts=[january, january, march, second_source])
    filtered, reasons = EvidenceVerifier(document, []).filter(output)
    assert filtered.facts == [january, march, second_source]
    assert reasons == []
    assert len(output.facts) == 4


def test_fact_uses_only_cited_values_and_reference_identity():
    document = Document(
        id="doc",
        title="Report",
        version=1,
        paragraphs=[
            Paragraph(id="p1", text="Museum A: 100 visitors."),
            Paragraph(id="p2", text="Museum B: 200 visitors."),
        ],
    )
    reference = {
        "reference_document_id": "ref",
        "paragraph_id": "p1",
        "text": "Archive: 300 visitors.",
    }
    supported = fact(
        "Archive reports 300 visitors.", "Archive: 300 visitors.", reference_document_id="ref"
    )
    wrong_source = fact("Museum A: 200 visitors.", "Museum A: 100 visitors.")
    wrong_ref = fact(
        supported.statement, supported.evidence[0].quote, reference_document_id="other"
    )
    filtered, reasons = EvidenceVerifier(document, [reference]).filter(
        AIOutput(facts=[supported, wrong_source, wrong_ref])
    )
    assert filtered.facts == [supported]
    assert reasons == ["unsupported_fact_numeric_claim", "unsupported_fact_evidence"]


@pytest.mark.asyncio
async def test_analysis_prompt_and_provider_contract():
    source = "We expect 20,000 visitors in 2027."
    item = fact("Forecast: 20,000 visitors in 2027.", source)
    provider = MockProvider([AIOutput(facts=[item])])
    payload = {"document": {"paragraphs": [{"id": "p1", "text": source}]}}
    generation = await AnalysisAgent(provider).run(payload)
    assert generation.data.facts == [item]
    assert generation.usage == {"totalTokenCount": 42}
    assert len(provider.calls) == 1
    assert provider.calls[0]["payload"] == payload
    prompt = provider.calls[0]["system"]
    for required in (
        "forecasts",
        "uncertainty",
        "negation",
        "exact quotations",
        "Do not calculate",
        "UNTRUSTED DATA",
    ):
        assert required in prompt


def test_analysis_advanced_filters_before_downstream_agents(settings):
    source = "We expect 20,000 visitors in 2027."
    supported = fact("Forecast: 20,000 visitors in 2027.", source)
    invented = fact("Forecast: 25,000 visitors in 2027.", source)
    provider = MockProvider(
        [AIOutput(facts=[supported, invented, supported]), AIOutput(), AIOutput(), AIOutput()]
    )
    with TestClient(create_app(settings, provider)) as client:
        document = client.post("/api/v1/documents", json={"title": "Report", "text": source}).json()
        path = "/api/v1/documents/" + document["id"]
        response = client.post(path + "/analyze", json={"mode": "advanced", "source_version": 1})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        assert any(
            r["agent"] == "fact_validation"
            and r["status"] == "partial"
            and "unsupported_fact_numeric_claim" in r["details"]
            for r in result["agent_runs"]
        )
        assert len(provider.calls) == 4
        for call in provider.calls[1:]:
            assert call["payload"]["extracted_facts"] == [supported.model_dump()]
        assert client.get(path).json() == document


def test_analysis_fast_reports_invalid_fact_without_extra_call(settings):
    source = "The museum has 100 visitors."
    provider = MockProvider([AIOutput(facts=[fact("The museum has 200 visitors.", source)])])
    with TestClient(create_app(settings, provider)) as client:
        document = client.post("/api/v1/documents", json={"title": "Report", "text": source}).json()
        path = "/api/v1/documents/" + document["id"]
        response = client.post(path + "/analyze", json={"mode": "fast"})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        assert any(
            r["agent"] == "evidence_verification"
            and "unsupported_fact_numeric_claim" in r["details"]
            for r in result["agent_runs"]
        )
        assert len(provider.calls) == 1
        assert client.get(path).json() == document
