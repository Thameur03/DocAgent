"""Opt-in network test. Default suite is entirely deterministic and offline."""

import os

import pytest

from app.agents.specialists import ConsolidatedAgent
from app.core.config import Settings
from app.services.llm import GeminiProvider


@pytest.mark.live
@pytest.mark.skipif(
    os.getenv("RUN_GEMINI_SMOKE") != "1",
    reason="Set RUN_GEMINI_SMOKE=1 to make a real Gemini request",
)
async def test_live_structured_generation():
    settings = Settings()
    assert settings.gemini_api_key.get_secret_value(), (
        "Configure GEMINI_API_KEY before running live tests"
    )
    provider = GeminiProvider(settings)
    try:
        result = await ConsolidatedAgent(provider).run(
            {
                "document": {
                    "id": "smoke",
                    "title": "Synthetic test",
                    "version": 1,
                    "paragraphs": [{"id": "p1", "text": "We has 10 visitors."}],
                },
                "reference_passages": [],
                "request": "Analyze",
                "target_paragraph_id": None,
            }
        )
        assert result.data.suggestions
        assert result.data.suggestions[0].paragraph_id == "p1"
    finally:
        await provider.close()
