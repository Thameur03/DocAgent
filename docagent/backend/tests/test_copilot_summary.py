"""TSK-010 (Copilot, C4): structured summaries.

The SummaryAgent keeps the ``Specialist.run(payload)`` interface and returns a generation
whose ``data`` is an ``AIOutput`` with a ``summary``. These tests check what the agent
guarantees deterministically; real summary quality needs an approved live evaluation.
"""

import asyncio

from fastapi.testclient import TestClient

from app.agents.copilot.summary import SummaryAgent
from app.main import create_app
from app.models.schemas import AIOutput, Evidence, FindingDraft, Summary
from tests.fakes import MockProvider

DOCUMENT = {
    "id": "doc-1",
    "title": "Museum",
    "version": 1,
    "paragraphs": [
        {"id": "p1", "text": "The museum opened in 2019."},
        {"id": "p2", "text": "The museum opened in 2020."},
    ],
}
CONFLICT = FindingDraft(
    category="contradiction",
    severity="high",
    title="Conflicting opening dates",
    explanation="Two different opening years are given.",
    evidence=[
        Evidence(paragraph_id="p1", quote="opened in 2019"),
        Evidence(paragraph_id="p2", quote="opened in 2020"),
    ],
    suggested_question="Which opening year is correct?",
)
CITATION = Evidence(paragraph_id="p1", quote="The museum opened in 2019")


def summarize(model_summary, **payload):
    provider = MockProvider([AIOutput(summary=model_summary)])
    request = {"document": DOCUMENT, "reference_passages": [], "request": ""} | payload
    generation = asyncio.run(SummaryAgent(provider).run(request))
    return generation.data.summary, provider


def test_known_findings_are_listed_as_unresolved_issues():
    summary, _ = summarize(
        Summary(overview="A museum opened.", citations=[CITATION]),
        findings=[CONFLICT.model_dump()],
    )
    assert summary.unresolved_issues == ["Conflicting opening dates"]


def test_findings_already_mentioned_are_not_repeated():
    summary, _ = summarize(
        Summary(
            overview="A museum opened.",
            unresolved_issues=["Conflicting opening dates: 2019 or 2020?"],
            citations=[CITATION],
        ),
        findings=[CONFLICT.model_dump()],
    )
    assert summary.unresolved_issues == ["Conflicting opening dates: 2019 or 2020?"]


def test_an_empty_summary_is_not_padded_with_findings():
    summary, _ = summarize(Summary(), findings=[CONFLICT.model_dump()])
    assert summary == Summary()


def test_blank_and_duplicate_entries_are_removed():
    summary, _ = summarize(
        Summary(
            overview="A museum opened.",
            key_points=["Opened in 2019.", "  ", "opened in 2019.", "Ten visitors."],
            unresolved_issues=["Opening year unclear", "Opening year unclear"],
            citations=[CITATION, CITATION],
        )
    )
    assert summary.key_points == ["Opened in 2019.", "Ten visitors."]
    assert summary.unresolved_issues == ["Opening year unclear"]
    assert summary.citations == [CITATION]


def test_document_language_is_given_to_the_model():
    french = DOCUMENT | {
        "paragraphs": [
            {"id": "p1", "text": "Le musée a ouvert en 2019 et les visiteurs sont venus."}
        ]
    }
    english = DOCUMENT | {
        "paragraphs": [{"id": "p1", "text": "The museum opened in 2019 and the visitors came."}]
    }
    _, provider = summarize(Summary(), document=french)
    assert provider.calls[0]["payload"]["document_language"] == "fr"
    _, provider = summarize(Summary(), document=english)
    assert provider.calls[0]["payload"]["document_language"] == "en"


def test_verified_findings_survive_the_item_limit():
    model_issues = [f"Open question {n}" for n in range(30)]
    summary, _ = summarize(
        Summary(overview="A museum opened.", unresolved_issues=model_issues, citations=[CITATION]),
        findings=[CONFLICT.model_dump()],
    )
    assert len(summary.unresolved_issues) == 30
    assert summary.unresolved_issues[0] == "Conflicting opening dates"


def test_a_title_inside_another_word_is_not_a_mention():
    date = CONFLICT.model_dump() | {"title": "Date"}
    summary, _ = summarize(
        Summary(
            overview="A museum opened.", unresolved_issues=["Update pending"], citations=[CITATION]
        ),
        findings=[date],
    )
    assert summary.unresolved_issues == ["Date", "Update pending"]


def test_short_french_text_is_detected_and_unclear_text_is_left_open():
    short_french = DOCUMENT | {"paragraphs": [{"id": "p1", "text": "Il a un an à Paris."}]}
    _, provider = summarize(Summary(), document=short_french)
    assert provider.calls[0]["payload"]["document_language"] == "fr"
    heading_only = DOCUMENT | {"paragraphs": [{"id": "p1", "text": "Budget 2021"}]}
    _, provider = summarize(Summary(), document=heading_only)
    assert "document_language" not in provider.calls[0]["payload"]


def test_advanced_analysis_summary_reports_the_detected_contradiction(settings):
    provider = MockProvider(
        [
            AIOutput(),  # analysis
            AIOutput(),  # correction
            AIOutput(findings=[CONFLICT]),  # coherence
            AIOutput(summary=Summary(overview="A museum opened.", citations=[CITATION])),
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={
                "title": "Museum",
                "text": "The museum opened in 2019.\nThe museum opened in 2020.",
            },
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        response = client.post(base + "/analyze", json={"mode": "advanced"})
    assert response.status_code == 200
    assert response.json()["summary"]["unresolved_issues"] == ["Conflicting opening dates"]


# --- Targeted summaries (integrated-review finding I-5) ----------------------------------


def test_targeted_summary_only_sends_the_target_paragraph():
    _, provider = summarize(Summary(), target_paragraph_id="p2")
    sent = provider.calls[0]["payload"]
    assert sent["document"]["paragraphs"] == [{"id": "p2", "text": "The museum opened in 2020."}]
    assert sent["target_paragraph_id"] == "p2"


def test_untargeted_or_unknown_target_summarizes_the_whole_document():
    for target in (None, "p9"):
        _, provider = summarize(Summary(), target_paragraph_id=target)
        assert provider.calls[0]["payload"]["document"]["paragraphs"] == DOCUMENT["paragraphs"]


def test_language_of_a_targeted_summary_comes_from_the_whole_document():
    document = DOCUMENT | {
        "paragraphs": [
            {"id": "p1", "text": "Le musée a ouvert en 2019 et les visiteurs sont venus."},
            {"id": "p2", "text": "Budget 2021"},
        ]
    }
    _, provider = summarize(Summary(), document=document, target_paragraph_id="p2")
    assert provider.calls[0]["payload"]["document_language"] == "fr"


def test_summary_endpoint_without_target_sends_the_whole_document(settings):
    provider = MockProvider([AIOutput(summary=Summary(overview="A museum.", citations=[CITATION]))])
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={
                "title": "Museum",
                "text": "The museum opened in 2019.\nThe museum opened in 2020.",
            },
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        assert client.post(base + "/summary").status_code == 200
    assert [p["id"] for p in provider.calls[0]["payload"]["document"]["paragraphs"]] == [
        "p1",
        "p2",
    ]


def test_chat_summary_of_one_paragraph_is_scoped_to_it(settings):
    provider = MockProvider(
        [
            AIOutput(
                summary=Summary(
                    overview="The museum opened in 2020.",
                    citations=[Evidence(paragraph_id="p2", quote="The museum opened in 2020")],
                )
            )
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={
                "title": "Museum",
                "text": "The museum opened in 2019.\nThe museum opened in 2020.",
            },
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        response = client.post(base + "/chat", json={"message": "Summarize paragraph 2"})
    assert response.status_code == 200
    assert [p["id"] for p in provider.calls[0]["payload"]["document"]["paragraphs"]] == ["p2"]
