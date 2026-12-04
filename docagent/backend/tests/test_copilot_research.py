"""TSK-010 (Copilot, C3): local reference retrieval used as RAG context.

``ResearchAgent(database).run(owner, document_id, query)`` must stay synchronous and return
records ``{reference_document_id, paragraph_id, text, title}`` taken verbatim from the
owner's references for that document. Expectations are hand-derived from the fixtures.
"""

import pytest
from fastapi.testclient import TestClient

from app.agents.copilot.research import ResearchAgent
from app.core.database import Database
from app.core.errors import AppError
from app.main import create_app
from app.models.schemas import AIOutput, Evidence
from tests.fakes import MockProvider


@pytest.fixture
def db(settings):
    database = Database(settings)
    database.initialize()
    return database


def document(db, owner="alice", text="Report body."):
    return db.create(owner, "Report", text).id


def texts(results):
    return [r["text"] for r in results]


def test_question_of_only_stop_words_retrieves_nothing(db):
    doc = document(db)
    db.add_reference("alice", doc, "History", "The museum opened in 2020. What a year it was.")
    assert ResearchAgent(db).run("alice", doc, "What is the answer to this?") == []
    assert ResearchAgent(db).run("alice", doc, "Qu'est-ce que c'est ?") == []


@pytest.mark.parametrize(
    ("reference", "query"),
    [
        ("The visitors were counted every morning.", "visitor numbers"),
        ("Each visitor signs the register.", "registered visitors"),
        ("Les visiteurs sont nombreux en été.", "nombre de visiteur"),
        ("Three galleries reopened after the works.", "gallery reopening"),
    ],
)
def test_singular_and_plural_forms_match(db, reference, query):
    doc = document(db)
    db.add_reference("alice", doc, "Record", reference)
    assert texts(ResearchAgent(db).run("alice", doc, query)) == [reference]


def test_document_derived_query_keeps_distinctive_terms(db):
    # With no chat message the orchestrator queries with the document text itself. Generic
    # opening words must not crowd out the distinctive names and numbers later in the text.
    filler = (
        "annual report general notes format overview section structure introduction "
        "context background purpose scope method approach outline chapter topic summary "
        "content material layout heading paragraph sentence wording style template version "
        "draft review comment remark update change detail item point aspect element feature"
    )
    text = f"{filler}. The Rotterdam harbour expansion costs 4200 euros. Rotterdam harbour works."
    doc = document(db, text=text)
    db.add_reference("alice", doc, "Port", "Rotterdam harbour expansion budget: 4200 euros.")
    db.add_reference("alice", doc, "Style", "General notes about the annual report format.")
    results = texts(ResearchAgent(db).run("alice", doc, text))
    assert "Rotterdam harbour expansion budget: 4200 euros." in results


def test_identical_passages_from_two_references_are_sent_once(db):
    doc = document(db)
    copy_a = db.add_reference("alice", doc, "Copy A", "Museum visitors are recorded daily.")
    copy_b = db.add_reference("alice", doc, "Copy B", "Museum visitors are recorded daily.")
    results = ResearchAgent(db).run("alice", doc, "museum visitors")
    # Equal BM25 scores have no guaranteed order, so either copy may be the one kept.
    assert len(results) == 1
    assert results[0]["text"] == "Museum visitors are recorded daily."
    assert (results[0]["reference_document_id"], results[0]["title"]) in {
        (copy_a.id, "Copy A"),
        (copy_b.id, "Copy B"),
    }


def test_duplicates_do_not_crowd_out_other_relevant_passages(db):
    doc = document(db)
    contract = "\n".join(
        f"Clause {i}: the supplier delivers museum equipment batch {i}." for i in range(1, 7)
    )
    db.add_reference("alice", doc, "Contract v1", contract)
    db.add_reference("alice", doc, "Contract v2", contract)
    db.add_reference(
        "alice", doc, "Delivery note", "The supplier delivered museum equipment late in June."
    )
    db.add_reference("alice", doc, "Invoice", "Invoice for museum equipment from the supplier.")
    results = texts(ResearchAgent(db).run("alice", doc, "When does the supplier deliver?"))
    assert "The supplier delivered museum equipment late in June." in results
    assert len(results) == len(set(results)) <= 8


@pytest.mark.parametrize(
    ("reference", "query"),
    [
        # Words that are stop words in lower case but content when written as names/acronyms
        # or when they are the only meaningful term.
        ("The budget was approved on 3 May 2021.", "What happened in May?"),
        ("The founder's will leaves the collection to the city.", "What does the will say?"),
        ("The WHO guidance covers masks.", "What does WHO recommend?"),
        ("Le bureau Est ferme le lundi.", "Quand ferme le bureau Est ?"),
    ],
)
def test_names_acronyms_and_months_are_not_discarded_as_stop_words(db, reference, query):
    doc = document(db)
    db.add_reference("alice", doc, "Record", reference)
    db.add_reference("alice", doc, "Other", "Unrelated passage about parking spaces.")
    assert texts(ResearchAgent(db).run("alice", doc, query)) == [reference]


@pytest.mark.parametrize(
    ("reference", "query"),
    [
        ("The surveys were sent to all members.", "What is the survey result?"),
        ("The keys are kept at reception.", "Where is the key?"),
    ],
)
def test_vowel_y_plurals_match(db, reference, query):
    doc = document(db)
    db.add_reference("alice", doc, "Record", reference)
    assert texts(ResearchAgent(db).run("alice", doc, query)) == [reference]


def test_sentence_initial_capitals_do_not_outrank_repeated_content_words():
    openers = (
        "However Furthermore Moreover Additionally Consequently Meanwhile Nevertheless "
        "Therefore Accordingly Similarly Likewise Instead Overall Finally Firstly Secondly "
        "Thirdly Notably Importantly Clearly Indeed Hence Thus Still Besides Regardless "
        "Ultimately Initially Subsequently Previously"
    ).split()
    text = " ".join(f"{word}, this applies." for word in openers)
    text += " The roof leaks badly. The roof needs repair."
    from app.agents.copilot.research import focus_terms

    terms = focus_terms(text)
    assert "roof" in terms


def test_discourse_markers_are_not_search_terms():
    from app.agents.copilot.research import focus_terms

    terms = focus_terms("However, the roof leaks. Cependant, le toit fuit. Furthermore, it rained.")
    assert {"however", "cependant", "furthermore"}.isdisjoint(terms)
    assert {"roof", "leaks", "toit", "fuit", "rained"} <= set(terms)


def test_no_variants_for_names_numbers_or_inflected_words():
    from app.agents.copilot.research import focus_terms

    # Mid-sentence capital = name; a sentence-initial capital carries no name signal.
    terms = focus_terms("In Lisbon the board approved 2021A plans quickly")
    assert {"lisbons", "approveds", "2021as", "quicklies"}.isdisjoint(terms)
    assert {"lisbon", "approved", "2021a", "plans", "plan", "quickly"} <= set(terms)


def test_empty_query_still_enforces_document_ownership(db):
    theirs = document(db, owner="bob")
    with pytest.raises(AppError):
        ResearchAgent(db).run("alice", theirs, "")


def test_retrieval_is_bounded_and_keeps_the_record_shape(db):
    doc = document(db)
    for n in range(12):
        db.add_reference("alice", doc, f"Ledger {n}", f"Ledger {n}: museum visitors {n + 100}.")
    results = ResearchAgent(db).run("alice", doc, "museum visitors ledger")
    assert len(results) == 8
    assert all(
        set(r) == {"reference_document_id", "paragraph_id", "text", "title"} for r in results
    )


def test_retrieval_never_crosses_owners_or_documents(db):
    mine = document(db)
    other_doc = document(db)
    theirs = document(db, owner="bob")
    db.add_reference("alice", mine, "Mine", "Museum visitors: 120.")
    db.add_reference("alice", other_doc, "Other doc", "Museum visitors: 999.")
    db.add_reference("bob", theirs, "Bob", "Museum visitors: 555.")
    assert texts(ResearchAgent(db).run("alice", mine, "museum visitors")) == [
        "Museum visitors: 120."
    ]
    with pytest.raises(AppError):
        ResearchAgent(db).run("alice", theirs, "museum visitors")


def test_chat_question_receives_the_matching_reference_passage(settings):
    provider = MockProvider()
    with TestClient(create_app(settings, provider)) as client:
        created = client.post(
            "/api/v1/documents", json={"title": "Report", "text": "Daily figures are attached."}
        )
        base = f"/api/v1/documents/{created.json()['id']}"
        reference = client.post(
            base + "/references", json={"title": "Counter", "text": "Visitors: 120 per day."}
        ).json()
        provider.outputs = [
            AIOutput(
                answer="120 visitors per day.",
                citations=[
                    Evidence(
                        paragraph_id="p1",
                        quote="Visitors: 120 per day",
                        reference_document_id=reference["id"],
                    )
                ],
            )
        ]
        response = client.post(base + "/chat", json={"message": "What is the visitor count?"})
    assert response.status_code == 200
    passages = provider.calls[0]["payload"]["reference_passages"]
    assert texts(passages) == ["Visitors: 120 per day."]
