"""Copilot (handoff C1): CorrectionAgent.

The agent keeps the ``Specialist.run(payload)`` interface. These tests check the
deterministic guarantees around the model call (minimal anchors, edit scope, payload
hints) and that its suggestions still pass the evidence verifier and human approval.
Real correction quality needs an approved live evaluation.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.correction import CorrectionAgent
from app.main import create_app
from app.models.schemas import AIOutput, SuggestionDraft, VerificationOutput
from tests.fakes import MockProvider


def suggestion(original, replacement, category="grammar", paragraph_id="p1"):
    return SuggestionDraft(
        paragraph_id=paragraph_id,
        original_text=original,
        replacement_text=replacement,
        reason="Test reason",
        category=category,
    )


def correct(paragraph, *suggestions, request="Correct paragraph 1"):
    provider = MockProvider([AIOutput(suggestions=list(suggestions))])
    payload = {
        "document": {
            "id": "doc-1",
            "title": "Report",
            "version": 1,
            "paragraphs": [{"id": "p1", "text": paragraph}],
        },
        "reference_passages": [],
        "request": request,
        "target_paragraph_id": "p1",
    }
    generation = asyncio.run(CorrectionAgent(provider).run(payload))
    edits = [(s.original_text, s.replacement_text) for s in generation.data.suggestions]
    return edits, provider.calls[0]["payload"]


def create(client, text):
    response = client.post("/api/v1/documents", json={"title": "Report", "text": text})
    assert response.status_code == 201
    return f"/api/v1/documents/{response.json()['id']}"


# --- Minimal, uniquely anchored edits ---------------------------------------------------


@pytest.mark.parametrize(
    ("paragraph", "fix", "expected"),
    [
        (
            "We has 10 visitors today.",
            suggestion("We has 10 visitors today.", "We have 10 visitors today."),
            ("has", "have"),
        ),
        (
            "The visitors was satisfied.",
            suggestion("visitors was satisfied", "visitors were satisfied"),
            ("was", "were"),
        ),
        # A change inside a word keeps the whole word.
        (
            "Please recieve the package.",
            suggestion("recieve the package", "receive the package", "spelling"),
            ("recieve", "receive"),
        ),
        (
            "Le musée a ouvert ses porte hier.",
            suggestion("ses porte hier", "ses portes hier"),
            ("porte", "portes"),
        ),
    ],
)
def test_long_anchors_are_trimmed_to_the_changed_words(paragraph, fix, expected):
    edits, _ = correct(paragraph, fix)
    assert edits == [expected]


@pytest.mark.parametrize(
    ("paragraph", "original", "replacement"),
    [
        # "has" alone is not unique in the paragraph: keep the model's unique anchor.
        ("We has 10 visitors and has 3 staff.", "We has 10 visitors", "We have 10 visitors"),
        # Trimming would leave an empty replacement (a deletion): keep the anchor.
        ("Hello,, world.", "Hello,, world", "Hello, world"),
    ],
)
def test_anchor_is_kept_when_trimming_would_be_unsafe(paragraph, original, replacement):
    edits, _ = correct(paragraph, suggestion(original, replacement))
    assert edits == [(original, replacement)]


def test_trimmed_suggestion_passes_verification_and_approval(settings):
    provider = MockProvider(
        [
            AIOutput(
                suggestions=[suggestion("We has 10 visitors today.", "We have 10 visitors today.")]
            )
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client, "We has 10 visitors today.\nThe owner is Alice.")
        response = client.post(base + "/rewrite", json={"paragraph_id": "p1", "source_version": 1})
        assert response.status_code == 200
        [proposed] = response.json()["suggestions"]
        assert (proposed["original_text"], proposed["replacement_text"]) == ("has", "have")
        decided = client.patch(
            f"/api/v1/suggestions/{proposed['id']}",
            json={"decision": "accepted", "expected_version": 1},
        )
        assert decided.status_code == 200
        paragraphs = client.get(base).json()["paragraphs"]
    assert paragraphs[0]["text"] == "We have 10 visitors today."
    assert paragraphs[1]["text"] == "The owner is Alice."


# --- Edit scope follows the request ------------------------------------------------------

GRAMMAR = suggestion("We has", "We have", "grammar")
STYLE = suggestion("visitors today", "visitors this day", "style")
REWRITE = suggestion("We has 10 visitors today.", "Ten people visited us today.", "rewrite")
GRAMMAR_EDIT = ("has", "have")
STYLE_EDIT = ("today", "this day")


@pytest.mark.parametrize(
    ("request_text", "allowed", "kept"),
    [
        ("Fix the grammar in paragraph 1", ["grammar", "spelling"], [GRAMMAR_EDIT]),
        ("Corrige les fautes du paragraphe 1", ["grammar", "spelling"], [GRAMMAR_EDIT]),
        # The default /rewrite instruction: a clarity request may reformulate.
        (
            "Improve clarity and grammar, preserving all facts.",
            ["grammar", "rewrite", "spelling", "style"],
            [GRAMMAR_EDIT, STYLE_EDIT],
        ),
        (
            "Simplify paragraph 1",
            ["grammar", "rewrite", "spelling", "style"],
            [GRAMMAR_EDIT, STYLE_EDIT],
        ),
        # An instruction we cannot classify does not restrict the model.
        (
            "Make paragraph 1 sound more formal",
            ["grammar", "rewrite", "spelling", "style"],
            [GRAMMAR_EDIT, STYLE_EDIT],
        ),
    ],
)
def test_edit_categories_follow_the_request(request_text, allowed, kept):
    edits, payload = correct("We has 10 visitors today.", GRAMMAR, STYLE, request=request_text)
    assert payload["allowed_categories"] == allowed
    assert edits == kept


def test_rewrite_request_keeps_a_full_reformulation():
    # A reformulation is reviewed as a whole sentence, so it is not trimmed.
    edits, _ = correct("We has 10 visitors today.", REWRITE, request="Rewrite paragraph 1")
    assert edits == [("We has 10 visitors today.", "Ten people visited us today.")]


def test_default_rewrite_instruction_keeps_a_reformulation():
    reformulation = suggestion(
        "The results, which were obtained by the team, are good.",
        "The team's results are good.",
        "rewrite",
    )
    edits, _ = correct(
        "The results, which were obtained by the team, are good.",
        reformulation,
        request="Improve clarity and grammar, preserving all facts.",
    )
    assert edits == [
        ("The results, which were obtained by the team, are good.", "The team's results are good.")
    ]


@pytest.mark.parametrize(
    ("request_text", "allowed"),
    [
        ("don't rewrite, just fix typos", ["grammar", "spelling"]),
        ("Fix typos without rephrasing", ["grammar", "spelling"]),
        ("Ne réécris pas, corrige seulement les fautes", ["grammar", "spelling"]),
        ("Corrige les fautes sans reformuler", ["grammar", "spelling"]),
        # The French possessive "ton" and "clearly" are not style requests.
        ("Corrige les fautes de ton texte", ["grammar", "spelling"]),
        ("Can you fix the grammar? It is clearly wrong", ["grammar", "spelling"]),
    ],
)
def test_negated_or_incidental_words_do_not_widen_the_scope(request_text, allowed):
    _, payload = correct("We has 10 visitors today.", request=request_text)
    assert payload["allowed_categories"] == allowed


def test_small_fix_with_an_out_of_scope_label_is_relabelled_not_dropped():
    mislabelled = suggestion("We has 10 visitors today.", "We have 10 visitors today.", "rewrite")
    provider = MockProvider([AIOutput(suggestions=[mislabelled])])
    payload = {
        "document": {
            "id": "doc-1",
            "title": "Report",
            "version": 1,
            "paragraphs": [{"id": "p1", "text": "We has 10 visitors today."}],
        },
        "reference_passages": [],
        "request": "Fix the grammar in paragraph 1",
        "target_paragraph_id": "p1",
    }
    [kept] = asyncio.run(CorrectionAgent(provider).run(payload)).data.suggestions
    assert (kept.original_text, kept.replacement_text, kept.category) == ("has", "have", "grammar")


def test_large_change_with_an_out_of_scope_label_is_dropped():
    edits, _ = correct(
        "We has 10 visitors today.", REWRITE, request="Fix the grammar in paragraph 1"
    )
    assert edits == []


def test_duplicate_suggestions_after_trimming_are_sent_once():
    edits, _ = correct(
        "We has 10 visitors today.",
        suggestion("We has", "We have"),
        suggestion("has 10", "have 10"),
    )
    assert edits == [("has", "have")]


@pytest.mark.parametrize(
    ("paragraph", "original", "replacement"),
    [
        # Whitespace/punctuation-only differences keep the readable model anchor.
        ("I saw the  cat today.", "the  cat", "the cat"),
        ("It is on the mat .", "the mat .", "the mat."),
    ],
)
def test_layout_only_fixes_keep_their_anchor(paragraph, original, replacement):
    edits, _ = correct(paragraph, suggestion(original, replacement, "spelling"))
    assert edits == [(original, replacement)]


def test_document_language_is_omitted_when_unclear():
    _, payload = correct("Budget 2021")
    assert "document_language" not in payload


def test_chat_grammar_request_returns_only_grammar_edits(settings):
    provider = MockProvider([AIOutput(suggestions=[GRAMMAR, STYLE])])
    with TestClient(create_app(settings, provider)) as client:
        base = create(client, "We has 10 visitors today.")
        response = client.post(
            base + "/chat", json={"message": "Fix the grammar in paragraph 1", "source_version": 1}
        )
    assert response.status_code == 200
    edits = [(s["original_text"], s["replacement_text"]) for s in response.json()["suggestions"]]
    assert edits == [("has", "have")]


def test_advanced_analysis_proposes_only_error_corrections(settings):
    provider = MockProvider(
        [
            AIOutput(),  # analysis
            AIOutput(suggestions=[GRAMMAR, STYLE]),  # correction
            AIOutput(),  # coherence
            VerificationOutput(),  # semantic verification
            AIOutput(),  # summary
        ]
    )
    with TestClient(create_app(settings, provider)) as client:
        base = create(client, "We has 10 visitors today.")
        result = client.post(base + "/analyze", json={"mode": "advanced"}).json()
    assert [(s["original_text"], s["category"]) for s in result["suggestions"]] == [
        ("has", "grammar")
    ]


# --- Over-editing guard ------------------------------------------------------------------


def test_sweeping_change_labelled_as_spelling_is_dropped():
    sweeping = suggestion("recieve the package", "accept the delivery", "spelling")
    edits, _ = correct("Please recieve the package.", sweeping)
    assert edits == []


def test_sweeping_change_labelled_as_grammar_is_dropped():
    sweeping = suggestion(
        "We has 10 visitors today and they liked it",
        "Ten people came by and enjoyed the visit",
        "grammar",
    )
    edits, _ = correct("We has 10 visitors today and they liked it.", sweeping)
    assert edits == []


@pytest.mark.parametrize(
    ("paragraph", "fix"),
    [
        ("The visitors is happy.", suggestion("is", "are", "grammar")),
        ("Me and him goes there.", suggestion("Me and him goes", "He and I go", "grammar")),
        ("We had alot of visitors.", suggestion("alot", "a lot", "spelling")),
        ("Its a big museum.", suggestion("Its", "It's", "spelling")),
        # A short grammar fix mislabelled as spelling is still a small, valid fix.
        ("They was late.", suggestion("was", "were", "spelling")),
        # French agreement chains and several typos change many words, each only slightly.
        (
            "Les nouvelle règle est entré en vigueur.",
            suggestion("nouvelle règle est entré", "nouvelles règles sont entrées"),
        ),
        (
            "Les petite fille est allé au musée.",
            suggestion("petite fille est allé", "petites filles sont allées"),
        ),
        (
            "Its rainning alot today.",
            suggestion("Its rainning alot", "It's raining a lot", "spelling"),
        ),
    ],
)
def test_small_real_fixes_are_not_mistaken_for_over_editing(paragraph, fix):
    edits, _ = correct(paragraph, fix)
    assert edits == [(fix.original_text, fix.replacement_text)]


def test_document_language_is_given_to_the_model():
    _, payload = correct("Le musée a ouvert ses porte hier et les visiteurs sont venus.")
    assert payload["document_language"] == "fr"
