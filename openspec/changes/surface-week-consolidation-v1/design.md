# Design: surface-week-consolidation-v1

## Окно отзыва — у адаптера, не у сервиса

`ensure_retract_window` уже живёт в `app/surfaces/base.py` и вызывается
из `dzen.py` и `max.py`. Проверять окно в `SurfaceService.retract` было бы
второй точкой истины: `dispatch_one` при переопубликации тоже зовёт
`publisher.retract`, и ему нужен тот же отказ («прежнее сообщение не
удалено (Telegram: срок отзыва истёк …)»). Поэтому проверка добавлена в
`TelegramPublisher.retract`, перед первым `deleteMessage`.

`published_at` в `PublicationReceipt` заполняет сервис: `_record_success`
пишет момент в строку, `_previous_receipt` читает его обратно. Пустой
`published_at` (старые строки, тесты) окно не проверяет — так уже было для
MAX.

## `unschedule` возвращает состояние, которое показывает канал

Строка `surface_publications` хранит `external_id` независимо от `state`.
После `schedule()` на опубликованной строке `state = scheduled`, а
`external_id` остаётся — именно он позволяет `dispatch_one` снять старое
сообщение перед новым. Значит, отмена плана обязана вернуть `published`,
если `external_id` есть: только в этом состоянии таблица `SURFACE_ACTIONS`
предлагает `retract`. Альтернатива — запрещать `schedule` для
`published` — отняла бы у «Запланировать везде» осмысленный сценарий
«заменить утренний пост вечером».

`schedule` добавлен в `SURFACE_ACTIONS[published]`, чтобы таблица говорила
правду о том, что маршрут принимает. Карточка в кабинете от этого не
меняется: у неё нет кнопки «запланировать» на одну поверхность, время
ставится только «везде».

## Общие helper'ы мессенджеров

`messenger.py` уже был местом, где два адаптера сходятся. Туда переехали:

| Было в обоих адаптерах | Стало |
|---|---|
| `_TAG_RE` + `html.unescape(_TAG_RE.sub("", markup))` | `plain_text(markup)` |
| разбор `config["request_timeout"]` с `try/except ValueError` | `request_timeout(config, default)` |
| `_api_error(exc)` через `short_error` + `is_transient_error` | `api_error(exc)` |

`visible_length` остался у каждого адаптера — UTF-16 у Telegram, символы у
MAX — и оба теперь считают поверх `plain_text`. Тесты продолжают патчить
`app.surfaces.telegram.post_json` и `app.surfaces.max.post_json`: seam не
двигался.

## `SurfaceService`

- `retract()`: `receipt = self._previous_receipt(record) or
  PublicationReceipt(external_id="")`. `_previous_receipt` — `@synchronized`,
  а `retract` уже под `db.lock`; `Database.lock` — `RLock`, повторный вход
  разрешён, как и в остальных методах сервиса.
- `_resolve_body`: источник override выбирается один раз (`holder` или
  `row`), чтение — одно.
- `check_account`: `CredentialCheck(ok=False, detail=…)` вместо
  анонимного класса; `CredentialCheck` уже был публичным типом `base.py`.
