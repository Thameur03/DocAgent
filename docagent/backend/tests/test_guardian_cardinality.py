"""Task 2: preserve explicit entity counts at proposal and approval time."""

import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.cardinality import cardinality_changed
from app.agents.guardian.verification import EvidenceVerifier
from app.main import create_app
from app.models.schemas import AIOutput, Analysis, Suggestion, Summary
from evaluation.guardian_pipeline_audit import InjectedProvider
from tests.test_guardian import document, edit

GREENWAVE = (
    "The company have successfully completed several residential and industrial solar projects. "
    "Its technical teams is responsible for installation, maintenance and customer support."
)
BAD = GREENWAVE.replace("company have", "company has").replace("teams is", "team is")
GOOD = GREENWAVE.replace("company have", "company has").replace("teams is", "teams are")


@pytest.mark.parametrize(
    "before,after",
    [
        (GREENWAVE, BAD),
        ("The museum's volunteer guides is available.", "The museum's volunteer guide is available."),
        ("The manager are ready.", "The managers are ready."),
        ("The children was visiting.", "The child was visiting."),
        ("Their facilities is open.", "Their facility is open."),
        ("Their boxes is ready.", "Their box is ready."),
        ("The company bought the machines.", "The company bought the machine."),
        ("Some students passed.", "All students passed."),
        ("Several visitors left.", "One visitor left."),
        ("Only registered visitors enter.", "Registered visitors enter."),
        ("Both tickets are valid.", "The tickets are valid."),
        ("The mice are in the enclosure.", "The mouse is in the enclosure."),
        ("Les guides sont présents.", "Le guide est présent."),
        ("Plusieurs visiteurs arrivent.", "Un visiteur arrive."),
        ("The board hired her assistants.", "The board hired her assistant."),
        ("Two guides is available.", "Two guide is available."),
        ("A guide are available.", "A guides are available."),
    ],
)
def test_hard_guard_rejects_even_supported_edits(before, after):
    assert cardinality_changed(before, after)
    candidate = edit(before, after)
    verifier = EvidenceVerifier(document(before), [])
    for options in ({}, {"semantic_candidates": True}, {"approved_suggestions": {candidate.model_dump_json()}}):
        result, rejected = verifier.filter(AIOutput(suggestions=[candidate]), **options)
        assert not result.suggestions
        assert "changed_entity_cardinality" in rejected


@pytest.mark.parametrize(
    "before,after",
    [
        (GREENWAVE, GOOD),
        ("The guides is ready.", "The guides are ready."),
        ("The child are ready.", "The child is ready."),
        ("The technicians has finished.", "The technicians have finished."),
        ("The companies was founded.", "The companies were founded."),
        ("The teams reports weekly.", "The teams report weekly."),
        ("The guide walk daily.", "The guide walks daily."),
        ("The reciepts are archived.", "The receipts are archived."),
        ("A teams is available.", "A team is available."),
        ("Two box are ready.", "Two boxes are ready."),
        ("Three child are visiting.", "Three children are visiting."),
        ("The company hired 2 guide.", "The company hired 2 guides."),
        ("Les guide sont disponibles.", "Les guides sont disponibles."),
        ("Les archives reste accessibles.", "Les archives restent accessibles."),
        ("Tous les salles sont ouvertes.", "Toutes les salles sont ouvertes."),
        ("The curator thanked the donors.", "The donors were thanked by the curator."),
        ("The series was complete.", "The series is complete."),
        ("A increase of 20%", "An increase of 20%"),
    ],
)
def test_cardinality_guard_allows_safe_controls(before, after):
    assert not cardinality_changed(before, after)


def test_minimal_anchor_checked_in_full_paragraph():
    candidate = edit("teams", "team")
    result, rejected = EvidenceVerifier(document(GREENWAVE), []).filter(
        AIOutput(suggestions=[candidate]), approved_suggestions={candidate.model_dump_json()}
    )
    assert not result.suggestions and rejected == ["changed_entity_cardinality"]


@pytest.mark.parametrize("endpoint", ["fast", "advanced", "rewrite", "chat"])
@pytest.mark.parametrize("safe", [False, True])
def test_api_cardinality_guard(settings, endpoint, safe):
    settings.guardian_semantic_review = True
    candidate = edit(GREENWAVE, GOOD if safe else BAD)
    provider = InjectedProvider(AIOutput(suggestions=[candidate]), True, mode="advanced" if endpoint == "advanced" else "fast")
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Test", "text": GREENWAVE}).json()
        path = "/api/v1/documents/" + doc["id"]
        if endpoint in {"fast", "advanced"}:
            response = client.post(path + "/analyze", json={"mode": endpoint, "source_version": 1})
        elif endpoint == "rewrite":
            response = client.post(path + "/rewrite", json={"paragraph_id": "p1", "instruction": "Fix grammar", "source_version": 1})
        else:
            response = client.post(path + "/chat", json={"paragraph_id": "p1", "message": "Fix grammar", "source_version": 1})
        assert response.status_code == 200, response.text
        result = response.json()
        assert bool(result["suggestions"]) is safe
        assert bool(client.get(path + "/suggestions").json()) is safe
        assert client.get(path).json() == doc
        review_calls = [c for c in provider.calls if "review_items" in c["payload"]]
        assert bool(review_calls) is safe
        if safe:
            [suggestion] = result["suggestions"]
            response = client.patch("/api/v1/suggestions/" + suggestion["id"], json={"decision": "accepted", "expected_version": 1})
            assert response.status_code == 200, response.text
            assert client.get(path).json()["paragraphs"][0]["text"] == GOOD
            assert client.get(path + "/versions").json()[0]["text"] == GREENWAVE


def test_legacy_unsafe_proposal_cannot_be_approved(settings):
    with TestClient(create_app(settings)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Legacy", "text": GREENWAVE}).json()
        path = "/api/v1/documents/" + doc["id"]
        candidate = Suggestion(**edit(GREENWAVE, BAD).model_dump(), id="s-legacy", source_version=1)
        client.app.state.db.save_analysis("local-developer", Analysis(analysis_id="analysis-legacy", document_id=doc["id"], source_version=1, status="completed", suggestions=[candidate], findings=[], summary=Summary(), agent_runs=[]))
        response = client.patch("/api/v1/suggestions/s-legacy", json={"decision": "accepted", "expected_version": 1})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "unsafe_cardinality_change"
        assert client.get(path).json() == doc
        assert client.patch("/api/v1/suggestions/s-legacy", json={"decision": "rejected", "expected_version": 1}).status_code == 200
