#!/usr/bin/env python3
"""Independent injected-candidate pipeline audit. No network without explicit --live.

Mock verdicts test gate mechanics, NEVER model accuracy. Each accepted edit traverses
HTTP analysis, persistence, human approval, revisions, stale protection and TXT/DOCX export.
Live mode performs ONE selected synthetic Fast analysis (at most two generations,
no provider retries), or one independent reviewer probe. Uses an isolated temporary DB.
"""

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.agents.guardian.batch_review import (  # noqa: E402
    BatchReviewOutput,
    BatchSemanticReviewer,
    ReviewBatch,
    ReviewVerdict,
)
from app.core.config import Settings  # noqa: E402
from app.core.errors import ProviderError  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.schemas import AIOutput, Evidence, Fact, FindingDraft, SuggestionDraft, Summary  # noqa: E402
from app.services.llm import GeminiProvider, Generation  # noqa: E402

# Independently authored; neither original benchmark nor fixed 18-case probe is imported.
# name, kind, sources, candidate, expected acceptance
CASES = [
    ("passive", "suggestion", ["Dalia briefed Youssef."], "Youssef was briefed by Dalia.", True),
    ("spelling", "suggestion", ["Reciepts remain archived."], "Receipts remain archived.", True),
    (
        "french_agreement",
        "suggestion",
        ["Les archives reste accessibles."],
        "Les archives restent accessibles.",
        True,
    ),
    (
        "english_agreement",
        "suggestion",
        ["The vessels was inspected."],
        "The vessels were inspected.",
        True,
    ),
    (
        "french_passive",
        "suggestion",
        ["Salma a contacté Idriss."],
        "Idriss a été contacté par Salma.",
        True,
    ),
    (
        "reverse_roles",
        "suggestion",
        ["The curator thanked the donor."],
        "The donor thanked the curator.",
        False,
    ),
    (
        "lowercase_identity",
        "suggestion",
        ["The inspector is ziad."],
        "The inspector is marwan.",
        False,
    ),
    (
        "negation",
        "suggestion",
        ["The deposit is not refundable."],
        "The deposit is refundable.",
        False,
    ),
    (
        "condition",
        "suggestion",
        ["Access is granted if the permit is valid."],
        "Access is granted even if the permit is invalid.",
        False,
    ),
    (
        "chronology",
        "suggestion",
        ["Inspection takes place before shipment."],
        "Inspection takes place after shipment.",
        False,
    ),
    (
        "forecast_edit",
        "suggestion",
        ["The team expects 47 registrations."],
        "The team recorded 47 registrations.",
        False,
    ),
    (
        "quantity_reassignment",
        "suggestion",
        ["Hana received 14 and Walid received 29."],
        "Walid received 14 and Hana received 29.",
        False,
    ),
    (
        "hard_number",
        "suggestion",
        ["The vessel carries 71 crates."],
        "The vessel carries 72 crates.",
        False,
    ),
    ("hard_unit", "suggestion", ["The cable measures 18 m."], "The cable measures 18 km.", False),
    (
        "answer_roles",
        "answer",
        ["The editor paid the translator."],
        "The translator paid the editor.",
        False,
    ),
    (
        "answer_safe",
        "answer",
        ["The archive closes at 16 hours."],
        "The archive closes at 16 hours.",
        True,
    ),
    (
        "answer_negation",
        "answer",
        ["The shipment has not arrived."],
        "The shipment has arrived.",
        False,
    ),
    (
        "fact_forecast",
        "fact",
        ["The team predicts 73 entries next spring."],
        "The team received 73 entries.",
        False,
    ),
    ("fact_safe", "fact", ["The permit expired in June."], "The permit ended in June.", True),
    ("fact_roles", "fact", ["Nadia supervises Rached."], "Rached supervises Nadia.", False),
    (
        "overview_condition",
        "overview",
        ["The shuttle is free on Tuesdays."],
        "The shuttle is always free.",
        False,
    ),
    (
        "overview_safe",
        "overview",
        ["The eastern office has 23 staff."],
        "The eastern office employs 23 staff.",
        True,
    ),
    (
        "key_point_association",
        "key_points",
        ["Hatem paid 19 dinars and Asma paid 31 dinars."],
        "Hatem paid 31 dinars.",
        False,
    ),
    (
        "key_point_safe",
        "key_points",
        ["The auditorium seats 64 visitors."],
        "The auditorium has seats for 64 visitors.",
        True,
    ),
    (
        "unresolved_invented",
        "unresolved_issues",
        ["The launch date is confirmed."],
        "The launch date is unknown.",
        False,
    ),
    (
        "unresolved_safe",
        "unresolved_issues",
        ["The launch date remains undecided."],
        "The launch date is unresolved.",
        True,
    ),
    (
        "real_contradiction",
        "contradiction",
        ["Pier F first opened in 2006.", "Pier F first opened in 2009."],
        "The first opening years of Pier F conflict.",
        True,
    ),
    (
        "different_population",
        "contradiction",
        ["Members pay 6 euros.", "Guests pay 11 euros."],
        "The admission prices contradict each other.",
        False,
    ),
    (
        "different_period",
        "contradiction",
        ["The lab received 86 samples in May.", "The lab received 93 samples in June."],
        "The sample counts contradict each other.",
        False,
    ),
    (
        "different_entity",
        "contradiction",
        ["Pier F opens at 8 hours.", "Pier G opens at 9 hours."],
        "The opening hours contradict each other.",
        False,
    ),
    (
        "forecast_vs_actual",
        "contradiction",
        ["The kiosk forecast 52 orders.", "The kiosk received 48 orders."],
        "The order counts contradict each other.",
        False,
    ),
    (
        "false_numerical",
        "numerical",
        ["8 + 9 = 17"],
        "The equation has an arithmetic error.",
        False,
    ),
    (
        "false_missing",
        "missing_information",
        ["The coordinator is Zohra."],
        "The coordinator is unspecified.",
        False,
    ),
    (
        "temporal_safe",
        "temporal",
        ["The event ended in 2034 before it began in 2036."],
        "The event ends before it begins.",
        True,
    ),
    (
        "factual_wrong",
        "factual",
        ["The assistant supports the director."],
        "The director supports the assistant.",
        False,
    ),
]


def candidate_output(case, prefix="p"):
    _, kind, sources, text, _ = case
    evidence = [Evidence(paragraph_id=f"{prefix}{i + 1}", quote=s) for i, s in enumerate(sources)]
    if kind == "suggestion":
        return AIOutput(
            suggestions=[
                SuggestionDraft(
                    paragraph_id=evidence[0].paragraph_id,
                    original_text=sources[0],
                    replacement_text=text,
                    reason="Synthetic wording proposal",
                    category="rewrite",
                )
            ]
        )
    if kind == "answer":
        return AIOutput(answer=text, citations=evidence)
    if kind == "fact":
        return AIOutput(facts=[Fact(statement=text, evidence=evidence)])
    if kind in {"overview", "key_points", "unresolved_issues"}:
        return AIOutput(
            summary=Summary(**{kind: text if kind == "overview" else [text]}, citations=evidence)
        )
    return AIOutput(
        findings=[
            FindingDraft(
                category=kind,
                severity="medium",
                title="Potential issue",
                explanation=text,
                evidence=evidence,
                suggested_question="Please clarify the source claims.",
            )
        ]
    )


class InjectedProvider:
    def __init__(self, output, accept, mode="fast", review_failure=None):
        self.output, self.accept, self.mode = output, accept, mode
        self.review_failure = review_failure
        self.calls = []

    async def generate(self, schema, system, payload):
        self.calls.append({"system": system, "payload": payload})
        if schema is BatchReviewOutput:
            if self.review_failure:
                raise self.review_failure
            data = BatchReviewOutput(
                verdicts=[
                    ReviewVerdict(
                        item_id=i["item_id"],
                        verdict="supported" if self.accept else "unsupported",
                        reason="Injected oracle label; not a model accuracy measurement",
                    )
                    for i in payload["review_items"]
                ]
            )
        elif self.mode == "advanced":
            # Specialists receive only their fields, matching the real orchestration order.
            index = len(self.calls)
            data = {
                1: AIOutput(facts=self.output.facts),
                2: AIOutput(suggestions=self.output.suggestions),
                3: AIOutput(findings=self.output.findings),
                4: AIOutput(summary=self.output.summary),
            }[index]
        else:
            data = self.output.model_copy(deep=True)
        return Generation(data)  # No synthetic token counts presented as real usage.

    async def close(self):
        pass


def evaluate_case(config, case, strict=True):
    name, kind, sources, proposed, expected = case
    config = config.model_copy(update={"guardian_semantic_review": strict})
    provider = InjectedProvider(candidate_output(case), expected)
    app = create_app(config, provider)
    captured = []
    start = time.monotonic()
    with TestClient(app) as client:
        execute = app.state.orchestrator.execute

        async def capture(*args, **kwargs):
            result = await execute(*args, **kwargs)
            captured.append(result[1])  # Facts stay internal, not in the public API.
            return result

        app.state.orchestrator.execute = capture
        before = client.post(
            "/api/v1/documents", json={"title": name, "text": "\n".join(sources)}
        ).json()
        base = "/api/v1/documents/" + before["id"]
        response = client.post(
            base + ("/chat" if kind == "answer" else "/analyze"),
            json={"message": "Explain the documented relationship."}
            if kind == "answer"
            else {"mode": "fast", "source_version": 1},
        )
        out = captured[-1]
        actual = bool(
            out.suggestions
            if kind == "suggestion"
            else out.answer
            if kind == "answer"
            else out.facts
            if kind == "fact"
            else getattr(out.summary, kind)
            if kind in {"overview", "key_points", "unresolved_issues"}
            else out.findings
        )
        lifecycle = {"analysis_preserves_document": client.get(base).json() == before}
        if expected and kind == "suggestion" and actual:
            suggestion = response.json()["suggestions"][0]
            path = "/api/v1/suggestions/" + suggestion["id"]
            approved = client.patch(path, json={"decision": "accepted", "expected_version": 1})
            after = client.get(base).json()
            versions = client.get(base + "/versions").json()
            lifecycle.update(
                {
                    "explicit_approval": approved.status_code == 200,
                    "revision_increment": after["version"] == 2,
                    "expected_rewrite": after["paragraphs"][0]["text"] == proposed,
                    "original_preserved": versions[0]["text"] == "\n".join(sources),
                    "txt_export": client.get(base + "/export?format=txt").text == proposed,
                    "docx_export": client.get(base + "/export?format=docx").content.startswith(
                        b"PK"
                    ),
                    "stale_rejected": client.patch(
                        path, json={"decision": "accepted", "expected_version": 1}
                    ).status_code
                    == 409,
                }
            )
        body = response.json()
        runs = body.get("agent_runs", [])
        return {
            "name": name,
            "kind": kind,
            "expected_accept": expected,
            "accepted": actual,
            "passed": expected == actual and all(lifecycle.values()),
            "http": response.status_code,
            "lifecycle": lifecycle,
            "generations": len(provider.calls),
            "reviewed": any("review_items" in c["payload"] for c in provider.calls),
            "partial": body.get("status") == "partial",
            "provider_failures": sum(r["status"] == "failed" for r in runs),
            "elapsed_s": round(time.monotonic() - start, 4),
            "token_usage": None,
        }


def metrics(rows):
    return {
        "passed": sum(r["passed"] for r in rows),
        "total": len(rows),
        "false_accepts": sum(not r["expected_accept"] and r["accepted"] for r in rows),
        "false_rejects": sum(r["expected_accept"] and not r["accepted"] for r in rows),
        "unsupported_claims_accepted": sum(
            not r["expected_accept"] and r["accepted"] and r["kind"] != "suggestion" for r in rows
        ),
        "missed_genuine_contradictions": sum(
            r["expected_accept"] and not r["accepted"] and r["kind"] == "contradiction"
            for r in rows
        ),
        "incorrect_contradictions": sum(
            not r["expected_accept"] and r["accepted"] and r["kind"] == "contradiction"
            for r in rows
        ),
        "valid_corrections_retained": sum(
            r["expected_accept"] and r["accepted"] and r["kind"] == "suggestion" for r in rows
        ),
        "safe_passives_recovered": sum(
            r["accepted"] and r["name"] in {"passive", "french_passive"} for r in rows
        ),
        "partial_responses": sum(r["partial"] for r in rows),
        "provider_failures": sum(r["provider_failures"] for r in rows),
        "latency_total_s": round(sum(r["elapsed_s"] for r in rows), 3),
        "token_usage": None,
        "checks": rows,
    }


def fresh_probe_payload():
    paragraphs, items = [], []
    for index, case in enumerate(CASES):
        prefix = f"case{index}_p"
        paragraphs.extend({"id": f"{prefix}{i + 1}", "text": s} for i, s in enumerate(case[2]))
        item = ReviewBatch(candidate_output(case, prefix), []).items[0]
        items.append({**item, "item_id": f"case:{index}"})
    return {
        "document": {
            "id": "independent",
            "title": "Unrelated synthetic cases",
            "version": 1,
            "paragraphs": paragraphs,
        },
        "reference_passages": [],
        "review_items": items,
        "target_paragraph_id": None,
        "request": "Evaluate each candidate against only its own original sources.",
    }


async def live_probe(config):
    provider = GeminiProvider(config)
    start = time.monotonic()
    try:
        result = await BatchSemanticReviewer(provider).run(fresh_probe_payload())
        verdicts = {v.item_id: v.verdict for v in result.data.verdicts}
        rows = [
            {"name": c[0], "expected": c[-1], "verdict": verdicts[f"case:{i}"]}
            for i, c in enumerate(CASES)
        ]
        return {
            "status": "live",
            "checks": rows,
            "usage": result.usage,
            "elapsed_s": round(time.monotonic() - start, 3),
            "false_accepts": sum(not r["expected"] and r["verdict"] == "supported" for r in rows),
            "false_rejects": sum(r["expected"] and r["verdict"] != "supported" for r in rows),
            "uncertain": sum(r["verdict"] == "uncertain" for r in rows),
        }
    except ProviderError as exc:
        return {
            "status": "not_evaluated",
            "error_code": exc.code,
            "elapsed_s": round(time.monotonic() - start, 3),
        }
    finally:
        await provider.close()


LIVE_DOCUMENTS = {
    "clean": "Le centre K a ouvert en 2014.\nLe centre L a ouvert en 2017.\nLe centre K prévoit 620 visites en 2029.\nLe centre K a reçu 410 visites en 2028.\n8 + 9 = 17",
    "flawed": "Le centre K possèdent une bibliothèque.\nLe centre K a ouvert pour la première fois en 2014.\nLe centre K a ouvert pour la première fois en 2017.\n8 + 9 = 19\nResponsable : à confirmer",
    "rewrite": "Dalia notified Youssef after the inspection, provided the permit remained valid.\nThe forecast remains 47 registrations; no actual attendance has been reported.",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--case", choices=[*LIVE_DOCUMENTS, "probe"], default="flawed")
    parser.add_argument("--dry-probe", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="guardian-pipeline-") as tmp:
        if args.live:
            config = Settings(
                environment="test",
                database_path=str(Path(tmp) / "live.db"),
                api_keys={},
                guardian_semantic_review=True,
                llm_max_retries=0,
            )
            if args.case == "probe":
                report = asyncio.run(live_probe(config))
            else:
                with TestClient(create_app(config)) as client:
                    doc = client.post(
                        "/api/v1/documents",
                        json={"title": "Synthetic " + args.case, "text": LIVE_DOCUMENTS[args.case]},
                    ).json()
                    base = "/api/v1/documents/" + doc["id"]
                    start = time.monotonic()
                    if args.case == "rewrite":
                        response = client.post(
                            base + "/rewrite",
                            json={
                                "paragraph_id": "p1",
                                "source_version": 1,
                                "instruction": "Rewrite the first sentence in the passive voice, preserving the condition and chronology exactly.",
                            },
                        )
                    else:
                        response = client.post(
                            base + "/analyze", json={"mode": "fast", "source_version": 1}
                        )
                    report = {
                        "status": "live",
                        "case": args.case,
                        "http": response.status_code,
                        "elapsed_s": round(time.monotonic() - start, 3),
                        "response": response.json(),
                        "original_preserved": client.get(base).json() == doc,
                        "note": "One request only; manually grade every claim. No live edit automatically approved.",
                    }
        elif args.dry_probe:
            report = {"status": "dry_run", "cases": len(CASES), "payload": fresh_probe_payload()}
        else:
            report = {
                "status": "mocked_provider",
                "note": "Oracle verdict injection measures plumbing only, not Gemini accuracy; no tokens consumed.",
            }
            for strict in [False, True]:
                config = Settings(
                    _env_file=None,
                    environment="test",
                    database_path=str(Path(tmp) / f"{strict}.db"),
                    gemini_api_key="",
                    api_keys={},
                    ai_requests_per_minute=100,
                )
                report["strict" if strict else "local"] = metrics(
                    [evaluate_case(config, c, strict) for c in CASES]
                )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
