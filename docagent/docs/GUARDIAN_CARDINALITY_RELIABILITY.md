# Task 2 — entity cardinality and quantifier preservation

## Failure observed

The GreenWave Fast analysis proposed changing `Its technical teams is responsible`
into `Its technical team is responsible`. This corrected verb agreement by changing
multiple teams into one team. The semantic reviewer accepted the proposal.

## Implementation

- A deterministic, bounded lexical guard compares the complete original and reconstructed
  paragraphs. It recognizes regular and common irregular noun inflections in local noun
  contexts and changes in explicit English/French quantifiers. Stable, unambiguous immediate
  count/determiner cues may justify a noun agreement repair (e.g. `two box` to `two boxes`).
- A recognized cardinality change is a hard rejection before semantic review and at final
  validation. A favorable model verdict cannot bypass it. The diagnostic is normally
  `changed_entity_cardinality` (an existing polarity diagnostic takes precedence if both apply).
- Human approval independently rechecks the guard inside the existing database write
  transaction. An unsafe legacy proposal receives HTTP 409 `unsafe_cardinality_change`;
  rejection of the proposal remains available. No revision is created on refusal.
- Generation and review instructions explicitly favor correcting agreement without changing
  entity count. Existing per-paragraph safety policy remains unchanged.

## Scope and limits

This is not a full syntactic parser or a guarantee of semantic equivalence. The local guard
covers explicit quantifier changes and recognizable noun inflection in bounded contexts;
complex noun phrases, implicit counts, possessive inflections, synonyms and reordered
paraphrases may still require semantic review. Conservative rules may withhold legitimate
edits, particularly complex agreement chains. Changed spans above 512 tokens are withheld
rather than invoking unbounded alignment. Other semantic hazards are still covered only by
existing safeguards and model review, not by this guard. Old findings and duplicate proposals
are not removed by this change; analysis lifecycle cleanup is Task 3.

## Verification

`python -m pytest -q tests/test_guardian_cardinality.py`

`python -m pytest -q -m 'not live'`

The tests use injected candidates and explicit synthetic review verdicts; they establish
safeguard behavior, not live model accuracy. No provider calls are required.
