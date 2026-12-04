import asyncio
import json
import math
import random
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.errors import ProviderError

T = TypeVar("T", bound=BaseModel)


@dataclass
class Generation:
    data: BaseModel
    usage: dict[str, int] = field(default_factory=dict)


@dataclass
class CallBudget:
    deadline: float
    diagnostics: dict[str, int] = field(default_factory=dict)


_CALL_BUDGET: ContextVar[CallBudget | None] = ContextVar("guardian_call_budget", default=None)


@contextmanager
def generation_budget(deadline):
    """Task-local deadline/telemetry; keep the provider protocol compatible."""
    budget = CallBudget(deadline)
    token = _CALL_BUDGET.set(budget)
    try:
        yield budget.diagnostics
    finally:
        _CALL_BUDGET.reset(token)


def retry_delay(headers, raw):
    """Read only standard retry hints. Never log or return error bodies."""
    delays = [0.0]
    header = headers.get("retry-after", "")
    try:
        delay = float(header)
    except ValueError:
        try:
            delay = parsedate_to_datetime(header).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            delay = 0
    if math.isfinite(delay):
        delays.append(max(0, delay))
    try:
        for detail in json.loads(raw).get("error", {}).get("details", []):
            if detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
                value = detail.get("retryDelay", "")
                if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,9})?s", value):
                    delays.append(float(value[:-1]))
    except (ValueError, TypeError, AttributeError):
        pass
    return max(delays)


class LLMProvider(Protocol):
    async def generate(self, schema: type[T], system: str, payload: dict) -> Generation: ...

    async def close(self) -> None: ...


def output_schema(schema: type[BaseModel]) -> dict:
    """Keep Gemini's grammar small; enforce all size bounds locally with Pydantic.

    Large nested maxItems/maxLength constraints exceed Gemini's serving-state
    budget. Types, required fields, enums and object structure remain enforced
    by the provider, while the unchanged Pydantic schema validates every result.
    """
    result = schema.model_json_schema()

    def visit(node):
        if isinstance(node, dict):
            for keyword in (
                "default",
                "title",
                "minLength",
                "maxLength",
                "minItems",
                "maxItems",
                "minimum",
                "maximum",
            ):
                node.pop(keyword, None)
            if "properties" in node:
                node["required"] = list(node["properties"])
            for key, value in node.items():
                if key in {"properties", "$defs"}:
                    # These dictionaries contain user field/type names, not schema
                    # keywords: e.g. Finding.title must never be stripped.
                    for child in value.values():
                        visit(child)
                else:
                    visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(result)
    return result


class GeminiProvider:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.llm_max_parallel)
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10),
            transport=transport,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=settings.llm_max_parallel),
        )

    async def close(self):
        await self.client.aclose()

    async def generate(self, schema: type[T], system: str, payload: dict) -> Generation:
        if not self.settings.gemini_api_key.get_secret_value():
            raise ProviderError(
                503, "provider_not_configured", "Gemini credentials are not configured"
            )
        budget = _CALL_BUDGET.get()
        start = time.monotonic()
        deadline = min(
            start + self.settings.llm_timeout_seconds,
            budget.deadline if budget else float("inf"),
        )
        diagnostics = budget.diagnostics if budget else {}
        try:
            # Includes admission queue, attempts, backoff, response reads and validation.
            async with asyncio.timeout_at(deadline):
                async with self.slots:
                    diagnostics["queue_ms"] = int((time.monotonic() - start) * 1000)
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    return await self._generate(schema, system, payload, deadline, diagnostics)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProviderError(504, "provider_timeout", "Gemini request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                503, "provider_unreachable", "Gemini is temporarily unreachable"
            ) from exc

    async def _generate(self, schema, system, payload, deadline, diagnostics):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.settings.llm_model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {"role": "user", "parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": output_schema(schema),
                "maxOutputTokens": self.settings.llm_max_output_tokens,
                "temperature": 0.1,
            },
        }
        if self.settings.llm_thinking_level != "default":
            body["generationConfig"]["thinkingConfig"] = {
                "thinkingLevel": self.settings.llm_thinking_level.upper()
            }
        for attempt in range(self.settings.llm_max_retries + 1):
            if time.monotonic() >= deadline:
                raise TimeoutError
            diagnostics["attempts"] = attempt + 1
            async with asyncio.timeout(
                min(self.settings.llm_attempt_timeout_seconds, deadline - time.monotonic())
            ):
                async with self.client.stream(
                    "POST",
                    url,
                    json=body,
                    headers={"x-goog-api-key": self.settings.gemini_api_key.get_secret_value()},
                ) as response:
                    status = response.status_code
                    diagnostics["last_http_status"] = status
                    raw = bytearray()
                    limit = 2_000_000 if status == 200 else 65_536
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > limit:
                            if status == 200:
                                raise ProviderError(
                                    502,
                                    "invalid_provider_response",
                                    "Gemini response exceeded size limit",
                                )
                            raw = (
                                bytearray()
                            )  # Ignore oversized error bodies, including retry hints.
                            break
                    hint = retry_delay(response.headers, raw) if status != 200 else 0
            if status != 200:
                errors = {
                    429: (429, "provider_quota", "Gemini quota exceeded; retry later"),
                    404: (503, "model_unavailable", "Configured Gemini model is unavailable"),
                    401: (503, "provider_auth", "Gemini credentials were rejected"),
                    403: (503, "provider_auth", "Gemini access was denied"),
                }
                values = errors.get(
                    status,
                    (503, "provider_overloaded", "Gemini is temporarily unavailable")
                    if status >= 500
                    else (
                        502,
                        "provider_request_rejected",
                        "Gemini rejected the structured request",
                    ),
                )
                if status in {500, 502, 503, 504} and attempt < self.settings.llm_max_retries:
                    base = min(
                        self.settings.llm_retry_max_seconds,
                        self.settings.llm_retry_base_seconds * 2**attempt,
                    )
                    delay = max(hint, random.uniform(base / 2, base))
                    # Never shorten a provider hint to fit our budget; stop instead.
                    if delay < deadline - time.monotonic():
                        diagnostics["backoff_ms"] = diagnostics.get("backoff_ms", 0) + int(
                            delay * 1000
                        )
                        # Response is already closed before waiting.
                        await asyncio.sleep(delay)
                        continue
                    diagnostics["retry_budget_exhausted"] = 1
                # No retries for quota, auth, schema, read timeouts or ambiguous transport errors.
                raise ProviderError(*values)
            try:
                envelope = json.loads(raw)
                candidate = envelope["candidates"][0]
                if candidate.get("finishReason") != "STOP":
                    raise ValueError("Incomplete or blocked response")
                content = "".join(
                    part.get("text", "")
                    for part in candidate["content"]["parts"]
                    if not part.get("thought", False)
                )
                parsed = json.loads(content)
                if not isinstance(parsed, dict) or not set(schema.model_fields).issubset(parsed):
                    raise ValueError("Incomplete structured response")
                data = schema.model_validate(parsed)
                usage = {
                    key: value
                    for key, value in envelope.get("usageMetadata", {}).items()
                    if key
                    in {
                        "promptTokenCount",
                        "candidatesTokenCount",
                        "totalTokenCount",
                        "thoughtsTokenCount",
                    }
                    and type(value) is int
                    and value >= 0
                }
                return Generation(data, usage)
            except (
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                ValidationError,
            ) as exc:
                raise ProviderError(
                    502,
                    "invalid_provider_response",
                    "Gemini returned invalid, incomplete, or blocked structured output",
                ) from exc
        raise ProviderError(503, "provider_overloaded", "Gemini is temporarily unavailable")
