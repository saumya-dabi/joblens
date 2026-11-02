"""Settings come from the environment (and an optional .env). Never hard-code secrets."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin

from pydantic import AliasChoices, Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIN_SECRET_LEN = 32  # joblens.auth.crypto.MIN_SECRET_LEN: a shorter JOBLENS_SECRET_KEY counts as none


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
    # Restore-on-sign-in kill switch (audit SA-12). The API's env file also carries the worker's SUPABASE_* on EC2, so
    # their presence must not turn the sign-in lookup on: only this flag does. Unset or blank = off.
    supa_restore: bool = Field(default=False, validation_alias="JOBLENS_SUPA_RESTORE")
    # AWS origin lock: CloudFront adds X-JobLens-Origin-Key to every request it forwards. When set, the app refuses
    # requests without it except from loopback (joblens.auth.security). Unset or blank = no lock.
    origin_key: SecretStr | None = Field(default=None, validation_alias="JOBLENS_ORIGIN_KEY")
    # Cutover maintenance mode: writes (POST/PUT/PATCH/DELETE) and sign-in get 503 + Retry-After, browsing works
    # (joblens.auth.security).
    read_only: bool = Field(default=False, validation_alias="JOBLENS_READ_ONLY")
    # EC2 secret guard (set by deploy/aws/systemd units): refuse to start without the existing JOBLENS_SECRET_KEY
    # instead of running keyless (stored Gmail grants would be unreadable). Unset or blank = off (Oracle).
    require_secret: bool = Field(default=False, validation_alias="JOBLENS_REQUIRE_SECRET")
    # Where the live server runs, for the hosting facts on /privacy and /account (ruling W5-R1): 'oracle-india' until
    # the Plan B AWS cutover, then 'aws-mumbai'. The cutover flips this one value; every AWS sentence keys on it.
    hosting_region: Literal["oracle-india", "aws-mumbai"] = Field(
        default="oracle-india", validation_alias="JOBLENS_HOSTING_REGION"
    )

    @field_validator("read_only", "require_secret", "supa_restore", mode="before")
    @classmethod
    def _blank_is_off(cls, v):
        # `JOBLENS_READ_ONLY=` (blank) in an .env means off, like a blank origin key, rather than a startup error.
        return False if isinstance(v, str) and not v.strip() else v

    @field_validator("hosting_region", mode="before")
    @classmethod
    def _blank_is_default_region(cls, v):
        return "oracle-india" if v is None or (isinstance(v, str) and not v.strip()) else v.strip()

    @field_validator("require_secret")
    @classmethod
    def _secret_when_required(cls, v: bool, info: ValidationInfo) -> bool:
        # A field validator (not a model validator): its error shows only this flag's input, never the env values.
        key = info.data.get("secret_key")
        if v and len(key.get_secret_value().strip() if key else "") < MIN_SECRET_LEN:
            raise ValueError(
                f"JOBLENS_SECRET_KEY is missing or shorter than {MIN_SECRET_LEN} characters and "
                "JOBLENS_REQUIRE_SECRET is set: refusing to start without the existing key"
            )
        return v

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
