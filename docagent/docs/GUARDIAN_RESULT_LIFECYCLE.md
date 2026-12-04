# Review lifecycle upgrade

## Observed failure

Repeated GreenWave reviews accumulated duplicate findings and obsolete pending
proposals on an unchanged revision. The old frontend fetched every stored row;
all previous pending suggestions were still approvable by ID.

## Implementation

- SQLite schema v2 introduces a superseded flag for suggestions and findings.
  The analysis payload, original documents, revision history, agent logs and
  human decisions are retained. The migration is atomic and idempotent.
- On first startup, v1 pending edits are quarantined until they are regenerated
  by the strengthened verifier. Legacy open numerical findings not matching the
  current independent proof are quarantined, not deleted. Recognizable duplicate
  findings are collapsed, favoring human decisions and otherwise the newest row.
- Successful full edit generation supersedes earlier pending edits, including
  partial runs with filtered candidates. A completed full analysis replaces old
  open findings. On partial runs, distinct unmatched findings remain available;
  a generation outage preserves prior verified edits. The UI explicitly warns
  that partial review may retain earlier findings.
- Scoped interactions merge matching results without clearing a full review.
  Repeated findings are matched by category and normalized source evidence,
  with conservative title matching and support for paired numeric contradiction
  quotations of different lengths. Edits are matched by exact paragraph/anchor/
  replacement. Matching human decisions remain in effect for that revision.
- Both item-list APIs support `include_history=true`; superseded pending/open
  records are rendered as `superseded`. The Review history dialog is read-only.
- Superseded records cannot be approved or otherwise decided. Existing revision
  guards continue to apply; old-revision results are not active. All changes
  are transactional, so concurrent same-revision reviews use last-commit order.

## Boundaries

This is not a semantic duplicate classifier. Different paraphrases, anchors or
rewrite spans can still represent the same issue. Conservative matching can
also group findings that share broad evidence. A partial review may retain an
older distinct non-numerical finding; users should inspect its evidence. The
migration cannot establish the original intent of every legacy run, so old
pending proposals are quarantined and must be regenerated. The history dialog
lists prior results rather than replaying full historical AI runs. Supersession
preserves rows and does not reset analysis/message storage limits.

## Local verification

Stop the server and back up the SQLite database before first starting the
upgraded backend. The next startup migrates the existing file in place. If an
older code version must be restored, restore the pre-migration DB backup too.

```bash
cd docagent/backend
.venv/bin/python -m pytest -q tests/test_result_lifecycle.py
.venv/bin/python -m pytest -q -m 'not live'
```

Tests inject provider outputs and do not consume Gemini quota. Test results
validate lifecycle mechanics, not general AI accuracy.
