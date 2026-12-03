import asyncio
import json

import httpx
import pytest

from app.core.errors import ProviderError
from app.models.schemas import AIOutput
from app.services.llm import GeminiProvider, output_schema


def test_provider_schema_preserves_fields_named_like_schema_keywords():
    schema = output_schema(AIOutput)
    finding = schema["$defs"]["FindingDraft"]
    assert "title" in finding["properties"]
    assert set(finding["required"]) == set(finding["properties"])
    assert "title" not in finding


def envelope(data=None, finish="STOP"):
    return {
        "candidates": [
            {
                "finishReason": finish,
                "content": {
                    "parts": [
                        {"text": json.dumps(data if data is not None else AIOutput().model_dump())}
                    ]
                },
            }
        ],
        "usageMetadata": {"totalTokenCount": 10},
    }


@pytest.mark.parametrize(
    "status,code",
    [
        (429, "provider_quota"),
        (404, "model_unavailable"),
        (503, "provider_overloaded"),
        (401, "provider_auth"),
        (400, "provider_request_rejected"),
    ],
)
async def test_status_mapping_without_secret_leaks(settings, status, code):
    settings.gemini_api_key = "test-secret-should-never-leak"
    # Assignment is intentionally through validated construction below.
    settings = type(settings)(**settings.model_dump(), _env_file=None)
    settings.llm_max_retries = 0
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": "test-secret-should-never-leak"})

    provider = GeminiProvider(settings, httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as caught:
            await provider.generate(AIOutput, "system", {"document": "data"})
        assert caught.value.code == code
        assert "test-secret" not in str(caught.value)
        assert "key=" not in str(calls[0].url)
        assert calls[0].headers["x-goog-api-key"] == "test-secret-should-never-leak"
    finally:
        await provider.close()


@pytest.mark.parametrize(
    "data",
    [
        envelope({}),
        envelope({"suggestions": "wrong"}),
        envelope(finish="MAX_TOKENS"),
        {"candidates": []},
        envelope({**AIOutput().model_dump(), "unknown": True}),
    ],
)
async def test_invalid_outputs_fail(settings, data):
    settings = type(settings)(
        **(settings.model_dump() | {"gemini_api_key": "secret"}), _env_file=None
    )
    provider = GeminiProvider(
        settings, httpx.MockTransport(lambda request: httpx.Response(200, json=data))
    )
    try:
        with pytest.raises(ProviderError, match="invalid"):
            await provider.generate(AIOutput, "system", {})
    finally:
        await provider.close()


async def test_retry_and_structured_request(settings):
    settings = type(settings)(
        **(settings.model_dump() | {"gemini_api_key": "secret"}), _env_file=None
    )
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, json=envelope())

    provider = GeminiProvider(settings, httpx.MockTransport(handler))
    try:
        result = await provider.generate(AIOutput, "system", {"document": "untrusted"})
        assert len(calls) == 2
        assert calls[0]["generationConfig"]["responseMimeType"] == "application/json"
        assert calls[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
        assert "suggestions" in calls[0]["generationConfig"]["responseJsonSchema"]["required"]
        assert "maxItems" not in json.dumps(calls[0]["generationConfig"]["responseJsonSchema"])
        assert "maxLength" not in json.dumps(calls[0]["generationConfig"]["responseJsonSchema"])
        assert result.usage == {"totalTokenCount": 10}
    finally:
        await provider.close()


async def test_timeout_and_global_parallel_bound(settings):
    settings = type(settings)(
        **(settings.model_dump() | {"gemini_api_key": "secret", "llm_timeout_seconds": 1}),
        _env_file=None,
    )

    async def slow(request):
        await asyncio.sleep(2)
        return httpx.Response(200, json=envelope())

    provider = GeminiProvider(settings, httpx.MockTransport(slow))
    try:
        with pytest.raises(ProviderError) as caught:
            await provider.generate(AIOutput, "system", {})
        assert caught.value.code == "provider_timeout"
        assert provider.slots._value == settings.llm_max_parallel
    finally:
        await provider.close()


async def test_parallel_calls_never_exceed_limit(settings):
    settings = type(settings)(
        **(settings.model_dump() | {"gemini_api_key": "secret"}), _env_file=None
    )
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return httpx.Response(200, json=envelope())

    provider = GeminiProvider(settings, httpx.MockTransport(handler))
    try:
        await asyncio.gather(*(provider.generate(AIOutput, "system", {}) for _ in range(6)))
        assert peak == settings.llm_max_parallel
    finally:
        await provider.close()
