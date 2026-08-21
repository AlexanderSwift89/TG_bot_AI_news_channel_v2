from __future__ import annotations

import base64
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime


from app.config import Settings
from app.http_client import get_json, post_bytes, post_json
from app.models import NormalizedNewsItem, SourceLink


TOPIC_LABELS_RU = {
    "llm_and_agents": "LLM и агенты",
    "ai_in_business": "ИИ в бизнесе",
    "ai_in_development": "ИИ в разработке",
    "robotics_and_hardware": "робототехника и железо",
    "ai_regulation_and_security": "регулирование и безопасность ИИ",
}


def topic_label(topic: str) -> str:
    return TOPIC_LABELS_RU.get(topic, topic)


@dataclass(slots=True)
class DraftContent:
    body_ru: str
    source_links: list[SourceLink]
    image_url: str | None


@dataclass(slots=True)
class PromptLogEntry:
    kind: str
    provider: str
    system_prompt: str
    user_prompt: str
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "provider": self.provider,
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
            "created_at": self.created_at,
        }


class ContentGenerator:
    """Content/image generator with real-provider and local fallback modes."""

    POST_SYSTEM_PROMPT = (
        "Ты аналитический редактор AI-издания. Пиши самостоятельный аналитический материал "
        "на русском языке. Без мета-описаний процесса («тема дня», «ниже обзор», "
        "«собрано из источников»). Начинай с факта или вопроса. Пиши конкретно и структурированно: "
        "короткий заголовок, вводный абзац, 2–4 смысловых блока с конкретными практиками или "
        "событиями, затем вывод «что это значит». Не перечисляй URL. "
        "Объём текста: строго от 900 до 1400 символов включая пробелы и знаки препинания."
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._gigachat_token: str | None = None
        self._gigachat_token_exp_ms: int = 0
        self._prompt_logs: list[PromptLogEntry] = []

    def drain_prompt_logs(self) -> list[dict[str, str]]:
        logs = [entry.as_dict() for entry in self._prompt_logs]
        self._prompt_logs.clear()
        return logs

    def _log_prompt(
        self,
        *,
        kind: str,
        provider: str,
        system_prompt: str,
        user_prompt: str,
    ) -> None:
        self._prompt_logs.append(
            PromptLogEntry(
                kind=kind,
                provider=provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
        )

    def select_items_for_topic(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        limit: int,
    ) -> tuple[list[NormalizedNewsItem], str | None]:
        if not items:
            return [], "no source items for thematic selection"
        provider = self._resolve_content_provider()
        if provider in {"deepseek", "gigachat"}:
            indices = self._select_indices_via_llm(
                items=items,
                topic=topic,
                provider=provider,
                limit=limit,
            )
            if indices:
                selected = [items[idx] for idx in indices if 0 <= idx < len(items)]
                if selected:
                    return selected[:limit], None
        selected_local = self._select_items_for_topic_local(items=items, topic=topic, limit=limit)
        self._log_prompt(
            kind="topic_selection",
            provider="local_keywords",
            system_prompt="Локальный отбор по ключевым словам темы.",
            user_prompt=(
                f"topic={topic}; limit={limit}; keywords="
                f"{', '.join(self.settings.topic_keywords.get(topic, []))}"
            ),
        )
        return (
            selected_local,
            "llm topic selection unavailable; used keyword fallback",
        )

    def generate_post(self, items: list[NormalizedNewsItem], topic: str) -> tuple[str, list[SourceLink]]:
        if not items:
            body = (
                f"Что происходит в теме «{topic_label(topic)}»?\n\n"
                "Свежих материалов для разбора сейчас недостаточно. "
                "Как только источники вернут релевантные публикации, "
                "здесь появится конкретный анализ тренда."
            )
            self._log_prompt(
                kind="post_summary",
                provider="local_empty",
                system_prompt=self.POST_SYSTEM_PROMPT,
                user_prompt=f"Нет источников для темы: {topic_label(topic)}",
            )
            return self._enforce_body_length(body), []
        provider = self._resolve_content_provider()
        if provider == "deepseek":
            text = self._generate_via_deepseek(items=items, topic=topic)
            if text:
                return self._enforce_body_length(text), self._source_links_from_items(items)
        if provider == "gigachat":
            text = self._generate_via_gigachat(items=items, topic=topic)
            if text:
                return self._enforce_body_length(text), self._source_links_from_items(items)
        body, links = self._generate_post_local(items=items, topic=topic)
        return self._enforce_body_length(body), links

    def generate_image(self, post_text: str, topic: str) -> str | None:
        provider = self._resolve_image_provider()
        if provider == "yandexart":
            image_prompt = self._generate_image_prompt_via_llm(post_text=post_text, topic=topic)
            if not image_prompt:
                return None
            self._log_prompt(
                kind="image_generation",
                provider="yandexart",
                system_prompt=self.settings.yandex_art_style,
                user_prompt=image_prompt,
            )
            return self._generate_image_via_yandexart(image_prompt)
        image_prompt = self._build_image_prompt(post_text=post_text, topic=topic)
        if not image_prompt.strip():
            return None
        self._log_prompt(
            kind="image_generation",
            provider="local",
            system_prompt="Локальная SVG-обложка без внешнего генератора.",
            user_prompt=image_prompt,
        )
        return self._generate_image_local(image_prompt)

    def _generate_post_local(self, items: list[NormalizedNewsItem], topic: str) -> tuple[str, list[SourceLink]]:
        facts = [self._as_sentence(self._article_fact(item)) for item in items]
        source_links = self._source_links_from_items(items)
        label = topic_label(topic)
        headline = self._local_headline(facts[0], label)
        opening = (
            f"{facts[0]} Это один из сигналов, которые сейчас задают повестку в теме «{label}»."
        )
        blocks: list[str] = []
        for fact in facts[1:4]:
            blocks.append(self._as_sentence(fact))
        middle = ""
        if blocks:
            middle = (
                "Что уже видно на практике:\n\n"
                + "\n\n".join(blocks)
            )
        extra_facts = facts[4:7]
        extra = ""
        if extra_facts:
            extra = "Дополнительный контекст:\n\n" + "\n\n".join(
                self._as_sentence(fact) for fact in extra_facts
            )
        more_facts = facts[7:]
        more = ""
        if more_facts:
            more = "Ещё сигналы из источников:\n\n" + "\n\n".join(
                self._as_sentence(fact) for fact in more_facts
            )
        conclusion = (
            "Что это значит для индустрии:\n"
            f"Тема «{label}» перестаёт быть набором разрозненных новостей и складывается "
            "в набор рабочих практик. Команды, которые раньше других собирают такие сигналы "
            "в систему решений, получают преимущество в скорости и доверии пользователей. "
            "Важно не ограничиваться отдельными анонсами: сопоставлять продукты, ограничения "
            "и сценарии внедрения, чтобы отделить маркетинг от реальной пользы на горизонте "
            "ближайших недель."
        )
        body = "\n\n".join(
            part for part in [headline, opening, middle, extra, more, conclusion] if part
        )
        prompt = self._build_summary_prompt(items=items, topic=topic)
        self._log_prompt(
            kind="post_summary",
            provider="local",
            system_prompt=self.POST_SYSTEM_PROMPT,
            user_prompt=prompt,
        )
        return body, source_links

    @staticmethod
    def _source_links_from_items(items: list[NormalizedNewsItem]) -> list[SourceLink]:
        links: list[SourceLink] = []
        for item in items:
            title = " ".join((item.title or "").split()) or item.canonical_url
            links.append({"title": title, "url": item.canonical_url})
        return links

    def _enforce_body_length(self, body: str) -> str:
        text = body.strip()
        min_chars = self.settings.post_body_min_chars
        max_chars = self.settings.post_body_max_chars
        if len(text) < min_chars:
            filler = (
                "\n\nДополнительный акцент редакции: важно сопоставлять заявления вендоров "
                "с проверяемыми кейсами внедрения, стоимостью сопровождения и рисками "
                "для данных. Практический вывод — строить пилоты с измеримыми критериями "
                "успеха и коротким циклом обратной связи, а не масштабировать обещания "
                "без операционной проверки."
            )
            while len(text) < min_chars:
                text = f"{text}{filler}"
                if len(text) >= min_chars:
                    break
            text = text[:min_chars].rstrip()
            if not text.endswith((".", "!", "?")):
                text = f"{text}."
        if len(text) > max_chars:
            trimmed = text[:max_chars].rstrip()
            cut = max(trimmed.rfind("."), trimmed.rfind("!"), trimmed.rfind("?"))
            if cut >= min_chars // 2:
                text = trimmed[: cut + 1]
            else:
                text = trimmed.rstrip(",:; ") + "…"
        return text

    @staticmethod
    def _local_headline(lead_fact: str, label: str) -> str:
        cleaned = lead_fact.strip().rstrip(".")
        if cleaned.endswith("?"):
            return cleaned
        words = cleaned.split()
        if len(words) >= 6:
            short = " ".join(words[:10]).rstrip(",:;.")
            return short
        return f"Что меняется в теме «{label}»"

    @staticmethod
    def _generate_image_local(prompt: str) -> str | None:
        if not prompt.strip():
            return None
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">'
            '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0%" stop-color="#12203d"/>'
            '<stop offset="100%" stop-color="#0b1220"/>'
            "</linearGradient></defs>"
            '<rect width="1200" height="630" fill="url(#g)"/>'
            '<circle cx="940" cy="170" r="110" fill="#4da3ff" fill-opacity="0.28"/>'
            '<circle cx="1040" cy="260" r="60" fill="#3ecf8e" fill-opacity="0.28"/>'
            '<text x="72" y="330" fill="#e9edf5" font-size="48" font-family="Segoe UI, Arial, sans-serif">'
            "AI News</text>"
            '<text x="72" y="390" fill="#9fb0cf" font-size="24" font-family="Segoe UI, Arial, sans-serif">'
            "Stage 1 local cover</text>"
            "</svg>"
        )
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"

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

    def _generate_via_deepseek(self, items: list[NormalizedNewsItem], topic: str) -> str | None:
        prompt = self._build_summary_prompt(items=items, topic=topic)
        return self._complete_text(
            provider="deepseek",
            kind="post_summary",
            system_prompt=self.POST_SYSTEM_PROMPT,
            user_prompt=prompt,
        )

    def _generate_via_gigachat(self, items: list[NormalizedNewsItem], topic: str) -> str | None:
        prompt = self._build_summary_prompt(items=items, topic=topic)
        return self._complete_text(
            provider="gigachat",
            kind="post_summary",
            system_prompt=self.POST_SYSTEM_PROMPT,
            user_prompt=prompt,
        )

    def _generate_image_prompt_via_llm(self, post_text: str, topic: str) -> str | None:
        provider = self._resolve_content_provider()
        if provider not in {"deepseek", "gigachat"}:
            return None
        return self._complete_text(
            provider=provider,
            kind="image_prompt",
            system_prompt=(
                "Ты арт-директор AI-издания. По готовому тексту статьи создай один "
                "самодостаточный промпт для генератора изображения. Опиши сюжет, "
                "композицию, настроение и визуальный стиль. Не добавляй текст, "
                "буквы, логотипы или пояснения вне промпта."
            ),
            user_prompt=(
                f"Тема статьи: {topic}\n\n"
                "Полный текст статьи:\n"
                f"{post_text}"
            ),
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
        try:
            raw = post_bytes(
                self.settings.gigachat_oauth_url,
                payload,
                headers={
                    "Authorization": f"Basic {self.settings.gigachat_api_key}",
                    "RqUID": str(uuid.uuid4()),
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=20,
            )
            data = json.loads(raw.decode("utf-8"))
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

    def _select_indices_via_llm(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        provider: str,
        limit: int,
    ) -> list[int]:
        prompt_lines = [
            f"Тема: {topic}",
            f"Выбери до {limit} самых релевантных новостей только по теме.",
            "Верни строго JSON: {\"selected_indices\":[...]}",
            "Используй индексы в диапазоне 1..N.",
            "",
            "Кандидаты:",
        ]
        for idx, item in enumerate(items, start=1):
            prompt_lines.append(f"{idx}. {item.title}")
        answer = self._complete_text(
            provider=provider,
            kind="topic_selection",
            system_prompt=(
                "Ты отбираешь релевантные новости по теме. "
                "Ответ только JSON без пояснений."
            ),
            user_prompt="\n".join(prompt_lines),
        )
        if not answer:
            return []
        try:
            payload = json.loads(answer)
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", answer)
            if not match:
                return []
            try:
                payload = json.loads(match.group(0))
            except json.JSONDecodeError:
                return []
        selected_indices = payload.get("selected_indices", [])
        if not isinstance(selected_indices, list):
            return []
        unique_zero_based: list[int] = []
        seen: set[int] = set()
        for value in selected_indices:
            if not isinstance(value, int):
                continue
            idx = value - 1
            if 0 <= idx < len(items) and idx not in seen:
                unique_zero_based.append(idx)
                seen.add(idx)
        return unique_zero_based[:limit]

    def _select_items_for_topic_local(
        self,
        items: list[NormalizedNewsItem],
        topic: str,
        limit: int,
    ) -> list[NormalizedNewsItem]:
        keywords = [word.lower() for word in self.settings.topic_keywords.get(topic, [])]
        if not keywords:
            return items[:limit]
        ranked = sorted(
            items,
            key=lambda item: (
                sum(1 for word in keywords if word in f"{item.title} {item.summary}".lower()),
                item.quality_score,
            ),
            reverse=True,
        )
        return ranked[:limit]

    def _build_summary_prompt(self, items: list[NormalizedNewsItem], topic: str) -> str:
        min_chars = self.settings.post_body_min_chars
        max_chars = self.settings.post_body_max_chars
        lines = [
            f"Подготовь русскоязычный аналитический пост по теме: {topic_label(topic)}.",
            "Формат ответа:",
            "1) Заголовок: факт или вопрос, без мета-фраз вроде «тема дня» / «обзор источников».",
            "2) Вводный абзац: сразу с факта или тезиса, без описания процесса сборки.",
            "3) 2–4 структурированных блока: конкретные практики, решения или события.",
            "4) Финальный блок «Что это значит для индустрии:» с выводом.",
            "Требования:",
            "- пиши как самостоятельный аналитический материал, а не техническую сводку;",
            "- конкретно и по делу, без воды и без URL;",
            f"- длина готового текста: от {min_chars} до {max_chars} символов (включая пробелы);",
            "- опирайся только на заголовки и краткие описания источников, не выдумывай факты;",
            "- можно использовать короткие подзаголовки и абзацы, но не маркированный список ссылок.",
            "",
            "Новости:",
        ]
        for idx, item in enumerate(items, start=1):
            snippet = " ".join((item.summary or "").split())
            if len(snippet) > 400:
                snippet = f"{snippet[:397]}..."
            extra = f" Кратко: {snippet}" if snippet else ""
            lines.append(f"{idx}. [{item.language}] {item.title}.{extra}")
        return "\n".join(lines)

    def _complete_text(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        kind: str = "llm_completion",
    ) -> str | None:
        self._log_prompt(
            kind=kind,
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        if provider == "deepseek":
            if not self.settings.deepseek_api_key:
                return None
            payload["model"] = self.settings.deepseek_model
            response = self._post_json(
                self.settings.deepseek_base_url,
                payload,
                headers={"Authorization": f"Bearer {self.settings.deepseek_api_key}"},
                timeout=40,
            )
        elif provider == "gigachat":
            access_token = self._gigachat_access_token()
            if not access_token:
                return None
            payload["model"] = self.settings.gigachat_model
            response = self._post_json(
                self.settings.gigachat_base_url,
                payload,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=40,
            )
        else:
            return None
        if not response:
            return None
        return (
            response.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
            or None
        )

    def _build_image_prompt(self, post_text: str, topic: str) -> str:
        trimmed = post_text.strip()
        if len(trimmed) > 900:
            trimmed = f"{trimmed[:900]}..."
        return (
            f"Обложка для AI-новостей. Тема: {topic}. "
            "Стиль: современная editorial-иллюстрация, "
            "без текста и логотипов. "
            f"Сюжет по сводке: {trimmed}"
        )

    @staticmethod
    def _summarize_title_locally(title: str) -> str:
        cleaned = " ".join(title.split())
        if len(cleaned) > 150:
            cleaned = f"{cleaned[:147]}..."
        return cleaned.rstrip(".")

    @staticmethod
    def _as_sentence(text: str) -> str:
        cleaned = text.strip()
        if cleaned.endswith((".", "!", "?")):
            return cleaned
        return f"{cleaned}."

    @classmethod
    def _article_fact(cls, item: NormalizedNewsItem) -> str:
        title = cls._summarize_title_locally(item.title)
        snippet = " ".join((item.summary or "").split())
        if len(snippet) > 220:
            snippet = f"{snippet[:217].rsplit(' ', 1)[0]}..."
        if snippet and snippet.lower() not in title.lower():
            return f"{title}: {snippet}"
        return f"{title}."

    @staticmethod
    def _post_json(
        url: str,
        payload: dict[str, object],
        headers: dict[str, str] | None = None,
        timeout: int = 30,
    ) -> dict[str, object] | None:
        try:
            return post_json(url, payload, headers=headers, timeout=timeout)
        except Exception:
            return None

    @staticmethod
    def _get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 30) -> dict[str, object] | None:
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        try:
            return get_json(url, headers=req_headers, timeout=timeout)
        except Exception:
            return None
