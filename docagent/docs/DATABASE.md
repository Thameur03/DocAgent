# Database

SQLite tables:

- users
- documents
- paragraphs
- analyses
- suggestions
- findings
- revisions
- messages
- reference_documents
- reference_chunks
- agent_runs

Preserve original documents.
Store validated revisions separately.
Enforce document ownership.
Use transactions for approved modifications.
Enable foreign keys.
Use parameterized SQL.
Support deletion of associated document data.
