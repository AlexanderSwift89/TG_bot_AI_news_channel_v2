from __future__ import annotations

from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    publish_time: str = Field(default="09:00")
    timezone: str = Field(default="Europe/Moscow")
    items_per_post: int = Field(default=10, ge=1, le=30)
    moderation_required: bool = True
    moderation_sla_minutes: int = Field(default=30, ge=1, le=360)
    moderation_reminders_minutes: list[int] = Field(default_factory=lambda: [60, 30])
    on_moderation_timeout: Literal["skip"] = "skip"
    draft_lead_time_hours: int = Field(default=3, ge=1, le=24)
    max_regenerate_attempts: int = Field(default=2, ge=0, le=10)
    ru_ratio: float = Field(default=0.7, gt=0.0, lt=1.0)
    en_ratio: float = Field(default=0.3, gt=0.0, lt=1.0)
    default_style: str = "brief"
    humor_topic_style: str = "light"
    post_without_image_allowed: bool = False
    image_required: bool = True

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
    yandex_art_operations_url: str = "https://operation.api.cloud.yandex.net/operations"
    yandex_art_folder_id: str = ""
    yandex_art_model: str = "yandex-art/latest"
    yandex_art_poll_timeout_seconds: int = Field(default=120, ge=10, le=600)
    yandex_art_poll_interval_seconds: int = Field(default=3, ge=1, le=30)
    yandex_art_style: str = "digital illustration"

    content_provider: Literal["auto", "local", "deepseek", "gigachat"] = "auto"
    image_provider: Literal["auto", "local", "yandexart"] = "auto"
    source_provider: Literal["auto", "local", "real"] = "auto"
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(default=30, ge=5, le=300)
    scheduler_auto_publish_approved: bool = True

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

    @model_validator(mode="after")
    def validate_ratio_sum(self) -> "Settings":
        if round(self.ru_ratio + self.en_ratio, 6) != 1.0:
            raise ValueError("ru_ratio + en_ratio must equal 1.0")
        if self.image_required and self.post_without_image_allowed:
            raise ValueError("post_without_image_allowed cannot be true when image_required is true")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
