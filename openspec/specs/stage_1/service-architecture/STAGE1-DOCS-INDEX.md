# Stage 1 Documentation Index

Короткий индекс актуальной документации Stage 1 для быстрого старта разработки без навигационных потерь.

## 1) С чего начинать (рекомендуемый порядок)

1. `openspec/specs/service-spec-v1.md`  
   Базовые требования сервиса v1, scope, ключевые правила и ограничения.

2. `openspec/specs/stage_1/service-architecture/service-architecture-stage1.md`  
   Реализованный Stage 1 MVP и явно отделенная от него целевая архитектура.

3. `openspec/specs/stage_1/service-architecture/web-mockup-stage1/WEB-SITE-DETAILED-DESCRIPTION.md`  
   Согласованный web-UX базис Stage 1: роли, доступы, экраны, поведение.

## 2) Документы по компонентам Stage 1

- `openspec/specs/stage_1/service-architecture/01-app-ai-news-web-service.md`  
  Логика оркестратора APP: pipeline, модерация, публикация, внутренние контракты.

- `openspec/specs/stage_1/service-architecture/02-db-sqlite-local-file.md`  
  Структура SQLite, DDL, ключевые SQL-запросы, транзакционные требования.

- `openspec/specs/stage_1/service-architecture/03-mod-moderator-user.md`  
  Роль модератора: SLA, действия, ограничения, аудит.

- `openspec/specs/stage_1/service-architecture/04-external-scenarios-and-api-contracts.md`  
  Контракты внешних API: RSS/GNews, LLM, IMG, WEB (auth/moderation/publication).

## 3) Документы по веб-макету Stage 1

- `openspec/specs/stage_1/service-architecture/web-mockup-stage1/README.md`  
  Быстрый обзор макета и сценария демонстрации.

- `openspec/specs/stage_1/service-architecture/web-mockup-stage1/WEB-SITE-DETAILED-DESCRIPTION.md`  
  Детальное описание согласованного макета и ориентиры для реализации.

## 4) Термины и идентификаторы

- `openspec/specs/glossary-identifiers-and-keys.md`  
  Единая терминология implemented MVP (`draft_id`, `request_id`, `actor`, `published_posts.id`, логический `public_url`, `week_key`).

## 5) Минимальный стартовый маршрут для команды

1. Прочитать `service-spec-v1.md` (что строим и какие проверки обязательны).  
2. Прочитать `service-architecture-stage1.md` (как система устроена целиком).  
3. Зафиксировать UI/доступы по `WEB-SITE-DETAILED-DESCRIPTION.md`.  
4. Разделить работу по направлениям: APP / DB / MOD / External contracts.  
5. Перед началом реализации сверить термины и ключи с `glossary-identifiers-and-keys.md`.

## 6) Операционные ссылки

- [`README.md`](../../../../README.md) — установка, запуск API/UI и основные команды.
- [`docs/runbook-local.md`](../../../../docs/runbook-local.md) — локальный runbook.
- [`docs/runbook-local.ru.md`](../../../../docs/runbook-local.ru.md) — локальный runbook на русском.
- [`docs/manual-scenarios-checklist.md`](../../../../docs/manual-scenarios-checklist.md) — ручные сценарии проверки.
- [`docs/deployment/README.md`](../../../../docs/deployment/README.md) —
  production deployment на Yandex Cloud VM и REG.RU, CI/CD, SEO-файлы и
  регистрация в Яндекс Вебмастере.
- [`app/config.py`](../../../../app/config.py) — фактические env names, defaults и validation.
- [`app/db.py`](../../../../app/db.py) — implemented SQLite DDL.
- [`app/service.py`](../../../../app/service.py) и [`app/moderation_api.py`](../../../../app/moderation_api.py) — pipeline и канонические HTTP response shapes.
- [`app/runtime_scheduler.py`](../../../../app/runtime_scheduler.py) — runtime loop scheduler.
- [`tests/`](../../../../tests/) — исполняемая фиксация текущего поведения.

## 7) Правило приоритета и legacy-материалы

- При конфликте документации с кодом источником истины implemented MVP являются перечисленные `app/*.py` и тесты. Целевая архитектура должна быть явно помечена.
- Любые документы с legacy-описанием TG-контуров используются только как исторический контекст и не являются нормативными для Stage 1 реализации.
