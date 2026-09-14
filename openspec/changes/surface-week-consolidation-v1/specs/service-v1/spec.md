# service-v1 Specification Delta: surface-week-consolidation-v1

## Статус и границы

Уточняет `publication-surfaces-v1`, `max-surface-v1`,
`messenger-post-format-v1` и `surface-actions-after-publication-v1`; ничего
из них не отменяет. Проверяется `tests/test_telegram_render.py`,
`tests/test_messenger_render.py`, `tests/test_surface_publications.py`.

## ADDED Requirements

### Requirement: Окно отзыва Telegram проверяется до вызова API
`TelegramPublisher.retract` SHALL отказывать с `SurfaceError` «срок отзыва
истёк — снять публикацию можно в течение 48 ч после выхода», если
`receipt.published_at` старше `TELEGRAM_SPEC.retract_window_hours`, и SHALL
не вызывать `deleteMessage` в этом случае.

#### Scenario: Через 49 часов
- **WHEN** `retract` получает `published_at` 49 ч назад
- **THEN** поднимается `SurfaceError` со «срок отзыва истёк» и «48 ч»
- **AND** `post_json` не вызывается

#### Scenario: Через 47 часов
- **WHEN** `retract` получает `published_at` 47 ч назад
- **THEN** `deleteMessage` вызывается для поста

### Requirement: Отмена плана возвращает состояние канала
`unschedule` SHALL перевести строку в `published`, если у неё есть
`external_id`, и в `idle` иначе; `SURFACE_ACTIONS[published]` SHALL
содержать `schedule`.

#### Scenario: План на замену вышедшего поста снят
- **WHEN** опубликованная строка была запланирована и план снят
- **THEN** `state = published`, `external_id` прежний, `actions` содержит `retract`, `scheduled_at` пуст

#### Scenario: План на ещё не вышедший пост снят
- **WHEN** строка без `external_id` была запланирована и план снят
- **THEN** `state = idle`, `actions` не содержит `retract`

### Requirement: Общие helper'ы мессенджеров
`app/surfaces/messenger.py` SHALL предоставлять `plain_text`,
`request_timeout` и `api_error`; `telegram.py` и `max.py` SHALL использовать
их вместо собственных копий, а `visible_length` каждого адаптера SHALL
считать поверх `plain_text`.

#### Scenario: Одна разметка, две меры
- **WHEN** `"<b>🚀</b> &amp; x"` измеряется обоими адаптерами
- **THEN** Telegram даёт 6 (UTF-16), MAX — 5 (символы)
