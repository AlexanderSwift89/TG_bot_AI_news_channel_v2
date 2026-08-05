from __future__ import annotations

import base64
import json
import time
import uuid
from dataclasses import dataclass
from urllib.request import Request, urlopen

from app.config import Settings
from app.models import NormalizedNewsItem


@dataclass(slots=True)
class DraftContent:
    body_ru: str
    source_links: list[str]
    image_url: str | None


class ContentGenerator:
    """Content/image generator with real-provider and local fallback modes."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._gigachat_token: str | None = None
        self._gigachat_token_exp_ms: int = 0

    def generate_post(self, items: list[NormalizedNewsItem]) -> tuple[str, list[str]]:
        if not items:
            return "Главные новости AI на сегодня: источники не вернули материалов.", []
        provider = self._resolve_content_provider()
        if provider == "deepseek":
            text = self._generate_via_deepseek(items)
            if text:
                return text, [item.canonical_url for item in items]
        if provider == "gigachat":
            text = self._generate_via_gigachat(items)
            if text:
                return text, [item.canonical_url for item in items]
        return self._generate_post_local(items)

    def generate_image(self, prompt: str) -> str | None:
        if not prompt.strip():
            return None
        provider = self._resolve_image_provider()
        if provider == "yandexart":
            generated = self._generate_image_via_yandexart(prompt)
            if generated:
                return generated
        return self._generate_image_local(prompt)

    def _generate_post_local(self, items: list[NormalizedNewsItem]) -> tuple[str, list[str]]:
        lines = ["Главные новости AI на сегодня:"]
        source_links: list[str] = []
        for idx, item in enumerate(items, start=1):
            lines.append(f"{idx}. {item.title}")
            source_links.append(item.canonical_url)
        body = "\n".join(lines)
        return body, source_links

    @staticmethod
    def _generate_image_local(prompt: str) -> str | None:
        if not prompt.strip():
            return None
        return "https://images.local/ai-news-mvp.png"

    def _resolve_content_provider(self) -> str:
        if self.settings.content_provider in {"deepseek", "gigachat", "local"}:
            return self.settings.content_provider
        if self.settings.deepseek_api_key:
            return "deepseek"
        if self.settings.gigachat_api_key:
            return "gigachat"
        return "local"

    def _resolve_image_provider(self) -> str:
        if self.settings.image_provider in {"yandexart", "local"}:
            return self.settings.image_provider
        return "yandexart" if self.settings.yandex_art_api_key else "local"

    def _generate_via_deepseek(self, items: list[NormalizedNewsItem]) -> str | None:
        if not self.settings.deepseek_api_key:
            return None
        prompt = self._build_summary_prompt(items)
        payload = {
            "model": self.settings.deepseek_model,
            "messages": [
                {"role": "system", "content": "Ты редактор AI-новостей. Пиши по-русски кратко, фактологично, без выдумок."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        response = self._post_json(
            self.settings.deepseek_base_url,
            payload,
            headers={"Authorization": f"Bearer {self.settings.deepseek_api_key}"},
            timeout=40,
        )
        if not response:
            return None
        return (
            response.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
            or None
        )

    def _generate_via_gigachat(self, items: list[NormalizedNewsItem]) -> str | None:
        access_token = self._gigachat_access_token()
        if not access_token:
            return None
        prompt = self._build_summary_prompt(items)
        payload = {
            "model": self.settings.gigachat_model,
            "messages": [
                {"role": "system", "content": "Ты редактор AI-новостей. Пиши по-русски кратко, фактологично, без выдумок."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        response = self._post_json(
            self.settings.gigachat_base_url,
            payload,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=40,
        )
        if not response:
            return None
        return (
            response.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
            or None
        )

    def _gigachat_access_token(self) -> str | None:
        if not self.settings.gigachat_api_key:
            return None
        now_ms = int(time.time() * 1000)
        if self._gigachat_token and now_ms < self._gigachat_token_exp_ms - 60_000:
            return self._gigachat_token

        # If key already looks like a bearer token, use it as-is.
        if "." in self.settings.gigachat_api_key and ":" not in self.settings.gigachat_api_key:
            self._gigachat_token = self.settings.gigachat_api_key
            self._gigachat_token_exp_ms = now_ms + 30 * 60 * 1000
            return self._gigachat_token

        payload = f"scope={self.settings.gigachat_scope}".encode("utf-8")
        req = Request(
            self.settings.gigachat_oauth_url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Basic {self.settings.gigachat_api_key}",
                "RqUID": str(uuid.uuid4()),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        token = data.get("access_token")
        if not token:
            return None
        self._gigachat_token = token
        self._gigachat_token_exp_ms = int(data.get("expires_at") or (now_ms + 30 * 60 * 1000))
        return token

    def _generate_image_via_yandexart(self, prompt: str) -> str | None:
        if not self.settings.yandex_art_api_key or not self.settings.yandex_art_folder_id:
            return None
        model_uri = f"art://{self.settings.yandex_art_folder_id}/{self.settings.yandex_art_model}"
        payload = {
            "modelUri": model_uri,
            "generationOptions": {"mimeType": "image/png"},
            "messages": [{"weight": 1, "text": f"{self.settings.yandex_art_style}. {prompt}"}],
        }
        started = self._post_json(
            self.settings.yandex_art_base_url,
            payload,
            headers={
                "Authorization": f"Api-Key {self.settings.yandex_art_api_key}",
                "x-folder-id": self.settings.yandex_art_folder_id,
            },
            timeout=30,
        )
        if not started:
            return None

        operation_id = started.get("id") or started.get("operationId")
        if operation_id:
            return self._poll_yandex_operation(operation_id)
        return self._extract_image_from_payload(started)

    def _poll_yandex_operation(self, operation_id: str) -> str | None:
        operation_url = f"{self.settings.yandex_art_operations_url.rstrip('/')}/{operation_id}"
        deadline = time.time() + self.settings.yandex_art_poll_timeout_seconds
        while time.time() < deadline:
            payload = self._get_json(
                operation_url,
                headers={"Authorization": f"Api-Key {self.settings.yandex_art_api_key}"},
                timeout=20,
            )
            if not payload:
                time.sleep(self.settings.yandex_art_poll_interval_seconds)
                continue
            if payload.get("done"):
                return self._extract_image_from_payload(payload)
            time.sleep(self.settings.yandex_art_poll_interval_seconds)
        return None

    @staticmethod
    def _extract_image_from_payload(payload: dict[str, object]) -> str | None:
        candidates: list[object] = [
            payload.get("image_url"),
            payload.get("url"),
            payload.get("response"),
            payload.get("result"),
        ]
        for item in candidates:
            if isinstance(item, str) and item.startswith(("http://", "https://", "data:image/")):
                return item
            if isinstance(item, dict):
                for key in ("image_url", "url", "imageUrl"):
                    value = item.get(key)
                    if isinstance(value, str) and value.startswith(("http://", "https://", "data:image/")):
                        return value
                for key in ("image", "b64_json", "base64"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        try:
                            base64.b64decode(value, validate=True)
                            return f"data:image/png;base64,{value}"
                        except Exception:
                            continue
        return None

    @staticmethod
    def _build_summary_prompt(items: list[NormalizedNewsItem]) -> str:
        lines = [
            "Сделай одну русскоязычную публикацию-суммаризацию по списку новостей.",
            "Требования: 5-8 пунктов, без выдумок, укажи главную мысль каждого пункта.",
            "",
            "Новости:",
        ]
        for idx, item in enumerate(items, start=1):
            lines.append(f"{idx}. [{item.language}] {item.title} ({item.canonical_url})")
        return "\n".join(lines)

    @staticmethod
    def _post_json(
        url: str,
        payload: dict[str, object],
        headers: dict[str, str] | None = None,
        timeout: int = 30,
    ) -> dict[str, object] | None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        req = Request(url, data=data, method="POST", headers=req_headers)
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    @staticmethod
    def _get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 30) -> dict[str, object] | None:
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        req = Request(url, headers=req_headers)
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
