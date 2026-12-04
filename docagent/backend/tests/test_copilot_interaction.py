"""Copilot: InteractionAgent (chat answers and edits proposed from chat).

Integrated-review finding I-1: an edit request the router leaves to the interaction agent
("Make paragraph 2 more formal") must not fail with 502 just because the proposal has no
citation. When every proposed edit would pass evidence verification, the agent cites the
exact text the edits change and answers with the same fixed, non-factual sentence the
rewrite path uses, so no model claim is ever "verified" by a citation the system added.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.interaction import PROPOSAL_ANSWER, InteractionAgent
from app.main import create_app
from app.models.schemas import AIOutput, Evidence, SuggestionDraft
from tests.fakes import MockProvider

TEXT = "Budget report for 2024.\nThe team have three members. The crew have offices."
DOCUMENT = {
    "id": "doc-1",
    "title": "Report",
    "version": 1,
    "paragraphs": [
        {"id": "p1", "text": "Budget report for 2024."},
        {"id": "p2", "text": "The team have three members. The crew have offices."},
    ],
}


def edit(original, replacement, paragraph_id="p2"):
    return SuggestionDraft(
        paragraph_id=paragraph_id,
        original_text=original,
        replacement_text=replacement,
        reason="Test reason",
        category="grammar",
    )


EDIT = edit("The team have", "The team has")


def answer(output, target="p2"):
    provider = MockProvider([output])
    payload = {
        "document": DOCUMENT,
        "reference_passages": [],
        "request": "Make paragraph 2 more formal",
        "target_paragraph_id": target,
    }
    return asyncio.run(InteractionAgent(provider).run(payload)).data


def test_proposed_edits_cite_the_changed_text_with_a_fixed_answer():
    data = answer(AIOutput(answer="I proposed an edit.", suggestions=[EDIT]))
    assert data.citations == [Evidence(paragraph_id="p2", quote="The team have")]
    assert data.answer == PROPOSAL_ANSWER


def test_an_uncited_factual_claim_is_not_passed_off_as_verified():
    data = answer(
        AIOutput(
            answer="The budget is 5 million euros. I also proposed an edit.", suggestions=[EDIT]
        )
    )
    assert data.answer == PROPOSAL_ANSWER


def test_an_empty_model_answer_gets_the_fixed_answer():
    data = answer(AIOutput(suggestions=[EDIT]))
    assert data.answer == PROPOSAL_ANSWER


def test_existing_citations_and_answer_are_kept_as_given():
    cited = Evidence(paragraph_id="p1", quote="Budget report")
    data = answer(AIOutput(answer="Here is an edit.", suggestions=[EDIT], citations=[cited]))
    assert (data.answer, data.citations) == ("Here is an edit.", [cited])


@pytest.mark.parametrize(
    ("suggestion", "target"),
    [
        (edit("The team hve", "The team have"), "p2"),  # anchor not in the paragraph
        (edit("Budget report", "Budget summary", "p1"), "p2"),  # outside the target
        (edit("have", "has"), "p2"),  # anchor occurs twice
        (edit("for 2024", "for 2025", "p1"), None),  # changes a number
        (edit("The team have", "The team have"), "p2"),  # no change
    ],
)
def test_no_citation_is_added_for_edits_the_verifier_would_reject(suggestion, target):
    output = AIOutput(answer="I proposed an edit.", suggestions=[EDIT, suggestion])
    data = answer(output, target=target)
    assert (data.answer, data.citations) == ("I proposed an edit.", [])


def chat(settings, message, output):
    provider = MockProvider([output])
    with TestClient(create_app(settings, provider)) as client:
        created = client.post("/api/v1/documents", json={"title": "Report", "text": TEXT})
        base = f"/api/v1/documents/{created.json()['id']}"
        return client.post(base + "/chat", json={"message": message})


def test_chat_edit_request_outside_the_router_vocabulary_returns_the_proposal(settings):
    response = chat(
        settings,
        "Make paragraph 2 more formal",
        AIOutput(answer="I proposed an edit.", suggestions=[EDIT]),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == PROPOSAL_ANSWER
    assert [(s["original_text"], s["status"]) for s in body["suggestions"]] == [
        ("The team have", "pending")
    ]
    assert body["citations"] == [
        {"paragraph_id": "p2", "quote": "The team have", "reference_document_id": None}
    ]


def test_chat_never_describes_an_edit_that_was_rejected(settings):
    rejected = edit("Budget report", "Budget summary", "p1")  # outside the requested p2
    response = chat(
        settings,
        "Make paragraph 2 more formal",
        AIOutput(answer="I proposed a more formal wording.", suggestions=[rejected]),
    )
    assert response.status_code == 502


def test_abstention_with_a_proposed_edit_keeps_the_abstention(settings):
    response = chat(
        settings,
        "Who approved paragraph 2?",
        AIOutput(answer="Unknown.", insufficient_evidence=True, suggestions=[EDIT]),
    )
    assert response.status_code == 200
    body = response.json()
    assert "do not contain enough evidence" in body["answer"]
    assert body["citations"] == []
