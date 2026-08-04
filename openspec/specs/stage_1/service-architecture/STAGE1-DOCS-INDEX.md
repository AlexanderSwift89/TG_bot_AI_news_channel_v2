# Stage 1 Documentation Index

Короткий индекс актуальной документации Stage 1 для быстрого старта разработки без навигационных потерь.

## 1) С чего начинать (рекомендуемый порядок)

1. `openspec/specs/service-spec-v1.md`  
   Базовые требования сервиса v1, scope, ключевые правила и ограничения.

2. `openspec/specs/stage_1/service-architecture/service-architecture-stage1.md`  
   Целевая архитектура Stage 1: компоненты, интеграции, deployment/sequence логика.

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
  Единая терминология идентификаторов (`draft_id`, `request_id`, `moderator_user_id`, `public_post_id`, `public_url`, `week_key`).

## 5) Минимальный стартовый маршрут для команды

1. Прочитать `service-spec-v1.md` (что строим и какие проверки обязательны).  
2. Прочитать `service-architecture-stage1.md` (как система устроена целиком).  
3. Зафиксировать UI/доступы по `WEB-SITE-DETAILED-DESCRIPTION.md`.  
4. Разделить работу по направлениям: APP / DB / MOD / External contracts.  
5. Перед началом реализации сверить термины и ключи с `glossary-identifiers-and-keys.md`.

## 6) Правило приоритета и legacy-материалы

- Источником истины для Stage 1 считается текущий web-контур (`APP + WEB + SQLite`) из документов этого индекса.
- Любые документы с legacy-описанием TG-контуров используются только как исторический контекст и не являются нормативными для Stage 1 реализации.
