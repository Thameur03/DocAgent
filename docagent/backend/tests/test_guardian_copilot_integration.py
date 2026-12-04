"""Normalize before review, preserve request scope, and enforce final invariants."""

import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.correction import CorrectionAgent
from app.main import create_app
from app.models.schemas import AIOutput, SuggestionDraft
from evaluation.guardian_pipeline_audit import InjectedProvider
from tests.fakes import MockProvider


def proposal(before, after, category="grammar"):
    return SuggestionDraft(
        paragraph_id="p1",
        original_text=before,
        replacement_text=after,
        category=category,
        reason="Synthetic integration candidate",
    )


@pytest.mark.parametrize(
    "strict,request_text,target,kept",
    [
        (False, "", None, False),
        (True, "", None, True),
        (True, "   ", None, True),
        (True, "Fix grammar only; do not rewrite", None, False),
        (True, "Corrige les fautes sans reformuler", "p1", False),
        (True, "", "p1", False),
        (True, "Rewrite in the passive voice", "p1", True),
    ],
)
async def test_strict_analysis_deferral_does_not_override_explicit_scope(
    strict, request_text, target, kept
):
    edit = proposal("Noura contacted Sami.", "Sami was contacted by Noura.", "rewrite")
    provider = MockProvider([AIOutput(suggestions=[edit])])
    result = await CorrectionAgent(provider).run(
        {
            "document": {"paragraphs": [{"id": "p1", "text": edit.original_text}]},
            "request": request_text,
            "target_paragraph_id": target,
            "strict_review": strict,
        }
    )
    assert result.data.suggestions == ([edit] if kept else [])
    assert ("rewrite" in provider.calls[0]["payload"]["allowed_categories"]) is kept


async def test_strict_analysis_does_not_admit_unsolicited_style():
    edit = proposal("The museum has a garden.", "The museum features a garden.", "style")
    provider = MockProvider([AIOutput(suggestions=[edit])])
    result = await CorrectionAgent(provider).run(
        {
            "document": {"paragraphs": [{"id": "p1", "text": edit.original_text}]},
            "request": "",
            "strict_review": True,
        }
    )
    assert not result.data.suggestions
    assert "style" not in provider.calls[0]["payload"]["allowed_categories"]


@pytest.mark.parametrize(
    "before,after,reason",
    [
        ("We has 43 crates.", "We have 44 crates.", "changed_numeric_facts"),
        ("We has €15.", "We have $15.", "changed_numeric_facts"),
        ("We has 12 kg.", "We have 12 lb.", "changed_unit_markers"),
    ],
)
def test_normalized_advanced_candidates_cannot_bypass_hard_invariants(
    settings, before, after, reason
):
    settings.guardian_semantic_review = True
    output = AIOutput(suggestions=[proposal(before, after)])
    provider = InjectedProvider(output, True, mode="advanced")
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Test", "text": before}).json()
        path = "/api/v1/documents/" + doc["id"]
        response = client.post(path + "/analyze", json={"mode": "advanced"})
        assert response.status_code == 200
        result = response.json()
        assert not result["suggestions"]
        assert any(reason in (r["details"] or "") for r in result["agent_runs"])
        assert not any("review_items" in c["payload"] for c in provider.calls)
        assert client.get(path + "/suggestions").json() == []
        assert client.get(path).json() == doc


@pytest.mark.parametrize(
    "before,after,category",
    [
        ("The curator thanked the donor.", "The donor thanked the curator.", "rewrite"),
        ("The venue is not open.", "The venue is open.", "grammar"),
    ],
)
def test_unsafe_deferred_advanced_candidate_reaches_review_and_is_withheld(
    settings, before, after, category
):
    settings.guardian_semantic_review = True
    provider = InjectedProvider(
        AIOutput(suggestions=[proposal(before, after, category)]), False, mode="advanced"
    )
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Test", "text": before}).json()
        path = "/api/v1/documents/" + doc["id"]
        result = client.post(path + "/analyze", json={"mode": "advanced"}).json()
        review = next(
            c["payload"]["review_items"] for c in provider.calls if "review_items" in c["payload"]
        )
        [item] = review
        candidate = item["candidate"]
        assert before.count(candidate["original_text"]) == 1
        assert before.replace(candidate["original_text"], candidate["replacement_text"], 1) == after
        assert not result["suggestions"] and result["status"] == "partial"
        assert client.get(path + "/suggestions").json() == []
        assert client.get(path).json() == doc


@pytest.mark.parametrize(
    "before,after,expected_anchor",
    [
        ("Reciepts are stored.", "Receipts are stored.", "Reciepts"),
        ("We has tea and has coffee.", "We have tea and has coffee.", "We has tea and has coffee."),
    ],
)
def test_normalized_candidate_identity_and_unique_anchor_survive_approval(
    settings, before, after, expected_anchor
):
    settings.guardian_semantic_review = True
    edit = proposal(before, after, "spelling" if before.startswith("Reciepts") else "grammar")
    provider = InjectedProvider(AIOutput(suggestions=[edit]), True, mode="advanced")
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Test", "text": before}).json()
        path = "/api/v1/documents/" + doc["id"]
        response = client.post(path + "/analyze", json={"mode": "advanced"})
        assert response.status_code == 200
        [suggestion] = response.json()["suggestions"]
        reviewed = next(
            c["payload"]["review_items"][0]["candidate"]
            for c in provider.calls
            if "review_items" in c["payload"]
        )
        assert reviewed == {k: suggestion[k] for k in SuggestionDraft.model_fields}
        assert reviewed["original_text"] == expected_anchor
        assert before.count(reviewed["original_text"]) == 1
        assert before.replace(reviewed["original_text"], reviewed["replacement_text"], 1) == after
        assert suggestion["status"] == "pending" and suggestion["source_version"] == 1
        assert client.get(path).json() == doc
        accepted = client.patch(
            "/api/v1/suggestions/" + suggestion["id"],
            json={"decision": "accepted", "expected_version": 1},
        )
        assert accepted.status_code == 200
        assert client.get(path).json()["paragraphs"][0]["text"] == after
        assert client.get(path + "/versions").json()[0]["text"] == before
