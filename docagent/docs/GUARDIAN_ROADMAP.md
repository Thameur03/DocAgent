# DocAgent — Guardian development roadmap

**Owner:** Developer 1 · `feature/guardian` · Nuit de l'Info 2026

Baseline: refactored backend, 41 passing offline tests on the developer machine.
The other developer owns `backend/app/agents/copilot/`. Do not change Copilot,
shared prompts, schemas, orchestrator, database interfaces or API contracts without
coordination. These are Guardian work increments within the wider team sprints,
not a replacement for the team's common release and integration milestones.

## Sprint tracker

| Sprint | Priority | Deliverable | Definition of done | Status |
| --- | --- | --- | --- | --- |
| G1 — Numerical and evidence verification | P0 | Signed/ordered numeric checks, contextual edit validation, distinct contradiction citations | Safe edits remain available; unsafe examples rejected; both analysis modes tested; original unchanged | Done — local tests passed; pushed c08fcb3 |
| G2 — Deterministic reasoning | P1 | Explicit arithmetic, signed amounts, unambiguous percentage changes, missing-field rules | Correct and incorrect bilingual fixtures; conservative abstention; both analysis modes under simulated outage | Local tests and lint passed; publication pending confirmation |
| G3 — Analysis Agent | P1 | Grounded fact extraction with entities, dates, quantities, units, uncertainty | Synthetic evaluation with exact source citations, unsupported explicit numerical claims withheld | Patch tested; local validation pending |
| G4 — Coherence Agent | P0 | Detect conflicts about the same entity/event and distinguish missing or uncertain information | Positive/negative temporal and semantic fixtures; findings cite both claims | To do |
| G5 — Semantic Verification Agent | P0 | Improve factual-preservation prompts and assess the verification path for unsafe edits | Advanced-mode regression tests, explicit uncertainty, separately measured live cases; coordinate fast-mode changes | To do |
| G6 — Guardian workspace | P0 | Evidence highlighting, findings and agent activity UI | Actual frontend integration, accessible review, loading/partial/failure states | To do; coordinate frontend paths |
| G7 — Integration and delivery | P0 | End-to-end tests, secure deployment, national-project integration and evaluation | Online demo, correct approval/export workflow, real measurements and documented limits | To do |

Prioritize a working integrated demo over additional model sophistication. Do not
wait for every G sprint before integrating the frontend or preparing deployment.
Coordinate the national-project workflow with the team; do not assume its details.

## G1 — Implementation and acceptance

Owned files:
- `backend/app/agents/guardian/verification.py`
- `backend/tests/test_guardian.py`
- `docs/GUARDIAN_ROADMAP.md`

Implemented in the prepared patch:
- Preserve explicit ASCII/Unicode minus and plus signs, numeric order and punctuation.
- Preserve explicit percentage and currency symbols.
- Check the entire proposed paragraph, not only the anchor, to detect boundary changes.
- Reject anchors that occur more than once, including overlapping occurrences.
- Require at least two distinct exact citations for contradiction findings.
- Keep the existing rejection code `changed_numeric_facts` and legacy `numbers` helper.
- Preserve the REST API, existing agent interfaces, model configuration and human approval.

Known limits: this is deliberately conservative lexical validation, not semantic
truth verification. It may reject harmless number reordering or formatting changes,
and a contradiction cited in a single combined quotation may need separate quotes.
It cannot guarantee that quantities are attached to the right entities, that written
units or spelled-out numbers are unchanged, that a citation entails a claim, or that
negation/factual meaning is preserved. Semantic checks remain G5 work. The advanced
verification stage is not newly live-tested. No Gemini calls are made by G1 tests.

Prepared-patch verification: 66 offline tests passed, 1 optional live test deselected
(including 25 new parametrized/unit/API regression cases). Executed on the uploaded
refactored snapshot with Python 3.13.5; local project uses Python 3.12.3. Ruff is not
available in the patch-test environment; run the repository's Ruff commands locally.

## G2 — Deterministic reasoning implementation

Owned files: `backend/app/agents/guardian/deterministic.py`,
`backend/tests/test_guardian_reasoning.py`, and this roadmap.

- Exact rational arithmetic (no binary floating-point errors) for explicit binary
  equations, including Unicode signs, decimal commas and space-grouped digits.
  Division by zero is reported. Decimal division allows rounding to the shown precision.
- Signed expense amounts with EUR/euro/€ and same-denomination USD or dollar symbols;
  only adjacent explicit item lists and matching totals are checked. Mixed currencies,
  ambiguous notation, qualifiers and unrelated numeric content are skipped.
- Visitor percentage increases/decreases with explicit counts; skip unrelated or
  ambiguous statements. Whole-person rounding is allowed.
- Exact named empty fields and standalone/field-level placeholders, rather than
  detecting arbitrary occurrences of TODO in explanatory prose.
- Exact source citations; skip paragraphs exceeding the evidence limit and cap
  deterministic findings at 100. No automatic document edits, no extra model calls.
- Mock-provider outage API tests verify that both modes return partial results and
  preserve the original document.

Trade-offs: checks deliberately abstain on arbitrary prose equations, chained or
unit-bearing expressions, ambiguous punctuation, complex expense lists, and implicit
percentage relationships. Expense findings report a difference in listed amounts and
ask the human to confirm completeness. Dollar signs do not identify a national currency;
there is no exchange-rate conversion. Visitor rules cannot establish real-world truth.
This is a bounded rules engine, not a general mathematical or semantic reasoner.

Snapshot: 54 new tests passed; full suite 120 passed, 1 deselected on Python 3.13.5.
No live calls. Local validation confirmed: 120 passed, 1 deselected in 9.32 seconds; Ruff and dependency checks passed. The three G2 files were staged; Git publication was not yet confirmed in the supplied log.

## G3 — Analysis Agent implementation

Owned files: `backend/app/agents/guardian/analysis.py`,
`backend/app/agents/guardian/verification.py`,
`backend/tests/test_guardian_analysis.py`, and this roadmap.

- Improve specialist instructions for atomic claims, entity/time/scope attribution,
  forecasts, targets, observations, uncertainty, and negation; retain conflicting
  claims separately. Require evidence including the qualifiers of each claim.
- Retain the existing Fact and AIOutput schemas and provider interface. No new LLM
  call, no API or database changes, no Copilot/shared-file changes.
- Local fact filter rejects blank statements, invalid quotations/source identities,
  and explicit numeric tokens or symbols absent from the fact's cited quotations.
  Remove exact duplicate claims with the same evidence without losing distinct sources.
- Test both modes with mocked outputs. Advanced mode validates extracted facts before
  forwarding them to correction, coherence and summary. Fast mode uses the same
  final local filter, but its consolidated prompt is unchanged and not improved here.

Limits: lexical membership does not prove semantic entailment. It does not detect all
misattributions, lost qualifiers, incorrect entity/number pairings, or a misleading
partial quotation; it may reject harmless changes to numeric notation. The agent
instructions encourage preservation but real-model adherence is unmeasured. Facts
remain internal; no new fact-list endpoint or UI is introduced. A real evaluation
with annotated examples is required before claiming improved extraction accuracy.

Snapshot tests: 20 new cases passed, full offline suite 140 passed, 1 deselected
in 6.32 seconds on Python 3.13.5. No live calls. Ruff and local tests pending.

## Repeatable workflow

1. Check the current branch and preserve any existing work.
2. Inspect the diff, apply only the intended patch, and run targeted plus full tests.
3. Run Ruff and dependency checks. Confirm no secrets or private documents are staged.
4. Commit only owned files. Push the Guardian branch after review.
5. At a team checkpoint, review PRs and run integrated tests before merging to `main`.
6. Update this tracker with actual results, commit hashes, remaining bugs and next tasks.

```bash
cd ~/DocAgent/docagent/backend
RUN_GEMINI_SMOKE=0 .venv/bin/python -m pytest -q tests/test_guardian.py
RUN_GEMINI_SMOKE=0 .venv/bin/python -m pytest -q -m 'not live'
.venv/bin/ruff check app tests scripts
.venv/bin/ruff format --check app tests scripts
.venv/bin/python -m pip check
```

## Sprint completion log

| Sprint | Actual tests | Commit | Remaining issues |
| --- | --- | --- | --- |
| G1 | Local: 66 passed, 1 deselected; Ruff and dependencies clean | c08fcb3 (pushed) | Semantic verification, ambiguous units and formatting, live evaluation |
| G2 | Local: 120 passed, 1 deselected; Ruff and dependencies clean | Staged; commit/push not confirmed | Restricted syntax, no live evaluation; arithmetic/expense coverage limits |
| G3 | Snapshot: 140 passed, 1 deselected (20 new cases); local: pending | Pending | Semantic entailment, fast-mode prompt, live fact-extraction evaluation |

No API keys, private documents, or production data belong in this roadmap.
