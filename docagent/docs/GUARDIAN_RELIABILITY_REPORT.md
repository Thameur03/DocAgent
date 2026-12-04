# Guardian reliability milestone — 2026-12-04

Implementation complete and offline validation passed on `feature/guardian`, based
on `655df24` plus the user's existing uncommitted G5.2 work. No live Gemini calls,
branch merges, commits, pushes, database migrations, frontend changes or Copilot
implementation changes were made. The integration branch was not modified.

## Results and evidence boundaries

| Evaluation | Before | Current result | Evidence type |
| --- | --- | --- | --- |
| Offline regression suite | 234 passed | **335 passed**, 1 live test deselected; 20.92 s | Real execution, mocked/offline providers |
| Original independent audit | 17/19 | **17/19** | Unchanged benchmark; two known Copilot routing failures |
| Original API editing workflow | 11/11 | **11/11** | Isolated database, HTTP approval/revision/export checks |
| Local holdout | 40/66 | **40/66** | Unchanged local-verifier benchmark |
| New 35-case pipeline audit | No pre-sprint measurement | **35/35 with injected review verdicts** | Gate/lifecycle validation, NOT model accuracy |
| Same new cases, local verification only | No pre-sprint measurement | 13/35 | Current local control, NOT a historical G5.2 run |
| Saved real-output replay | 3 saved synthetic responses | All 3 replay tests pass | Old Gemini outputs replayed locally; no new generation |
| Existing 18-case semantic probe | 18/18, 9.24 s, 4,340 tokens | Dry-run inspected, 18 cases unchanged | Historical live result; current code not live-tested |
| Strict full Fast pipeline | 69.65 s, partial, reviewer failed | No new live measurement | Availability improvement remains unmeasured live |

Ruff lint passed; Ruff format check passed for 55 files; `pip check` reported no
broken requirements. The complete suite ran with a 120-second process timeout and
exited successfully. One existing Starlette TestClient/httpx deprecation warning
remains. No dependency upgrade was needed. There were no hanging operations on
resumption and no critical regression remained after final validation.

The original audit, 66-case holdout and 18-case probe are byte-for-byte unchanged
from the sprint's starting copies. The audit's existing uncommitted change forcing
semantic review off in its offline baseline was preserved. No labels were changed.

Saved reports inspected: `~/DOCAGENT_OFFLINE_AUDIT.json`,
`~/DOCAGENT_LIVE_FAST_FR.json`, `~/DOCAGENT_LIVE_ADVANCED_FR.json`,
`~/DOCAGENT_OFFLINE_AFTER_G51.json`, `~/DOCAGENT_HOLDOUT_G51.json`,
`~/DOCAGENT_INTEGRATED_AUDIT.json`, `~/DOCAGENT_INTEGRATED_HOLDOUT.json`,
`~/DOCAGENT_SEMANTIC_PROBE_G52.json`, and `~/DOCAGENT_STRICT_FAST_FR.json`.
Current offline measurements are retained in
[`../backend/evaluation/results/guardian_reliability_offline.json`](../backend/evaluation/results/guardian_reliability_offline.json).

## Root cause investigation

The strict Fast report records successful consolidated generation in **65.192 s**,
then a reviewer failure in **4.357 s**, mapped to `provider_overloaded`. Thirteen
AI items were withheld; two Python findings and the original document survived.
The response was HTTP 200/partial. This is an observed availability failure, not
an observed incorrect semantic verdict. The raw failing HTTP response, individual
attempt timing and raw pre-filter summary are absent from that report. The exact
server status, number of attempts and reason for slow generation cannot be recovered.

Code inspection established that the old direct-HTTP provider already had a total
per-generation deadline, a concurrency semaphore, and bounded retries for
500/502/503/504. It did not retry 429. There was no outer orchestration deadline;
sequential stages could each consume a full generation budget. Backoff was linear,
ignored provider retry hints, and slept while the response context was still open.
Stage logs exposed duration/tokens but not attempts, queue time or retry delay.
There is no SDK retry layer here, so adding orchestration retries would multiply
requests unnecessarily.

The summary warning has a reproducible explanation in the saved French Fast replay:
summary citations cover p1/p6/p7/p8, while unresolved issues mention opening dates
from p2/p3 and arithmetic from p4. The old filter dropped ungrounded fields and
rebuilt the entire issue list from finding titles. It also rebuilt valid issue
lists merely because unrelated findings were not cited. That replay explains a
real evidence-coverage defect; it does not establish the exact raw wording of the
later failed strict run.

## Implemented behavior

- **One retry owner:** the provider retries only 500/502/503/504, within the configured
  attempt count and total remaining budget. Exponential backoff includes jitter.
  `Retry-After` seconds/date and structured `google.rpc.RetryInfo.retryDelay` are
  honored when they fit; a hint longer than the remaining budget stops retrying.
  Responses close before sleeping. Quota, authentication, request/schema errors,
  read timeouts and ambiguous network failures are not retried. The model is unchanged.
- **Shared deadlines:** generation, semaphore queueing, backoff and review share
  Fast/Advanced deadlines. Strict mode reserves up to one-third of the total
  budget for review, capped by the review timeout. Review cannot extend the remaining
  deadline. Terminal quota/auth/config/request failures suppress subsequent stage
  calls. Already-running parallel requests may finish; there is no cross-request
  quota circuit breaker. Cancellation propagates and releases admission/semaphore slots.
- **Diagnostics:** existing `AgentRun` fields report stage budgets, queue time,
  attempts, last HTTP status, backoff, skipped calls and exhausted retry budgets.
  Verdict counts distinguish supported, unsupported, uncertain and unreviewed items.
  No raw provider payloads or credentials enter these diagnostics. Token usage is
  reported when the provider returns it, not invented for failures.
- **Strict degradation:** unreviewed/unsupported/uncertain AI content is withheld.
  Deterministic findings remain available. If partial analysis has no surviving
  summary, Python findings supply a bounded, cited fallback explicitly labeled
  `Local validation results (Python rules; not a document summary).` It cannot invent
  a grammar edit or recover a semantic contradiction during a provider outage.
  No unverified preview or new acceptable-suggestion path was introduced.
- **G5.3 recovery:** structurally valid edits flagged only by entity-order,
  polarity/modality or state-word heuristics can reach strict review. Only an explicit
  supported verdict restores them. Exact candidate snapshots are filtered again
  for scope, unique anchors, overlap, replacement structure, numbers, currency and
  recognized units. LLM approval cannot override those hard invariants. With review
  disabled, the conservative heuristic behavior remains.
- **Combined edits:** strict mode withholds all multiple suggestions in the same
  paragraph and asks generation for one self-contained edit per paragraph. This
  intentionally sacrifices some valid multi-edit outputs to avoid unsafe combinations
  or approvals whose correctness depends on another candidate. Final validation
  still checks overlaps; acceptance still checks document version and human approval.
- **Summary grounding:** supported-by-local-check fields are retained during issue
  rebuilding, and unrelated uncited findings no longer trigger rebuilding. Only
  relevant finding evidence is appended, not every paragraph. Known paragraph IDs
  and bounded list-number prefixes are treated as metadata. Exact Python calculation
  explanations may support a derived conclusion when their full evidence is cited;
  free-form derived wording requires strict semantic approval. Rebuilding is disabled
  after final review so it cannot create new unreviewed claims.
- **Intermediate facts:** shared instructions identify extracted facts and prior
  findings as untrusted hints, require checking original passages, retain conflicts,
  and prohibit using another generated candidate as evidence. The final reviewer
  receives original sources and candidates, not an authoritative derived-fact store.
  No extra model call was added. Prompt compliance remains a model limitation.

Retry policy follows the primary-source guidance on bounded exponential backoff
and jitter in [Gemini troubleshooting](https://ai.google.dev/gemini-api/docs/troubleshooting)
and the minimum-delay semantics of
[Google RetryInfo](https://docs.cloud.google.com/dotnet/docs/reference/Google.Api.CommonProtos/latest/Google.Rpc.RetryInfo).
These sources do not diagnose the historical request.

## False accepts, false rejects and security

The unchanged local holdout still has **24 false accepts and 2 false rejects**:
edits 6/2; answers 5/0; facts 5/0; summaries 5/0; contradiction validation 3/0;
provenance and deterministic reasoning 0/0. Local lexical verification does not
establish semantic truth, identity/quantity association or contradiction validity.

In the independent pipeline control, local-only processing has 19 false accepts
and 3 false rejects. Injected correct semantic verdicts produce 0/0, retain all
5 safe edits (including two passive paraphrases), and reject the four incorrect
contradiction candidates while retaining the genuine one. All five safe edits
traverse explicit approval, revision increment, original-revision retention,
TXT/DOCX export and stale-version rejection. These are expected gate mechanics
with a known oracle; **35/35 is not a Gemini accuracy claim**. Mock tokens are null,
and local execution latency is not a prediction of live latency.

The final strict pipeline run produced 21 partial analysis responses, reflecting
withheld candidates, and zero provider failures; local-only processing produced
7 partial responses. Summed case execution time was 3.225 s strict and 2.970 s
local-only, using mocks and temporary databases. Chat has no partial-status field.

Passing offline controls cover document/reference/reason prompt injections kept
in the data payload, original-source review instructions, fabricated citations and
invalid source IDs, missing/duplicate/unknown verdict IDs, blank reasons, malformed
review outputs, empty and oversized batches, overflow withholding, deferred-edit
failure, hard-invariant bypass attempts, interacting edits, contradictory derived
hints, provider status handling, queue deadlines, cancellation and resource cleanup.
Existing ownership, stale-revision and document-preservation tests also pass.
Injection tests use injected denials and inspect prompt separation; they do not
prove that Gemini resists adversarial instructions. Live security accuracy is unmeasured.

Three existing test expectations changed deliberately: the strict-outage test now
asserts the exact local fallback and its citations instead of an empty summary;
the replay test asserts retention of an existing issue alongside rebuilt titles;
the API test locates evidence diagnostics by agent name and verifies the new final
validation stage. Rejection and document-preservation coverage remains in place.

## Configuration and remaining limits

| Setting | Default | Purpose |
| --- | --- | --- |
| `GUARDIAN_SEMANTIC_REVIEW` | `false` | Opt-in strict batch review and semantic recovery |
| `GUARDIAN_FAST_TIMEOUT_SECONDS` | `45` | Shared Fast AI deadline |
| `GUARDIAN_ADVANCED_TIMEOUT_SECONDS` | `90` | Shared Advanced AI deadline |
| `GUARDIAN_REVIEW_TIMEOUT_SECONDS` | `15` | Review cap and reserved allowance |
| `LLM_TIMEOUT_SECONDS` | `90` | Standalone generation budget, clipped by parent deadline |
| `LLM_ATTEMPT_TIMEOUT_SECONDS` | `30` | Per-HTTP-attempt cap |
| `LLM_MAX_RETRIES` | `1` | At most two HTTP attempts per generation by default |
| `LLM_RETRY_BASE_SECONDS` | `0.5` | Initial exponential-backoff ceiling before jitter |
| `LLM_RETRY_MAX_SECONDS` | `5` | Backoff ceiling; provider hints can exceed it within budget |
| `LLM_MAX_PARALLEL` | `2` | Existing provider concurrency/admission bound |

Keep semantic review opt-in until controlled live validation. Defaults are a
bounded responsiveness policy, not empirically optimized latency settings. A
65-second generation that formerly succeeded will now time out under the default
Fast budget. The policy bounds waiting but cannot improve provider capacity.
Database/thread-pool work, synchronous local validation and response persistence
can add overhead beyond the AI deadline; it is not a hard HTTP wall-time SLA.

No API schemas changed. Analysis exposes partial status and diagnostics; existing
chat/summary endpoints have narrower contracts and may return a provider error
rather than partial metadata. A future unverified-preview contract would need a
separate non-approvable representation and explicit verification state; none was
implemented. The fallback label is English even for French source documents.

Summary citations remain pooled, not claim-specific. Lexical checks can still
accept unsupported relationships or reject valid paraphrases; recognized unit
coverage is finite. The 64-item review cap withholds overflow. Intermediate facts
can influence downstream generation before review despite explicit instructions;
final review is the safety gate, not a proof. Real semantic accuracy, adversarial
robustness, quota behavior and end-to-end latency after these changes remain
unvalidated. The historic 18/18 result must not be generalized.

## Reproduction and controlled live validation

Offline commands (all executed; no credentials required):

```bash
cd ~/DocAgent/docagent/backend
timeout --signal=TERM --kill-after=5s 120s env RUN_GEMINI_SMOKE=0 .venv/bin/python -m pytest -q -m 'not live'
.venv/bin/ruff check app tests scripts evaluation/guardian_pipeline_audit.py
.venv/bin/ruff format --check app tests scripts evaluation/guardian_pipeline_audit.py
.venv/bin/python -m pip check
.venv/bin/python evaluation/guardian_audit.py
.venv/bin/python evaluation/guardian_holdout_audit.py
.venv/bin/python evaluation/guardian_semantic_probe.py
.venv/bin/python evaluation/guardian_pipeline_audit.py
```

The following commands are **not executed**. Run one at a time only after live
validation is authorized; inspect each report and stop on quota, overload or other
provider failure. No loop, retries or automatic continuation is required. Each
probe uses one generation; each selected Fast/rewrite case uses at most two.
Synthetic documents use temporary isolated databases and no live edit is applied.

```bash
cd ~/DocAgent/docagent/backend
# Existing immutable 18-case probe; at most one HTTP attempt, 30-second budget.
LLM_TIMEOUT_SECONDS=30 LLM_ATTEMPT_TIMEOUT_SECONDS=30 .venv/bin/python evaluation/guardian_semantic_probe.py --live

# Fresh independent 35-case reviewer probe; at most one HTTP attempt.
LLM_TIMEOUT_SECONDS=30 LLM_ATTEMPT_TIMEOUT_SECONDS=30 .venv/bin/python evaluation/guardian_pipeline_audit.py --live --case probe

# Strict Fast: one flawed document, then (only after inspection) one clean control.
GUARDIAN_FAST_TIMEOUT_SECONDS=45 GUARDIAN_REVIEW_TIMEOUT_SECONDS=15 LLM_ATTEMPT_TIMEOUT_SECONDS=30 .venv/bin/python evaluation/guardian_pipeline_audit.py --live --case flawed
GUARDIAN_FAST_TIMEOUT_SECONDS=45 GUARDIAN_REVIEW_TIMEOUT_SECONDS=15 LLM_ATTEMPT_TIMEOUT_SECONDS=30 .venv/bin/python evaluation/guardian_pipeline_audit.py --live --case clean

# Complex passive rewrite retaining conditions and chronology.
GUARDIAN_FAST_TIMEOUT_SECONDS=45 GUARDIAN_REVIEW_TIMEOUT_SECONDS=15 LLM_ATTEMPT_TIMEOUT_SECONDS=30 .venv/bin/python evaluation/guardian_pipeline_audit.py --live --case rewrite
```

The scripts explicitly set `llm_max_retries=0`; the pipeline live script explicitly
enables strict review. They use the configured model without switching it. Grade
all returned claims and edits manually; a fallback summary is not successful AI
summary generation. The rewrite API does not expose stage-level token diagnostics.

## Change inventory and suggested commit

Production changes: `app/services/llm.py`, `app/core/config.py`,
`app/agents/orchestrator.py`, `app/agents/shared/base.py`, and Guardian
`batch_review.py`, `verification.py`, `grounding.py`.

Tests/evaluation: new `tests/test_guardian_provider_budget.py`,
`tests/test_guardian_g53.py`, `evaluation/guardian_pipeline_audit.py`; strengthened
existing G5.2 `tests/test_guardian_batch_review.py`; updated replay and API tests.
Pre-existing untracked holdout/probe and G5.2 batch reviewer remain preserved.
Documentation: this report, roadmap, architecture, testing, and `.env.example`.
No Copilot module, public schema, database implementation or dependency file changed.

Final Git summary relative to `655df24`: 13 tracked files changed, 556 insertions
and 85 deletions, plus 9 untracked files (including preserved G5.2 files and the
new report/results artifact). These totals include pre-existing user changes.
`git diff --check` passes. Nothing is staged or committed.

Suggested commit message (not committed):
`fix(guardian): bound provider deadlines and safely recover reviewed edits`
