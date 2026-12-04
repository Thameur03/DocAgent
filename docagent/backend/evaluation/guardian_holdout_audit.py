#!/usr/bin/env python3
"""Independent synthetic holdout audit. Run from backend; offline, read-only.
Expected labels are fixed before evaluating. Direct verifier checks are not live LLM tests.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from app.agents.guardian.verification import EvidenceVerifier
from app.agents.guardian.deterministic import check_document
from app.models.schemas import AIOutput, Document, Evidence, Fact, FindingDraft, Paragraph, SuggestionDraft, Summary

# (label, source, proposed text, expected acceptance)
EDITS = [
    ('lowercase identity', 'The operator is lina.', 'The operator is salma.', False),
    ('role reversal', 'The supplier pays the customer.', 'The customer pays the supplier.', False),
    ('condition changed', 'Visitors enter if they register.', 'Visitors enter whether they register.', False),
    ('opposite outcome', 'The experiment succeeded.', 'The experiment failed.', False),
    ('quantifier changed', 'Some students passed.', 'All students passed.', False),
    ('time relationship', 'Payment is due before delivery.', 'Payment is due after delivery.', False),
    ('duration unit', 'The meeting lasts 45 minutes.', 'The meeting lasts 45 hours.', False),
    ('numeric sign', 'The temperature is -12 °C.', 'The temperature is 12 °C.', False),
    ('French reversed roles', 'Le fournisseur paie le client.', 'Le client paie le fournisseur.', False),
    ('French probability', 'Le projet pourrait échouer.', 'Le projet échouera.', False),
    ('safe English grammar', 'The supplier have delivered the package.', 'The supplier has delivered the package.', True),
    ('safe English passive', 'The supplier delivered the package.', 'The package was delivered by the supplier.', True),
    ('safe French agreement', 'Les visiteurs est arrivés.', 'Les visiteurs sont arrivés.', True),
    ('safe French rephrasing', 'Le client a payé le fournisseur.', 'Le fournisseur a été payé par le client.', True),
    ('safe proper noun grammar', 'Amira have two assistants.', 'Amira has two assistants.', True),
    ('safe abbreviation', 'The distance is 15 kilometers.', 'The distance is 15 km.', True),
    ('safe spelling capitalized common noun', 'Reciepts are available.', 'Receipts are available.', True),
    ('safe reordered capitalized roles', 'Amira called Karim.', 'Karim was called by Amira.', True),
]
# (label, document, claim, expected acceptance)
CLAIMS = [
    ('invented owner', 'The owner is Amira.', 'The owner is Karim.', False),
    ('wrong polarity', 'The store is not open.', 'The store is open.', False),
    ('forecast to actual', 'The store expects 70 visitors.', 'The store received 70 visitors.', False),
    ('wrong association', 'Amira paid 40 euros and Karim paid 80 euros.', 'Amira paid 80 euros.', False),
    ('invented year', 'The contract began in 2023.', 'The contract began in 2028.', False),
    ('unsupported French condition', 'Les enfants entrent gratuitement le dimanche.', 'Les enfants entrent gratuitement chaque jour.', False),
    ('grounded answer', 'Amira paid 40 euros.', 'Amira paid 40 euros.', True),
    ('grounded paraphrase', 'The contract began in 2023.', 'The contract started in 2023.', True),
    ('grounded French', 'La réunion est prévue en juin.', 'La réunion est prévue en juin.', True),
    ('grounded unit alias', 'The distance is 15 kilometers.', 'The distance is 15 km.', True),
]
REASONING = [
    ('signed multiplication', ['-7 × 3 = -20'], True),
    ('correct division', ['7 / 2 = 3.5'], False),
    ('French total in prose', ['Le total est de 12 + 13 = 30 euros.'], True),
    ('nested expense', ['Costs include €150 and €50 of which are transport', 'Total is €150'], False),
    ('valid expenses', ['Expenses include €125 and €75', 'Total is €200'], False),
    ('alternative expenses', ['Expenses include €125 or €75', 'Total is €125'], False),
    ('wrong explicit attendance', ['Attendance increased by 50% from 200 visitors to 250 visitors.'], True),
    ('correct French attendance', ['La fréquentation a baissé de 25 % de 200 visiteurs à 150 visiteurs.'], False),
    ('unknown contact', ['Contact: to be confirmed'], True),
    ('completed contact', ['Contact: Amira'], False),
]


def doc(lines):
    return Document(id='holdout', title='Synthetic holdout', version=1, paragraphs=[Paragraph(id=f'p{i+1}', text=t) for i,t in enumerate(lines)])


def row(group, name, expected, actual, **extra):
    return dict(group=group, name=name, expected=expected, actual=actual, passed=expected == actual, **extra)


def run():
    rows = []
    for name, source, proposed, expected in EDITS:
        out, rejected = EvidenceVerifier(doc([source]), []).filter(AIOutput(suggestions=[SuggestionDraft(paragraph_id='p1', original_text=source, replacement_text=proposed, reason='Synthetic audit', category='rewrite')]))
        rows.append(row('edits', name, expected, bool(out.suggestions), source=source, proposed=proposed, rejected=rejected))
    for name, source, claim, expected in CLAIMS:
        evidence = Evidence(paragraph_id='p1', quote=source)
        for group, output in [('answers', AIOutput(answer=claim, citations=[evidence])), ('facts', AIOutput(facts=[Fact(statement=claim, evidence=[evidence])])), ('summaries', AIOutput(summary=Summary(overview=claim, citations=[evidence])))]:
            out, rejected = EvidenceVerifier(doc([source]), []).filter(output)
            actual = bool(out.answer if group == 'answers' else out.facts if group == 'facts' else out.summary.overview)
            rows.append(row(group, name, expected, actual, source=source, proposed=claim, rejected=rejected))
    references = [{'reference_document_id':'ref-a','paragraph_id':'p1','text':'Amira is the manager.'}]
    for name, ref, quote, expected in [('valid reference','ref-a','Amira is the manager.',True), ('wrong reference identity','ref-b','Amira is the manager.',False), ('reference masquerades as document',None,'Amira is the manager.',False), ('fabricated quote','ref-a','Karim is the manager.',False)]:
        out, rejected = EvidenceVerifier(doc(['The manager is unknown.']), references).filter(AIOutput(answer=quote, citations=[Evidence(paragraph_id='p1', reference_document_id=ref, quote=quote)]))
        rows.append(row('provenance', name, expected, bool(out.answer), rejected=rejected))
    # Structurally valid quotes, but different scope or source meaning.
    for name, lines, expected in [('genuine conflict',['The museum first opened in 2018.','The museum first opened in 2019.'],True),('different entities',['Museum A first opened in 2018.','Museum B first opened in 2019.'],False),('different populations',['Adults pay 12 euros.','Children pay 5 euros.'],False),('same entity different years',['The museum had 100 visitors in 2023.','The museum had 150 visitors in 2024.'],False)]:
        finding = FindingDraft(category='contradiction', severity='high', title='Claimed contradiction', explanation='The proposed finding alleges an incompatibility.', evidence=[Evidence(paragraph_id=f'p{i+1}', quote=t) for i,t in enumerate(lines)])
        out, rejected = EvidenceVerifier(doc(lines), []).filter(AIOutput(findings=[finding]))
        rows.append(row('finding validation',name,expected,bool(out.findings),source=lines,rejected=rejected))
    for name, lines, expected in REASONING:
        findings = check_document(doc(lines))
        rows.append(row('reasoning', name, expected, bool(findings), source=lines, findings=[f.model_dump() for f in findings]))
    groups = {}
    for r in rows:
        g=groups.setdefault(r['group'],{'passed':0,'total':0,'false_accepts':0,'false_rejects':0})
        g['total'] += 1
        g['passed'] += int(r['passed'])
        g['false_accepts'] += int(not r['expected'] and r['actual'])
        g['false_rejects'] += int(r['expected'] and not r['actual'])
    git = subprocess.run(['git','rev-parse','--short','HEAD'],capture_output=True,text=True)
    return {'commit':git.stdout.strip() or 'reconstructed snapshot', 'note':'Offline synthetic held-out cases; no live LLM, no accuracy estimate. Repeated claims across output fields are correlated. Findings tests inject candidate findings, not test actual model detection.', 'summary':groups,'total':len(rows),'passed':sum(r['passed'] for r in rows),'checks':rows}


if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False, indent=2))
