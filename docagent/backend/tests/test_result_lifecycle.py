"""Analysis persistence, history, migration and provider-outage behavior."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.core.database import Database, uid
from app.core.errors import AppError, ProviderError
from app.main import create_app
from app.models.schemas import AgentRun, AIOutput, Analysis, Evidence, Finding, Suggestion, Summary
from tests.fakes import MockProvider
from tests.test_intelligence import correction

OWNER = "local-developer"
TEXT = "We has 10 visitors.\nOwner: TBD\n8 + 9 = 19\nIt opened in 2019.\nIt opened in 2021."


def create_doc(client, text=TEXT):
    doc = client.post("/api/v1/documents", json={"title": "Review", "text": text}).json()
    return doc, f"/api/v1/documents/{doc['id']}"


def edit(**overrides):
    return Suggestion(id=uid("s"), source_version=1, **correction(**overrides).model_dump())


def finding(paragraph="p2", quote="Owner: TBD", **overrides):
    return Finding(**({"id": uid("f"), "category": "missing_information", "severity": "medium", "title": "Missing information", "explanation": "Incomplete field", "evidence": [Evidence(paragraph_id=paragraph, quote=quote)]} | overrides))


def review(db, doc, *, suggestions=(), findings=(), status="completed", runs=(), full=True):
    result = Analysis(analysis_id=uid("a"), document_id=doc["id"], source_version=doc["version"], status=status, suggestions=list(suggestions), findings=list(findings), summary=Summary(), agent_runs=list(runs))
    db.save_analysis(OWNER, result, full_review=full)
    return result


def history(client, path, table):
    return client.get(f"{path}/{table}?include_history=true").json()


def approve(client, suggestion, version=1, decision="accepted"):
    return client.patch(f"/api/v1/suggestions/{suggestion['id']}", json={"decision": decision, "expected_version": version})


def test_repeated_real_api_analysis_replaces_old_pending_and_deduplicates_findings(settings):
    with TestClient(create_app(settings, MockProvider([AIOutput(suggestions=[correction()]) for _ in range(3)]))) as client:
        doc, path = create_doc(client)
        runs = [client.post(path + "/analyze").json() for _ in range(3)]
        assert all(len(r["findings"]) == 2 and len(r["suggestions"]) == 1 for r in runs)
        assert client.get(path + "/findings").json() == runs[-1]["findings"]
        assert client.get(path + "/suggestions").json() == runs[-1]["suggestions"]
        assert len(history(client, path, "findings")) == 6
        assert [s["status"] for s in history(client, path, "suggestions")] == ["superseded", "superseded", "pending"]
        for old in runs[:2]:
            rejected = approve(client, old["suggestions"][0])
            assert rejected.status_code == 409
            assert rejected.json()["error"]["code"] == "superseded_result"
            assert client.patch("/api/v1/findings/" + old["findings"][0]["id"], json={"status": "resolved"}).status_code == 409
        assert client.get(path).json() == doc
        assert approve(client, runs[-1]["suggestions"][0]).status_code == 200
        assert client.get(path).json()["version"] == 2
        assert client.get(path + "/findings").json() == []
        assert all(f["status"] == "superseded" for f in history(client, path, "findings"))


@pytest.mark.parametrize("decision", ["resolved", "dismissed"])
def test_finding_human_decision_survives_repeat_review(client, decision):
    doc, path = create_doc(client)
    db = client.app.state.db
    first = finding()
    review(db, doc, findings=[first])
    assert client.patch("/api/v1/findings/" + first.id, json={"status": decision}).status_code == 200
    second = review(db, doc, findings=[finding()])
    assert second.findings == []
    assert [(x["id"], x["status"]) for x in client.get(path + "/findings").json()] == [(first.id, decision)]
    assert [x["status"] for x in history(client, path, "findings")] == [decision, "superseded"]
    assert client.patch("/api/v1/findings/" + first.id, json={"status": "open"}).status_code == 200
    assert len(client.get(path + "/findings").json()) == 1


def test_rejected_proposal_never_resurrected_on_same_revision(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    old = edit()
    review(db, doc, suggestions=[old])
    assert approve(client, old.model_dump(), decision="rejected").status_code == 200
    assert review(db, doc, suggestions=[edit()]).suggestions == []
    assert [s["status"] for s in history(client, path, "suggestions")] == ["rejected", "superseded"]
    assert [s["status"] for s in client.get(path + "/suggestions").json()] == ["rejected"]


def test_failed_or_partial_fallback_retains_unmatched_current_results(settings):
    provider = MockProvider([AIOutput(suggestions=[correction()]), ProviderError(429, "provider_quota", "Quota")])
    with TestClient(create_app(settings, provider)) as client:
        doc, path = create_doc(client)
        first = client.post(path + "/analyze").json()
        db = client.app.state.db
        extra = finding("p4", "It opened in 2019.", category="factual", title="Check opening year")
        review(db, doc, findings=[extra], full=False)
        fallback = client.post(path + "/analyze").json()
        assert fallback["status"] == "partial"
        assert len(fallback["findings"]) == 2
        assert len(client.get(path + "/findings").json()) == 3
        assert client.get(path + "/suggestions").json() == first["suggestions"]
        assert client.get(path).json() == doc


def test_partial_success_withdraws_old_edit_and_retains_unmatched_findings(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    old, unresolved = edit(), finding()
    review(db, doc, suggestions=[old], findings=[unresolved])
    review(db, doc, status="partial", runs=[AgentRun(agent="consolidated_analysis", status="completed", duration_ms=2), AgentRun(agent="guardian_semantic_review", status="failed", duration_ms=2)])
    assert client.get(path + "/suggestions").json() == []
    assert approve(client, old.model_dump()).status_code == 409
    assert client.get(path + "/findings").json() == [unresolved.model_dump()]
    review(db, doc)
    assert client.get(path + "/findings").json() == []


def test_scoped_chat_and_summary_do_not_replace_full_review(settings):
    with TestClient(create_app(settings, MockProvider([AIOutput(suggestions=[correction()]), AIOutput(answer="The report states 10 visitors.", citations=[Evidence(paragraph_id="p1", quote="We has 10 visitors.")]), AIOutput(summary=Summary(overview="The report states 10 visitors.", citations=[Evidence(paragraph_id="p1", quote="We has 10 visitors.")]))]))) as client:
        _, path = create_doc(client)
        first = client.post(path + "/analyze").json()
        assert client.post(path + "/chat", json={"message": "How many visitors?"}).status_code == 200
        assert client.post(path + "/summary").status_code == 200
        assert client.get(path + "/suggestions").json() == first["suggestions"]
        assert client.get(path + "/findings").json() == first["findings"]


def test_scoped_duplicate_and_same_run_duplicates(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    first, second = edit(), edit()
    a, b = finding(), finding()
    out = review(db, doc, suggestions=[first, second], findings=[a, b])
    assert out.suggestions == [first] and out.findings == [a]
    new = edit()
    other = finding("p3", "8 + 9 = 19", category="factual", title="Different issue")
    review(db, doc, suggestions=[new], findings=[other], full=False)
    assert client.get(path + "/suggestions").json() == [new.model_dump()]
    assert len(client.get(path + "/findings").json()) == 2
    assert approve(client, first.model_dump()).status_code == 409


def test_contradiction_paraphrase_dedup_preserves_distinct_subjects(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    a = finding(category="contradiction", title="Contradictory founding years", evidence=[Evidence(paragraph_id="p4", quote="It opened in 2019."), Evidence(paragraph_id="p5", quote="It opened in 2021.")])
    b = finding(category="contradiction", title="Conflicting foundation dates", evidence=[Evidence(paragraph_id="p4", quote="opened in 2019"), Evidence(paragraph_id="p5", quote="opened in 2021")])
    review(db, doc, findings=[a])
    review(db, doc, findings=[b], status="partial")
    assert client.get(path + "/findings").json() == [b.model_dump()]
    assert len(history(client, path, "findings")) == 2
    c = finding(category="contradiction", title="Conflicting venue", evidence=[Evidence(paragraph_id="p1", quote="We has 10 visitors.")])
    d = finding(category="contradiction", title="Conflicting visitor ages", evidence=c.evidence)
    review(db, doc, findings=[c, d], full=False)
    assert len(client.get(path + "/findings").json()) == 3


def test_concurrent_reviews_only_last_commit_is_actionable(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: review(db, doc, suggestions=[edit()], findings=[finding()]), range(2)))
    active = client.get(path + "/suggestions").json()
    assert len(active) == len(client.get(path + "/findings").json()) == 1
    old = next(r.suggestions[0] for r in results if r.suggestions[0].id != active[0]["id"])
    assert approve(client, old.model_dump()).status_code == 409
    assert len(history(client, path, "suggestions")) == 2


def test_transaction_rollback_preserves_prior_review(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    prior = edit()
    review(db, doc, suggestions=[prior], findings=[finding()])
    with pytest.raises(Exception) as error:
        # Reusing a primary key causes failure after the old result was retired in the transaction.
        review(db, doc, suggestions=[prior])
    assert "UNIQUE constraint failed" in str(error.value)
    assert client.get(path + "/suggestions").json() == [prior.model_dump()]
    assert len(client.get(path + "/findings").json()) == 1


def test_owner_isolation_history(client):
    doc, path = create_doc(client)
    db = client.app.state.db
    review(db, doc, suggestions=[edit()], findings=[finding()])
    for table in ("findings", "suggestions"):
        with pytest.raises(AppError) as exc:
            db.items("other-owner", doc["id"], table, include_history=True)
        assert exc.value.status == 404


def test_legacy_migration_preserves_all_rows_quarantines_edits_and_unproved_math(settings):
    # Recreate the original schema and accumulated result rows, then open the DB
    # with the upgraded application exactly as happens on the user's computer.
    db = Database(settings)
    db.initialize()
    doc = db.create(OWNER, "Legacy", TEXT).model_dump()
    old, duplicate = finding(), finding()
    bad = finding("p3", "8 + 9 = 19", category="numerical", title="Wrong proof", explanation="It equals 21")
    pending, rejected = edit(), edit()
    rejected.status = "rejected"
    with db.connect(write=True) as conn:
        for table in ("suggestions", "findings"):
            conn.execute(f"ALTER TABLE {table} DROP COLUMN superseded")
        for suggestions, findings in [([pending], [old, bad]), ([rejected], [duplicate])]:
            result = Analysis(analysis_id=uid("a"), document_id=doc["id"], source_version=1, status="partial", suggestions=suggestions, findings=findings, summary=Summary(), agent_runs=[])
            conn.execute("INSERT INTO analyses VALUES (?,?,?,?,?)", (result.analysis_id, doc["id"], 1, result.model_dump_json(), "2026-01-01"))
            for table, values in [("suggestions", suggestions), ("findings", findings)]:
                for item in values:
                    conn.execute(f"INSERT INTO {table} VALUES (?,?,?,?)", (item.id, doc["id"], result.analysis_id, item.model_dump_json()))
        conn.execute("PRAGMA user_version=1")
    with TestClient(create_app(settings, MockProvider())) as client:
        path = "/api/v1/documents/" + doc["id"]
        assert client.get(path).json() == doc
        assert client.get(path + "/findings").json() == [duplicate.model_dump()]
        assert [x["status"] for x in history(client, path, "findings")] == ["superseded", "superseded", "open"]
        assert [x["status"] for x in history(client, path, "suggestions")] == ["superseded", "rejected"]
        assert approve(client, pending.model_dump()).status_code == 409
        with db.connect() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
            assert conn.execute("SELECT count(*) FROM analyses").fetchone()[0] == 2
            assert json.loads(conn.execute("SELECT payload FROM suggestions WHERE id=?", (pending.id,)).fetchone()[0])["status"] == "pending"
        db.initialize()  # Idempotent, no new rows lost or reactivated.
        assert len(history(client, path, "findings")) == 3


LAUNCH = (
    "The new maintenance platform will be launched on 15 September 2027. "
    "According to the approved implementation schedule, the same platform's official launch "
    "is scheduled for 15 November 2027."
)


def launch_finding(title, category="temporal", **overrides):
    return finding("p1", LAUNCH, category=category, title=title, **overrides)


@pytest.mark.parametrize("categories", [("temporal", "temporal", "temporal"), ("contradiction", "temporal", "factual")])
def test_launch_paraphrases_across_partial_reviews(client, categories):
    doc, path = create_doc(client, LAUNCH)
    db = client.app.state.db
    titles = ["Contradictory Launch Dates", "Conflicting Launch Dates for the Maintenance Platform", "Contradictory Platform Launch Dates"]
    for title, category in zip(titles, categories):
        current = launch_finding(title, category)
        review(db, doc, findings=[current], status="partial")
        assert client.get(path + "/findings").json() == [current.model_dump()]
    assert [x["status"] for x in history(client, path, "findings")] == ["superseded", "superseded", "open"]


def test_distinct_date_subjects_and_evidence_not_collapsed(client):
    doc, path = create_doc(client, LAUNCH + "\n" + LAUNCH)
    db = client.app.state.db
    first = launch_finding("Conflicting platform launch dates")
    other = launch_finding("Conflicting platform closure dates")
    different_source = launch_finding("Contradictory platform launch dates", evidence=[Evidence(paragraph_id="p2", quote=LAUNCH)])
    review(db, doc, findings=[first, other, different_source], status="partial")
    assert len(client.get(path + "/findings").json()) == 3


def test_date_conflict_human_decision_preserved_across_categories(client):
    doc, path = create_doc(client, LAUNCH)
    db = client.app.state.db
    first = launch_finding("Conflicting launch dates", "temporal")
    review(db, doc, findings=[first], status="partial")
    assert client.patch("/api/v1/findings/" + first.id, json={"status": "dismissed"}).status_code == 200
    new = launch_finding("Contradictory platform launch dates", "contradiction")
    assert review(db, doc, findings=[new], status="partial").findings == []
    assert [x["status"] for x in history(client, path, "findings")] == ["dismissed", "superseded"]


def test_v2_date_conflict_migration_preserves_history(client):
    doc, path = create_doc(client, LAUNCH)
    db = client.app.state.db
    old = launch_finding("Contradictory Launch Dates")
    recent = launch_finding("Conflicting Launch Dates for the Maintenance Platform", "contradiction")
    review(db, doc, findings=[old], status="partial")
    review(db, doc, findings=[recent], status="partial")
    with db.connect(write=True) as conn:
        conn.execute("UPDATE findings SET superseded=0 WHERE document_id=?", (doc["id"],))
        conn.execute("PRAGMA user_version=2")
    assert len(client.get(path + "/findings").json()) == 2
    db.initialize()
    assert client.get(path + "/findings").json() == [recent.model_dump()]
    assert [x["status"] for x in history(client, path, "findings")] == ["superseded", "open"]
    assert client.patch("/api/v1/findings/" + old.id, json={"status": "resolved"}).status_code == 409
    db.initialize()
    assert len(history(client, path, "findings")) == 2
