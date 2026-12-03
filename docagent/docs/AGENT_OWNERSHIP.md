# Agent ownership — Sprint 1

Both developers implement AI features; the packages below are ownership boundaries,
not separate services. Keep the single FastAPI backend and the shared provider.

| Owner | Implementation under `backend/app/agents/` | Responsibility |
| --- | --- | --- |
| Guardian (Developer 1) | `guardian/analysis.py` | Extract grounded facts |
| Guardian | `guardian/coherence.py` | Detect contradictions, missing data and inconsistencies |
| Guardian | `guardian/semantic.py` | LLM verification of proposed edits |
| Guardian | `guardian/verification.py` | Local evidence, anchors, numeric and overlap checks |
| Guardian | `guardian/deterministic.py` | Python reasoning and arithmetic rules |
| Copilot (Developer 2) | `copilot/correction.py` | Grammar, style and targeted rewriting |
| Copilot | `copilot/research.py` | Local retrieval / RAG |
| Copilot | `copilot/summary.py` | Cited structured summaries |
| Copilot | `copilot/interaction.py` | Chat generation and intent routing |
| Shared | `shared/base.py`, `shared/consolidated.py`, `orchestrator.py` | System instructions, fast mode and agent coordination |

The old `specialists.py`, `deterministic.py` and `verification.py` paths are
compatibility re-exports. Do not add implementation there.

## Other ownership and coordination

- Guardian maintains backend infrastructure, authentication, storage and deployment.
  Copilot owns retrieval behavior; coordinate with Guardian before altering the
  database interface or schema. Guardian owns evidence/contradiction/agent-status UI
  features once their paths are agreed with Copilot.
- Copilot maintains frontend foundation, API client and editor/chat/reference/summary
  UI features. Agree on actual frontend paths after reviewing the frontend baseline.
- Guardian is the designated maintainer of shared backend files; review changes to
  them together before implementation. Coordinate provider, Pydantic schema,
  API contract, route, database and consolidated prompt changes in particular.
- Add new owner-specific tests in separate files such as `test_guardian.py` and
  `test_copilot.py`. Existing integration tests and shared fixtures are coordinated.
- The consolidated fast-mode prompt is separate from specialist prompts. Updating a
  specialist instruction does not automatically change fast-mode behavior; evaluate
  both modes and coordinate equivalent fast-mode changes when needed.

## Git workflow

1. Review/merge the tested backend baseline and this refactoring into `main`.
2. Preserve and review the existing frontend branch; integrate its work without
   overwriting it. Both developers branch from the latest integrated `main`.
3. Use `feature/guardian` and `feature/copilot` (or sprint-specific equivalents).
4. Work in owned files, test, open PRs, review together, merge and synchronize.
5. Never commit real `.env` files, credentials, databases or private documents.

## Definition of done

All existing offline tests pass, the API contract remains compatible, no real-model
calls occur in default tests, and proposed edits still require explicit human approval.
Report real AI evaluation separately. This refactor does not fix existing factual
verification, chat routing or revision usability limitations.
