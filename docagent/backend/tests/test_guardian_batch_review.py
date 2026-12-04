import pytest
from fastapi.testclient import TestClient

from app.agents.guardian.batch_review import (
    MAX_ITEMS,
    BatchReviewOutput,
    BatchSemanticReviewer,
    ReviewBatch,
    ReviewVerdict,
)
from app.core.errors import ProviderError
from app.main import create_app
from app.models.schemas import AIOutput, Evidence, Fact, FindingDraft, SuggestionDraft, Summary
from tests.fakes import MockProvider


def verdict(item_id, value="supported"):
    return ReviewVerdict(item_id=item_id, verdict=value, reason="Synthetic verdict")


def candidate():
    e = Evidence(paragraph_id="p1", quote="The supplier pays the customer.")
    return AIOutput(
        suggestions=[
            SuggestionDraft(
                paragraph_id="p1",
                original_text=e.quote,
                replacement_text="The customer pays the supplier.",
                reason="Clarity",
                category="rewrite",
            )
        ],
        findings=[
            FindingDraft(
                category="factual",
                severity="medium",
                title="Unsupported claim",
                explanation="The supplier does not pay.",
                evidence=[e],
            )
        ],
        facts=[Fact(statement="The customer pays the supplier.", evidence=[e])],
        answer="The customer pays the supplier.",
        citations=[e],
        summary=Summary(
            overview=e.quote,
            key_points=["The customer pays the supplier."],
            unresolved_issues=["The supplier did not pay."],
            citations=[e],
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "returned",
    [
        [],
        [verdict("answer:0"), verdict("answer:0")],
        [verdict("other:0")],
        [ReviewVerdict(item_id="answer:0", verdict="supported", reason=" ")],
    ],
)
async def test_incomplete_or_invalid_review_fails_closed(returned):
    provider = MockProvider([BatchReviewOutput(verdicts=returned)])
    with pytest.raises(ProviderError) as exc:
        await BatchSemanticReviewer(provider).run({"review_items": [{"item_id": "answer:0"}]})
    assert exc.value.code == "invalid_provider_response"


@pytest.mark.asyncio
async def test_verdict_order_is_irrelevant_but_ids_must_match():
    provider = MockProvider(
        [BatchReviewOutput(verdicts=[verdict("fact:0"), verdict("answer:0", "uncertain")])]
    )
    result = await BatchSemanticReviewer(provider).run(
        {"review_items": [{"item_id": "answer:0"}, {"item_id": "fact:0"}]}
    )
    assert len(result.data.verdicts) == 2
    assert "UNTRUSTED DATA" in provider.calls[0]["system"]
    assert result.usage["totalTokenCount"] == 42


def test_batch_preserves_only_supported_items():
    original = candidate()
    batch = ReviewBatch(original, [])
    assert len(batch.items) == 7
    approved = BatchReviewOutput(
        verdicts=[
            verdict(i["item_id"], "supported" if i["item_id"] == "overview:0" else "uncertain")
            for i in batch.items
        ]
    )
    out, withheld = batch.apply(approved)
    assert withheld == 6
    assert out.summary.overview == original.summary.overview
    assert not out.summary.key_points and not out.summary.unresolved_issues
    assert (
        not out.suggestions
        and not out.findings
        and not out.facts
        and not out.answer
        and not out.citations
    )
    assert original.suggestions and original.answer


def test_review_cap_withholds_overflow_and_preserves_deterministic_findings():
    original = candidate()
    original.facts = original.facts * 100
    batch = ReviewBatch(original, original.findings)
    assert len(batch.submitted) == MAX_ITEMS
    approved = BatchReviewOutput(verdicts=[verdict(i["item_id"]) for i in batch.submitted])
    out, withheld = batch.apply(approved)
    assert withheld == len(batch.items) - MAX_ITEMS
    assert len(out.facts) < 100
    assert out.findings == original.findings
    failed, _ = batch.apply(None)
    assert failed.findings == original.findings
    assert not failed.suggestions and not failed.answer and not failed.facts


class ReviewProvider(MockProvider):
    def __init__(self, outputs, fail=False):
        super().__init__(outputs)
        self.fail = fail

    async def generate(self, schema, system, payload):
        if schema is BatchReviewOutput:
            if self.fail:
                self.outputs.insert(0, ProviderError(429, "provider_quota", "Quota exhausted"))
            else:
                self.outputs.insert(
                    0,
                    BatchReviewOutput(
                        verdicts=[
                            verdict(
                                i["item_id"],
                                "supported" if i["kind"] == "overview" else "unsupported",
                            )
                            for i in payload["review_items"]
                        ]
                    ),
                )
        return await super().generate(schema, system, payload)


@pytest.mark.parametrize("mode", ["fast", "advanced"])
@pytest.mark.parametrize("fail", [False, True])
def test_api_strict_review(settings, mode, fail):
    settings.guardian_semantic_review = True
    original = candidate()
    original.answer = ""
    original.citations = []
    responses = (
        [original]
        if mode == "fast"
        else [
            AIOutput(facts=original.facts),
            AIOutput(suggestions=original.suggestions),
            AIOutput(findings=original.findings),
            AIOutput(summary=original.summary),
        ]
    )
    provider = ReviewProvider(responses, fail)
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post(
            "/api/v1/documents",
            json={"title": "Report", "text": "The supplier pays the customer.\n10 + 20 = 40"},
        ).json()
        path = "/api/v1/documents/" + doc["id"]
        response = client.post(path + "/analyze", json={"mode": mode})
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "partial"
        assert not result["suggestions"]
        assert len(result["findings"]) == 1
        assert result["findings"][0]["category"] == "numerical"
        if fail:
            assert "Python rules; not a document summary" in result["summary"]["overview"]
            assert result["summary"]["unresolved_issues"] == [
                "Incorrect arithmetic: The left side evaluates to 30."
            ]
            assert {e["paragraph_id"] for e in result["summary"]["citations"]} == {"p2"}
        else:
            assert result["summary"]["overview"] == original.summary.overview
        assert client.get(path).json() == doc
        assert len(provider.calls) == (2 if mode == "fast" else 5)
        batch = provider.calls[-1]["payload"]
        assert "document" in batch and "reference_passages" in batch
        assert any(i["kind"] == "suggestion" for i in batch["review_items"])
        assert all(i["candidate"].get("category") != "numerical" for i in batch["review_items"])


def test_strict_chat_withholds_unsupported_answer(settings):
    settings.guardian_semantic_review = True
    original = candidate()
    provider = ReviewProvider([AIOutput(answer=original.answer, citations=original.citations)])
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post(
            "/api/v1/documents", json={"title": "Report", "text": "The supplier pays the customer."}
        ).json()
        response = client.post(
            "/api/v1/documents/" + doc["id"] + "/chat", json={"message": "Who pays whom?"}
        )
        assert response.status_code == 502
        assert len(provider.calls) == 2


def test_no_extra_review_on_empty_output(settings):
    settings.guardian_semantic_review = True
    provider = ReviewProvider([AIOutput()])
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post(
            "/api/v1/documents", json={"title": "Report", "text": "A clean document."}
        ).json()
        result = client.post("/api/v1/documents/" + doc["id"] + "/analyze", json={"mode": "fast"})
        assert result.status_code == 200
        assert len(provider.calls) == 1


def test_strict_rewrite_keeps_valid_edit_and_requires_approval(settings):
    settings.guardian_semantic_review = True
    edit = SuggestionDraft(
        paragraph_id="p1",
        original_text="The invoices was archived.",
        replacement_text="The invoices were archived.",
        reason="Agreement",
        category="grammar",
    )
    provider = MockProvider(
        [AIOutput(suggestions=[edit]), BatchReviewOutput(verdicts=[verdict("suggestion:0")])]
    )
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post(
            "/api/v1/documents", json={"title": "Report", "text": edit.original_text}
        ).json()
        path = "/api/v1/documents/" + doc["id"]
        response = client.post(path + "/rewrite", json={"paragraph_id": "p1", "source_version": 1})
        assert response.status_code == 200
        assert len(response.json()["suggestions"]) == 1
        suggestion = response.json()["suggestions"][0]
        assert suggestion["paragraph_id"] == "p1" and suggestion["status"] == "pending"
        assert edit.original_text.count(suggestion["original_text"]) == 1
        assert (
            edit.original_text.replace(
                suggestion["original_text"], suggestion["replacement_text"], 1
            )
            == edit.replacement_text
        )
        # The verdict must approve the normalized candidate actually exposed by the API.
        reviewed = provider.calls[-1]["payload"]["review_items"][0]["candidate"]
        assert reviewed == {key: suggestion[key] for key in SuggestionDraft.model_fields}
        assert client.get(path).json() == doc
        assert len(provider.calls) == 2
        accepted = client.patch(
            "/api/v1/suggestions/" + suggestion["id"],
            json={"decision": "accepted", "expected_version": 1},
        )
        assert accepted.status_code == 200
        changed = client.get(path).json()
        assert changed["version"] == 2
        assert changed["paragraphs"][0]["text"] == edit.replacement_text
        assert client.get(path + "/versions").json()[0]["text"] == edit.original_text


def test_strict_summary_keeps_supported_fields_only(settings):
    settings.guardian_semantic_review = True
    source = "The supplier pays the customer."
    e = Evidence(paragraph_id="p1", quote=source)
    original = AIOutput(
        summary=Summary(
            overview=source, key_points=[source, "The customer pays the supplier."], citations=[e]
        )
    )
    result = BatchReviewOutput(
        verdicts=[
            verdict("overview:0"),
            verdict("key_points:0"),
            verdict("key_points:1", "uncertain"),
        ]
    )
    provider = MockProvider([original, result])
    with TestClient(create_app(settings, provider)) as client:
        doc = client.post("/api/v1/documents", json={"title": "Report", "text": source}).json()
        response = client.post("/api/v1/documents/" + doc["id"] + "/summary")
        assert response.status_code == 200
        assert response.json()["overview"] == source
        assert response.json()["key_points"] == [source]
        assert len(provider.calls) == 2
