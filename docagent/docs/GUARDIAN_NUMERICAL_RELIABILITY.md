# Guardian numerical reliability (Task 1)

## Change

Numerical findings previously required exact source citations but could still contain false arithmetic. Both generation and semantic review could agree on an incorrect claim. This change uses source-only deterministic findings as the authority for the `numerical` category.

- Existing equation, expense and visitor change rules remain available.
- Additional bounded English report patterns cover branch panel totals, gallery object totals, explicit expense and exhaustive budget lists, revenue minus total expenses, maintenance rates, and pilot visitor proportions.
- Numeric parsing uses exact rational arithmetic. The new report grammar explicitly assumes English comma grouping and decimal dots. Mixed currency codes, duplicate labels, qualified amounts, incomplete budget lists, invalid denominators and unrecognized syntax are withheld.
- The evidence verifier accepts a numerical finding only if its complete serialized content matches a finding generated locally from the source document. A genuine discrepancy cannot authorize invented corrected values, questions or explanations. Model review cannot override this rule.
- The orchestrator includes locally established findings in both analysis modes, including when the provider fails, and passes them to the Advanced summary stage.
- No automatic edits, API schema changes, database migrations, frontend edits or additional dependencies are introduced.

## Tests

Run from `docagent/backend`:

```bash
.venv/bin/python -m pytest -q tests/test_guardian_numerical_proof.py
.venv/bin/python -m pytest -q -m 'not live'
```

The 50 new tests cover positive calculations, correct and ambiguous inputs, rejection of model-generated false findings, API persistence and preservation of the original document. The API tests exercise Fast and Advanced modes with semantic review enabled and disabled and with simulated provider quota failures.

## Limitations

This is a precision-first policy for numerical **findings**, not a general arithmetic solver or an external factual verification service. Calculations outside the recognized source patterns, including unsupported reference-only calculations, are withheld rather than treated as established errors. The English patterns are intentionally narrow; existing French and explicit equation rules are retained. Repeated analytical runs may still accumulate persisted findings until the separate lifecycle task is implemented. Summaries, conversational answers, and findings categorized as other types remain subject to existing verification; this policy does not prove all numerical claims in those outputs. Counts, currency amounts and percentages establish internal consistency only, not the truth of external facts.

The sandbox offline suite passed with 627 tests and one deselected live test. No live Gemini calls were made, and the user's checkout still requires validation.
