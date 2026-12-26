from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+pysqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str
    access_token_expire_minutes: int = 480
    admin_email: str = ""
    admin_password: str = ""
    cors_origins: str = "http://localhost:3000"
    cookie_secure: bool = False
    bcrypt_rounds: int = 10
    # Per API worker process. workers x (pool + overflow) must stay below Postgres max_connections.
    db_pool_size: int = 10
    db_max_overflow: int = 10
    login_max_attempts: int = 5
    login_lock_minutes: int = 15
    max_import_rows: int = 500
    max_import_bytes: int = 1_000_000

    # Storage / uploads
    upload_dir: str = "./uploads"
    max_upload_bytes: int = 20_000_000
    max_pdf_pages: int = 500
    max_extracted_chars: int = 2_000_000
    chunk_size: int = 1500
    chunk_overlap: int = 200

    # Proctoring
    violation_dedupe_seconds: int = 2  # tab hide + window blur fire together; count them once
    max_events_per_attempt: int = 500
    snapshot_interval_seconds: int = 30
    snapshot_min_interval_seconds: int = 10
    max_snapshots_per_attempt: int = 600
    snapshot_max_bytes: int = 300_000
    audio_max_bytes: int = 5_000_000  # one spoken viva answer (about 2 minutes of compressed audio)
    audio_min_interval_seconds: float = 2.0
    snapshot_max_dimension: int = 1920
    snapshot_retention_days: int = 30

    # Background jobs: "celery" (production), "thread" (dev without Redis) or "manual" (tests: queue until drained)
    job_mode: str = "celery"

    # AI
    ai_provider: str = "gemini"  # "gemini", "nvidia", or "fake" (offline demo/testing)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    nvidia_api_key: str = ""
    nvidia_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_embedding_model: str = ""
    embedding_dim: int = 768
    ai_timeout_seconds: int = 120
    ai_max_retries: int = 3
    context_char_budget: int = 200_000
    gen_batch_size: int = 15
    max_questions_per_exam: int = 100

    @field_validator("secret_key")
    @classmethod
    def _secret_long_enough(cls, v: str) -> str:
        if len(v) < 32 or v.startswith("change_me"):
            raise ValueError("SECRET_KEY must be a random string of at least 32 characters")
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
