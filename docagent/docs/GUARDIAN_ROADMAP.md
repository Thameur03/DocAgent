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
| G2 — Deterministic reasoning | P1 | Explicit arithmetic, signed amounts, unambiguous percentage changes, missing-field rules | Correct and incorrect bilingual fixtures; conservative abstention; both analysis modes under simulated outage | Done — local tests and lint passed; present in published Guardian history |
| G3 — Analysis Agent | P1 | Grounded fact extraction with entities, dates, quantities, units, uncertainty | Synthetic evaluation with exact source citations, unsupported explicit numerical claims withheld | Done — local tests passed; pushed 86d472e |
| G4 — Coherence Agent | P0 | Detect conflicts about the same entity/event and distinguish missing or uncertain information | Prompt contract and citation regressions; live positive/negative semantic evaluation pending | Done — local tests and lint passed; commit/push pending confirmation |
| G5 — Semantic Verification Agent | P0 | Improve factual-preservation prompts and assess the verification path for unsafe edits | Advanced-mode regression tests, explicit uncertainty, separately measured live cases; coordinate fast-mode changes | Patch tested; local validation pending |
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
No live calls. Local validation confirmed: 120 passed, 1 deselected in 9.32 seconds; Ruff and dependency checks passed. The subsequent G3 patch applied cleanly and was pushed from a clean Guardian branch; G2 is treated as published in the preceding history. The remote tip before G3 was a83d185; its individual commit message has not been inspected.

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
in 6.32 seconds on Python 3.13.5. No live calls. Local validation: 140 passed, 1 deselected in 10.68 seconds; Ruff, formatting (46 files), and dependencies passed. Pushed as 86d472e.

## G4 — Coherence Agent implementation

Owned files: `backend/app/agents/guardian/coherence.py`,
`backend/app/agents/guardian/verification.py`,
`backend/tests/test_guardian_coherence.py`, and this roadmap.

- Improve specialist instructions to compare matching entities, metrics, time periods,
  groups, conditions, units and scope. Distinguish forecasts, targets, estimates,
  historical revisions, attribution, negation and actual observations.
- Ask for neutral clarification rather than choosing a true claim. Separate temporal,
  numerical and missing-information findings from contradictions; abstain when scope
  is uncertain. Treat derived facts as hints, not independent evidence.
- Require two different exact quotations for a contradiction. Normalize whitespace
  only when comparing quotations for duplication. For citations from the same paragraph,
  require a possible pair of disjoint source spans. Keep the existing rejection code
  `insufficient_contradiction_evidence` and support valid cross-reference evidence.
- Test the prompt contract and evidence filter, including both analysis modes and
  downstream summary input in Advanced mode. No new model calls or shared file changes.

Limits: distinct source spans are necessary evidence, not proof of contradiction.
The filter can still accept misleading excerpts, different scopes or unrelated claims;
identical quotations can sometimes need surrounding context to establish a genuine
conflict. The gate applies only to category `contradiction`, not every temporal or
numerical finding. Fast mode shares the local gate but does not use the new specialist
prompt. Semantic adherence, precision and recall require real model evaluation.

Live evaluation backlog (French and English variants): same entity/event with conflicting
opening dates; different entities; same metric in different periods; forecast vs actual;
free admission vs paid under identical conditions; different age groups; explicit revised
figures; impossible explicit chronology; ambiguous scope. Record expected categories,
actual outcomes, exact citation validity, false positives and misses. Do not treat prompt
contract or mocked-response tests as measured model accuracy.

Snapshot: 17 new tests passed; full suite 157 passed, 1 deselected in 6.38 seconds
on Python 3.13.5. No live calls. Local: 157 passed, 1 deselected in 10.37 seconds; Ruff, formatting (47 files), and dependencies passed. Git publication pending confirmation.

## G5 — Semantic Verification Agent implementation

Owned files: `backend/app/agents/guardian/semantic.py`,
`backend/app/agents/guardian/verification.py`,
`backend/tests/test_guardian_semantic.py`, and this roadmap.

- Expand the Advanced-mode semantic reviewer instructions to reconstruct the
  edited paragraph, preserve entity identity, attribution, polarity, uncertainty,
  permissions, conditions and causal relationships; inspect combined edits and
  reject uncertain factual equivalence. Keep the same provider schema and call count.
- Require a consistent verdict: unique rejected indexes, one nonblank reason per
  rejected index. Malformed verdicts raise the existing safe ProviderError;
  the orchestrator still checks index bounds and withholds edits on failure.
- Add a conservative local guard for explicit English/French polarity and modality
  markers, comparing whole-paragraph signatures before/after each edit. This
  applies to Fast and Advanced analysis and rewrite/chat suggestions. Optional
  French ne/n' is not tracked; common English negation contractions normalize
  to not. Existing numeric and source anchor checks remain intact.
- Test removal/insertion of markers, safe grammar, malformed verdicts, out-of-bounds
  indexes, simulated provider outage, and preservation of the original document.

Limits: the lexical guard does not establish semantic equivalence. It can miss
changed names, antonyms, implicit negation, altered scope, unlisted markers and
unsafe combinations; it may reject harmless paraphrases or marker reordering.
Some markers are ambiguous in context (e.g. May, pas, expected). The model's
verdict remains fallible, even if structurally valid. Fast mode and targeted
rewrite do not invoke the separate semantic reviewer; coordinate that shared
orchestration trade-off before adding calls. No live Gemini accuracy measured.

Live evaluation backlog: names/roles changed, open vs closed, forecasts turned
into facts, negation removed, permissions changed, safe bilingual grammar,
combined edits, and adversarial instructions embedded in source text. Record
unsafe acceptance and safe rejection rates separately from automated tests.

Snapshot: 36 new tests passed; full suite 193 passed, 1 deselected in 7.06 seconds
on Python 3.13.5. No live calls; local formatting, validation and publication pending.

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
| G2 | Local: 120 passed, 1 deselected; Ruff and dependencies clean | Published before G3 (preceding remote tip a83d185) | Restricted syntax, no live evaluation; arithmetic/expense coverage limits |
| G3 | Local: 140 passed, 1 deselected; Ruff and dependencies clean | 86d472e (pushed) | Semantic entailment, fast-mode prompt, live fact-extraction evaluation |
| G4 | Local: 157 passed, 1 deselected; Ruff and dependencies clean | Pending publication confirmation | Real-model contradiction accuracy, fast-mode prompt, semantic evidence validation |
| G5 | Snapshot: 193 passed, 1 deselected (36 new cases); local pending | Pending | Lexical guard limitations, live semantic evaluation, fast-mode trade-off |

No API keys, private documents, or production data belong in this roadmap.

## G5.1 — Reliability quality gate (2026-12-04)

Audited user checkout `de2ef62` (Guardian). Baseline independent audit: 8/19
adversarial checks, 11/11 offline API lifecycle checks. Real synthetic French
fixture: Fast 4/4 intended issues (8.17 s, 3,947 tokens), Advanced 4/4
(24.26 s, 16,870 tokens); Fast clean 0 findings/edits, Advanced clean blocked
by provider quota (429). These small tests are not general accuracy estimates.

Hardening scope:
- Preserve capitalized entity/label order, explicit state markers and recognized
  measurement units during edits. Allow tested equivalent unit spellings.
- Block unsupported numeric/state/unit claims in cited answers and summaries;
  filter facts for additional state/unit markers. Retain supported summary fields.
- If unresolved summary issues lack numerical grounding or omit finding evidence,
  rebuild the issue list from validated finding titles and exact evidence; report
  a partial result. This is pooled summary-level evidence, not per-claim entailment.
- Recognize explicit bilingual total equations; avoid known subset double counting.
- Preserve the unchanged 19-case audit in `backend/evaluation/guardian_audit.py`;
  replay three successful real synthetic responses in `tests/fixtures/`.

Remaining risks: lexical heuristics can overblock harmless rewrites and miss
implicit or arbitrary factual changes, lowercase names, unrecognized units,
relationships and scope. Numeric presence in pooled citations does not prove
correct entity/value associations. Semantic verification is still fallible and
Fast mode does not invoke the separate semantic reviewer. Two router failures
are Copilot-owned. More diverse live evaluation and integration remain required.
No new provider calls; replay is not a live accuracy measurement.

Reproduce from `docagent/backend`:

```bash
RUN_GEMINI_SMOKE=0 .venv/bin/python -m pytest -q -m 'not live'
.venv/bin/python evaluation/guardian_audit.py > ~/DOCAGENT_OFFLINE_AFTER_G51.json
```

G5.1 local installation and publication pending. Do not start new features until
reviewing the independent audit, remaining failures and integrated user workflow.
