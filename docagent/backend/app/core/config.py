from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "production", "test"] = "development"
    # Extra semantic review is opt-in until live quality and quota are evaluated.
    guardian_semantic_review: bool = False
    # Total AI wall-time budgets include queueing and retries; review is reserved.
    guardian_fast_timeout_seconds: float = Field(45, ge=1, le=180)
    guardian_advanced_timeout_seconds: float = Field(90, ge=1, le=300)
    guardian_review_timeout_seconds: float = Field(15, ge=1, le=90)
    llm_provider: Literal["gemini"] = "gemini"
    llm_model: str = "gemini-4-hydrogen"
    llm_thinking_level: Literal["default", "low", "medium", "high", "xhigh"] = "low"
    gemini_api_key: SecretStr = SecretStr("")
    database_path: str = str(ROOT / "data/docagent.db")
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # JSON mapping of bearer tokens to stable owner IDs. Never return this setting.
    api_keys: dict[str, str] = Field(default_factory=dict, repr=False)
    max_upload_mb: int = Field(10, ge=1, le=30)
    max_document_chars: int = Field(100_000, ge=100, le=500_000)
    max_documents_per_user: int = Field(100, ge=1)
    max_references_per_document: int = Field(20, ge=1)
    max_analyses_per_document: int = Field(100, ge=1)
    max_messages_per_document: int = Field(200, ge=1)
    max_pdf_pages: int = Field(200, ge=1)
    max_zip_expanded_mb: int = Field(40, ge=1, le=100)
    llm_timeout_seconds: float = Field(90, ge=1, le=180)
    llm_attempt_timeout_seconds: float = Field(30, ge=1, le=180)
    llm_retry_base_seconds: float = Field(0.5, ge=0.01, le=5)
    llm_retry_max_seconds: float = Field(5, ge=0.01, le=30)
    llm_max_parallel: int = Field(2, ge=1, le=4)
    llm_max_retries: int = Field(1, ge=0, le=2)
    llm_max_output_tokens: int = Field(8192, ge=512, le=16384)
    ai_requests_per_minute: int = Field(10, ge=1)

    @model_validator(mode="after")
    def secure_deployment(self):
        if not self.llm_model or not all(c.isalnum() or c in "-_." for c in self.llm_model):
            raise ValueError("LLM_MODEL must be a nonempty model identifier")
        if any(len(key) < 24 or not owner for key, owner in self.api_keys.items()):
            raise ValueError("API_KEYS requires tokens of at least 24 characters and owner IDs")
        if self.environment == "production" and not self.api_keys:
            raise ValueError("Production requires API_KEYS for document ownership")
        if "*" in self.cors_origins:
            raise ValueError("Use explicit CORS_ORIGINS")
        return self
