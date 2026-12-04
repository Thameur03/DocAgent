import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.semantic import VerificationAgent
from app.agents.guardian.verification import EvidenceVerifier
from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import AIOutput, Document, Paragraph, SuggestionDraft, VerificationOutput
from tests.fakes import MockProvider


def edit(original, replacement):
    return SuggestionDraft(
        paragraph_id="p1",
        original_text=original,
        replacement_text=replacement,
        reason="Clarity",
        category="rewrite",
    )


@pytest.mark.parametrize(
    "text,original,replacement",
    [
        ("Admission is not free.", "not free", "free"),
        ("Admission is free.", "is free", "is not free"),
        ("The museum isn't open.", "isn't", "is"),
        ("The museum isn’t open.", "isn’t", "is"),
        ("The museum never opens on Sunday.", "never opens", "opens"),
        ("The manager may be Lina.", "may be", "is"),
        ("The event might happen.", "might happen", "will happen"),
        ("The cost is approximately 500 euros.", "approximately 500", "500"),
        ("Visitors must register.", "must", "can"),
        ("Le musée n'est pas ouvert.", "pas ouvert", "ouvert"),
        ("Le musée ferme sans préavis.", "sans préavis", "avec préavis"),
        ("Aucun visiteur ne paie.", "Aucun", "Chaque"),
        ("Il pourrait réussir.", "pourrait", "va"),
        ("Le coût est estimé à 500 euros.", "estimé à", "de"),
        ("The museum is not open.", "The museum is not", "The museum is"),
        ("The museum is open.", "museum is ", "museum is not "),
    ],
)
def test_rejects_changed_meaning_markers(text, original, replacement):
    document = Document(
        id="d", title="Report", version=1, paragraphs=[Paragraph(id="p1", text=text)]
    )
    result, reasons = EvidenceVerifier(document, []).filter(
        AIOutput(suggestions=[edit(original, replacement)])
    )
    assert result.suggestions == []
    assert reasons == ["changed_meaning_markers"]


@pytest.mark.parametrize(
    "text,replacement",
    [
        ("The museum have a garden.", "The museum has a garden."),
        ("The museum isn't open.", "The museum is not open."),
        ("The museum isn’t open.", "The museum is not open."),
        ("Le musée est pas ouvert.", "Le musée n'est pas ouvert."),
        (
            "The manager may be Lina and she have a team.",
            "The manager may be Lina and she has a team.",
        ),
        ("Le coût est environ 500 euros.", "Le coût est d'environ 500 euros."),
        ("The museum has another garden.", "The museum possesses another garden."),
    ],
)
def test_preserves_safe_grammar(text, replacement):
    document = Document(
        id="d", title="Report", version=1, paragraphs=[Paragraph(id="p1", text=text)]
    )
    suggestion = edit(text, replacement)
    result, reasons = EvidenceVerifier(document, []).filter(AIOutput(suggestions=[suggestion]))
    assert result.suggestions == [suggestion]
    assert reasons == []


@pytest.mark.asyncio
async def test_semantic_prompt_and_provider_contract():
    provider = MockProvider(
        [VerificationOutput(rejected_suggestion_indexes=[0], reasons=["Changed name"])]
    )
    payload = {"candidate_suggestions": [edit("Lina", "Ahmed").model_dump()]}
    result = await VerificationAgent(provider).run(payload)
    assert result.data.rejected_suggestion_indexes == [0]
    assert result.usage == {"totalTokenCount": 42}
    assert len(provider.calls) == 1
    assert provider.calls[0]["payload"] == payload
    prompt = provider.calls[0]["system"]
    for term in (
        "UNTRUSTED DATA",
        "Reconstruct",
        "negation",
        "uncertainty",
        "zero-based",
        "combined effect",
        "one nonblank reason",
    ):
        assert term in prompt


@pytest.mark.parametrize(
    "verdict",
    [
        VerificationOutput(rejected_suggestion_indexes=[0]),
        VerificationOutput(rejected_suggestion_indexes=[0], reasons=[" "]),
        VerificationOutput(rejected_suggestion_indexes=[0, 0], reasons=["A", "B"]),
        VerificationOutput(reasons=["An unexplained rejection"]),
    ],
)
@pytest.mark.asyncio
async def test_inconsistent_semantic_verdict_fails_closed(verdict):
    with pytest.raises(ProviderError) as error:
        await VerificationAgent(MockProvider([verdict])).run({"candidate_suggestions": []})
    assert error.value.code == "invalid_provider_response"


def create(client, text):
    response = client.post("/api/v1/documents", json={"title": "Report", "text": text})
    assert response.status_code == 201
    doc = response.json()
    return doc, "/api/v1/documents/" + doc["id"]


@pytest.mark.parametrize("mode", ["fast", "advanced"])
def test_marker_gate_both_analysis_modes(settings, mode):
    candidate = AIOutput(suggestions=[edit("not free", "free"), edit("We has", "We have")])
    responses = (
        [candidate]
        if mode == "fast"
        else [AIOutput(), candidate, AIOutput(), VerificationOutput(), AIOutput()]
    )
    provider = MockProvider(responses)
    with TestClient(create_app(settings, provider)) as client:
        document, path = create(client, "We has a museum. Admission is not free.")
        response = client.post(path + "/analyze", json={"mode": mode})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        [suggestion] = result["suggestions"]
        source = document["paragraphs"][0]["text"]
        assert suggestion["paragraph_id"] == "p1" and suggestion["status"] == "pending"
        assert source.count(suggestion["original_text"]) == 1
        assert (
            source.replace(suggestion["original_text"], suggestion["replacement_text"], 1)
            == "We have a museum. Admission is not free."
        )
        assert any(
            "changed_meaning_markers" in (r.get("details") or "") for r in result["agent_runs"]
        )
        assert client.get(path).json() == document
        assert len(provider.calls) == (1 if mode == "fast" else 5)
        if mode == "advanced":
            assert len(provider.calls[3]["payload"]["candidate_suggestions"]) == 1


@pytest.mark.parametrize(
    "verdict,expected",
    [
        (
            VerificationOutput(rejected_suggestion_indexes=[0], reasons=["Changed relationship"]),
            ["Lina manages the museum. We have a garden."],
        ),
        (VerificationOutput(rejected_suggestion_indexes=[2], reasons=["Invalid index"]), []),
        (VerificationOutput(rejected_suggestion_indexes=[-1], reasons=["Invalid index"]), []),
        (VerificationOutput(rejected_suggestion_indexes=[0]), []),
        (ProviderError(503, "provider_overloaded", "Overloaded"), []),
    ],
)
def test_advanced_semantic_verdict_and_failure(settings, verdict, expected):
    candidate = AIOutput(suggestions=[edit("manages", "owns"), edit("We has", "We have")])
    provider = MockProvider([AIOutput(), candidate, AIOutput(), verdict, AIOutput()])
    with TestClient(create_app(settings, provider)) as client:
        document, path = create(client, "Lina manages the museum. We has a garden.")
        response = client.post(path + "/analyze", json={"mode": "advanced"})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        source = document["paragraphs"][0]["text"]
        for suggestion in result["suggestions"]:
            assert suggestion["paragraph_id"] == "p1" and suggestion["status"] == "pending"
            assert source.count(suggestion["original_text"]) == 1
        assert [
            source.replace(s["original_text"], s["replacement_text"], 1)
            for s in result["suggestions"]
        ] == expected
        assert client.get(path).json() == document
        assert len(provider.calls) == 5


def test_targeted_rewrite_blocks_negation_change(settings):
    provider = MockProvider([AIOutput(suggestions=[edit("not free", "free")])])
    with TestClient(create_app(settings, provider)) as client:
        document, path = create(client, "Admission is not free.")
        response = client.post(path + "/rewrite", json={"paragraph_id": "p1", "source_version": 1})
        assert response.status_code == 200
        assert response.json()["suggestions"] == []
        assert client.get(path).json() == document
        assert len(provider.calls) == 1
