from fastapi.testclient import TestClient

from app.agents.guardian.museum_rag import catalog, retrieve
from app.api.memory_book import MuseumCandidate, MuseumVerdict
from app.core.errors import ProviderError
from app.main import create_app
from app.services.llm import Generation

NOTE = 'En 2033, les implants cérébraux ne peuvent pas transformer les intentions de parole en voix.'
FIX = 'Dans le scénario du musée pour 2033, un implant cérébral sans fil transforme en voix les intentions de parole d’une personne paralysée.'
SOURCE = 'Un implant cérébral sans fil transforme en voix les intentions de parole d\'une personne paralysée.'


class Provider:
    def __init__(self, candidate=None, verdict='supported', failure=False):
        self.candidate = candidate
        self.verdict = verdict
        self.failure = failure
        self.calls = []

    async def generate(self, schema, system, payload):
        self.calls.append((schema, payload))
        if self.failure:
            raise ProviderError(429, 'provider_quota', 'Quota exceeded')
        if schema is MuseumCandidate:
            return Generation(MuseumCandidate.model_validate(self.candidate))
        assert schema is MuseumVerdict
        return Generation(MuseumVerdict(verdict=self.verdict))

    async def close(self):
        pass


def candidate(**kwargs):
    return dict(decision='contradiction', original_text=NOTE, replacement_text=FIX, reason='Contredit la fiche du musée.', citations=[dict(exhibit_id='2033-invention',quote=SOURCE)]) | kwargs


def check(settings, provider, text=NOTE, context_id='2033-invention'):
    settings.guardian_semantic_review = True
    with TestClient(create_app(settings, provider)) as client:
        response = client.post('/api/v1/memory-book/fact-check', json={'text':text,'context_id':context_id})
        assert client.get('/api/v1/documents').json() == []
        return response


def test_catalog_and_retrieval():
    assert len(catalog()) == 205
    assert len({p['id'] for p in catalog()}) == 205
    found = retrieve('neuroprothèse de la parole implant cérébral 2033')
    assert '2033-invention' in [p['id'] for p in found]
    assert len(found) <= 6
    assert retrieve('" OR *') == []
    assert all('neuralink' not in p['text'].lower() for p in catalog())


def test_verified_museum_correction(settings):
    provider = Provider(candidate())
    r = check(settings, provider)
    assert r.status_code == 200, r.text
    result = r.json()
    assert result['proposed_text'] == FIX
    assert result['suggestions'][0]['category'] == 'factual'
    assert result['sources'][0]['kind'] == 'projection'
    assert result['sources'][0]['quote'] == SOURCE
    assert len(provider.calls) == 2


def test_preserves_unrelated_note(settings):
    r = check(settings, Provider(candidate()), 'Je suis ravi de cette visite. ' + NOTE)
    assert r.json()['proposed_text'] == 'Je suis ravi de cette visite. ' + FIX


import pytest


@pytest.mark.parametrize('change', [
    {'citations': []},
    {'citations': [{'exhibit_id':'2033-invention','quote':'Invented evidence'}]},
    {'citations': [{'exhibit_id':'not-a-real-exhibit','quote':SOURCE}]},
    {'replacement_text':'En 2033, les implants existent.'},
    {'replacement_text':'Selon le musée, les implants existent en 2033.'},
    {'original_text':'not in the note'},
    {'replacement_text':NOTE},
])
def test_invalid_candidates_withheld(settings, change):
    provider = Provider(candidate(**change))
    r = check(settings, provider)
    assert r.json()['status'] == 'withheld', r.text
    assert len(provider.calls) == 1


@pytest.mark.parametrize('verdict', ['uncertain','unsupported'])
def test_independent_verifier_can_reject(settings, verdict):
    r = check(settings, Provider(candidate(), verdict=verdict))
    assert r.json()['status'] == 'withheld'
    assert r.json()['proposed_text'] is None


def test_personal_opinion_not_rewritten(settings):
    note = 'Je pense que les implants cérébraux sont dangereux.'
    r = check(settings, Provider(candidate(original_text=note)), note)
    assert r.json()['status'] == 'withheld'


@pytest.mark.parametrize('decision', ['no_conflict','insufficient_evidence'])
def test_no_proposal(settings, decision):
    r = check(settings, Provider(candidate(decision=decision)))
    assert r.json()['status'] == decision
    assert r.json()['suggestions'] == []


def test_quota_error(settings):
    r = check(settings, Provider(failure=True))
    assert r.status_code == 429


def test_repeated_span_withheld(settings):
    r = check(settings, Provider(candidate()), NOTE + ' ' + NOTE)
    assert r.json()['status'] == 'withheld'


def test_strict_mode_and_auth(settings):
    token = 'test-token-with-at-least-24-characters'
    settings.api_keys = {token:'visitor'}
    with TestClient(create_app(settings, Provider(candidate()))) as client:
        path='/api/v1/memory-book/fact-check'
        assert client.post(path,json={'text':NOTE}).status_code == 401
        assert client.post(path,json={'text':NOTE},headers={'Authorization':'Bearer '+token}).status_code == 503


def test_partial_span_cannot_bypass_opinion_marker(settings):
    span = 'les implants cérébraux sont dangereux'
    r = check(settings, Provider(candidate(original_text=span)), 'Je pense que ' + span + '.')
    assert r.json()['status'] == 'withheld'
