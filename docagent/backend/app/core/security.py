import secrets
import time
from collections import defaultdict, deque

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.responses import JSONResponse

from app.core.errors import AppError

bearer = HTTPBearer(auto_error=False)


def owner_id(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
) -> str:
    settings = request.app.state.settings
    if not settings.api_keys:
        # Development only; production startup explicitly refuses this mode.
        return "local-developer"
    if credentials:
        for candidate, owner in settings.api_keys.items():
            if secrets.compare_digest(
                credentials.credentials.encode("utf-8"), candidate.encode("utf-8")
            ):
                return owner
    raise AppError(401, "unauthorized", "A valid bearer token is required")


class RateLimiter:
    def __init__(self, limit: int):
        self.limit = limit
        self.calls = defaultdict(deque)

    def check(self, owner: str):
        current = time.monotonic()
        calls = self.calls[owner]
        while calls and calls[0] <= current - 60:
            calls.popleft()
        if len(calls) >= self.limit:
            raise AppError(429, "rate_limited", "AI request limit reached; retry in one minute")
        calls.append(current)


class BodyLimitMiddleware:
    """Enforce actual received size even without Content-Length before multipart parsing."""

    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.max_bytes:
                return await JSONResponse(
                    {
                        "error": {
                            "code": "request_too_large",
                            "message": "Request body exceeds limit",
                        }
                    },
                    status_code=413,
                )(scope, receive, send)
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        async def secure_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-content-type-options", b"nosniff"),
                    (b"cache-control", b"no-store"),
                ]
            await send(message)

        await self.app(scope, replay, secure_send)
