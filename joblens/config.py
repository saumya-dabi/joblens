"""Settings come from the environment (and an optional .env). Never hard-code secrets."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    public_base_url: str = Field(
        default="https://getjoblens.vercel.app",
        validation_alias=AliasChoices("PUBLIC_BASE_URL", "JOBLENS_PUBLIC_BASE_URL"),
    )
    db_path: Path = Field(default=PROJECT_ROOT / "data" / "joblens.db", validation_alias="JOBLENS_DB_PATH")
    host: str = Field(default="127.0.0.1", validation_alias="JOBLENS_HOST")
    port: int = Field(default=8710, validation_alias="JOBLENS_PORT")
    log_level: str = Field(default="INFO", validation_alias="JOBLENS_LOG_LEVEL")
    log_json: bool = Field(default=True, validation_alias="JOBLENS_LOG_JSON")
    llm_enabled: bool = Field(default=True, validation_alias="JOBLENS_LLM_ENABLED")
    llm_daily_calls: int = Field(default=600, validation_alias="JOBLENS_LLM_DAILY_CALLS")
    source_linkedin_guest: bool = Field(default=True, validation_alias="SOURCE_LINKEDIN_GUEST")
    max_upload_mb: int = Field(default=5, validation_alias="JOBLENS_MAX_UPLOAD_MB")
    # P6 sign-in (joblens/auth, docs/accounts.md). A provider is enabled once both its id and secret are set.
    google_client_id: str | None = Field(default=None, validation_alias="JOBLENS_GOOGLE_CLIENT_ID")
    google_client_secret: SecretStr | None = Field(
        default=None, validation_alias="JOBLENS_GOOGLE_CLIENT_SECRET"
    )
    github_client_id: str | None = Field(default=None, validation_alias="JOBLENS_GITHUB_CLIENT_ID")
    github_client_secret: SecretStr | None = Field(
        default=None, validation_alias="JOBLENS_GITHUB_CLIENT_SECRET"
    )
    linkedin_client_id: str | None = Field(default=None, validation_alias="JOBLENS_LINKEDIN_CLIENT_ID")
    linkedin_client_secret: SecretStr | None = Field(
        default=None, validation_alias="JOBLENS_LINKEDIN_CLIENT_SECRET"
    )
    secret_key: SecretStr | None = Field(default=None, validation_alias="JOBLENS_SECRET_KEY")
    # Plan A durable copy in Supabase (joblens/supa). All optional: without them sync stays off and nothing else
    # changes. SUPABASE_DB_URL keeps the dashboard's literal [YOUR-PASSWORD]; see joblens.supa.config.
    supabase_db_url: SecretStr | None = Field(default=None, validation_alias="SUPABASE_DB_URL")
    supabase_db_password: SecretStr | None = Field(default=None, validation_alias="SUPABASE_DB_PASSWORD")
    supabase_sync_password: SecretStr | None = Field(default=None, validation_alias="SUPABASE_SYNC_PASSWORD")

    @field_validator("public_base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not v.startswith(("http://", "https://")):
            raise ValueError("PUBLIC_BASE_URL must be an absolute http(s) URL")
        return v

    def absolute_url(self, path: str) -> str:
        """Build an absolute URL from PUBLIC_BASE_URL only (DR-003): never from the Host header."""
        return urljoin(self.public_base_url + "/", path.lstrip("/"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
