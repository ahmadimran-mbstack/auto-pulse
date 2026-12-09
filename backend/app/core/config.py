import os
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse
import sys
import uuid
from pydantic import AliasChoices, Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Find the backend directory so we can load backend/.env regardless of where uvicorn is launched
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    # Neon Auth base URL - e.g. https://<project>.neon.tech/neondb/auth
    NEON_AUTH_BASE_URL: str

    # Pooled connection string for the backend application (supports POSTGRES_URI as alias)
    DATABASE_URL: str = Field(
        validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_URI")
    )

    # Single canonical frontend URL used for OAuth and email redirects
    FRONTEND_URL: str

    # Comma-separated list of allowed CORS origins
    CORS_ALLOWED_ORIGINS: Optional[str] = None

    # Regex pattern for allowed origins (e.g. Vercel preview and production deployments)
    CORS_ORIGIN_REGEX: Optional[str] = r"^https:\/\/(?:[a-zA-Z0-9-]+\.)*vercel\.app$"

    # Application environment: must be 'development' or 'production'
    ENV: str

    # Logging level: defaults to INFO
    LOG_LEVEL: str = "INFO"

    # LinkedIn OAuth 2.0 credentials and redirect URI
    LINKEDIN_CLIENT_ID: str
    LINKEDIN_CLIENT_SECRET: str
    LINKEDIN_REDIRECT_URI: str

    # Fernet key for encrypting OAuth tokens in the database
    TOKEN_ENCRYPTION_KEY: str

    # Search provider configuration: tavily or exa
    SEARCH_PROVIDER: str = "tavily"
    TAVILY_API_KEY: Optional[str] = None
    EXA_API_KEY: Optional[str] = None

    # LLM configuration (Google Gemini, OpenAI, Anthropic, etc.)
    LLM_PROVIDER: Optional[str] = None
    LLM_API_KEY: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("LLM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    LLM_MODEL: str = "gemini-3.5-flash-lite"
    LLM_MODEL_FAST: str = "gemini-3.5-flash-lite"
    LLM_MODEL_DETECTOR: str = "gemini-3.5-flash-lite"
    LLM_MODEL_DRAFTER: str = "gemini-3.5-flash-lite"
    LLM_MODEL_FINDER: str = "gemini-3.5-flash-lite"
    LLM_MODEL_GTM: str = "gemini-3.5-flash-lite"
    GROQ_API_KEY: Optional[str] = None
    GROQ_FALLBACK_MODEL: str = "openai/gpt-oss-120b"
    LLM_CALL_TIMEOUT_SECONDS: float = 30.0
    TOTAL_RUN_TIMEOUT_SECONDS: float = 240.0

    # Multi-agent thresholds and iteration bounds
    AI_SCORE_THRESHOLD: int = 15
    MAX_REWRITE_ROUNDS: int = 4
    MAX_TOPICS_PER_RUN: int = 4
    MAX_REWRITES_PER_TOPIC: int = 4
    MAX_LLM_CALLS_PER_RUN: int = 30
    MAX_CONCURRENT_RUNS: int = 3

    # Process and execution lifecycle constants
    BOOT_ID: str = Field(default_factory=lambda: str(uuid.uuid4()))
    LLM_TIMEOUT_SECONDS: int = 60
    SEARCH_TIMEOUT_SECONDS: int = 30
    PAGE_FETCH_TIMEOUT_SECONDS: int = 20
    RUN_SAFETY_CEILING_SECONDS: int = 1200
    TOTAL_RUN_DEADLINE_SECONDS: int = 1200
    PER_NODE_TIMEOUT_SECONDS: int = 45
    REAPER_INTERVAL_SECONDS: int = 30
    STALL_SECONDS: int = 180
    STALLED_PROGRESS_TIMEOUT_SECONDS: int = 180
    STALLED_WARNING_TIMEOUT_SECONDS: int = 90

    # Pipeline schedule and lead time settings
    DRAFT_LEAD_MINUTES: int = 180
    SEARCH_LOOKBACK_DAYS: int = 3

    # Master switch for pipeline execution
    GENERATION_ENABLED: bool = True

    # Feature flag for auto-generating branded poster images on pipeline posts
    AUTO_IMAGE_ENABLED: bool = False

    # AI image generation settings (OpenAI Images API)
    AI_IMAGE_ENABLED: bool = True
    IMAGE_LIVE: bool = True
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_IMAGE_MODEL: str = "gpt-image-1"
    OPENAI_IMAGE_SIZE: str = "1024x1024"
    OPENAI_IMAGE_QUALITY: str = "medium"

    # TEST_LAB_REMOVE: Development-only Test Lab feature flag and allowlist (defaults to False)
    ENABLE_TEST_LAB: bool = Field(
        default=False,
        validation_alias=AliasChoices("TEST_LAB_ENABLED", "ENABLE_TEST_LAB"),
    )
    TEST_LAB_ALLOWED_EMAILS: str = ""

    # Billing & manual QR payment settings
    PAYMENT_ACCOUNT_TITLE: str = "Hafiz Ahmad Ali"
    PAYMENT_ACCOUNT_LAST4: str = "9182"
    ADMIN_EMAILS: str = "ahmadimran@mbstack.net,ahmadimran67208@gmail.com,teammbstack@gmail.com,haris@mbstack.net"
    SUPPORT_EMAIL: str = "contact@mbstack.net"
    SUPPORT_ADMIN_EMAIL: Optional[str] = None
    REVALIDATE_SECRET: Optional[str] = None
    FRONTEND_REVALIDATE_URL: Optional[str] = None
    ADMIN_ACTIVATE_SECRET: Optional[str] = None

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in (self.ADMIN_EMAILS or "").split(",") if e.strip()}

    @property
    def support_admin_recipient(self) -> Optional[str]:
        if self.SUPPORT_ADMIN_EMAIL and self.SUPPORT_ADMIN_EMAIL.strip():
            return self.SUPPORT_ADMIN_EMAIL.strip()
        for email in (self.ADMIN_EMAILS or "").split(","):
            clean = email.strip()
            if clean:
                return clean
        return None

    # Day 5: Email delivery settings
    EMAIL_API_KEY: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("EMAIL_API_KEY", "RESEND_API_KEY"),
    )
    EMAIL_PROVIDER: str = "auto"  # auto | resend | smtp
    EMAIL_FROM: str = "AutoPulse <noreply@autopulse.app>"
    APP_BASE_URL: str = "https://autopulse-three.vercel.app"
    OPS_ALERT_EMAIL: Optional[str] = None

    # SMTP configuration for sending approval emails
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("SMTP_USER", "SMTP_USERNAME"),
    )
    SMTP_PASSWORD: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("SMTP_PASSWORD", "SMTP_PASS"),
    )
    SMTP_USE_TLS: bool = True

    # Day 5: LinkedIn publishing settings
    LINKEDIN_API_VERSION: str = "202601"
    LINKEDIN_VISIBILITY: str = "CONNECTIONS"
    PUBLISH_ENABLED: bool = True

    # Day 6: Redis and caching settings
    REDIS_URL: Optional[str] = None
    REDIS_ENABLED: bool = False
    CACHE_READS_ENABLED: bool = False
    TRUSTED_PROXY_COUNT: int = 0

    # Slack integration settings
    SLACK_CLIENT_ID: Optional[str] = None
    SLACK_CLIENT_SECRET: Optional[str] = None
    SLACK_REDIRECT_URI: Optional[str] = None
    SLACK_APP_TOKEN: Optional[str] = None
    SLACK_SIGNING_SECRET: Optional[str] = None
    SLACK_SCOPES: str = "chat:write,im:write,files:write,files:read"

    # Customization module settings
    CUSTOMIZATION_ENABLED: bool = False
    CUSTOMIZATION_BETA_USER_IDS: Optional[str] = None
    CUSTOMIZATION_MAX_FILE_MB: int = 10
    CUSTOMIZATION_WORKER_ENABLED: bool = True
    LLM_MODEL_DISTILLER: str = "gemini-3.5-flash-lite"

    # Object storage (local | s3)
    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_DIR: str = "./.storage"
    S3_ENDPOINT_URL: Optional[str] = None
    S3_BUCKET: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None
    S3_ACCOUNT_API_TOKEN: Optional[str] = None
    S3_REGION: str = "auto"
    RETAIN_ORIGINALS: bool = True

    # Embeddings & retrieval (Gemini Embedding API)
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    GEMINI_EMBEDDING_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/models"
    HF_EMBEDDING_API_KEY: Optional[str] = None
    HF_EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    HF_EMBEDDING_PROVIDER: str = "hf-inference"
    HF_EMBEDDING_BASE_URL: str = "https://router.huggingface.co/hf-inference/models"
    EMBEDDING_DIM: int = 384
    EMBEDDING_BATCH_SIZE: int = 32
    EMBEDDING_TIMEOUT_SECONDS: int = 20
    EMBEDDING_QUERY_PREFIX: str = ""
    RETRIEVAL_ENABLED: bool = True
    RETRIEVAL_FACTS_TOP_K: int = 8
    RETRIEVAL_EXEMPLARS_TOP_K: int = 3
    RETRIEVAL_MIN_SIMILARITY: float = 0.35
    ENABLE_IMAGES: bool = True
    PLAYGROUND_GENERATE_IMAGE_DEFAULT: bool = True
    TEST_LAB_GENERATE_IMAGE_DEFAULT: bool = False
    TEST_LAB_MAX_IMAGES_PER_BATCH: int = 3
    IMAGE_STEP_TIMEOUT_SECONDS: int = 60
    PLAYGROUND_IMAGE_PENDING_TIMEOUT_SECONDS: int = 90

    @field_validator("STORAGE_BACKEND")
    @classmethod
    def validate_storage_backend(cls, value: str) -> str:
        cleaned = value.split("#", 1)[0].strip().lower()
        if cleaned not in {"local", "s3"}:
            raise ValueError("STORAGE_BACKEND must be either 'local' or 's3'")
        return cleaned

    def is_customization_enabled_for(self, user_id: Optional[str] = None) -> bool:
        if self.CUSTOMIZATION_ENABLED:
            return True
        if user_id and self.CUSTOMIZATION_BETA_USER_IDS:
            allowed = {u.strip() for u in self.CUSTOMIZATION_BETA_USER_IDS.split(",") if u.strip()}
            return user_id in allowed
        return False

    # Configure pydantic-settings to read from backend/.env if it exists
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE) if ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Validate that ENV is either development or production
    @field_validator("ENV")
    @classmethod
    def validate_env(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"development", "production"}:
            raise ValueError("ENV must be either 'development' or 'production'")
        return cleaned

    # Neon requires sslmode=require for secure database connections
    @field_validator("DATABASE_URL")
    @classmethod
    def validate_sslmode(cls, value: str, info) -> str:
        if "sslmode=require" not in value:
            raise ValueError(f"{info.field_name} must contain 'sslmode=require'")
        return value

    # Validate that SEARCH_PROVIDER is either tavily or exa
    @field_validator("SEARCH_PROVIDER")
    @classmethod
    def validate_search_provider(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"tavily", "exa"}:
            raise ValueError("SEARCH_PROVIDER must be either 'tavily' or 'exa'")
        return cleaned

    # Validate that LINKEDIN_VISIBILITY is either PUBLIC or CONNECTIONS
    @field_validator("LINKEDIN_VISIBILITY")
    @classmethod
    def validate_linkedin_visibility(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned not in {"PUBLIC", "CONNECTIONS"}:
            raise ValueError("LINKEDIN_VISIBILITY must be either 'PUBLIC' or 'CONNECTIONS'")
        return cleaned

    # Validate provider keys when generation is enabled
    @model_validator(mode="after")
    def validate_generation_keys(self):
        if self.GENERATION_ENABLED:
            if self.SEARCH_PROVIDER == "tavily" and not self.TAVILY_API_KEY:
                raise ValueError("TAVILY_API_KEY is required when SEARCH_PROVIDER is 'tavily'")
            if self.SEARCH_PROVIDER == "exa" and not self.EXA_API_KEY:
                raise ValueError("EXA_API_KEY is required when SEARCH_PROVIDER is 'exa'")
            if not self.LLM_API_KEY:
                raise ValueError("LLM_API_KEY is required when GENERATION_ENABLED is true")
        # Align default EMAIL_FROM with authenticated SMTP_USER so SPF/DKIM checks succeed
        if "autopulse.app" in self.EMAIL_FROM and self.SMTP_USER and "@" in self.SMTP_USER:
            self.EMAIL_FROM = f"AutoPulse <{self.SMTP_USER}>"
        return self

    # Direct (unpooled) connection string for Alembic migrations.
    # Automatically derived by removing '-pooler.' from DATABASE_URL.
    @property
    def DATABASE_URL_DIRECT(self) -> str:
        return self.DATABASE_URL.replace("-pooler.", ".")

    # Split CORS_ALLOWED_ORIGINS (and include FRONTEND_URL) into a clean list of origins for CORS
    @property
    def cors_origins(self) -> List[str]:
        raw_sources = self.CORS_ALLOWED_ORIGINS or self.FRONTEND_URL
        origins = [
            origin.strip().rstrip("/")
            for origin in raw_sources.split(",")
            if origin.strip()
        ]
        front = self.FRONTEND_URL.strip().rstrip("/")
        if front and front not in origins:
            origins.append(front)
        # Always allow primary production and preview Vercel domains
        for vercel_domain in ("https://autopulse-three.vercel.app", "https://autopulse.vercel.app"):
            if vercel_domain not in origins:
                origins.append(vercel_domain)
        if self.ENV == "development":
            for local_origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
                if local_origin not in origins:
                    origins.append(local_origin)
        return origins

    def is_origin_allowed(self, origin: Optional[str]) -> bool:
        if not origin:
            return False
        if "*" in self.cors_origins:
            return True
        clean_origin = origin.strip().rstrip("/")
        if clean_origin in self.cors_origins:
            return True
        if self.CORS_ORIGIN_REGEX:
            import re
            if re.fullmatch(self.CORS_ORIGIN_REGEX, origin) or re.fullmatch(self.CORS_ORIGIN_REGEX, clean_origin):
                return True
        return False

    # Neon tokens use the scheme + host of NEON_AUTH_BASE_URL as both issuer and audience
    # Reference: https://neon.com/docs/auth/guides/plugins/jwt
    @property
    def auth_origin(self) -> str:
        parsed = urlparse(self.NEON_AUTH_BASE_URL)
        return f"{parsed.scheme}://{parsed.netloc}"

    # The JWKS endpoint where Neon publishes its EdDSA public keys
    @property
    def jwks_url(self) -> str:
        return f"{self.NEON_AUTH_BASE_URL.rstrip('/')}/.well-known/jwks.json"


# Instantiate settings once. If any required variable is missing, refuse to start and state which one.
try:
    settings = Settings()
except ValidationError as exc:
    missing_vars = [
        str(err["loc"][0])
        for err in exc.errors()
        if err.get("type") == "missing"
    ]
    if missing_vars:
        msg = f"Application configuration error: Missing required environment variable(s): {', '.join(missing_vars)}"
        print(msg, file=sys.stderr)
        raise SystemExit(msg) from exc
    raise exc


# Startup check: Ensure LangSmith and LangChain tracing are disabled to protect customer privacy
def check_tracing_disabled() -> None:
    tracing_env_vars = [
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
    ]
    for var in tracing_env_vars:
        val = os.environ.get(var, "").strip().lower()
        if val in {"true", "1", "yes", "on"}:
            msg = f"Security error: {var} is enabled. LangChain and LangSmith tracing must stay OFF to protect user privacy."
            print(msg, file=sys.stderr)
            raise SystemExit(msg)


check_tracing_disabled()
