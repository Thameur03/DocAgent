import asyncio
import json
from dataclasses import dataclass, field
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
        try:
            # This deadline includes queueing, retries, transport and validation.
            async with asyncio.timeout(self.settings.llm_timeout_seconds):
                async with self.slots:
                    return await self._generate(schema, system, payload)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ProviderError(504, "provider_timeout", "Gemini request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                503, "provider_unreachable", "Gemini is temporarily unreachable"
            ) from exc

    async def _generate(self, schema, system, payload):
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
            async with self.client.stream(
                "POST",
                url,
                json=body,
                headers={
                    "x-goog-api-key": self.settings.gemini_api_key.get_secret_value(),
                },
            ) as response:
                status = response.status_code
                if status in {500, 502, 503, 504} and attempt < self.settings.llm_max_retries:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                errors = {
                    429: (429, "provider_quota", "Gemini quota exceeded; retry later"),
                    404: (503, "model_unavailable", "Configured Gemini model is unavailable"),
                    401: (503, "provider_auth", "Gemini credentials were rejected"),
                    403: (503, "provider_auth", "Gemini access was denied"),
                }
                if status != 200:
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
                    raise ProviderError(*values)
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2_000_000:
                        raise ProviderError(
                            502, "invalid_provider_response", "Gemini response exceeded size limit"
                        )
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
