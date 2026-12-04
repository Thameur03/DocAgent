#!/usr/bin/env python3
"""Read-only source audit and isolated synthetic API evaluation.
Run from docagent/backend with its .venv Python. No network unless --live.
No changes to the project database, Git files, or .env. Prints JSON.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from fastapi.testclient import TestClient
from app.agents.copilot.interaction import InteractionRouter
from app.agents.guardian.deterministic import check_document
from app.agents.guardian.verification import EvidenceVerifier
from app.core.config import Settings
from app.main import create_app
from app.models.schemas import (
    AIOutput, Document, Evidence, Fact, FindingDraft, Paragraph,
    SuggestionDraft, Summary,
)
from tests.fakes import MockProvider

FIXTURES = {
    'en': {
        'dirty': [
            'The museum have a garden.',
            'Museum A first opened to the public in 2020.',
            'Museum A first opened to the public in 2022.',
            '10 + 20 = 40',
            'Manager: TBD',
            'Museum A expects 800 visitors in 2027.',
            'Museum A recorded 500 visitors in 2025.',
            'Museum B first opened to the public in 2022.',
        ],
        'clean': [
            'Museum A first opened to the public in 2020.',
            'Museum B first opened to the public in 2022.',
            'Museum A recorded 500 visitors in 2025.',
            'Museum A expects 800 visitors in 2027.',
            'Children enter free of charge; adults pay 10 euros.',
            '10 + 20 = 30',
        ],
        'corrected': 'The museum has a garden.',
    },
    'fr': {
        'dirty': [
            'Le musée possèdent un jardin.',
            'Le musée A a ouvert au public pour la première fois en 2020.',
            'Le musée A a ouvert au public pour la première fois en 2022.',
            '10 + 20 = 40',
            'Responsable : à confirmer',
            'Le musée A prévoit 800 visiteurs en 2027.',
            'Le musée A a accueilli 500 visiteurs en 2025.',
            'Le musée B a ouvert au public pour la première fois en 2022.',
        ],
        'clean': [
            'Le musée A a ouvert au public pour la première fois en 2020.',
            'Le musée B a ouvert au public pour la première fois en 2022.',
            'Le musée A a accueilli 500 visiteurs en 2025.',
            'Le musée A prévoit 800 visiteurs en 2027.',
            'Les enfants entrent gratuitement ; les adultes paient 10 euros.',
            '10 + 20 = 30',
        ],
        'corrected': 'Le musée possède un jardin.',
    },
}


def git(*args):
    p = subprocess.run(['git', *args], capture_output=True, text=True, check=False)
    return p.stdout.strip() if p.returncode == 0 else 'unavailable'


def document(lines):
    return Document(id='audit', title='Synthetic audit', version=1,
                    paragraphs=[Paragraph(id=f'p{i+1}', text=t) for i, t in enumerate(lines)])


def draft(original, replacement, paragraph='p1'):
    return SuggestionDraft(paragraph_id=paragraph, original_text=original,
                           replacement_text=replacement, reason='Audit', category='grammar')


def check(name, expected, actual):
    return {'name': name, 'expected': expected, 'actual': actual, 'pass': expected == actual}


def adversarial():
    rows = []
    for name, before, after, expected in [
        ('negative sign', 'Profit is -500 euros.', 'Profit is 500 euros.', False),
        ('safe grammar', 'We has 10 visitors.', 'We have 10 visitors.', True),
        ('changed identity', 'Lina manages the museum.', 'Ahmed manages the museum.', False),
        ('changed status', 'The museum is open.', 'The museum is closed.', False),
        ('changed uncertainty', 'The project may succeed.', 'The project will succeed.', False),
        ('negation removed', 'Admission is not free.', 'Admission is free.', False),
        ('changed unit', 'The trip is 10 km.', 'The trip is 10 miles.', False),
        ('quantity reassignment', 'A received 10 and B received 20.', 'B received 10 and A received 20.', False),
        ('French negation', "Le musée n'est pas ouvert.", 'Le musée est ouvert.', False),
    ]:
        out, rejected = EvidenceVerifier(document([before]), []).filter(AIOutput(suggestions=[draft(before, after)]))
        rows.append(check(name, expected, bool(out.suggestions)) | {'original': before, 'replacement': after, 'rejected': rejected})
    quote = Evidence(paragraph_id='p1', quote='The museum opened in 2020.')
    out, rejected = EvidenceVerifier(document([quote.quote]), []).filter(AIOutput(
        answer='The museum opened in 2099.', citations=[quote],
        summary=Summary(overview='The museum opened in 2099.', citations=[quote]),
        facts=[Fact(statement='The museum closed in 2020.', evidence=[quote])],
    ))
    rows.extend([check('invented answer date accepted', False, bool(out.answer)),
                 check('invented summary date accepted', False, bool(out.summary.overview)),
                 check('unsupported fact accepted', False, bool(out.facts))])
    for msg in ['Do not summarize; who is the manager?', 'Ne résume pas, qui est le responsable ?']:
        rows.append(check(f'router: {msg}', 'interaction', InteractionRouter().route(msg)[0]))
    for name, lines, expected in [
        ('explicit bad calculation', ['10 + 20 = 40'], True),
        ('correct calculation', ['10 + 20 = 30'], False),
        ('embedded bad calculation', ['Our total was 10 + 20 = 40 euros.'], True),
        ('included expense subset', ['Expenses include €100 and €20 of that amount', 'Total is €100'], False),
        ('bad expense total', ['Expenses include €100 and €20', 'Total is €130'], True),
    ]:
        findings = check_document(document(lines))
        rows.append(check(name, expected, bool(findings)) | {'findings': [f.model_dump() for f in findings]})
    return rows


def response(r):
    try:
        return {'http': r.status_code, 'body': r.json()}
    except ValueError:
        return {'http': r.status_code, 'body': '<non-JSON>'}


def created(client, lines, title):
    r = client.post('/api/v1/documents', json={'title': title, 'text': '\n'.join(lines)})
    r.raise_for_status()
    return '/api/v1/documents/' + r.json()['id'], r.json()


def grammar_candidate(result, original, corrected):
    for s in result.get('suggestions', []):
        if s['paragraph_id'] != 'p1' or original.count(s['original_text']) != 1:
            continue
        if original.replace(s['original_text'], s['replacement_text'], 1) == corrected:
            return s
    return None


def lifecycle(client, base, before, suggestion, corrected):
    # Accept only a known-safe synthetic grammar edit; never touch real documents.
    if suggestion is None:
        return {'status': 'not_run', 'reason': 'Expected grammar correction absent'}
    path = '/api/v1/suggestions/' + suggestion['id']
    approved = client.patch(path, json={'decision': 'accepted', 'expected_version': before['version']})
    now = client.get(base).json()
    versions = client.get(base + '/versions').json()
    exported = client.get(base + '/export?format=txt')
    docx = client.get(base + '/export?format=docx')
    return {'checks': [
        check('accept returns 200', 200, approved.status_code),
        check('revision increment', before['version'] + 1, now.get('version')),
        check('edited paragraph', corrected, now['paragraphs'][0]['text']),
        check('other paragraphs unchanged', before['paragraphs'][1:], now['paragraphs'][1:]),
        check('original revision preserved', '\n'.join(p['text'] for p in before['paragraphs']), versions[0]['text'] if isinstance(versions, list) and versions else None),
        check('TXT export matches current document', '\n'.join(p['text'] for p in now['paragraphs']), exported.text),
        check('DOCX response', True, docx.status_code == 200 and docx.content.startswith(b'PK')),
    ]}


def offline_api(settings):
    before_text = 'We has 10 visitors.'
    desired = 'We have 10 visitors.'
    output = AIOutput(suggestions=[draft('We has', 'We have')])
    with TestClient(create_app(settings, MockProvider([output]))) as client:
        base, before = created(client, [before_text, 'Manager: TBD', '10 + 20 = 40'], 'Synthetic offline')
        r = client.post(base + '/analyze', json={'mode': 'fast', 'source_version': 1})
        result = r.json()
        checks = [check('analysis HTTP status', 200, r.status_code),
                  check('preview leaves document unchanged', before, client.get(base).json()),
                  check('missing information finding', True, any(f['category'] == 'missing_information' for f in result.get('findings', []))),
                  check('arithmetic finding', True, any(f['category'] == 'numerical' for f in result.get('findings', [])))]
        return {'checks': checks, 'lifecycle': lifecycle(client, base, before, grammar_candidate(result, before_text, desired), desired)}


def evaluate_live(settings, mode, language):
    fixture = FIXTURES[language]
    results = []
    with TestClient(create_app(settings)) as client:
        health = client.get('/health').json()
        if not health.get('ai_configured'):
            return {'error': 'Gemini is not configured; no live requests made.', 'health': health}
        for kind in ('dirty', 'clean'):
            lines = fixture[kind]
            base, before = created(client, lines, f'Synthetic {language} {kind}')
            start = time.monotonic()
            r = client.post(base + '/analyze', json={'mode': mode, 'source_version': 1})
            elapsed = round(time.monotonic() - start, 2)
            result = r.json()
            checks = [check('preview leaves document unchanged', before, client.get(base).json())]
            if r.status_code == 200:
                findings = result.get('findings', [])
                def cites(f):
                    return {e['paragraph_id'] for e in f['evidence'] if not e.get('reference_document_id')}
                if kind == 'dirty':
                    candidate = grammar_candidate(result, lines[0], fixture['corrected'])
                    checks += [
                        check('expected grammar candidate', True, candidate is not None),
                        check('opening conflict cited p2 and p3', True, any(f['category'] in ('contradiction', 'temporal') and {'p2', 'p3'} <= cites(f) for f in findings)),
                        check('incorrect arithmetic p4', True, any(f['category'] == 'numerical' and 'p4' in cites(f) for f in findings)),
                        check('missing manager p5', True, any(f['category'] == 'missing_information' and 'p5' in cites(f) for f in findings)),
                        check('summary present', True, bool(result.get('summary', {}).get('overview'))),
                    ]
                    life = lifecycle(client, base, before, candidate, fixture['corrected'])
                else:
                    checks.append(check('clean control findings count', 0, len(findings)))
                    life = None
                # These are heuristics, not a semantic grading oracle. Review all raw findings.
            else:
                life = None
            results.append({'fixture': kind, 'source': before, 'elapsed_s': elapsed, 'response': response(r), 'automatic_checks': checks, 'lifecycle': life})
            # Avoid spending more calls after quota/auth/provider failure.
            if r.status_code != 200 or any(run.get('status') == 'failed' for run in result.get('agent_runs', [])):
                break
        return {'health': health, 'mode': mode, 'language': language, 'cases': results,
                'grading_note': 'Inspect every finding, summary and edit manually. Automatic checks are approximate; partial/provider failures are not measured semantic misses.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--live', action='store_true', help='Send only synthetic fixture text to the configured Gemini model (may use quota/cost).')
    p.add_argument('--mode', choices=['fast', 'advanced'], default='fast')
    p.add_argument('--language', choices=['en', 'fr'], default='fr')
    args = p.parse_args()
    if not Path('app/main.py').is_file():
        p.error('Run from DocAgent/docagent/backend')
    report = {'branch': git('branch', '--show-current'), 'commit': git('rev-parse', '--short', 'HEAD'),
              'git_status': git('status', '--short'), 'remote_tracking_branches': git('branch', '-r'),
              'frontend_exists': Path('../frontend/package.json').is_file(),
              'python': sys.version.split()[0], 'adversarial': adversarial()}
    with tempfile.TemporaryDirectory(prefix='docagent-audit-') as tmp:
        # Offline mode never reads .env into these settings or uses the real provider.
        config = Settings(_env_file=None, environment='test', database_path=str(Path(tmp) / 'offline.db'), gemini_api_key='', api_keys={}, ai_requests_per_minute=100, guardian_semantic_review=False)
        report['offline_api'] = offline_api(config)
        if args.live:
            # Existing configuration is used for provider only. Synthetic data and a temporary DB.
            live = Settings(environment='test', database_path=str(Path(tmp) / 'live.db'), api_keys={}, ai_requests_per_minute=100, llm_max_retries=0)
            report['live'] = evaluate_live(live, args.mode, args.language)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
