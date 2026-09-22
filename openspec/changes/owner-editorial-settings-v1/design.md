# Design: owner-editorial-settings-v1

Решения — `docs/platform/adr/ADR-002-single-generator-owner-settings.md`.

## Хранилище и состояние

`app/owner_settings.py`: протокол `SettingsStore` (`read`, `write`, `delete`, `row`) с двумя
реализациями — над `runtime_settings` (волна 1, единственный владелец) и над `account_settings`
(после `owner-schema-v3`). `EditorialSettings(settings, store, owner_account_id)`: `load()` читает
шесть ключей в поля; `apply_to(generator)` — `set_provider_overrides`, `set_generation_profile`,
`set_topic_catalogue`. Карточки: `provider_settings()` строится из полей через чистую
`resolve_provider(selection, settings)` (вынесена из `ContentGenerator.resolve_content_provider`),
`generation_profile()` — через `effective_text_preset(profile, settings)`.

## Реестр владельцев

`OwnerEditorialSettings.for_owner(account_id)` — ленивое создание, кэш в словаре, `invalidate(id)`
после записи из другого потока не требуется: запись идёт через тот же объект. Фасад
`AINewsService.editorial_for(owner_id)`; прежние делегаты фасада (`publish_time`, `ru_ratio`, …)
остаются для администратора и тика.

## `owner_generation` и `generating_for`

Контекст-менеджер в `app/service.py`: (1) `editorial_for(owner).apply_to(self.generator)`;
(2) `ensure_budget(owner)` (`owner-budget-v1`; для администратора — пропуск); (3) `usage_account(owner)`.
Декоратор `generating_for(owner_from=<имя аргумента | callable по строке материала>)` берёт
`generation_lock` и входит в контекст. Порядок замков прежний: генератор → база. Инвентарный тест
проходит `app/` и падает на `@generating` вне allow-list (`run_scheduler_tick` ставит контекст сам,
по владельцам в цикле — `owner-scheduler-v1`).

## Владелец по строке материала

Для перегенераций и правок владелец известен из строки черновика или дайджеста
(`owner_account_id`), не из запроса — так администратор, работающий над материалом модератора,
генерирует под настройками и бюджетом модератора, и расход ложится на модератора.
