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
        default="https://joblens.club",
        validation_alias=AliasChoices("PUBLIC_BASE_URL", "JOBLENS_PUBLIC_BASE_URL"),
    )
    db_path: Path = Field(default=PROJECT_ROOT / "data" / "joblens.db", validation_alias="JOBLENS_DB_PATH")
    host: str = Field(default="127.0.0.1", validation_alias="JOBLENS_HOST")
    port: int = Field(default=8710, validation_alias="JOBLENS_PORT")
    log_level: str = Field(default="INFO", validation_alias="JOBLENS_LOG_LEVEL")
    log_json: bool = Field(default=True, validation_alias="JOBLENS_LOG_JSON")
    llm_enabled: bool = Field(default=True, validation_alias="JOBLENS_LLM_ENABLED")
    llm_daily_calls: int = Field(default=600, validation_alias="JOBLENS_LLM_DAILY_CALLS")
    # Interview prep (DR-035): the one paid AI feature. Off without ANTHROPIC_API_KEY (the rules pack is served).
    prep_enabled: bool = Field(default=True, validation_alias="JOBLENS_PREP_ENABLED")
    prep_model: str = Field(default="claude-haiku-5-5", validation_alias="JOBLENS_PREP_MODEL")
    # Only for an organisation-level API key (one that belongs to no workspace): the workspace its calls run in.
    prep_workspace_id: str | None = Field(default=None, validation_alias="JOBLENS_PREP_WORKSPACE_ID")
    prep_user_packs: int = Field(default=10, validation_alias="JOBLENS_PREP_USER_PACKS")
    prep_monthly_packs: int = Field(default=300, validation_alias="JOBLENS_PREP_MONTHLY_PACKS")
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
    # Gmail connect asks Google for gmail.readonly, a RESTRICTED scope: until Google verifies JobLens (paid CASA
    # assessment) every visitor sees the "unverified app" screen and the project is capped at 100 users for life.
    # Off unless set (DR-029); a grant stored before the switch keeps syncing. Unset or blank = off.
    gmail_connect: bool = Field(default=False, validation_alias="JOBLENS_GMAIL_CONNECT")
    # Alerts inbox (spec 2026-11-06-alert-forwarding-inbox-design): a per-user forwarding address
    # <local_part>@alerts_domain; SES stores the mail under s3://inbound_bucket/incoming/ and the poller files the jobs.
    # Off unless set (the infrastructure must exist first): the /connect card and routes stay hidden. Blank = off.
    alerts_inbox: bool = Field(default=False, validation_alias="JOBLENS_ALERTS_INBOX")
    alerts_domain: str = Field(default="alerts.joblens.club", validation_alias="JOBLENS_ALERTS_DOMAIN")
    inbound_bucket: str = Field(
        default="joblens-inbound-788575282739", validation_alias="JOBLENS_INBOUND_BUCKET"
    )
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
    # Product analytics (joblens/analytics, DR-027). The project token is public by design (it can only send events).
    # No token, or JOBLENS_ANALYTICS=0, = nothing is ever sent. Only the web app's lifespan creates the client.
    posthog_token: str | None = Field(default=None, validation_alias="JOBLENS_POSTHOG_TOKEN")
    posthog_host: str = Field(default="https://us.i.posthog.com", validation_alias="JOBLENS_POSTHOG_HOST")
    analytics_enabled: bool = Field(default=True, validation_alias="JOBLENS_ANALYTICS")
    # Serverless (Vercel): send queued events after each response, before the function freezes (DR-049)
    analytics_flush: bool = Field(default=False, validation_alias="JOBLENS_ANALYTICS_FLUSH")
    # Serverless (Vercel): keep the public sample ranking in page_cache for every instance (DR-050)
    sample_cache_db: bool = Field(default=False, validation_alias="JOBLENS_SAMPLE_CACHE_DB")
    # person:write only: "Delete my data" queues a PostHog bulk_delete of the account's events (spec 5.1).
    posthog_delete_key: SecretStr | None = Field(default=None, validation_alias="JOBLENS_POSTHOG_DELETE_KEY")
    posthog_project_id: int = Field(default=712125, validation_alias="JOBLENS_POSTHOG_PROJECT_ID")
    # Requests from these IPs (the VM, local QA) carry internal: true, which the dashboards' test filter hides.
    internal_ips: str = Field(default="80.225.247.159,127.0.0.1,::1", validation_alias="JOBLENS_INTERNAL_IPS")
    # Accounts with these emails get the person property $internal_or_test_user (the email itself is never sent).
    internal_emails: str = Field(default="", validation_alias="JOBLENS_INTERNAL_EMAILS")
    # EC2 secret guard (set by deploy/aws/systemd units): refuse to start without the existing JOBLENS_SECRET_KEY
    # instead of running keyless (stored Gmail grants would be unreadable). Unset or blank = off (Oracle).
    require_secret: bool = Field(default=False, validation_alias="JOBLENS_REQUIRE_SECRET")
    # Where the app and its data run, for the privacy/account copy (templates: `hosting_region`). Oracle until the B11
    # cutover; EC2 gets `aws-mumbai` through joblens.ops.envpush. Unset or blank = oracle-india.
    # `vercel-turso` (DR-033, set in deploy/vercel/app/api/index.py): the app on Vercel in Mumbai, user data in Turso.
    hosting_region: Literal["oracle-india", "aws-mumbai", "vercel-turso"] = Field(
        default="oracle-india", validation_alias="JOBLENS_HOSTING_REGION"
    )

    @field_validator("posthog_token", "posthog_delete_key", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("analytics_enabled", mode="before")
    @classmethod
    def _blank_is_on(cls, v):
        return True if v is None or (isinstance(v, str) and not v.strip()) else v

    @field_validator(
        "read_only", "require_secret", "supa_restore", "gmail_connect", "alerts_inbox", mode="before"
    )
    @classmethod
    def _blank_is_off(cls, v):
        # `JOBLENS_READ_ONLY=` (blank) in an .env means off, like a blank origin key, rather than a startup error.
        return False if isinstance(v, str) and not v.strip() else v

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

    @field_validator("alerts_domain", "inbound_bucket", mode="before")
    @classmethod
    def _blank_is_default(cls, v, info: ValidationInfo):
        if v is None or (isinstance(v, str) and not v.strip()):
            return cls.model_fields[info.field_name].default
        return v.strip() if isinstance(v, str) else v

    @field_validator("hosting_region", mode="before")
    @classmethod
    def _blank_region_is_default(cls, v):
        return "oracle-india" if v is None or (isinstance(v, str) and not v.strip()) else v.strip()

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
