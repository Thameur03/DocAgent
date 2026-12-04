from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateDocument(Schema):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=500_000)

    @field_validator("title", "text")
    @classmethod
    def not_blank(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("Must contain text without NUL characters")
        return value


class Paragraph(Schema):
    id: str
    text: str


class Document(Schema):
    id: str
    title: str
    version: int
    paragraphs: list[Paragraph]


class Evidence(Schema):
    paragraph_id: str = Field(min_length=1, max_length=100)
    quote: str = Field(min_length=1, max_length=10_000)
    reference_document_id: str | None = None


class SuggestionDraft(Schema):
    paragraph_id: str = Field(min_length=1, max_length=100)
    original_text: str = Field(min_length=1, max_length=100_000)
    replacement_text: str = Field(min_length=1, max_length=100_000)
    reason: str = Field(min_length=1, max_length=2000)
    category: Literal["grammar", "spelling", "style", "rewrite"]

    @field_validator("replacement_text")
    @classmethod
    def one_paragraph(cls, value):
        if any(c in value for c in ("\r", "\n", "\x00")) or not value.strip():
            raise ValueError("Replacement must be a nonblank single paragraph")
        return value


class Suggestion(SuggestionDraft):
    id: str
    status: Literal["pending", "accepted", "rejected", "superseded"] = "pending"
    source_version: int


class FindingDraft(Schema):
    category: Literal["contradiction", "numerical", "missing_information", "factual", "temporal"]
    severity: Literal["low", "medium", "high"]
    title: str = Field(min_length=1, max_length=250)
    explanation: str = Field(min_length=1, max_length=4000)
    evidence: list[Evidence] = Field(min_length=1, max_length=20)
    suggested_question: str = Field(default="", max_length=1000)


class Finding(FindingDraft):
    id: str
    status: Literal["open", "resolved", "dismissed", "superseded"] = "open"


class Summary(Schema):
    overview: str = Field(default="", max_length=8000)
    key_points: list[str] = Field(default_factory=list, max_length=30)
    unresolved_issues: list[str] = Field(default_factory=list, max_length=30)
    citations: list[Evidence] = Field(default_factory=list, max_length=50)


class Fact(Schema):
    statement: str = Field(max_length=2000)
    evidence: list[Evidence] = Field(min_length=1, max_length=10)


class AIOutput(Schema):
    suggestions: list[SuggestionDraft] = Field(default_factory=list, max_length=100)
    findings: list[FindingDraft] = Field(default_factory=list, max_length=100)
    summary: Summary = Field(default_factory=Summary)
    facts: list[Fact] = Field(default_factory=list, max_length=100)
    answer: str = Field(default="", max_length=8000)
    citations: list[Evidence] = Field(default_factory=list, max_length=50)
    insufficient_evidence: bool = False


class VerificationOutput(Schema):
    rejected_suggestion_indexes: list[int] = Field(default_factory=list, max_length=100)
    reasons: list[str] = Field(default_factory=list, max_length=100)


class AgentRun(Schema):
    agent: str
    status: Literal["completed", "failed", "partial"]
    duration_ms: int
    error_code: str | None = None
    details: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)


class Analysis(Schema):
    analysis_id: str
    document_id: str
    source_version: int
    status: Literal["completed", "partial", "failed"]
    suggestions: list[Suggestion]
    findings: list[Finding]
    summary: Summary
    agent_runs: list[AgentRun]


class AnalyzeRequest(Schema):
    mode: Literal["fast", "advanced"] = "fast"
    source_version: int | None = Field(default=None, ge=1)


class RewriteRequest(Schema):
    paragraph_id: str = Field(min_length=1, max_length=100)
    instruction: str = Field(
        default="Improve clarity and grammar, preserving all facts.", min_length=1, max_length=2000
    )
    source_version: int = Field(ge=1)


class ChatRequest(Schema):
    message: str = Field(min_length=1, max_length=4000)
    paragraph_id: str | None = Field(default=None, max_length=100)
    source_version: int | None = Field(default=None, ge=1)


class ChatResponse(Schema):
    answer: str
    suggestions: list[Suggestion]
    findings: list[Finding]
    citations: list[Evidence]


class SuggestionDecision(Schema):
    decision: Literal["accepted", "rejected"]
    expected_version: int = Field(ge=1)


class FindingDecision(Schema):
    status: Literal["open", "resolved", "dismissed"]


class Revision(Schema):
    version: int
    text: str
    paragraphs: list[Paragraph]
    created_at: str
    suggestion_id: str | None


class Reference(Schema):
    id: str
    title: str
    paragraph_count: int
