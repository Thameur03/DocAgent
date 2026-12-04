# Shared API Contract

Base URL: /api/v1

GET    /health

POST   /api/v1/documents
POST   /api/v1/documents/import
GET    /api/v1/documents
GET    /api/v1/documents/{id}
DELETE /api/v1/documents/{id}

POST   /api/v1/documents/{id}/analyze
POST   /api/v1/documents/{id}/chat
POST   /api/v1/documents/{id}/rewrite

GET    /api/v1/documents/{id}/suggestions
PATCH  /api/v1/suggestions/{id}

GET    /api/v1/documents/{id}/findings
PATCH  /api/v1/findings/{id}

GET    /api/v1/documents/{id}/versions
POST   /api/v1/documents/{id}/summary
POST   /api/v1/documents/{id}/references

GET    /api/v1/documents/{id}/export?format=docx

Document creation:
{"title":"Report","text":"Document content"}

Document response:
{"id":"doc-1","title":"Report","version":1,
 "paragraphs":[{"id":"p1","text":"Document content"}]}

Analysis response:
{"analysis_id":"a1","document_id":"doc-1",
 "source_version":1,"status":"completed",
 "suggestions":[],"findings":[],"summary":{},
 "agent_runs":[]}

Suggestion:
{"id":"s1","paragraph_id":"p1",
 "original_text":"We has",
 "replacement_text":"We have",
 "reason":"Grammar correction",
 "category":"grammar","status":"pending",
 "source_version":1}

Finding:
{"id":"f1","category":"contradiction",
 "severity":"high","title":"Conflicting dates",
 "explanation":"Different dates for the same event",
 "evidence":[{"paragraph_id":"p1","quote":"2020"}],
 "suggested_question":"Which date is correct?",
 "status":"open"}

Chat request:
{"message":"Correct paragraph 1",
 "paragraph_id":"p1","source_version":1}

Chat response:
{"answer":"Proposed correction",
 "suggestions":[],"findings":[],"citations":[]}

Suggestion decision:
{"decision":"accepted","expected_version":1}

Only approved edits modify documents.
Reject stale modifications with HTTP 409.

Frontend and backend developers must coordinate
before changing this contract.
FastAPI OpenAPI schemas must remain synchronized.

## Review lifecycle (SQLite schema v2)

`GET /documents/{id}/suggestions` and `GET /documents/{id}/findings`
return current actionable results by default (decided suggestions remain available
for compatibility). Append `?include_history=true` to include read-only history,
including items returned with `status: "superseded"`. Accepted/rejected and
resolved/dismissed human decisions retain their original statuses.

A new full analysis with a successful edit-generation stage withdraws earlier
pending proposals from the same revision. Completed full analyses also replace
old open findings. Partial/failed reviews retain unmatched findings; matching
results replace duplicates. A provider outage alone does not clear the last
verified proposals. Scoped chat, summary and rewrite do not replace a full review.
Equivalent previously rejected edits and resolved/dismissed findings (as matched
by the lifecycle's conservative keys) are not automatically reopened on the
same revision. A new revision requires fresh review. Prior decisions remain in history.

Superseded suggestions and findings reject new PATCH decisions with HTTP 409
(`superseded_result`). Stale suggestions cannot be accepted. Stale findings
cannot be reopened. All changes and inserts run in one SQLite write transaction.
The analysis response contains the new visible results, not the entire retained
active workspace; GET the two result lists to refresh the workspace.
