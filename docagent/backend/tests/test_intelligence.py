from fastapi.testclient import TestClient

from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import (
    AIOutput,
    Evidence,
    FindingDraft,
    SuggestionDraft,
    Summary,
    VerificationOutput,
)
from tests.fakes import MockProvider


def correction(**overrides):
    return SuggestionDraft(
        **(
            {
                "paragraph_id": "p1",
                "original_text": "We has",
                "replacement_text": "We have",
                "reason": "Grammar",
                "category": "grammar",
            }
            | overrides
        )
    )


def create(client, text="We has 10 visitors.\nThe owner is:"):
    response = client.post("/api/v1/documents", json={"title": "Report", "text": text})
    assert response.status_code == 201
    return f"/api/v1/documents/{response.json()['id']}"


def test_analysis_approval_staleness_and_original(settings):
    provider = MockProvider(
        [
            AIOutput(
                suggestions=[
                    correction(),
                    correction(
                        paragraph_id="p2", original_text="The owner", replacement_text="The manager"
                    ),
                ]
            )
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client)
        before = client.get(base).json()
        result = client.post(base + "/analyze").json()
        assert result["status"] == "completed"
        assert len(provider.calls) == 1
        assert client.get(base).json() == before
        assert result["findings"][0]["category"] == "missing_information"
        first, second = result["suggestions"]
        accepted = client.patch(
            "/api/v1/suggestions/" + first["id"],
            json={"decision": "accepted", "expected_version": 1},
        )
        assert accepted.status_code == 200
        assert accepted.json()["status"] == "accepted"
        current = client.get(base).json()
        assert current["version"] == 2
        assert current["paragraphs"][0] == {"id": "p1", "text": "We have 10 visitors."}
        assert (
            client.patch(
                "/api/v1/suggestions/" + second["id"],
                json={"decision": "accepted", "expected_version": 2},
            ).status_code
            == 409
        )
        rejected = client.patch(
            "/api/v1/suggestions/" + second["id"],
            json={"decision": "rejected", "expected_version": 2},
        )
        assert rejected.status_code == 200
        versions = client.get(base + "/versions").json()
        assert [v["version"] for v in versions] == [1, 2]
        assert versions[0]["text"] == "We has 10 visitors.\nThe owner is:"
        assert client.post(base + "/analyze", json={"source_version": 1}).status_code == 409
        assert len(provider.calls) == 1
        finding = result["findings"][0]
        assert (
            client.patch("/api/v1/findings/" + finding["id"], json={"status": "resolved"}).json()[
                "status"
            ]
            == "resolved"
        )
        assert client.get(base).json() == current


def test_unsupported_edits_and_evidence_are_filtered(settings):
    output = AIOutput(
        suggestions=[
            correction(original_text="10", replacement_text="20"),
            correction(),
            correction(original_text="We has 10", replacement_text="We have 10"),
        ],
        findings=[
            FindingDraft(
                category="contradiction",
                severity="high",
                title="Fake",
                explanation="Unsupported",
                evidence=[Evidence(paragraph_id="p1", quote="invented")],
            )
        ],
    )
    with TestClient(create_app(settings, MockProvider([output]))) as client:
        base = create(client, "We has 10 visitors.")
        result = client.post(base + "/analyze").json()
        assert result["status"] == "partial"
        assert len(result["suggestions"]) == 1
        assert result["findings"] == []
        evidence_run = next(
            r for r in result["agent_runs"] if r["agent"] == "evidence_verification"
        )
        assert "changed_numeric_facts" in evidence_run["details"]
        assert result["agent_runs"][-1]["agent"] == "guardian_final_validation"


def test_provider_failure_partial_and_total(settings):
    provider = MockProvider(
        [
            ProviderError(429, "provider_quota", "Quota exceeded"),
            ProviderError(504, "provider_timeout", "Timeout"),
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client, "The owner is:")
        result = client.post(base + "/analyze")
        assert result.status_code == 200
        assert result.json()["status"] == "partial"
        assert result.json()["suggestions"] == []
        clean = create(client, "A complete sentence.")
        assert client.post(clean + "/analyze").status_code == 504
        assert client.get(clean).json()["version"] == 1
        with client.app.state.db.connect() as db:
            assert db.execute("SELECT count(*) FROM analyses").fetchone()[0] == 2


def test_targeted_chat_summary_and_reference_grounding(settings):
    provider = MockProvider(
        [
            AIOutput(suggestions=[correction()]),
            AIOutput(
                summary=Summary(
                    overview="Ten visitors.",
                    citations=[Evidence(paragraph_id="p1", quote="10 visitors")],
                )
            ),
            AIOutput(),
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client)
        response = client.post(
            base + "/chat", json={"message": "Correct paragraph 1", "source_version": 1}
        )
        assert response.status_code == 200
        assert response.json()["suggestions"][0]["status"] == "pending"
        assert provider.calls[0]["payload"]["target_paragraph_id"] == "p1"
        assert client.post(base + "/summary").json()["overview"] == "Ten visitors."
        reference = client.post(
            base + "/references",
            json={"title": "Visitor record", "text": "The museum has 10 visitors."},
        ).json()
        provider.outputs = [
            AIOutput(
                answer="The record lists 10 visitors.",
                citations=[
                    Evidence(
                        paragraph_id="p1",
                        quote="10 visitors",
                        reference_document_id=reference["id"],
                    )
                ],
            )
        ]
        response = client.post(
            base + "/chat",
            json={"message": "How many visitors are in the record?", "source_version": 1},
        )
        assert response.status_code == 200
        assert response.json()["citations"][0]["reference_document_id"] == reference["id"]
        assert provider.calls[-1]["payload"]["reference_passages"]
        assert client.get(base).json()["version"] == 1
        assert (
            client.post(
                base + "/rewrite", json={"paragraph_id": "p999", "source_version": 1}
            ).status_code
            == 404
        )


def test_advanced_parallel_and_partial_failure(settings):
    provider = MockProvider(
        [
            AIOutput(),
            AIOutput(suggestions=[correction()]),
            ProviderError(503, "provider_overloaded", "Overloaded"),
            VerificationOutput(),
            AIOutput(
                summary=Summary(
                    overview="Visitors.", citations=[Evidence(paragraph_id="p1", quote="visitors")]
                )
            ),
        ],
        delay=0.01,
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client)
        response = client.post(base + "/analyze", json={"mode": "advanced"})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        assert len(result["suggestions"]) == 1
        assert provider.max_active == 2
        assert len(provider.calls) == 5


def test_no_credentials_means_real_error_not_mock(client):
    base = create(client, "A complete sentence.")
    response = client.post(base + "/analyze")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_not_configured"


def test_semantic_verification_failure_withholds_suggestions(settings):
    provider = MockProvider(
        [
            AIOutput(),
            AIOutput(suggestions=[correction()]),
            AIOutput(),
            ProviderError(503, "provider_overloaded", "Overloaded"),
            AIOutput(),
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client, "We has 10 visitors.")
        result = client.post(base + "/analyze", json={"mode": "advanced"}).json()
        assert result["status"] == "partial"
        assert result["suggestions"] == []
        assert client.get(base).json()["version"] == 1


def test_summary_and_answers_require_evidence(settings):
    provider = MockProvider(
        [
            AIOutput(summary=Summary(overview="Invented summary.")),
            AIOutput(answer="Invented answer."),
            AIOutput(answer="Unsupported statement", insufficient_evidence=True),
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client)
        assert client.post(base + "/summary").status_code == 502
        assert client.post(base + "/chat", json={"message": "Who owns it?"}).status_code == 502
        response = client.post(base + "/chat", json={"message": "Who owns it?"})
        assert response.status_code == 200
        assert "not contain enough evidence" in response.json()["answer"]


def test_revision_changed_during_generation_rejects_result(settings):
    from app.core.database import uid
    from app.models.schemas import Analysis, Suggestion
    from app.services.llm import Generation

    class ChangingProvider(MockProvider):
        async def generate(self, schema, system, payload):
            db.decide_suggestion("local-developer", pending.id, "accepted", 1)
            return Generation(AIOutput(suggestions=[correction()]))

    with TestClient(create_app(settings, ChangingProvider())) as client:
        base = create(client)
        db = client.app.state.db
        document_id = base.rsplit("/", 1)[1]
        pending = Suggestion(id=uid("s"), source_version=1, **correction().model_dump())
        db.save_analysis(
            "local-developer",
            Analysis(
                analysis_id=uid("a"),
                document_id=document_id,
                source_version=1,
                status="completed",
                suggestions=[pending],
                findings=[],
                summary={},
                agent_runs=[],
            ),
        )
        response = client.post(base + "/analyze")
        assert response.status_code == 409
        assert client.get(base).json()["version"] == 2
        assert len(client.get(base + "/suggestions").json()) == 1
