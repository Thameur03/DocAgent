"""TSK-008 (Copilot): natural-language intent router.

Routing contract: ``InteractionRouter().route(message, paragraph_id)`` returns
``(task, target)`` with task in {analysis, summary, rewrite, interaction}.
Expected values below are hand-derived from the intended semantics.
"""

import unicodedata

import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.interaction import InteractionRouter
from app.main import create_app
from app.models.schemas import AIOutput, Evidence, Summary
from tests.fakes import MockProvider


@pytest.mark.parametrize(
    ("message", "paragraph_id", "expected"),
    [
        # Plain commands, English and French.
        ("Summarize this document", None, ("summary", None)),
        ("Résume ce document", None, ("summary", None)),
        ("Analyze the document", None, ("analysis", None)),
        ("Analyse ce document", None, ("analysis", None)),
        ("Correct paragraph 3", None, ("rewrite", "p3")),
        ("Corrige le paragraphe 2", None, ("rewrite", "p2")),
        ("Can you summarize paragraph 2?", None, ("summary", "p2")),
        ("Please correct p1", None, ("rewrite", "p1")),
        # Simple fact questions.
        ("Who is the manager?", None, ("interaction", None)),
        ("Quelle est la date d'ouverture ?", None, ("interaction", None)),
    ],
)
def test_router_commands_and_questions(message, paragraph_id, expected):
    assert InteractionRouter().route(message, paragraph_id) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Do not summarize; who is the manager?", ("interaction", None)),
        ("Don't summarize it. What is the budget?", ("interaction", None)),
        ("Ne résume pas, qui est le responsable ?", ("interaction", None)),
        ("N'analyse pas ce document. Quelle est la date ?", ("interaction", None)),
        ("Never analyze anything, just tell me the date", ("interaction", None)),
        ("Don't rewrite paragraph 2, just summarize it", ("summary", "p2")),
        ("Ne corrige pas le paragraphe 2, résume-le", ("summary", "p2")),
    ],
)
def test_router_negated_requests_are_not_executed(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Does the document include a summary?", ("interaction", None)),
        ("What does the analysis section say?", ("interaction", None)),
        ("Qui a écrit le résumé ?", ("interaction", None)),
        ("Where is the summary of costs?", ("interaction", None)),
    ],
)
def test_router_questions_mentioning_task_words_are_questions(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Fix the grammar in p4", ("rewrite", "p4")),
        ("Rephrase paragraph 2", ("rewrite", "p2")),
        ("Reword para 5", ("rewrite", "p5")),
        ("Simplifie le paragraphe 3", ("rewrite", "p3")),
        ("Réécris le §2", ("rewrite", "p2")),
        ("Proofread paragraph #6", ("rewrite", "p6")),
    ],
)
def test_router_rewrite_verbs_and_paragraph_references(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Two different operations requested: do neither silently.
        ("Summarize the document and correct paragraph 2", ("interaction", "p2")),
        ("Analyse le document puis résume-le", ("interaction", None)),
        # Two different paragraphs: no single rewrite target.
        ("Correct paragraph 2 and paragraph 3", ("interaction", None)),
        ("Compare paragraph 2 and paragraph 3", ("interaction", None)),
        # Edit request without a paragraph stays a conversation (no document-wide rewrite).
        ("Correct the grammar", ("interaction", None)),
    ],
)
def test_router_ambiguous_requests_fall_back_to_interaction(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "paragraph_id", "expected"),
    [
        ("Correct paragraph 3", "p1", ("rewrite", "p1")),
        ("Do not summarize; correct this paragraph", "p2", ("rewrite", "p2")),
        ("Who wrote this?", "p4", ("interaction", "p4")),
    ],
)
def test_router_explicit_paragraph_id_takes_precedence(message, paragraph_id, expected):
    assert InteractionRouter().route(message, paragraph_id) == expected


# --- Regressions found in code review (Gate 2) -------------------------------------------


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Bare pN is not a paragraph reference in ordinary text (percentiles, versions).
        ("What does P50 mean?", ("interaction", None)),
        ("Explain the p95 latency figure", ("interaction", None)),
        ("Quelle est la valeur de p95 ?", ("interaction", None)),
    ],
)
def test_router_bare_p_number_is_only_a_target_in_commands(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Nouns and adjectives sharing a stem with a task verb are not commands.
        ("In the analysis section, what is the conclusion?", ("interaction", None)),
        ("List the analysts named in the report", ("interaction", None)),
        ("Name the auditors mentioned in the document", ("interaction", None)),
        ("List the improvements proposed in paragraph 2", ("interaction", "p2")),
        ("Show the fixed costs in paragraph 4", ("interaction", "p4")),
    ],
)
def test_router_task_nouns_do_not_trigger_tasks(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # The leading verb is the command; task words in its object are not extra intents.
        ("Correct the summary in paragraph 1", ("rewrite", "p1")),
        ("Improve the analysis in paragraph 4", ("rewrite", "p4")),
        ("Simplifie l'analyse du paragraphe 3", ("rewrite", "p3")),
        ("Rewrite paragraph 2 to make it a short summary", ("rewrite", "p2")),
        ("Correct paragraph 2: the summary says 2019", ("rewrite", "p2")),
        ("Summarize the analysis section", ("summary", None)),
        ("Résume l'analyse financière", ("summary", None)),
        ("Analyze the summary", ("analysis", None)),
        ("Give me a short summary of the document", ("summary", None)),
        ("Fais un résumé du document", ("summary", None)),
    ],
)
def test_router_leading_verb_decides_the_task(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("According to the summary, who is the manager?", ("interaction", None)),
        ("Dans le résumé, qui est le responsable ?", ("interaction", None)),
        ("Based on the audit, what is the total cost?", ("interaction", None)),
        ("Y a-t-il un résumé ?", ("interaction", None)),
        ("Le document contient-il une synthèse ?", ("interaction", None)),
        ("Le paragraphe 2 est-il correct ?", ("interaction", "p2")),
        ("Paragraph 2 is correct, right?", ("interaction", "p2")),
        ("What, in paragraph 2, should be corrected?", ("interaction", "p2")),
        ("Tell me who wrote the summary", ("interaction", None)),
        ("Dis-moi qui a écrit le résumé", ("interaction", None)),
        # Requests phrased as questions are still requests.
        ("Est-ce que tu peux résumer ce document ?", ("summary", None)),
        ("Est-ce que vous pouvez corriger le paragraphe 2 ?", ("rewrite", "p2")),
        ("Is it possible to summarize this document?", ("summary", None)),
        ("Could you please rephrase paragraph 3?", ("rewrite", "p3")),
    ],
)
def test_router_detects_questions_and_question_shaped_requests(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # A question plus a command must not silently drop the question.
        ("Summarize the document. Who is the manager?", ("interaction", None)),
        ("Who is the manager? Also summarize the document.", ("interaction", None)),
    ],
)
def test_router_question_with_command_falls_back(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Excluded paragraphs are not targets.
        ("Summarize the document, not paragraph 2", ("summary", None)),
        ("Summarize paragraph 2 but not paragraph 3", ("summary", "p2")),
        ("Don't touch paragraph 3; fix paragraph 2", ("rewrite", "p2")),
        # Several paragraphs in one reference are several targets.
        ("Correct paragraph 2 and 3", ("interaction", None)),
        ("Rewrite paragraphs 2-3", ("interaction", None)),
    ],
)
def test_router_target_extraction_respects_exclusions_and_lists(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Negation scope: these negations do not cancel the command that follows.
        ("Ensure no typos remain and correct paragraph 2", ("rewrite", "p2")),
        ("N'hésite pas à corriger le paragraphe 2", ("rewrite", "p2")),
        ("Don't forget to summarize the document", ("summary", None)),
        ("Stop being vague and summarize the document", ("summary", None)),
        ("Instead of analyzing it, summarize the document", ("summary", None)),
        ("Don’t summarize; who is the manager?", ("interaction", None)),
        # Decomposed (NFD) accents are the same text.
        (unicodedata.normalize("NFD", "Résume ce document"), ("summary", None)),
        ("Do a summary of the document", ("summary", None)),
    ],
)
def test_router_negation_scope_and_text_normalization(message, expected):
    assert InteractionRouter().route(message) == expected


# --- Regressions found in code review round 2 ---------------------------------------------


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # A bare token such as "P95" is only a paragraph right after the verb or a preposition.
        ("Summarize the P95 latency section", ("summary", None)),
        ("Analyze the P99 latency", ("analysis", None)),
        ("Rewrite the sentence about P90 latency", ("interaction", None)),
        ("Fix the P50 value in paragraph 2", ("rewrite", "p2")),
        ("Correct the P95 figure in paragraph 3", ("rewrite", "p3")),
        ("Corrige le p2", ("rewrite", "p2")),
    ],
)
def test_router_bare_tokens_inside_commands(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Counts after a paragraph number are not more paragraphs.
        ("Summarize paragraph 2 to 3 lines", ("summary", "p2")),
        ("Simplify paragraph 3 to 2 sentences", ("rewrite", "p3")),
        ("Rewrite paragraph 2 to 100 words", ("rewrite", "p2")),
        ("Simplifie le paragraphe 2 à 3 phrases", ("rewrite", "p2")),
        ("Fix paragraph 3 - 2 typos remain", ("rewrite", "p3")),
        ("Correct paragraph 2, 15 is wrong", ("rewrite", "p2")),
        ("Correct paragraph 2 and 12 other typos", ("rewrite", "p2")),
        # Several paragraphs cannot be one summary target either.
        ("Summarize paragraph 2 & 3", ("interaction", None)),
        ("Summarize paragraphs 2-3", ("interaction", None)),
        ("Summarize p3 and p4", ("interaction", None)),
        ("Correct paragraph 2 or 3", ("interaction", None)),
    ],
)
def test_router_paragraph_lists_versus_counts(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Reformulate paragraph 2", ("rewrite", "p2")),
        ("Peux-tu me résumer le document ?", ("summary", None)),
        ("Pouvez-vous me corriger le paragraphe 2 ?", ("rewrite", "p2")),
        ("J'aimerais que tu corriges le paragraphe 2", ("rewrite", "p2")),
        ("Je veux que tu résumes le document", ("summary", None)),
        ("Could you quickly summarize the document?", ("summary", None)),
        ("Only fix paragraph 2", ("rewrite", "p2")),
        ("Only correct paragraph 2, nothing else", ("rewrite", "p2")),
        ("Let's summarize the document", ("summary", None)),
        ("Hi can you summarize the document", ("summary", None)),
        ("Summary please", ("summary", None)),
        ("Résumé du document", ("summary", None)),
        ("Un résumé svp", ("summary", None)),
        ("A short summary of paragraph 3, please", ("summary", "p3")),
        ("I want a summary of the document", ("summary", None)),
        ("Je voudrais un résumé du document", ("summary", None)),
        ("Voulez-vous corriger le paragraphe 2 ?", ("rewrite", "p2")),
        ("Synthesize the document", ("summary", None)),
        ("Shorten paragraph 2", ("rewrite", "p2")),
        # Statements about an existing summary are not requests for one.
        ("The summary of costs is wrong", ("interaction", None)),
        ("Le résumé est trop long", ("interaction", None)),
    ],
)
def test_router_common_request_phrasings(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # English "-on" compounds are not French inversion questions.
        ("Summarize the add-on section", ("summary", None)),
        ("Rewrite the hands-on part of paragraph 3", ("rewrite", "p3")),
        ("Fix the follow-on study description in paragraph 2", ("rewrite", "p2")),
        ("Peut-on résumer ce document ?", ("summary", None)),
        ("Que dit-on du budget ?", ("interaction", None)),
        # A trailing "?" on a plain command does not make it a question.
        ("Summarize the document?", ("summary", None)),
        ("Please fix paragraph 2?", ("rewrite", "p2")),
        ("Summarize the document, could you?", ("summary", None)),
    ],
)
def test_router_question_detection_edge_cases(message, expected):
    assert InteractionRouter().route(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # A negation only excludes a paragraph it governs directly.
        ("Not sure about paragraph 2, please fix it", ("rewrite", "p2")),
        ("Not happy with paragraph 2, please fix it", ("rewrite", "p2")),
        ("No typos should remain in paragraph 2, fix them", ("rewrite", "p2")),
        ("Fix the typo in paragraph 2 and don't touch paragraph 3", ("rewrite", "p2")),
        ("Corrige le paragraphe 2 mais ne touche pas au paragraphe 3", ("rewrite", "p2")),
        # An information request joined to a command is not dropped.
        ("Can you summarize the document and tell me who the manager is?", ("interaction", None)),
        ("Explain paragraph 2 and fix it", ("interaction", "p2")),
        # "the" + summary refers to existing content, not a request for a new summary.
        ("Give me the summary table from paragraph 3", ("interaction", "p3")),
    ],
)
def test_router_exclusions_and_embedded_requests(message, expected):
    assert InteractionRouter().route(message) == expected


def test_chat_percentile_inside_command_is_not_a_missing_paragraph(settings):
    provider = MockProvider(
        [
            AIOutput(
                summary=Summary(
                    overview="P95 latency is 90 ms.",
                    citations=[Evidence(paragraph_id="p2", quote="P95 latency is 90 ms")],
                )
            )
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={"title": "Perf", "text": "P50 latency is 20 ms.\nP95 latency is 90 ms."},
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        response = client.post(
            base + "/chat", json={"message": "Summarize the P95 latency section"}
        )
    assert response.status_code == 200
    assert response.json()["answer"] == "P95 latency is 90 ms."


def test_chat_percentile_question_is_not_a_missing_paragraph(settings):
    provider = MockProvider(
        [
            AIOutput(
                answer="P50 is the median latency.",
                citations=[Evidence(paragraph_id="p1", quote="P50 latency is 20 ms")],
            )
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={"title": "Perf", "text": "P50 latency is 20 ms.\nP95 latency is 90 ms."},
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        response = client.post(base + "/chat", json={"message": "What does P50 mean?"})
    assert response.status_code == 200
    assert response.json()["answer"] == "P50 is the median latency."


def test_chat_negated_summary_question_is_answered_not_summarized(settings):
    answer = AIOutput(
        answer="The manager is Alice.",
        citations=[Evidence(paragraph_id="p1", quote="The manager is Alice")],
    )
    provider = MockProvider([answer])
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents",
            json={"title": "Report", "text": "The manager is Alice.\nThe museum opened in 2020."},
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        response = client.post(
            base + "/chat",
            json={"message": "Do not summarize; who is the manager?", "source_version": 1},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "The manager is Alice."
    assert body["citations"] == [
        {"paragraph_id": "p1", "quote": "The manager is Alice", "reference_document_id": None}
    ]
    assert body["suggestions"] == []
