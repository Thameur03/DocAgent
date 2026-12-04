from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from app.agents.copilot.interaction import InteractionRouter
from app.api.routes import Owner
from app.core.errors import AppError
from app.models.schemas import (
    Analysis,
    AnalyzeRequest,
    ChatRequest,
    ChatResponse,
    RewriteRequest,
    Summary,
)

router = APIRouter(prefix="/api/v1/documents")


async def prepare(request, owner, document_id, expected_version):
    document = await run_in_threadpool(request.app.state.db.get, owner, document_id)
    if expected_version is not None and expected_version != document.version:
        raise AppError(409, "stale_revision", "Document changed; reload the current revision")
    request.app.state.limiter.check(owner)
    return document


@router.post("/{document_id}/analyze", response_model=Analysis)
async def analyze(
    document_id: str, request: Request, owner: Owner, body: AnalyzeRequest | None = None
):
    body = body or AnalyzeRequest()
    document = await prepare(request, owner, document_id, body.source_version)
    result, _, failures = await request.app.state.orchestrator.execute(
        owner, document, mode=body.mode
    )
    await run_in_threadpool(request.app.state.db.save_analysis, owner, result)
    if result.status == "failed":
        if failures:
            raise failures[0]
        raise AppError(502, "analysis_failed", "No verified analysis could be produced")
    return result


async def interact(document_id, request, owner, message, paragraph_id, source_version, task=None):
    document = await prepare(request, owner, document_id, source_version)
    inferred_task, target = InteractionRouter().route(message, paragraph_id)
    task = task or inferred_task
    result, output, failures = await request.app.state.orchestrator.execute(
        owner, document, task=task, request=message, target=target
    )
    if failures:
        await run_in_threadpool(request.app.state.db.save_analysis, owner, result, full_review=task == "analysis" and target is None)
        raise failures[0]
    if task == "rewrite":
        answer = (
            "Proposed edits are ready for your approval."
            if result.suggestions
            else "No verified edit was produced; the document is unchanged."
        )
        citations = []
    elif task == "summary":
        answer, citations = result.summary.overview, result.summary.citations
    elif task == "analysis":
        answer, citations = result.summary.overview, result.summary.citations
        if not answer:
            answer = "Analysis finished. Review the suggestions and findings; no edits have been applied."
    else:
        answer, citations = output.answer, output.citations
    if not answer:
        await run_in_threadpool(request.app.state.db.save_analysis, owner, result, full_review=task == "analysis" and target is None)
        raise AppError(
            502,
            "unverified_answer",
            "The provider did not produce an answer with valid source evidence",
        )
    response = ChatResponse(
        answer=answer, suggestions=result.suggestions, findings=result.findings, citations=citations
    )
    await run_in_threadpool(request.app.state.db.save_analysis, owner, result, message, response, full_review=task == "analysis" and target is None)
    return response


@router.post("/{document_id}/chat", response_model=ChatResponse)
async def chat(document_id: str, body: ChatRequest, request: Request, owner: Owner):
    return await interact(
        document_id, request, owner, body.message, body.paragraph_id, body.source_version
    )


@router.post("/{document_id}/rewrite", response_model=ChatResponse)
async def rewrite(document_id: str, body: RewriteRequest, request: Request, owner: Owner):
    return await interact(
        document_id,
        request,
        owner,
        body.instruction,
        body.paragraph_id,
        body.source_version,
        task="rewrite",
    )


@router.post("/{document_id}/summary", response_model=Summary)
async def summary(
    document_id: str, request: Request, owner: Owner, body: AnalyzeRequest | None = None
):
    document = await prepare(request, owner, document_id, body.source_version if body else None)
    result, _, failures = await request.app.state.orchestrator.execute(
        owner, document, task="summary"
    )
    await run_in_threadpool(request.app.state.db.save_analysis, owner, result, full_review=False)
    if failures:
        raise failures[0]
    if not result.summary.overview:
        raise AppError(
            502,
            "unverified_summary",
            "The provider did not produce a summary with valid source evidence",
        )
    return result.summary
