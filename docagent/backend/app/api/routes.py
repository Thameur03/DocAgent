from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.core.security import owner_id
from app.models.schemas import (
    CreateDocument,
    Document,
    Finding,
    FindingDecision,
    Reference,
    Revision,
    Suggestion,
    SuggestionDecision,
)
from app.services.documents import export_docx
from app.services.parsing import safe_parse_upload

router = APIRouter(prefix="/api/v1")
Owner = Annotated[str, Depends(owner_id)]


@router.post("/documents", response_model=Document, status_code=201)
def create_document(body: CreateDocument, request: Request, owner: Owner):
    return request.app.state.db.create(owner, body.title, body.text)


@router.post("/documents/import", response_model=Document, status_code=201)
async def import_document(
    request: Request,
    owner: Owner,
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=200),
):
    filename = file.filename or "document.txt"
    content = await file.read(request.app.state.settings.max_upload_mb * 1024 * 1024 + 1)
    text = await run_in_threadpool(safe_parse_upload, filename, content, request.app.state.settings)
    try:
        body = CreateDocument(title=title or filename[:200], text=text)
    except ValidationError as exc:
        from app.core.errors import AppError

        raise AppError(
            422, "invalid_document", "Document title must contain readable text"
        ) from exc
    return await run_in_threadpool(
        request.app.state.db.create, owner, body.title, text, content, filename
    )


@router.get("/documents", response_model=list[Document])
def list_documents(
    request: Request,
    owner: Owner,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return request.app.state.db.list(owner, limit, offset)


@router.get("/documents/{document_id}", response_model=Document)
def get_document(document_id: str, request: Request, owner: Owner):
    return request.app.state.db.get(owner, document_id)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str, request: Request, owner: Owner):
    request.app.state.db.delete(owner, document_id)
    return Response(status_code=204)


@router.get("/documents/{document_id}/versions", response_model=list[Revision])
def versions(document_id: str, request: Request, owner: Owner):
    return request.app.state.db.versions(owner, document_id)


@router.get("/documents/{document_id}/suggestions", response_model=list[Suggestion])
def suggestions(document_id: str, request: Request, owner: Owner, include_history: bool = False):
    return request.app.state.db.items(owner, document_id, "suggestions", include_history)


@router.patch("/suggestions/{suggestion_id}", response_model=Suggestion)
def decide_suggestion(suggestion_id: str, body: SuggestionDecision, request: Request, owner: Owner):
    return request.app.state.db.decide_suggestion(
        owner, suggestion_id, body.decision, body.expected_version
    )


@router.get("/documents/{document_id}/findings", response_model=list[Finding])
def findings(document_id: str, request: Request, owner: Owner, include_history: bool = False):
    return request.app.state.db.items(owner, document_id, "findings", include_history)


@router.patch("/findings/{finding_id}", response_model=Finding)
def decide_finding(finding_id: str, body: FindingDecision, request: Request, owner: Owner):
    return request.app.state.db.decide_finding(owner, finding_id, body.status)


@router.post("/documents/{document_id}/references", response_model=Reference, status_code=201)
def add_reference(document_id: str, body: CreateDocument, request: Request, owner: Owner):
    return request.app.state.db.add_reference(owner, document_id, body.title, body.text)


@router.get("/documents/{document_id}/export")
def export(
    document_id: str, request: Request, owner: Owner, format: Literal["docx", "txt"] = "docx"
):
    title, text = request.app.state.db.text(owner, document_id)
    if format == "docx":
        content = export_docx(title, text)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        content, media_type = text.encode("utf-8"), "text/plain; charset=utf-8"
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="document.{format}"'},
    )
