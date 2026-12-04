# Architecture

React frontend
    -> FastAPI REST API
    -> Document parser
    -> AI orchestrator
        -> Analysis agent
        -> Correction agent
        -> Coherence agent
        -> Research agent
        -> Verification agent
        -> Summary agent
    -> Human validation
    -> SQLite revisions
    -> Document export

Use a modular backend, not separate microservices
for every agent.

Use Pydantic for structured AI outputs.
Use asyncio for bounded parallel agent execution.
Use pypdf and python-docx for file imports.
Use SQLite FTS5 for initial RAG retrieval.
Use Docker for reproducible deployment.

Keep DocAgent independently runnable.
Integrate with the national application through REST.

## Guardian reliability and strict review

Guardian uses one provider retry layer and a shared AI deadline (Fast 45 s,
Advanced 90 s by default). Strict review reserves up to 15 s within that deadline.
Per-attempt caps, semaphore waiting and backoff obey the remaining budget.
Cancellation propagates; database and synchronous local work may add response overhead.

With `GUARDIAN_SEMANTIC_REVIEW=true`, evidence/structural checks precede a single
64-item batched semantic gate. Entity, polarity and state-word heuristics can defer
edits, but numbers, recognized currency/units, scope, anchors and structure cannot
be overridden. Only supported candidates pass the mandatory final filter. Strict
mode requires at most one self-contained edit per paragraph; multiple proposals
are withheld. All exposed edits remain pending explicit version-checked approval.

Python findings survive provider failure. Partial analysis with no surviving
summary can return a labeled summary of local findings, never an unverified AI
preview. Existing Analysis/AgentRun fields carry status and diagnostics; API
schemas and database storage are unchanged. Intermediate extracted facts remain
untrusted hints, and original passages remain authoritative evidence for review.
See [GUARDIAN_RELIABILITY_REPORT.md](GUARDIAN_RELIABILITY_REPORT.md) for limitations.
