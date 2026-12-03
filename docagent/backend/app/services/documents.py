import io
import re
import zipfile
from pathlib import Path

from docx import Document as WordDocument
from pypdf import PdfReader

from app.core.config import Settings
from app.core.errors import AppError


def segment(text: str) -> list[dict]:
    """Each nonblank line is a paragraph; offsets preserve all original whitespace."""
    return [
        {"id": f"p{i}", "text": m.group(), "start": m.start(), "end": m.end()}
        for i, m in enumerate(
            (m for m in re.finditer(r"[^\r\n]+", text) if m.group().strip()), start=1
        )
    ]


def validate_text(text: str, settings: Settings) -> str:
    if len(text) > settings.max_document_chars:
        raise AppError(413, "document_too_large", "Extracted document exceeds character limit")
    if not text.strip() or "\x00" in text:
        raise AppError(422, "invalid_text", "Document must contain readable text without NUL bytes")
    return text


def parse_upload(filename: str, content: bytes, settings: Settings) -> str:
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise AppError(413, "upload_too_large", "Upload exceeds configured limit")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".pdf", ".docx"}:
        raise AppError(415, "unsupported_format", "Supported formats: TXT, PDF, DOCX")
    try:
        if suffix == ".txt":
            text = content.decode("utf-8-sig")
        elif suffix == ".pdf":
            if not content.startswith(b"%PDF-"):
                raise ValueError("Invalid PDF signature")
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDFs are not supported")
            if len(reader.pages) > settings.max_pdf_pages:
                raise AppError(413, "too_many_pages", "PDF exceeds page limit")
            parts = []
            total = 0
            for page in reader.pages:
                # Bound extracted content streams; the isolated worker also limits
                # memory/CPU while pypdf decompresses streams.
                contents = page.get("/Contents")
                if contents is not None:
                    from pypdf.generic import ArrayObject

                    obj = contents.get_object()
                    streams = obj if isinstance(obj, ArrayObject) else [obj]
                    if sum(len(s.get_object().get_data()) for s in streams) > 8_000_000:
                        raise AppError(
                            413, "pdf_page_too_large", "PDF page exceeds extraction limit"
                        )
                part = page.extract_text() or ""
                total += len(part)
                if total > settings.max_document_chars:
                    raise AppError(413, "document_too_large", "PDF exceeds character limit")
                parts.append(part)
            text = "\n\n".join(parts)
        else:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if (
                    len(entries) > 2000
                    or sum(e.file_size for e in entries)
                    > settings.max_zip_expanded_mb * 1024 * 1024
                ):
                    raise AppError(413, "archive_too_large", "DOCX expanded size exceeds limit")
                if "word/document.xml" not in archive.namelist():
                    raise ValueError("Missing DOCX document")
            word = WordDocument(io.BytesIO(content))
            # Include tables in source order; do not silently drop cell content.
            from docx.table import Table
            from docx.text.paragraph import Paragraph

            parts = []
            for item in word.iter_inner_content():
                if isinstance(item, Paragraph):
                    parts.append(item.text)
                elif isinstance(item, Table):
                    parts.extend("\t".join(cell.text for cell in row.cells) for row in item.rows)
            text = "\n".join(parts)
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            422, "invalid_file", "File is invalid, encrypted, or not UTF-8 text"
        ) from exc
    return validate_text(text, settings)


def export_docx(title: str, text: str) -> bytes:
    word = WordDocument()
    word.core_properties.title = title
    for line in text.splitlines():
        word.add_paragraph(line)
    output = io.BytesIO()
    word.save(output)
    return output.getvalue()
