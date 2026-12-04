"""Bounded retrieval from a bundled, read-only snapshot of the museum."""
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from functools import lru_cache
from pathlib import Path

STOP = set('a au aux de du des le la les un une et en est sont ce cette ces que qui dans pour par sur avec il elle ils elles je nous vous on ne pas plus se son sa ses the a an of in is are was were and to for that this it has have'.split())


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.lower()) if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def catalog():
    path = Path(__file__).resolve().parents[2] / 'knowledge' / 'museum_passages.json'
    return json.loads(path.read_text(encoding='utf-8'))['passages']


def retrieve(text, context_id='', limit=6):
    """FTS5 lexical retrieval with a bounded current-context boost. No client sources."""
    rows = catalog()
    by_id = {r['id']: r for r in rows}
    tokens = list(dict.fromkeys(t for t in re.findall(r'\b\w+\b', normalize(text)) if len(t) >= 3 and t not in STOP))[:64]
    ids = []
    if tokens:
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE VIRTUAL TABLE passages USING fts5(id UNINDEXED, content, tokenize="unicode61 remove_diacritics 2")')
            db.executemany('INSERT INTO passages VALUES (?,?)', [(r['id'], f"{r['year']} {r['title']} {r['title']} {r['text']}") for r in rows])
            query = ' OR '.join('"' + t + '"' for t in tokens)
            ids = [r[0] for r in db.execute('SELECT id FROM passages WHERE passages MATCH ? ORDER BY bm25(passages), id LIMIT ?', (query, limit))]
    if context_id in by_id:
        ids = [context_id] + [i for i in ids if i != context_id]
    return [by_id[i] for i in ids[:limit]]


# Explicitly subjective language is not a factual correction target.
OPINION = re.compile(r"\b(?:je pense|je crois|je trouve|j['’]imagine|à mon avis|selon moi|i think|i believe|in my opinion|i imagine|pourrait|pourraient|peut-être|might|could|perhaps)\b", re.I)


def subjective_context(note, original):
    # Inspect the surrounding sentence as well as the proposed span: an AI
    # must not sidestep "I think" by selecting only the following clause.
    start = note.index(original)
    left = max(note.rfind(mark, 0, start) for mark in '.!?;\n') + 1
    end = start + len(original)
    boundaries = [note.find(mark, end) for mark in '.!?;\n']
    right = min((pos for pos in boundaries if pos >= 0), default=len(note))
    return bool(OPINION.search(note[left:right]))


def preserve_scope(replacement, sources):
    """A projection or fiction must never be presented as established reality."""
    s = normalize(replacement)
    if not re.search(r'\b(musee|museum|memoires 2046)\b', s):
        return False
    kinds = {r['kind'] for r in sources}
    if 'projection' in kinds and not re.search(r'\b(projection|scenario|hypothese|projected|projection|scenario|hypothetical)\b', s):
        return False
    if 'fiction' in kinds and not re.search(r'\b(fiction|fictif|fictive|imaginaire|fictional|imagined)\b', s):
        return False
    return True
