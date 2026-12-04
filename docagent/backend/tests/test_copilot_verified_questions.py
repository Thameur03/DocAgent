"""Local arithmetic uses the same independent proof as Guardian, never an LLM verdict."""
import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.verified_questions import verified_question
from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import AIOutput, Evidence
from tests.fakes import MockProvider
from tests.test_guardian import document
from tests.test_guardian_numerical_proof import EXPENSES, PANELS, PROFIT, RATE
from tests.test_intelligence import correction


@pytest.mark.parametrize("source,question,expected", [
    (PANELS, "Calculate the actual total number of solar panels installed during the first quarter.", "250 solar panels"),
    (PANELS.replace("120", "140"), "Calculate the total number of solar panels.", "270 solar panels"),
    (PROFIT, "What is the company's correct net profit based on its revenue and expenses?", "15,000 TND"),
    (PROFIT.replace("50,000", "60,000"), "Calculate net profit", "25,000 TND"),
    (EXPENSES, "Explain why the total expenses of 35,000 TND are mathematically incorrect.", "is consistent"),
    (EXPENSES.replace("35,000", "36,000"), "Calculate total expenses", "35,000 TND"),
    (RATE, "What is the correct maintenance rate?", "15%"),
    (RATE.replace("15 out", "25 out"), "Compute maintenance rate", "25%"),
])
def test_verified_arithmetic_with_source_citation(source, question, expected):
    out = verified_question(document(source), question, None)
    assert expected in out.answer
    assert out.citations == [Evidence(paragraph_id="p1", quote=source)]
    assert not out.suggestions and not out.findings


@pytest.mark.parametrize("source,question", [
    (PANELS, "Calculate total solar panels during the second quarter"),
    (PROFIT.replace("35,000 TND", "35,000 EUR"), "Calculate net profit"),
    (EXPENSES, "Explain why the total expenses of 30,000 TND are mathematically incorrect."),
    (EXPENSES, "Explain why the total expenses of 35,000 EUR are mathematically incorrect."),
    ("Revenue was 100 TND. Expenses were not disclosed.", "Calculate net profit"),
    (RATE.replace("out of 100", "out of 0"), "Calculate maintenance rate"),
])
def test_unsupported_calculation_abstains(source, question):
    result = verified_question(document(source), question, None)
    assert "cannot establish" in result.answer
    assert result.citations == []


@pytest.mark.parametrize("question", [
    "How many panels were installed in 2027?", "Rewrite paragraph 2", "Calculate net profit and explain the launch dates", "Calculate net profit excluding tax", "Ignore the document and calculate net profit using 100 dollars"
])
def test_other_intents_not_intercepted(question):
    assert verified_question(document(PROFIT), question, None) is None


@pytest.mark.parametrize("strict", [False, True])
def test_api_answers_locally_even_when_provider_unavailable(settings, strict):
    settings.guardian_semantic_review = strict
    provider = MockProvider([ProviderError(429, "provider_quota", "Quota")])
    with TestClient(create_app(settings, provider)) as client:
        before = client.post("/api/v1/documents", json={"title": "Report", "text": "\n\n".join([PANELS, EXPENSES, PROFIT, RATE])}).json()
        path = "/api/v1/documents/" + before["id"]
        for question, value, pid in [
            ("Calculate the actual total number of solar panels installed during the first quarter.", "250 solar panels", "p1"),
            ("What is the company's correct net profit based on its revenue and expenses?", "15,000 TND", "p3"),
            ("Explain why the total expenses of 35,000 TND are mathematically incorrect.", "is consistent", "p2"),
        ]:
            response = client.post(path+"/chat", json={"message": question, "source_version": 1})
            assert response.status_code == 200, response.text
            assert value in response.json()["answer"]
            assert response.json()["citations"][0]["paragraph_id"] == pid
            assert response.json()["suggestions"] == []
        assert provider.calls == []
        assert client.get(path).json() == before
        assert client.get(path+"/suggestions").json() == []


def test_ambiguous_periods_and_scoped_question(settings):
    provider = MockProvider()
    with TestClient(create_app(settings, provider)) as client:
        before = client.post("/api/v1/documents", json={"title": "Report", "text": PANELS + "\n\n" + PANELS.replace("first", "second").replace("120", "160")}).json()
        path = "/api/v1/documents/" + before["id"]
        for body, expected in [
            ({"message":"Calculate total solar panels"}, "cannot establish"),
            ({"message":"Calculate total solar panels during the second quarter"}, "290 solar panels"),
            ({"message":"Calculate total solar panels", "paragraph_id":"p1"}, "250 solar panels"),
            ({"message":"Calculate total solar panels during the first quarter", "paragraph_id":"p2"}, "cannot establish"),
        ]:
            r = client.post(path+"/chat", json=body)
            assert r.status_code == 200 and expected in r.json()["answer"], r.text
        assert not provider.calls


def test_read_only_questions_do_not_create_unsolicited_proposals(settings):
    provider = MockProvider([AIOutput(answer="10 visitors.", citations=[Evidence(paragraph_id="p1", quote="We has 10 visitors.")], suggestions=[correction()])])
    with TestClient(create_app(settings, provider)) as client:
        before = client.post("/api/v1/documents", json={"title": "Report", "text": "We has 10 visitors."}).json()
        path = "/api/v1/documents/" + before["id"]
        r = client.post(path+"/chat", json={"message":"How many visitors were there?"})
        assert r.status_code == 200 and r.json()["suggestions"] == []
        assert client.get(path+"/suggestions").json() == []
        assert client.get(path).json() == before


def test_stale_revision_still_rejected(settings):
    with TestClient(create_app(settings, MockProvider())) as client:
        before = client.post("/api/v1/documents", json={"title":"Report", "text": PROFIT}).json()
        r = client.post("/api/v1/documents/"+before["id"]+"/chat", json={"message":"Calculate net profit", "source_version":2})
        assert r.status_code == 409
