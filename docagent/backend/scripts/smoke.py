"""Explicit real-model smoke: python -m scripts.smoke --output /tmp/docagent-smoke.json."""

import argparse
import json
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

FIXTURE = """Le musée Horizon a ouvert en janvier 2024.
Les visiteurs est satisfaits de leur visite.
Le musée Horizon a ouvert en mars 2024.
En 2024, le musée a accueilli 15000 visiteurs.
En 2025, la fréquentation a augmenté de 20 %, soit 17000 visiteurs.
Le responsable du musée est :
Les dépenses comprennent 3000 euros de matériel et 2000 euros de transport.
Le total des dépenses est de 4000 euros."""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/tmp/docagent-smoke.json"))
    args = parser.parse_args()
    settings = Settings()
    if not settings.gemini_api_key.get_secret_value():
        raise SystemExit("GEMINI_API_KEY is not configured")
    with tempfile.TemporaryDirectory(prefix="docagent-smoke-") as directory:
        settings.database_path = str(Path(directory) / "smoke.sqlite3")
        settings.api_keys = {}
        settings.environment = "test"
        with TestClient(create_app(settings)) as client:
            document = client.post(
                "/api/v1/documents",
                json={"title": "Public synthetic smoke fixture", "text": FIXTURE},
            ).json()
            start = time.monotonic()
            response = client.post(f"/api/v1/documents/{document['id']}/analyze")
            report = {
                "timestamp": datetime.now(UTC).isoformat(),
                "model": settings.llm_model,
                "thinking_level": settings.llm_thinking_level,
                "timeout_seconds": settings.llm_timeout_seconds,
                "mode": "fast",
                "http_status": response.status_code,
                "latency_seconds": round(time.monotonic() - start, 3),
                "fixture": FIXTURE,
                "response": response.json(),
            }
            unchanged = client.get(f"/api/v1/documents/{document['id']}").json() == document
            report["original_unchanged"] = unchanged
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
            print(
                json.dumps(
                    {
                        key: report[key]
                        for key in ("model", "http_status", "latency_seconds", "original_unchanged")
                    }
                )
            )
            print(f"Report: {args.output}")
            if (
                response.status_code != 200
                or report["response"].get("status") != "completed"
                or not unchanged
            ):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
