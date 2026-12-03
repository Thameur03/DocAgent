# DocAgent backend

FastAPI + SQLite + Gemini, independently runnable on Python 3.12. No Redis,
external vector database, or separate agent services are required. The default
model is `gemini-4-hydrogen`; `LLM_MODEL` overrides it. There is no automatic
fallback to unavailable models and no runtime mock provider.

`LLM_THINKING_LEVEL=low` is the interactive default. Use `medium`, `high`, or
`xhigh` when trading latency for reasoning depth, or `default` to omit this
parameter when changing to a model with different capabilities. The configuration
uses Google's documented [thinking levels](https://ai.google.dev/gemini-api/docs/thinking)
and [structured JSON output](https://ai.google.dev/gemini-api/docs/structured-output).

## Run locally

From the repository root:

```bash
bash backend/scripts/setup.sh
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Settings load from the repository-root `.env`; process environment variables take
precedence. Merge any missing settings from `backend/.env.example` into your
existing `.env` without replacing credentials. Paths in `DATABASE_PATH` are
relative to the working directory; use an absolute path for deployments.

OpenAPI: <http://127.0.0.1:8000/docs>. Health: `/health`. The health endpoint checks
SQLite and reports whether AI is configured; it does **not** claim the external
model is currently reachable. All document endpoints use `/api/v1`.

`requirements.lock` pins the entire tested environment, including test tools.
`pyproject.toml` records supported dependency ranges. To update dependencies,
use a fresh virtual environment, install `.[test]`, run the suite, and regenerate
the lock with `python -m pip freeze > requirements.lock` after removing editable
project entries. Do not update dependencies during deployment.

## Frontend integration

`docs/API_CONTRACT.md` is unchanged. Its existing paths, document structure,
analysis fields, suggestions, findings, chat shape and acceptance semantics are
implemented. This section documents previously unspecified request/response
details; it does not require frontend implementation changes.

| Endpoint | Request | Response |
| --- | --- | --- |
| `POST /documents` | JSON `{ "title": "Report", "text": "..." }` | Document, HTTP 201 |
| `POST /documents/import` | Multipart `file`, optional `title` | Document, HTTP 201 |
| `GET /documents` | Optional `limit` (1–100), `offset` | Document array |
| `GET /documents/{id}` | — | Document |
| `DELETE /documents/{id}` | — | HTTP 204 |
| `POST /documents/{id}/analyze` | Optional `{ "mode": "fast", "source_version": 1 }` | Analysis |
| `POST /documents/{id}/rewrite` | `{ "paragraph_id": "p1", "source_version": 1, "instruction": "Improve clarity" }` | ChatResponse with pending suggestions |
| `POST /documents/{id}/chat` | Contract's message, optional paragraph ID/version | ChatResponse |
| `POST /documents/{id}/summary` | Optional `{ "source_version": 1 }` | Structured summary |
| `POST /documents/{id}/references` | `{ "title": "Source", "text": "..." }` | Reference ID/title/paragraph count, HTTP 201 |
| `GET /documents/{id}/suggestions` | — | Suggestion array, including historical decisions |
| `PATCH /suggestions/{id}` | Contract's decision and expected version | Updated suggestion |
| `GET /documents/{id}/findings` | — | Finding array |
| `PATCH /findings/{id}` | `{ "status": "resolved" }`, `dismissed`, or `open` | Updated finding; never edits text |
| `GET /documents/{id}/versions` | — | Original and approved snapshots in version order |
| `GET /documents/{id}/export` | `format=docx` (default) or `txt` | Download of current approved text |

Summary fields: `overview`, `key_points`, `unresolved_issues`, `citations`.
Document citations contain `paragraph_id`, exact `quote`, and
`reference_document_id: null`. Reference citations include the reference's ID;
paragraph IDs are local to that reference. Reference ingestion uses JSON text;
the document import endpoint supports files. No internet research is performed.

Errors use `{ "error": { "code": "...", "message": "..." } }`, with sanitized
validation details when relevant. `401` means authentication required, `404`
means absent or inaccessible, `409` means stale/already decided, `413` means a
size limit, `415` unsupported format, and `422` invalid content. `429` includes
`Retry-After` for quota/admission/rate limits. Provider failures use `502`, `503`,
or `504`; partial analysis can return HTTP 200 with `status: "partial"` and failed
`agent_runs`. Always display analysis status rather than treating HTTP 200 as
complete AI success. No model output is synthesized when a provider fails.

Include `source_version` in AI requests where possible. It is checked both before
generation and atomically before saving results. Accepting a suggestion requires
both its original source revision and `expected_version` to match the document.
After acceptance, reload the document and reanalyze before accepting remaining
stale suggestions. Rejection is allowed against the current expected revision.
Render document and AI strings as text, never raw HTML.

## AI architecture and data integrity

- Fast mode uses one structured Gemini call for facts, corrections, coherence
  findings, and summary. Local FTS5 research and deterministic checks add no calls.
- Advanced mode extracts facts first, runs correction and coherence concurrently,
  verifies proposed edits semantically, and generates a summary. At most two
  provider calls run concurrently by default, globally within the process.
- Each provider call has a 90-second overall deadline including queueing/retry;
  at most one transient 5xx retry occurs. Quota, auth, unavailable model and bad
  structured responses are not retried. Advanced analysis may take several such
  stages; use a sufficiently long client/reverse-proxy timeout (up to 420 seconds).
- The interaction router handles French/English intent and paragraph selection;
  general questions are answered from the document and retrieved passages.
- All agents use the injectable `LLMProvider` interface. Pydantic validates every
  response. The transmitted JSON schema omits large length/cardinality bounds
  that exceed Gemini's grammar budget; those bounds remain enforced locally.
- Verbatim evidence must match a supplied source paragraph. Edits need a unique
  original anchor, unchanged numeric tokens and no overlapping spans. Advanced
  verification additionally checks semantic preservation. Unsupported output is
  discarded and the analysis reports partial status.
- Python checks cover explicit arithmetic expressions, explicitly itemized
  adjacent expense totals, visitor percentage changes and missing-field markers.
  They deliberately avoid inferring arithmetic from unrelated numbers.
- Documents and references are untrusted data, separated from system instructions.
  The model has no tools, credentials or arbitrary network/file access. AI text
  cannot trigger approvals. Citation matching does not prove semantic truth, and
  prompt injection/semantic correctness cannot be guaranteed; human review remains
  required for every edit.

Original extracted text, original uploaded bytes, and revision 1 are immutable.
Every nonblank source line gets a stable `p1`, `p2`, … ID. Edits stay within one
paragraph, so IDs remain stable. Exact offsets preserve surrounding whitespace
and line endings. Approval uses a SQLite `BEGIN IMMEDIATE` transaction and creates
a separate revision; rejection and resolving findings never alter text. Deletion
cascades through revisions, analyses, messages, references and the FTS index.

PDF import requires a text layer; OCR is not included. DOCX body paragraphs and
table cells are imported in order. Text export preserves stored text exactly;
DOCX export creates a new text-focused document. Complex formatting, drawings,
headers/footers and layout are not reconstructed; original upload bytes remain
stored. No automatic factual resolution or rich-text editor is implemented.

## Tests and live evaluation

```bash
cd backend
.venv/bin/python -m pytest -q
.venv/bin/ruff check app tests scripts
.venv/bin/ruff format --check app tests scripts
.venv/bin/python -m pip check
```

Default tests use an explicitly injected mock provider or HTTP transport fixtures;
they make no model calls and measure software behavior, not AI quality. Tests cover
ownership, persistence, parsing, FTS isolation, quotation validation, deterministic
checks, approval races, stale versions, partial failures, provider deadlines,
schema errors and concurrency/resource limits.

Optional real calls (send synthetic text to Google and may consume quota):

```bash
RUN_GEMINI_SMOKE=1 .venv/bin/python -m pytest tests/test_live.py -q
.venv/bin/python -m scripts.smoke --output /tmp/docagent-smoke.json
```

The smoke script records actual latency, token usage from Gemini, exact returned
output and whether the original was preserved. It exits nonzero for partial or
failed results. A smoke test is not a broad precision/recall benchmark. The existing
model-selection benchmark is preserved in `evaluation/model_benchmark.json`.
See `docs/STATUS_BACKEND.md` for executed checks and known limitations.

## Docker and deployment

```bash
docker compose -f backend/compose.yaml up --build -d
docker compose -f backend/compose.yaml logs --tail=100 backend
curl http://127.0.0.1:8000/health
```

The image pins its Python base digest and dependencies, runs as UID 10001, and
never copies `.env`, credentials, uploads or the local database into the image.
Compose binds localhost, uses a persistent named volume, drops capabilities,
sets a read-only root filesystem and enforces memory/CPU/PID limits. It runs one
ASGI worker: rate/admission limits are in-process. Do not scale workers or replicas
without adding shared rate limits and revisiting SQLite deployment constraints.

For a public deployment, set `ENVIRONMENT=production`, explicit `CORS_ORIGINS`, and
`API_KEYS` to a JSON map of strong random private bearer tokens to stable owner IDs.
Production refuses to start without keys. A request uses
`Authorization: Bearer <private-token>`. Each owner sees only its own documents;
tokens mapped to the same owner share access. Never bundle these tokens in a public
frontend build: use a trusted server integration or provision individual private
tokens. A full public account/login system is outside this backend MVP.

Terminate HTTPS at a reverse proxy; keep port 8000 private. Set proxy body/time
limits, restrict CORS to actual frontend origins, back up the volume, and disclose
to users that AI operations send document text and retrieved references to Google.
No claims of regulatory compliance are made. Default development mode is a shared
local workspace and must not be exposed publicly.

Default limits: 10 MiB files, 100k extracted characters, 200 PDF pages, 40 MiB DOCX
expanded size, 100 documents per owner, 20 references and 100 saved analyses per
document, and 10 AI requests/minute per owner. PDF/DOCX parsers run in isolated
subprocesses (15-second wall deadline; Linux: 512 MiB address space and 10 CPU
seconds), with at most two concurrent parsers. No shell is used for parsing.

Back up SQLite using its online backup API (not a live copy of only the main file):

```bash
docker compose -f backend/compose.yaml exec backend python -c \
  "import sqlite3; a=sqlite3.connect('/data/docagent.sqlite3'); b=sqlite3.connect('/data/backup.sqlite3'); a.backup(b); b.close(); a.close()"
```

Schema version 1 is created idempotently at startup. Future schema changes require
a migration and backup. National-application integration can use the documented
authenticated REST API once its stack/workflow is confirmed. No remote deployment,
push, merge or unrelated frontend edit is performed by the setup scripts.
