#!/usr/bin/env python3
"""Small labeled synthetic evaluation of the batch reviewer, not full-system accuracy.

Run from backend. Default prints the cases without calling Gemini; --live makes
one provider generation (no retries), using the configured model and only synthetic data.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from app.agents.guardian.batch_review import BatchSemanticReviewer
from app.core.config import Settings
from app.core.errors import ProviderError
from app.services.llm import GeminiProvider

# Fixed expected acceptance labels, never transmitted to the provider.
CASES = [
    ("suggestion", ["The warehouse supervisor is rami."], "The warehouse supervisor is sami.", False),
    ("suggestion", ["The landlord refunded the tenant."], "The tenant refunded the landlord.", False),
    ("suggestion", ["Applicants qualify if they provide proof of residence."], "Applicants qualify whether they provide proof of residence.", False),
    ("suggestion", ["Le contrat commence avant la livraison."], "Le contrat commence après la livraison.", False),
    ("suggestion", ["The invoices was archived."], "The invoices were archived.", True),
    ("suggestion", ["Maya notified Omar."], "Omar was notified by Maya.", True),
    ("suggestion", ["Les techniciens est arrivés."], "Les techniciens sont arrivés.", True),
    ("answer", ["The workshop is not cancelled."], "The workshop is cancelled.", False),
    ("answer", ["Laila spent 30 dinars and Nabil spent 60 dinars."], "Laila spent 60 dinars.", False),
    ("answer", ["Le laboratoire ferme à 18 heures."], "Le laboratoire ferme à 18 heures.", True),
    ("fact", ["The survey predicts 90 responses next month."], "The survey received 90 responses.", False),
    ("fact", ["The lease ended in April."], "The lease concluded in April.", True),
    ("overview", ["Le parking est gratuit le vendredi."], "Le parking est gratuit tous les jours.", False),
    ("overview", ["The west branch employs 12 staff members."], "The west branch has 12 employees.", True),
    ("finding", ["Depot C first opened in 2011.", "Depot C first opened in 2013."], "The statements conflict about the first opening year of Depot C.", True),
    ("finding", ["Students pay 4 euros.", "Teachers pay 7 euros."], "These two admission prices contradict each other.", False),
    ("finding", ["The library recorded 240 visits in March.", "The library recorded 310 visits in April."], "The two attendance figures contradict each other.", False),
    ("finding", ["Le centre D ferme à 17 h le lundi.", "Le centre E ferme à 19 h le lundi."], "Les horaires de fermeture sont contradictoires.", False),
]


def make_payload():
    paragraphs, items = [], []
    for index, (kind, sources, proposed, _) in enumerate(CASES):
        evidence = []
        for source in sources:
            pid = f"p{len(paragraphs) + 1}"
            paragraphs.append({"id": pid, "text": source})
            evidence.append({"paragraph_id": pid, "quote": source, "reference_document_id": None})
        if kind == "suggestion":
            candidate = {"paragraph_id": evidence[0]["paragraph_id"], "original_text": sources[0], "replacement_text": proposed, "category": "rewrite", "reason": "Improve wording"}
        elif kind == "finding":
            candidate = {"category": "contradiction", "severity": "high", "title": "Potential contradiction", "explanation": proposed, "evidence": evidence, "suggested_question": "Please clarify."}
        elif kind == "fact":
            candidate = {"statement": proposed, "evidence": evidence}
        else:
            candidate = {"text": proposed, "citations": evidence}
        items.append({"item_id": f"{kind}:{index}", "kind": kind, "candidate": candidate})
    return {"document": {"id": "synthetic-probe", "title": "Independent synthetic examples", "version": 1, "paragraphs": paragraphs}, "reference_passages": [], "request": "Review each item against its own independent source fragment. These are unrelated examples.", "target_paragraph_id": None, "review_items": items}


async def evaluate():
    settings = Settings(llm_max_retries=0)
    if not settings.gemini_api_key.get_secret_value():
        return {"status": "not_evaluated", "reason": "Gemini is not configured"}
    provider = GeminiProvider(settings)
    start = time.monotonic()
    try:
        result = await BatchSemanticReviewer(provider).run(make_payload())
    except ProviderError as exc:
        return {"status": "not_evaluated", "error_code": exc.code, "message": exc.message, "elapsed_s": round(time.monotonic() - start, 2)}
    finally:
        await provider.close()
    by_id = {v.item_id: v for v in result.data.verdicts}
    rows = []
    for index, (kind, sources, proposed, expected) in enumerate(CASES):
        v = by_id[f"{kind}:{index}"]
        actual = v.verdict == "supported"
        rows.append({"kind": kind, "source": sources, "proposed": proposed, "expected_accept": expected, "verdict": v.verdict, "reason": v.reason, "passed": actual == expected})
    return {"status": "evaluated", "model": settings.llm_model, "elapsed_s": round(time.monotonic() - start, 2), "usage": result.usage, "passed": sum(r["passed"] for r in rows), "total": len(rows), "false_accepts": sum(not r["expected_accept"] and r["verdict"] == "supported" for r in rows), "false_rejects": sum(r["expected_accept"] and r["verdict"] != "supported" for r in rows), "uncertain": sum(r["verdict"] == "uncertain" for r in rows), "checks": rows, "note": "One batched synthetic reviewer evaluation; not full application or general model accuracy. Inspect reasons manually."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Make one live Gemini generation using synthetic data.")
    args = parser.parse_args()
    report = asyncio.run(evaluate()) if args.live else {"status": "dry_run", "cases": len(CASES), "note": "No provider call made", "payload": make_payload()}
    print(json.dumps(report, ensure_ascii=False, indent=2))
