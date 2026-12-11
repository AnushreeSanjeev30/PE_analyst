"""Environment-based application configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pe_analyst.core.enums import Environment

PROJECT_ROOT = Path(__file__).resolve().parents[3]

DEFAULT_SECRET_KEY = "dev-only-insecure-secret-change-me"

# Values that must never sign tokens in production: the built-in default and the
# placeholder shipped in .env.example.
_PLACEHOLDER_SECRET_KEYS = {DEFAULT_SECRET_KEY, "change-me-to-a-long-random-value"}

MIN_PRODUCTION_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    """Validated application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------

    app_name: str = "PE-Analyst"

    app_env: Environment = Environment.DEVELOPMENT

    debug: bool = True

    host: str = "127.0.0.1"

    port: int = Field(
        default=8000,
        ge=1,
        le=65535,
    )

    # Origins allowed to call the API from a browser (the frontend's dev/prod URLs).
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    log_level: str = "INFO"

    # ------------------------------------------------------------------
    # OpenAI
    # ------------------------------------------------------------------

    openai_api_key: str | None = None

    openai_model: str = "gpt-5-mini"

    openai_embedding_model: str = "text-embedding-3-small"

    embedding_dimension: int = Field(default=1536, gt=0)

    # Which model turns text into search vectors: "auto" | "openai" | "gemini" | "local".
    # "auto" picks OpenAI when OPENAI_API_KEY is set, then Gemini (free tier) when
    # GEMINI_API_KEY is set, and otherwise the offline keyword-hashing fallback.
    embedding_provider: str = "auto"

    gemini_embedding_model: str = "gemini-embedding-001"

    anthropic_api_key: str | None = None

    gemini_api_key: str | None = None

    ollama_base_url: str = "http://127.0.0.1:11434"

    # Groq (free tier, OpenAI-compatible) is the default provider for agent narration.
    groq_api_key: str | None = None

    groq_model: str = "openai/gpt-oss-120b"

    xai_api_key: str | None = None

    xai_model: str = "grok-4.3"

    ollama_model: str = "llama3.1"

    # Provider the agents narrate with: groq | xai | openai | anthropic | gemini | ollama.
    # Agents fall back to deterministic text when this provider has no credentials.
    llm_provider: str = "groq"

    # Overrides the provider's default model when set.
    llm_model: str | None = None

    # Every agent LLM call is appended here as JSONL -- the raw material for fine-tuning.
    llm_log_dir: Path | None = Path("data/llm_logs")

    llm_timeout_seconds: float = Field(default=60.0, gt=0)

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/pe_analyst"

    # Give up on an unreachable database quickly instead of hanging the request.
    db_connect_timeout_seconds: int = Field(default=5, gt=0)

    # One audit_log row per API request. Disable where no database is available.
    audit_log_enabled: bool = True

    # ------------------------------------------------------------------
    # Background jobs
    # ------------------------------------------------------------------

    # Where queued jobs (analysis runs, and later document processing) execute.
    # "inline": inside the API process right after the request, through the same job table
    #   and code. No extra process to run; suits local development. Jobs cut off by a restart
    #   are failed on startup.
    # "worker": by `python -m pe_analyst.jobs.worker` processes (docker-compose runs one).
    #   Survives API restarts; a job whose worker died is retried.
    job_runner: Literal["inline", "worker"] = "inline"

    # How long an idle worker waits before looking for work again.
    job_poll_interval_seconds: float = Field(default=1.0, gt=0)

    # A running job not finished after this long is assumed to have lost its worker and is
    # retried (or failed once out of attempts). Must exceed the slowest legitimate job.
    job_lock_timeout_seconds: int = Field(default=900, gt=0)

    # ------------------------------------------------------------------
    # Vector Store
    # ------------------------------------------------------------------

    # "local" (default) needs no infrastructure -- a file-backed store under
    # PROCESSED_DATA_DIR. Set to "pgvector" (as docker-compose.yml does for the
    # containerized API) to use the real Postgres+pgvector-backed store instead.
    vector_store_provider: str = "local"

    vector_collection_name: str = "pe_analyst_documents"

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------

    # Where document originals live. "local": files under UPLOAD_DIR. "s3": an S3-compatible
    # bucket (AWS S3, SeaweedFS, MinIO, ...). Originals are only ever served through the
    # authenticated API, never by a public or pre-signed URL.
    storage_backend: Literal["local", "s3"] = "local"

    upload_dir: Path = Path("data/uploads")

    storage_s3_bucket: str = "pe-analyst-documents"
    # Leave unset for AWS; set for SeaweedFS, MinIO or another S3-compatible service.
    storage_s3_endpoint_url: str | None = None
    storage_s3_region: str = "us-east-1"
    storage_s3_access_key_id: str | None = None
    storage_s3_secret_access_key: str | None = None
    # Server-side encryption requested on every object, e.g. "AES256" or "aws:kms". Unset
    # sends no header (self-hosted services may need a KMS configured to accept one).
    storage_s3_server_side_encryption: str | None = None
    # Create the bucket at startup if it is missing. For the local S3 service; leave off in
    # production, where the bucket and its policies are provisioned separately.
    storage_s3_create_bucket: bool = False

    processed_data_dir: Path = Path("data/processed")

    max_upload_size_mb: int = Field(
        default=50,
        gt=0,
    )

    # ------------------------------------------------------------------
    # Document Processing
    # ------------------------------------------------------------------

    document_chunk_size: int = Field(
        default=1200,
        gt=0,
    )

    document_chunk_overlap: int = Field(
        default=200,
        ge=0,
    )

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    retrieval_top_k: int = Field(
        default=10,
        gt=0,
    )

    rerank_top_k: int = Field(
        default=5,
        gt=0,
    )

    # ------------------------------------------------------------------
    # Agent Workflow
    # ------------------------------------------------------------------

    max_agent_iterations: int = Field(
        default=10,
        gt=0,
    )

    enable_agent_tracing: bool = True

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    # Dev-only placeholder. Every real deployment must override this via SECRET_KEY.
    secret_key: str = DEFAULT_SECRET_KEY

    algorithm: str = "HS256"

    access_token_expire_minutes: int = Field(default=60, gt=0)

    # ------------------------------------------------------------------
    # External Research
    # ------------------------------------------------------------------

    sec_user_agent: str | None = None

    # ------------------------------------------------------------------
    # Market Data
    # ------------------------------------------------------------------

    # "unconfigured" (default) or "alphavantage" (free key: alphavantage.co/support/#api-key).
    market_data_provider: str = "unconfigured"

    market_data_api_key: str | None = None

    # Vendor responses are cached on disk so the free tier's daily quota goes further.
    market_data_cache_dir: Path = Path("data/market_cache")

    market_data_cache_ttl_hours: float = Field(default=24.0, ge=0.0)

    # ------------------------------------------------------------------
    # LBO Defaults
    # ------------------------------------------------------------------

    default_holding_period_years: int = Field(
        default=5,
        gt=0,
    )

    default_tax_rate: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
    )

    default_interest_rate: float = Field(
        default=0.08,
        ge=0.0,
        le=1.0,
    )

    # ------------------------------------------------------------------
    # Validators
    # ------------------------------------------------------------------

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Normalize and validate the configured logging level."""

        normalized_value = value.upper()

        allowed_levels = {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }

        if normalized_value not in allowed_levels:
            message = f"Invalid LOG_LEVEL '{value}'. Expected one of: {sorted(allowed_levels)}."
            raise ValueError(message)

        return normalized_value

    @field_validator("document_chunk_overlap")
    @classmethod
    def validate_chunk_overlap(
        cls,
        value: int,
        info: ValidationInfo,
    ) -> int:
        """Ensure overlap remains smaller than the configured chunk size."""

        chunk_size = info.data.get("document_chunk_size")

        if chunk_size is not None and value >= chunk_size:
            message = "DOCUMENT_CHUNK_OVERLAP must be smaller than DOCUMENT_CHUNK_SIZE."
            raise ValueError(message)

        return value

    @field_validator("rerank_top_k")
    @classmethod
    def validate_rerank_top_k(
        cls,
        value: int,
        info: ValidationInfo,
    ) -> int:
        """Ensure reranking does not request more items than retrieval."""

        retrieval_top_k = info.data.get("retrieval_top_k")

        if retrieval_top_k is not None and value > retrieval_top_k:
            message = "RERANK_TOP_K cannot exceed RETRIEVAL_TOP_K."
            raise ValueError(message)

        return value

    @model_validator(mode="after")
    def validate_production_secret_key(self) -> "Settings":
        """Refuse to start in production with a guessable token-signing key."""

        if self.app_env != Environment.PRODUCTION:
            return self
        if (
            self.secret_key in _PLACEHOLDER_SECRET_KEYS
            or len(self.secret_key) < MIN_PRODUCTION_SECRET_KEY_LENGTH
        ):
            message = (
                "SECRET_KEY must be set to a unique random value of at least "
                f"{MIN_PRODUCTION_SECRET_KEY_LENGTH} characters when APP_ENV=production. "
                'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
            raise ValueError(message)
        return self

    # ------------------------------------------------------------------
    # Environment Helpers
    # ------------------------------------------------------------------

    @property
    def is_development(self) -> bool:
        """Return whether the application is running in development."""

        return self.app_env == Environment.DEVELOPMENT

    @property
    def is_testing(self) -> bool:
        """Return whether the application is running in testing."""

        return self.app_env == Environment.TESTING

    @property
    def is_production(self) -> bool:
        """Return whether the application is running in production."""

        return self.app_env == Environment.PRODUCTION

    # ------------------------------------------------------------------
    # Storage Helpers
    # ------------------------------------------------------------------

    def ensure_directories(self) -> None:
        """Create application-managed storage directories when missing."""

        self.upload_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.processed_data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings instance."""

    return Settings()
