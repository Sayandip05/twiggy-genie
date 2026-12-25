"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_env: str = "development"
    app_name: str = "twiggy-genie"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    log_level: str = "INFO"

    # Database (NeonDB PostgreSQL connection string)
    database_url: str = Field(
        default="sqlite:///./twiggy_dev.db",
        description="SQLAlchemy DB URL (PostgreSQL via psycopg3 in prod/NeonDB).",
    )

    # Auth & tokens
    token_ttl_hours: int = 24
    eval_token_ttl_hours: int = 6
    eval_token_rate_limit_per_min: int = 30
    auth_signup_rate_limit_per_min: int = 10
    auth_login_rate_limit_per_min: int = 20
    chat_rate_limit_per_min: int = 30
    voice_rate_limit_per_min: int = 20

    # Order guardrails & confirmation rules
    confirmation_ttl_minutes: int = 10
    extra_confirmation_threshold_inr: int = 2000

    # Order status simulator
    order_simulator_step_seconds: int = 15

    # CORS
    cors_origins: str = "http://localhost:5173"

    # MCP server
    mcp_server_url: str = "http://localhost:8000/mcp"

    # LLM (Groq 120b -> Gemini 3.1 Flash Lite -> Cloudflare -> Groq 20b)
    llm_provider: str = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "openai/gpt-oss-20b"
    groq_api_key: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    cf_model: str = "@cf/zai-org/glm-4.7-flash"

    # Voice (Sarvam AI STT/TTS)
    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_speaker: str = "simran_en_customer"

    # LangSmith tracing (optional)
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "twiggy-genie"

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            cleaned
            for origin in self.cors_origins.split(",")
            if (cleaned := origin.strip().rstrip("/"))
        ]

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.strip() and self.gemini_model.strip())

    @property
    def gemini_base_url(self) -> str:
        return "https://generativelanguage.googleapis.com/v1beta/openai"

    @property
    def cloudflare_configured(self) -> bool:
        return bool(
            self.cloudflare_account_id.strip()
            and self.cloudflare_api_token.strip()
            and self.cf_model.strip()
        )

    @property
    def cloudflare_base_url(self) -> str:
        account = self.cloudflare_account_id.strip()
        return f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1"

    @property
    def normalized_database_url(self) -> str:
        """Ensure postgres:// or postgresql:// URLs use psycopg3 driver."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
