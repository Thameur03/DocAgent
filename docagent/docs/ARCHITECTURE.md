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
