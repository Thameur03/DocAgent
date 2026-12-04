import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.agents.guardian.cardinality import cardinality_changed
from app.core.config import Settings
from app.core.errors import AppError
from app.models.schemas import Analysis, Document, Reference, Revision
from app.services.documents import segment, validate_text


def uid(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def now() -> str:
    return datetime.now(UTC).isoformat()


DDL = """
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS documents (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), title TEXT NOT NULL,
 version INTEGER NOT NULL, original_text TEXT NOT NULL, current_text TEXT NOT NULL,
 original_file BLOB, original_filename TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paragraphs (
 document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 id TEXT NOT NULL, text TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
 PRIMARY KEY(document_id, id)
);
CREATE TABLE IF NOT EXISTS analyses (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 source_version INTEGER NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS suggestions (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 analysis_id TEXT NOT NULL REFERENCES analyses(id) ON DELETE CASCADE, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 analysis_id TEXT NOT NULL REFERENCES analyses(id) ON DELETE CASCADE, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
 document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 version INTEGER NOT NULL, text TEXT NOT NULL, paragraphs TEXT NOT NULL,
 suggestion_id TEXT, created_at TEXT NOT NULL, PRIMARY KEY(document_id,version)
);
CREATE TABLE IF NOT EXISTS messages (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 source_version INTEGER NOT NULL, message TEXT NOT NULL, response TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reference_documents (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 title TEXT NOT NULL, original_text TEXT NOT NULL, original_file BLOB, original_filename TEXT
);
CREATE TABLE IF NOT EXISTS reference_chunks (
 id INTEGER PRIMARY KEY, reference_id TEXT NOT NULL REFERENCES reference_documents(id) ON DELETE CASCADE,
 paragraph_id TEXT NOT NULL, text TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS reference_fts USING fts5(
 text, content='reference_chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS reference_insert AFTER INSERT ON reference_chunks BEGIN
 INSERT INTO reference_fts(rowid,text) VALUES (new.id,new.text);
END;
CREATE TRIGGER IF NOT EXISTS reference_delete AFTER DELETE ON reference_chunks BEGIN
 INSERT INTO reference_fts(reference_fts,rowid,text) VALUES ('delete',old.id,old.text);
END;
CREATE TABLE IF NOT EXISTS agent_runs (
 id INTEGER PRIMARY KEY, analysis_id TEXT NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
 payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_owner ON documents(owner_id);
CREATE INDEX IF NOT EXISTS analyses_doc ON analyses(document_id);
CREATE INDEX IF NOT EXISTS suggestions_doc ON suggestions(document_id);
CREATE INDEX IF NOT EXISTS findings_doc ON findings(document_id);
CREATE INDEX IF NOT EXISTS references_doc ON reference_documents(document_id);
CREATE INDEX IF NOT EXISTS messages_doc ON messages(document_id);
CREATE INDEX IF NOT EXISTS chunks_reference ON reference_chunks(reference_id);
"""


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.path = str(Path(settings.database_path).resolve())

    def initialize(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(DDL)
            db.execute("PRAGMA user_version=1")

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _owned(self, db, owner, document_id):
        row = db.execute(
            "SELECT * FROM documents WHERE id=? AND owner_id=?", (document_id, owner)
        ).fetchone()
        if row is None:
            raise AppError(404, "not_found", "Document not found")
        return row

    @staticmethod
    def check_version(row, expected):
        if expected is not None and row["version"] != expected:
            raise AppError(
                409, "stale_revision", "Document changed; reload and analyze its current revision"
            )

    def _paragraphs(self, db, document_id):
        return [
            dict(p)
            for p in db.execute(
                "SELECT id,text,start,end FROM paragraphs WHERE document_id=? ORDER BY start",
                (document_id,),
            )
        ]

    def _snapshot(self, db, row):
        return Document(
            id=row["id"],
            title=row["title"],
            version=row["version"],
            paragraphs=[
                {"id": p["id"], "text": p["text"]} for p in self._paragraphs(db, row["id"])
            ],
        )

    def _write_paragraphs(self, db, document_id, text):
        db.execute("DELETE FROM paragraphs WHERE document_id=?", (document_id,))
        db.executemany(
            "INSERT INTO paragraphs VALUES (?,?,?,?,?)",
            [(document_id, p["id"], p["text"], p["start"], p["end"]) for p in segment(text)],
        )

    def _revision(self, db, document_id, version, text, suggestion_id=None):
        paragraphs = [{"id": p["id"], "text": p["text"]} for p in segment(text)]
        db.execute(
            "INSERT INTO revisions VALUES (?,?,?,?,?,?)",
            (document_id, version, text, json.dumps(paragraphs), suggestion_id, now()),
        )

    def create(self, owner, title, text, original_file=None, filename=None):
        validate_text(text, self.settings)
        with self.connect(write=True) as db:
            count = db.execute(
                "SELECT count(*) FROM documents WHERE owner_id=?", (owner,)
            ).fetchone()[0]
            if count >= self.settings.max_documents_per_user:
                raise AppError(
                    429, "document_limit", "Document limit reached; delete unused documents"
                )
            document_id = uid("doc")
            db.execute("INSERT OR IGNORE INTO users VALUES (?)", (owner,))
            db.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?)",
                (document_id, owner, title, 1, text, text, original_file, filename, now()),
            )
            self._write_paragraphs(db, document_id, text)
            self._revision(db, document_id, 1, text)
            return self._snapshot(db, self._owned(db, owner, document_id))

    def get(self, owner, document_id):
        with self.connect() as db:
            return self._snapshot(db, self._owned(db, owner, document_id))

    def list(self, owner, limit=50, offset=0):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM documents WHERE owner_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (owner, limit, offset),
            )
            return [self._snapshot(db, r) for r in rows]

    def delete(self, owner, document_id):
        with self.connect(write=True) as db:
            self._owned(db, owner, document_id)
            db.execute("DELETE FROM documents WHERE id=?", (document_id,))

    def versions(self, owner, document_id):
        with self.connect() as db:
            self._owned(db, owner, document_id)
            return [
                Revision(
                    version=r["version"],
                    text=r["text"],
                    paragraphs=json.loads(r["paragraphs"]),
                    created_at=r["created_at"],
                    suggestion_id=r["suggestion_id"],
                )
                for r in db.execute(
                    "SELECT * FROM revisions WHERE document_id=? ORDER BY version", (document_id,)
                )
            ]

    def text(self, owner, document_id):
        with self.connect() as db:
            row = self._owned(db, owner, document_id)
            return row["title"], row["current_text"]

    def check_ai_capacity(self, owner, document_id):
        with self.connect() as db:
            self._owned(db, owner, document_id)
            count = db.execute(
                "SELECT count(*) FROM analyses WHERE document_id=?", (document_id,)
            ).fetchone()[0]
            if count >= self.settings.max_analyses_per_document:
                raise AppError(429, "analysis_limit", "Analysis history limit reached")

    def save_analysis(self, owner, result: Analysis, message=None, response=None):
        with self.connect(write=True) as db:
            row = self._owned(db, owner, result.document_id)
            self.check_version(row, result.source_version)
            count = db.execute(
                "SELECT count(*) FROM analyses WHERE document_id=?", (result.document_id,)
            ).fetchone()[0]
            if count >= self.settings.max_analyses_per_document:
                raise AppError(429, "analysis_limit", "Analysis history limit reached")
            db.execute(
                "INSERT INTO analyses VALUES (?,?,?,?,?)",
                (
                    result.analysis_id,
                    result.document_id,
                    result.source_version,
                    result.model_dump_json(),
                    now(),
                ),
            )
            for table, values in (
                ("suggestions", result.suggestions),
                ("findings", result.findings),
            ):
                db.executemany(
                    f"INSERT INTO {table} VALUES (?,?,?,?)",
                    [
                        (v.id, result.document_id, result.analysis_id, v.model_dump_json())
                        for v in values
                    ],
                )
            db.executemany(
                "INSERT INTO agent_runs(analysis_id,payload) VALUES (?,?)",
                [(result.analysis_id, run.model_dump_json()) for run in result.agent_runs],
            )
            if message is not None:
                count = db.execute(
                    "SELECT count(*) FROM messages WHERE document_id=?", (result.document_id,)
                ).fetchone()[0]
                if count >= self.settings.max_messages_per_document:
                    raise AppError(429, "message_limit", "Message history limit reached")
                db.execute(
                    "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                    (
                        uid("msg"),
                        result.document_id,
                        result.source_version,
                        message,
                        response.model_dump_json(),
                        now(),
                    ),
                )

    def items(self, owner, document_id, table):
        assert table in {"suggestions", "findings"}
        with self.connect() as db:
            self._owned(db, owner, document_id)
            return [
                json.loads(r[0])
                for r in db.execute(
                    f"SELECT payload FROM {table} WHERE document_id=? ORDER BY rowid",
                    (document_id,),
                )
            ]

    def decide_suggestion(self, owner, suggestion_id, decision, expected_version):
        with self.connect(write=True) as db:
            item = db.execute(
                "SELECT s.* FROM suggestions s JOIN documents d ON d.id=s.document_id WHERE s.id=? AND d.owner_id=?",
                (suggestion_id, owner),
            ).fetchone()
            if item is None:
                raise AppError(404, "not_found", "Suggestion not found")
            row = self._owned(db, owner, item["document_id"])
            self.check_version(row, expected_version)
            suggestion = json.loads(item["payload"])
            if suggestion["status"] != "pending":
                raise AppError(409, "already_decided", "Suggestion already has a decision")
            if decision == "accepted":
                self.check_version(row, suggestion["source_version"])
                paragraph = db.execute(
                    "SELECT * FROM paragraphs WHERE document_id=? AND id=?",
                    (row["id"], suggestion["paragraph_id"]),
                ).fetchone()
                if paragraph is None or paragraph["text"].count(suggestion["original_text"]) != 1:
                    raise AppError(
                        409, "invalid_anchor", "Suggestion no longer matches a unique passage"
                    )
                before = paragraph["text"]
                after = before.replace(suggestion["original_text"], suggestion["replacement_text"], 1)
                # Recheck even proposals persisted before the cardinality safeguard existed.
                if cardinality_changed(before, after):
                    raise AppError(
                        409, "unsafe_cardinality_change", "Edit may change entity counts; reject and regenerate it"
                    )
                offset = paragraph["start"] + before.index(suggestion["original_text"])
                text = row["current_text"]
                text = (
                    text[:offset]
                    + suggestion["replacement_text"]
                    + text[offset + len(suggestion["original_text"]) :]
                )
                validate_text(text, self.settings)
                db.execute(
                    "UPDATE documents SET current_text=?,version=version+1 WHERE id=?",
                    (text, row["id"]),
                )
                self._write_paragraphs(db, row["id"], text)
                self._revision(db, row["id"], row["version"] + 1, text, suggestion_id)
            suggestion["status"] = decision
            db.execute(
                "UPDATE suggestions SET payload=? WHERE id=?",
                (json.dumps(suggestion), suggestion_id),
            )
            return suggestion

    def decide_finding(self, owner, finding_id, status):
        with self.connect(write=True) as db:
            item = db.execute(
                "SELECT f.* FROM findings f JOIN documents d ON d.id=f.document_id WHERE f.id=? AND d.owner_id=?",
                (finding_id, owner),
            ).fetchone()
            if item is None:
                raise AppError(404, "not_found", "Finding not found")
            finding = json.loads(item["payload"])
            finding["status"] = status
            db.execute(
                "UPDATE findings SET payload=? WHERE id=?", (json.dumps(finding), finding_id)
            )
            return finding

    def add_reference(self, owner, document_id, title, text, original_file=None, filename=None):
        validate_text(text, self.settings)
        with self.connect(write=True) as db:
            self._owned(db, owner, document_id)
            count = db.execute(
                "SELECT count(*) FROM reference_documents WHERE document_id=?", (document_id,)
            ).fetchone()[0]
            if count >= self.settings.max_references_per_document:
                raise AppError(429, "reference_limit", "Reference limit reached")
            ref_id = uid("ref")
            db.execute(
                "INSERT INTO reference_documents VALUES (?,?,?,?,?,?)",
                (ref_id, document_id, title, text, original_file, filename),
            )
            parts = segment(text)
            db.executemany(
                "INSERT INTO reference_chunks(reference_id,paragraph_id,text) VALUES (?,?,?)",
                [(ref_id, p["id"], p["text"]) for p in parts],
            )
            return Reference(id=ref_id, title=title, paragraph_count=len(parts))

    def search(self, owner, document_id, query, limit=8):
        # Construct a quoted FTS expression ourselves: user input is never FTS syntax.
        tokens = list(dict.fromkeys(re.findall(r"[^\W_]{3,}", query.lower())))[:32]
        with self.connect() as db:
            self._owned(db, owner, document_id)
            if not tokens:
                return []
            expression = " OR ".join('"' + t + '"' for t in tokens)
            rows = db.execute(
                """SELECT c.reference_id AS reference_document_id,c.paragraph_id,c.text,r.title
                FROM reference_fts JOIN reference_chunks c ON c.id=reference_fts.rowid
                JOIN reference_documents r ON r.id=c.reference_id
                JOIN documents d ON d.id=r.document_id
                WHERE reference_fts MATCH ? AND r.document_id=? AND d.owner_id=?
                ORDER BY bm25(reference_fts) LIMIT ?""",
                (expression, document_id, owner, limit),
            )
            # Only bounded retrieved passages are sent to the provider.
            return [{**dict(r), "text": r["text"][:6000]} for r in rows]
