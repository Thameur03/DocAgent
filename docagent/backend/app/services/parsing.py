import base64
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from app.core.errors import AppError
from app.services.documents import parse_upload

_slots = threading.BoundedSemaphore(2)


def safe_parse_upload(filename, content, settings):
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise AppError(413, "upload_too_large", "Upload exceeds configured limit")
    if Path(filename).suffix.lower() not in {".pdf", ".docx"}:
        return parse_upload(filename, content, settings)
    if not _slots.acquire(blocking=False):
        raise AppError(429, "parser_busy", "Document parsers are busy; retry shortly")
    try:
        payload = {
            "filename": filename,
            "content": base64.b64encode(content).decode(),
            "settings": {
                key: getattr(settings, key)
                for key in (
                    "max_upload_mb",
                    "max_document_chars",
                    "max_pdf_pages",
                    "max_zip_expanded_mb",
                )
            },
        }
        # The parser receives no API credentials and is killed on timeout. Linux workers
        # additionally enforce address-space and CPU limits before importing parsers.
        result = subprocess.run(
            [sys.executable, "-m", "app.services.parse_worker"],
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=15,
            cwd=Path(__file__).resolve().parents[2],
            env={"PATH": os.defpath},
        )
        if result.returncode != 0:
            raise AppError(
                422, "parser_failed", "Document could not be parsed within resource limits"
            )
        data = json.loads(result.stdout)
        if "error" in data:
            raise AppError(**data["error"])
        return data["text"]
    except subprocess.TimeoutExpired as exc:
        raise AppError(422, "parser_timeout", "Document parsing exceeded its time limit") from exc
    finally:
        _slots.release()
