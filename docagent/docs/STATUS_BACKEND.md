# Backend Status

Backend MVP implemented on `feature/backend-ai` (2026-12-03).
Frontend files and `docs/API_CONTRACT.md` are unchanged. No push, merge, remote
deployment, or credential commit has been performed.

## Completed

- FastAPI application, Pydantic schemas/OpenAPI, all shared-contract routes,
  explicit CORS, environment configuration, reproducible Python 3.12 setup and
  pinned dependencies.
- SQLite WAL, foreign keys, ownership, original text/upload storage, stable
  paragraph IDs, immutable revision snapshots, and cascading document deletion.
- TXT, PDF and DOCX import; isolated PDF/DOCX parser processes with wall-time,
  memory/CPU and decompression limits; TXT and DOCX exports of approved content.
- Modular Gemini provider, configurable Hydrogen default, structured JSON and
  local schema validation, timeout/quota/overload handling and bounded retry.
- Analysis, correction, coherence, research, verification and summary components;
  natural-language router; one-call fast mode and bounded advanced orchestration.
- Local FTS5 reference retrieval; exact source evidence validation; edit anchors,
  overlap and numeric-preservation checks; Python arithmetic, expense-total,
  percentage-change and missing-field checks.
- Previewable pending suggestions, individual acceptance/rejection, transactional
  revisions and stale protection before and after AI calls. No AI endpoint applies
  document changes; finding status changes never rewrite text.
- Bearer-token owner isolation, production startup authentication requirement,
  request/file/document/history limits, AI rate limits and admission control.
- Non-root Docker image with pinned base digest, hardened Compose configuration,
  deployment/integration instructions and explicit optional real-model tests.

## Verification

- Foundation phase: 3 passing tests.
- AI/approval phase: 9 passing tests.
- Provider/error phase: 22 passing tests.
- Parsing/security phase: 33 passing tests.
- Most recent complete suite: **39 passed, 1 live test skipped** (8.06 seconds).
  These are deterministic software tests, not AI quality measurements. A dependency
  emits one Starlette TestClient/httpx deprecation warning; it does not fail tests.
- Ruff checks and formatting pass; `pip check` reports no broken requirements.
- Docker image build passed. Running container passed health, document creation,
  retrieval, exact TXT export, DOCX export/import through the isolated parser,
  OpenAPI bearer auth schema and deletion. Compose configuration validation passed.

## Live Gemini validation

The original model benchmark remains unchanged in `evaluation/model_benchmark.json`.
Actual integration calls exposed Gemini's grammar complexity limit. The provider
now transmits a smaller typed schema while retaining full Pydantic bounds locally;
a regression test protects fields named like JSON Schema keywords.

Live integration checks completed:

- Optional real structured-generation test: **1 passed**, 43.85 seconds.
- Full synthetic French-document smoke: **HTTP 200, completed**, 16.222 seconds,
  `gemini-4-hydrogen`, thinking level `low`, **4,757 total tokens** reported by
  Gemini (2,063 prompt, 1,327 output, 1,367 thinking).
- The final backend response correctly identified all five expected issues:
  grammar, conflicting opening dates, visitor growth arithmetic, missing manager,
  and expense total. It returned one pending suggestion, four evidenced findings,
  a cited summary, and preserved the original document exactly.
- Exact response and single-fixture review are saved in
  `backend/evaluation/hydrogen_smoke_2026-12-03.json`. Issue-level precision,
  recall and F1 are each 1.0 **for this one reviewed fixture and the combined
  Python + Gemini pipeline only**, not a general model-quality benchmark.

Earlier live calls encountered transient high-demand responses and 90-second
deadlines. Those returned only deterministic findings with partial status and
preserved the document. The successful full-fixture run allowed a 180-second
deadline but completed in 16.222 seconds; the application default remains 90
seconds. A timeout example is retained in
`backend/evaluation/hydrogen_timeout_2026-12-03.json`. Provider availability and
latency remain variable; no speedup or availability guarantee is claimed.

## Integration and limits

Run/deploy instructions and previously unspecified endpoint payload details are in
`backend/README.md`; local API documentation is `/docs`. Reference creation accepts
JSON text. Public deployments require private owner tokens and a trusted frontend
integration; a public login/account system is not included. Default development
mode is localhost-only, with a shared development owner.

PDF OCR, rich document layout reconstruction and internet research are not included.
Citation matching checks provenance, not semantic truth; human review is still
required. Accepting one edit invalidates other suggestions from the old revision.
SQLite and in-process rate limits require one application worker. National-project
integration and remote publication await the confirmed host/workflow and approval.
