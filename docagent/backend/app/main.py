import logging
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from app.agents.orchestrator import Orchestrator
from app.api.intelligence import router as intelligence_router
from app.api.memory_book import router as memory_book_router
from app.api.routes import router
from app.core.config import Settings
from app.core.database import Database
from app.core.errors import AppError
from app.core.security import BodyLimitMiddleware, RateLimiter
from app.services.llm import GeminiProvider
from app.workspace_routes import install_workspace


def create_app(settings: Settings | None = None, provider=None) -> FastAPI:
    config = settings or Settings()
    db = Database(config)

    @asynccontextmanager
    async def lifespan(app):
        db.initialize()
        configured_provider = provider or GeminiProvider(config)
        app.state.provider = configured_provider
        app.state.orchestrator = Orchestrator(configured_provider, db, config)
        try:
            yield
        finally:
            await configured_provider.close()

    app = FastAPI(
        title="DocAgent",
        version="0.1.0",
        lifespan=lifespan,
        description="Document intelligence with explicit human approval. AI endpoints send document text and retrieved references to Google Gemini.",
    )
    app.state.settings, app.state.db = config, db
    app.state.provider = provider
    app.state.limiter = RateLimiter(config.ai_requests_per_minute)
    app.add_middleware(
        BodyLimitMiddleware, max_bytes=config.max_upload_mb * 1024 * 1024 + 64 * 1024
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition", "Retry-After"],
    )

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        headers = {"Retry-After": "60"} if exc.status == 429 else {}
        if exc.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Do not echo uploaded/private content or credentials in error payloads.
        details = [
            {"loc": list(e["loc"]), "type": e["type"], "msg": e["msg"]} for e in exc.errors()
        ]
        return JSONResponse(
            {
                "error": {
                    "code": "validation_error",
                    "message": "Invalid request",
                    "details": details,
                }
            },
            status_code=422,
        )

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request: Request, exc: sqlite3.OperationalError):
        logging.getLogger(__name__).error("Database operation failed (%s)", type(exc).__name__)
        return JSONResponse(
            {
                "error": {
                    "code": "database_unavailable",
                    "message": "Database temporarily unavailable",
                }
            },
            status_code=503,
        )

    @app.get("/health")
    def health():
        with db.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {
            "status": "ok",
            "database": "ok",
            "llm_provider": config.llm_provider,
            "llm_model": config.llm_model,
            "ai_configured": bool(config.gemini_api_key.get_secret_value()),
            "auth_required": bool(config.api_keys),
        }

    app.include_router(router)
    app.include_router(intelligence_router)
    app.include_router(memory_book_router)
    install_workspace(app)
    return app


app = create_app()
