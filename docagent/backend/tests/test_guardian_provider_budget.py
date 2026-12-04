"""Transport/deadline tests use only synthetic responses and MockTransport."""

import asyncio
import json
import time
from email.utils import formatdate

import httpx
import pytest

from app.core.errors import ProviderError
from app.models.schemas import AIOutput
from app.services.llm import GeminiProvider, generation_budget, retry_delay
from tests.test_provider import envelope


def configured(settings, **changes):
    return type(settings)(
        _env_file=None,
        **(settings.model_dump() | {"gemini_api_key": "synthetic-secret", **changes}),
    )


@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_retryable_status_recovers_once_with_diagnostics(settings, status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status) if len(calls) == 1 else httpx.Response(200, json=envelope())

    provider = GeminiProvider(
        configured(settings, llm_retry_base_seconds=0.01), httpx.MockTransport(handler)
    )
    try:
        with generation_budget(time.monotonic() + 1) as metrics:
            result = await provider.generate(AIOutput, "system", {})
        assert result.data == AIOutput()
        assert metrics["attempts"] == 2 and metrics["last_http_status"] == 200
        assert metrics["backoff_ms"] <= 10
        assert all("gemini-4-hydrogen" in str(r.url) for r in calls)
    finally:
        await provider.close()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
async def test_nonretryable_status_never_retried(settings, status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status, headers={"Retry-After": "0"}, json={"secret": "synthetic-secret"}
        )

    provider = GeminiProvider(configured(settings, llm_max_retries=2), httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as error:
            await provider.generate(AIOutput, "system", {})
        assert len(calls) == 1 and "synthetic-secret" not in str(error.value)
    finally:
        await provider.close()


async def test_provider_hint_larger_than_remaining_budget_stops_without_wait(settings):
    provider = GeminiProvider(
        configured(settings),
        httpx.MockTransport(lambda r: httpx.Response(503, headers={"Retry-After": "120"})),
    )
    try:
        with generation_budget(time.monotonic() + 0.2) as metrics:
            with pytest.raises(ProviderError) as caught:
                await provider.generate(AIOutput, "system", {})
        assert caught.value.code == "provider_overloaded"
        assert metrics["attempts"] == 1 and metrics["retry_budget_exhausted"] == 1
        assert "backoff_ms" not in metrics
    finally:
        await provider.close()


@pytest.mark.parametrize(
    "header,body,expected",
    [
        ("2", {}, 2),
        ("invalid", {}, 0),
        ("NaN", {}, 0),
        ("-2", {}, 0),
        (
            "0",
            {
                "error": {
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "1.250s",
                        }
                    ]
                }
            },
            1.25,
        ),
        (
            "3",
            {
                "error": {
                    "details": [
                        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "1s"}
                    ]
                }
            },
            3,
        ),
        ("", {"error": {"details": [None]}}, 0),
    ],
)
def test_retry_hint_parser(header, body, expected):
    assert retry_delay({"retry-after": header}, json.dumps(body)) == expected


def test_http_date_hint():
    assert 8 < retry_delay({"retry-after": formatdate(time.time() + 10, usegmt=True)}, b"") <= 10


async def test_response_closes_before_backoff_and_budget_cancels_sleep(settings):
    closed = []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{}"

        async def aclose(self):
            closed.append(True)

    provider = GeminiProvider(
        configured(settings, llm_retry_base_seconds=1),
        httpx.MockTransport(lambda r: httpx.Response(503, stream=Stream())),
    )
    try:
        task = asyncio.create_task(provider.generate(AIOutput, "system", {}))
        await asyncio.sleep(0.02)
        assert closed == [True]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert provider.slots._value == settings.llm_max_parallel
    finally:
        await provider.close()
    assert provider.client.is_closed


async def test_parent_deadline_includes_queue_and_does_not_send_expired_request(settings):
    calls = []
    provider = GeminiProvider(
        configured(settings, llm_max_parallel=1),
        httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200, json=envelope())),
    )
    await provider.slots.acquire()
    try:
        with generation_budget(time.monotonic() + 0.02):
            with pytest.raises(ProviderError) as caught:
                await provider.generate(AIOutput, "system", {})
        assert caught.value.code == "provider_timeout" and not calls
    finally:
        provider.slots.release()
        await provider.close()


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
async def test_ambiguous_network_failures_do_not_duplicate_generations(settings, error):
    calls = []

    def handler(request):
        calls.append(request)
        raise error("synthetic-secret", request=request)

    provider = GeminiProvider(configured(settings), httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as caught:
            await provider.generate(AIOutput, "system", {})
        assert len(calls) == 1 and "synthetic-secret" not in str(caught.value)
    finally:
        await provider.close()


async def test_attempt_timeout_releases_stream_and_semaphore(settings):
    closed = []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(10)
            yield b"{}"

        async def aclose(self):
            closed.append(True)

    config = configured(settings)
    config.llm_attempt_timeout_seconds = 0.02  # Test acceleration, not a production setting.
    provider = GeminiProvider(
        config, httpx.MockTransport(lambda r: httpx.Response(200, stream=Stream()))
    )
    try:
        with generation_budget(time.monotonic() + 1) as metrics:
            with pytest.raises(ProviderError) as caught:
                await provider.generate(AIOutput, "system", {})
        assert caught.value.code == "provider_timeout"
        assert metrics["attempts"] == 1 and closed == [True]
        assert provider.slots._value == config.llm_max_parallel
    finally:
        await provider.close()
