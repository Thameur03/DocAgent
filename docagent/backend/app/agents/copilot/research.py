class ResearchAgent:
    """Local retrieval only; no browsing, fabricated sources, or extra LLM call."""

    name = "research"

    def __init__(self, database):
        self.database = database

    def run(self, owner, document_id, query):
        return self.database.search(owner, document_id, query)
