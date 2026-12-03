"""Isolated, short-lived file parser. Input/output is private JSON over pipes."""

import base64
import json
import sys


def main():
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    from app.core.config import Settings
    from app.core.errors import AppError
    from app.services.documents import parse_upload

    try:
        payload = json.loads(sys.stdin.buffer.read(44_000_000))
        text = parse_upload(
            payload["filename"],
            base64.b64decode(payload["content"], validate=True),
            Settings(_env_file=None, **payload["settings"]),
        )
        result = {"text": text}
    except AppError as exc:
        result = {"error": {"status": exc.status, "code": exc.code, "message": exc.message}}
    except Exception:
        result = {
            "error": {
                "status": 422,
                "code": "invalid_file",
                "message": "Document could not be parsed",
            }
        }
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
