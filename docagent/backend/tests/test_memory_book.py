from fastapi.testclient import TestClient

from app.main import create_app
from app.models.schemas import AIOutput
from evaluation.guardian_pipeline_audit import InjectedProvider
from tests.test_guardian import edit


def test_note_correction_is_verified_and_not_stored(settings):
    settings.guardian_semantic_review = True
    before = "The guides is ready."
    after = "The guides are ready."
    provider = InjectedProvider(AIOutput(suggestions=[edit(before, after)]), True)
    with TestClient(create_app(settings, provider)) as client:
        response = client.post('/api/v1/memory-book/correct', json={'text': before})
        assert response.status_code == 200, response.text
        [suggestion] = response.json()['suggestions']
        assert response.json()['proposed_text'] == after
        assert before.replace(suggestion['original_text'], suggestion['replacement_text'], 1) == after
        assert client.get('/api/v1/documents').json() == []
        assert any('review_items' in c['payload'] for c in provider.calls)


def test_note_blocks_unsafe_number_change(settings):
    settings.guardian_semantic_review = True
    before = 'The guides is ready.'
    provider = InjectedProvider(AIOutput(suggestions=[edit(before, 'The guide is ready.')]), True)
    with TestClient(create_app(settings, provider)) as client:
        response = client.post('/api/v1/memory-book/correct', json={'text': before})
        assert response.status_code == 200, response.text
        assert response.json()['suggestions'] == []


def test_note_requires_strict_and_auth(settings):
    token = 'test-token-with-at-least-24-characters'
    settings.api_keys = {token: 'visitor'}
    with TestClient(create_app(settings)) as client:
        assert client.post('/api/v1/memory-book/correct', json={'text': 'Hello'}).status_code == 401
        headers = {'Authorization': 'Bearer ' + token}
        assert client.post('/api/v1/memory-book/correct', json={'text': 'Hello'}, headers=headers).status_code == 503
        assert client.post('/api/v1/memory-book/correct', json={'text': 'a\nb'}, headers=headers).status_code == 422


FRENCH_NOTE = ("Aujourd'hui, j'ai visiter le musée avec mes amis et nous avons découvert beaucoup de chose intéressantes. "
    "Les différentes invention présenté dans les salles était vraiment impressionnantes. "
    "Les chercheurs a travaillé pendant plusieurs années pour développés des nouvelles technologies. "
    "J'ai particulièrement aimer les expérience scientifique qui nous permet de mieux comprendres le monde. "
    "Cette visite ma appris que les découvertes du passé sont essentielle pour construire un avenir meilleur. "
    "Je recommande vivement cette musée à tous les personne qui s'intéresse à la sciences et au nouvelles technologies.")
FRENCH_CORRECTED = ("Aujourd'hui, j'ai visité le musée avec mes amis et nous avons découvert beaucoup de choses intéressantes. "
    "Les différentes inventions présentées dans les salles étaient vraiment impressionnantes. "
    "Les chercheurs ont travaillé pendant plusieurs années pour développer de nouvelles technologies. "
    "J'ai particulièrement aimé les expériences scientifiques qui nous permettent de mieux comprendre le monde. "
    "Cette visite m'a appris que les découvertes du passé sont essentielles pour construire un avenir meilleur. "
    "Je recommande vivement ce musée à toutes les personnes qui s'intéressent à la science et aux nouvelles technologies.")


def test_full_french_note_correction(settings):
    settings.guardian_semantic_review = True
    provider = InjectedProvider(AIOutput(suggestions=[edit(FRENCH_NOTE, FRENCH_CORRECTED)]), True)
    with TestClient(create_app(settings, provider)) as client:
        result = client.post('/api/v1/memory-book/correct', json={'text': FRENCH_NOTE}).json()
        assert result['proposed_text'] == FRENCH_CORRECTED, result
        assert len(result['suggestions']) == 1
        assert client.get('/api/v1/documents').json() == []
        assert len(provider.calls) == 2


def test_disjoint_note_edits_jointly_reviewed(settings):
    settings.guardian_semantic_review = True
    before = 'Les chercheurs a travaillé. La sciences est intéressante.'
    after = 'Les chercheurs ont travaillé. La science est intéressante.'
    provider = InjectedProvider(AIOutput(suggestions=[edit('chercheurs a', 'chercheurs ont'), edit('La sciences', 'La science')]), True)
    with TestClient(create_app(settings, provider)) as client:
        result = client.post('/api/v1/memory-book/correct', json={'text': before}).json()
        assert result['proposed_text'] == after, result
        assert len(result['suggestions']) == 1
        review = provider.calls[-1]['payload']['review_items']
        assert len(review) == 1
        assert review[0]['candidate']['original_text'] == before
        assert review[0]['candidate']['replacement_text'] == after


def test_combined_unsafe_note_still_blocked(settings):
    settings.guardian_semantic_review = True
    provider = InjectedProvider(AIOutput(suggestions=[edit('Les guides', 'Le guide'), edit('a visiter', 'a visité')]), True)
    with TestClient(create_app(settings, provider)) as client:
        result = client.post('/api/v1/memory-book/correct', json={'text': 'Les guides a visiter.'}).json()
        assert result['proposed_text'] is None, result
        assert len(provider.calls) == 1
        assert any('cardinality' in (run.get('details') or '') or 'meaning_markers' in (run.get('details') or '') for run in result['agent_runs'])


def test_overlapping_note_edits_withheld(settings):
    settings.guardian_semantic_review = True
    provider = InjectedProvider(AIOutput(suggestions=[edit('chercheurs a', 'chercheurs ont'), edit('a visiter', 'ont visité')]), True)
    with TestClient(create_app(settings, provider)) as client:
        result = client.post('/api/v1/memory-book/correct', json={'text': 'Les chercheurs a visiter.'}).json()
        assert result['proposed_text'] is None, result


def test_semantic_rejection_of_combined_note(settings):
    settings.guardian_semantic_review = True
    provider = InjectedProvider(AIOutput(suggestions=[edit('a visiter', 'a visité'), edit('la sciences', 'la science')]), False)
    with TestClient(create_app(settings, provider)) as client:
        result = client.post('/api/v1/memory-book/correct', json={'text': 'Il a visiter le musée de la sciences.'}).json()
        assert result['proposed_text'] is None, result
        assert len(provider.calls) == 2
