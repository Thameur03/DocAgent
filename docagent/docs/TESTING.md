# Testing

Test document parsing, API requests, persistence,
agent outputs, arithmetic checks, evidence validation,
suggestion approval, stale revisions and export.

Create examples containing:
- Grammar errors.
- Contradictory dates.
- Incorrect arithmetic.
- Missing information.
- Prompt injection.
- Clean content without errors.

Evaluate real LLM results using precision,
recall, F1 and latency.

Distinguish mocked tests from real AI evaluation.
Never fabricate results.

## Guardian reliability milestone

Final offline result: 335 passed, 1 live test deselected in 20.92 s, using a
120-second process timeout. Ruff lint/format and dependency checks pass. Run:

```bash
cd docagent/backend
timeout --signal=TERM --kill-after=5s 120s env RUN_GEMINI_SMOKE=0 .venv/bin/python -m pytest -q -m 'not live'
.venv/bin/ruff check app tests scripts evaluation/guardian_pipeline_audit.py
.venv/bin/ruff format --check app tests scripts evaluation/guardian_pipeline_audit.py
.venv/bin/python -m pip check
.venv/bin/python evaluation/guardian_audit.py
.venv/bin/python evaluation/guardian_holdout_audit.py
.venv/bin/python evaluation/guardian_semantic_probe.py
.venv/bin/python evaluation/guardian_pipeline_audit.py
```

The unchanged original audit remains 17/19 (two Copilot router failures), with
11/11 editing-workflow checks. The unchanged local holdout remains 40/66. The new
35-case pipeline audit passes 35/35 using injected review verdicts; its local-only
control passes 13/35. These are not actual Gemini accuracy estimates. Pipeline
coverage includes approval, revision preservation, stale decisions and export.

Provider tests use HTTP mocks for retry statuses, hints, deadlines and cleanup.
Security tests inspect prompt/data separation and fail-closed verdict/provenance
handling; mocked denials do not establish model-level injection resistance.
Saved real-output replays are distinguished from fresh live generation. No live
calls were made for this milestone. See
[GUARDIAN_RELIABILITY_REPORT.md](GUARDIAN_RELIABILITY_REPORT.md) for exact authorized-
only live commands, historical measurements and remaining limitations.
