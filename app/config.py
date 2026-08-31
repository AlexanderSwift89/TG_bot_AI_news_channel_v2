from __future__ import annotations

from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    cors_allow_origins: list[str] = Field(default_factory=list)
    public_api_base_url: str = ""
    demo_login_enabled: bool = True
    session_secret: str = "local-development-session-secret-change-me"
    session_cookie_secure: bool = False
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_cookie_domain: str | None = None

    publish_time: str = Field(default="09:00")
    timezone: str = Field(default="Europe/Moscow")
    items_per_post: int = Field(default=10, ge=1, le=30)
    moderation_required: bool = True
    moderation_sla_minutes: int = Field(default=30, ge=1, le=360)
    moderation_reminders_minutes: list[int] = Field(default_factory=lambda: [60, 30])
    on_moderation_timeout: Literal["skip"] = "skip"
    draft_lead_time_hours: int = Field(default=3, ge=1, le=24)
    max_regenerate_attempts: int = Field(
        default=0,
        ge=0,
        le=100,
        description="0 = unlimited moderator regenerations",
    )
    ru_ratio: float = Field(default=0.7, gt=0.0, lt=1.0)
    en_ratio: float = Field(default=0.3, gt=0.0, lt=1.0)
    default_style: str = "brief"
    humor_topic_style: str = "light"
    post_body_min_chars: int = Field(default=900, ge=100, le=5000)
    post_body_max_chars: int = Field(default=1400, ge=100, le=8000)
    post_without_image_allowed: bool = False
    image_required: bool = True
    # Mirror of `image_required` for the English translation: when true, a daily
    # draft or a digest without `body_en` is neither stored nor published.
    translation_required: bool = True
    # Multi-agent editorial review of a generated body. The author model writes,
    # an editor model scores it against `app.editorial_review.QUALITY_CRITERIA`,
    # and the author revises. `0` rounds disables the loop entirely and restores
    # the single-shot behaviour; the ceiling of 3 is the agreed round budget.
    editorial_review_enabled: bool = True
    editorial_review_max_rounds: int = Field(default=2, ge=0, le=3)
    editorial_review_min_score: int = Field(default=4, ge=1, le=5)
    # `same` reviews with the model that wrote the post. Naming a different
    # provider is the stronger setup -- two models miss different defects -- but
    # it needs that provider's credentials, so it stays opt-in.
    editorial_review_provider: Literal["same", "deepseek", "gigachat"] = "same"
    editorial_fact_check_enabled: bool = True
    daily_topics: list[str] = Field(
        default_factory=lambda: [
            "llm_and_agents",
            "ai_in_business",
            "ai_in_development",
            "robotics_and_hardware",
            "ai_regulation_and_security",
        ]
    )
    topic_keywords: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "llm_and_agents": ["llm", "agent", "copilot", "gpt", "claude", "prompt"],
            "ai_in_business": ["startup", "funding", "enterprise", "рынок", "бизнес", "productivity"],
            "ai_in_development": ["open source", "framework", "model release", "api", "benchmark", "sdk"],
            "robotics_and_hardware": ["robot", "drone", "chip", "npu", "gpu", "edge ai"],
            "ai_regulation_and_security": ["safety", "regulation", "compliance", "ethics", "privacy", "risk"],
        }
    )
    topic_selection_min_items: int = Field(default=3, ge=1, le=20)

    rss_urls: list[str] = Field(default_factory=list)
    gnews_api_key: str = ""
    gnews_language: str = "en"
    gnews_query: str = "artificial intelligence"
    gnews_max_items: int = Field(default=20, ge=1, le=100)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1/chat/completions"
    deepseek_model: str = "deepseek-chat"
    gigachat_api_key: str = ""
    gigachat_base_url: str = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
    gigachat_oauth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-2-Max"
    yandex_art_api_key: str = ""
    yandex_art_base_url: str = "https://llm.api.cloud.yandex.net/foundationModels/v1/imageGenerationAsync"
    yandex_art_operations_url: str = "https://llm.api.cloud.yandex.net/operations"
    yandex_art_folder_id: str = ""
    yandex_art_model: str = "yandex-art/latest"
    yandex_art_prompt_max_chars: int = Field(default=500, ge=100, le=500)
    yandex_art_poll_timeout_seconds: int = Field(default=120, ge=10, le=600)
    yandex_art_poll_interval_seconds: int = Field(default=3, ge=1, le=30)
    yandex_art_style: str = "digital illustration"

    content_provider: Literal["auto", "local", "deepseek", "gigachat"] = "auto"
    image_provider: Literal["auto", "local", "yandexart"] = "auto"
    source_provider: Literal["auto", "local", "real"] = "auto"
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(default=30, ge=5, le=300)
    scheduler_auto_publish_approved: bool = True

    moderator_login: str = Field(default="moderator", min_length=3)
    moderator_password: str = Field(default="stage1-demo", min_length=6)
    moderator_password_hash: str = ""
    session_cookie_name: str = Field(default="ai_news_session", min_length=3)
    session_ttl_minutes: int = Field(default=480, ge=30, le=1440)
    moderator_token: str = Field(default="change-me-token", min_length=8)
    sqlite_path: str = "data/service.sqlite3"

    @field_validator("publish_time")
    @classmethod
    def validate_publish_time(cls, value: str) -> str:
        if len(value) != 5 or value[2] != ":":
            raise ValueError("publish_time must be in HH:MM format")
        hours, minutes = value.split(":")
        if not (hours.isdigit() and minutes.isdigit()):
            raise ValueError("publish_time must contain digits")
        if not (0 <= int(hours) <= 23 and 0 <= int(minutes) <= 59):
            raise ValueError("publish_time has invalid range")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:  # pragma: no cover - defensive
            raise ValueError(f"unsupported timezone: {value}") from exc
        return value

    @field_validator("daily_topics")
    @classmethod
    def validate_daily_topics(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        if len(cleaned) < 5:
            raise ValueError("daily_topics must contain at least 5 non-empty topics")
        return cleaned

    @field_validator("topic_keywords")
    @classmethod
    def validate_topic_keywords(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        cleaned: dict[str, list[str]] = {}
        for topic, keywords in value.items():
            topic_key = topic.strip()
            if not topic_key:
                continue
            normalized_keywords = [word.strip() for word in keywords if word and word.strip()]
            cleaned[topic_key] = normalized_keywords
        return cleaned

    @field_validator("moderator_password_hash")
    @classmethod
    def validate_moderator_password_hash(cls, value: str) -> str:
        if not value:
            return value
        try:
            algorithm, iterations_raw, salt, digest = value.split("$", 3)
            iterations = int(iterations_raw)
        except ValueError as exc:
            raise ValueError("moderator_password_hash has an invalid format") from exc
        if algorithm != "pbkdf2_sha256" or iterations < 100_000 or not salt:
            raise ValueError("moderator_password_hash must use PBKDF2-SHA256 with at least 100000 iterations")
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower()):
            raise ValueError("moderator_password_hash digest must be 64 hexadecimal characters")
        return value

    @model_validator(mode="after")
    def validate_ratio_sum(self) -> "Settings":
        if round(self.ru_ratio + self.en_ratio, 6) != 1.0:
            raise ValueError("ru_ratio + en_ratio must equal 1.0")
        if self.post_body_min_chars > self.post_body_max_chars:
            raise ValueError("post_body_min_chars cannot exceed post_body_max_chars")
        if self.image_required and self.post_without_image_allowed:
            raise ValueError("post_without_image_allowed cannot be true when image_required is true")
        for topic in self.daily_topics:
            if topic not in self.topic_keywords:
                raise ValueError(f"topic_keywords must contain config for topic: {topic}")
        if self.session_cookie_samesite == "none" and not self.session_cookie_secure:
            raise ValueError("session_cookie_secure must be true when session_cookie_samesite is 'none'")
        if self.app_env == "production":
            if self.demo_login_enabled:
                raise ValueError("demo_login_enabled must be false in production")
            if not self.moderator_password_hash:
                raise ValueError("moderator_password_hash must be configured in production")
            if self.moderator_token == "change-me-token":
                raise ValueError("moderator_token must be changed in production")
            if self.session_secret == "local-development-session-secret-change-me":
                raise ValueError("session_secret must be changed in production")
            if len(self.session_secret) < 32:
                raise ValueError("session_secret must contain at least 32 characters in production")
            if not self.session_cookie_secure:
                raise ValueError("session_cookie_secure must be true in production")
            if not self.cors_allow_origins:
                raise ValueError("cors_allow_origins must contain the production frontend origin")
            if "*" in self.cors_allow_origins:
                raise ValueError("cors_allow_origins cannot contain '*' in production")
            if any(not origin.startswith("https://") for origin in self.cors_allow_origins):
                raise ValueError("production CORS origins must use HTTPS")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
