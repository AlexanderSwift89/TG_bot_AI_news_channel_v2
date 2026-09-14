# Change Proposal: surface-week-consolidation-v1

## Почему

За 09–14.09 в проект вошли пять change'ей подряд: MAX как поверхность
(`max-surface-v1`), единый формат поста мессенджеров
(`messenger-post-format-v1`), действия после публикации
(`surface-actions-after-publication-v1`), редакционные правки дайджеста
(`digest-editorial-corrections-v1`) и три исправления DeepSeek V4 /
пресетов генерации. Командный разбор кода этого периода нашёл расхождения,
которые ни один из change'ей сам по себе не закрыл:

- **Окно отзыва Telegram обещано, но не проверяется.** Документация
  (`07-surfaces.ru.md` §7, §8) говорит «срок отзыва истёк» для Telegram
  через 48 ч; `TELEGRAM_SPEC.retract_window_hours = 48`; MAX и Дзен зовут
  `ensure_retract_window`, Telegram — нет, и модератор получал английский
  `MESSAGE_DELETE_FORBIDDEN` от Bot API.
- **«Снять план» прятал живое сообщение.** «Запланировать везде» на уже
  опубликованной карточке (переопубликация позже) переводит строку в
  `scheduled`; `unschedule` возвращал её в `idle` — без `retract`, при том
  что сообщение по-прежнему в канале. `SURFACE_ACTIONS[published]` при этом
  не содержал `schedule`, хотя маршрут его принимал.
- **Дубли между адаптерами мессенджеров.** `_TAG_RE` + `html.unescape`,
  `_api_error`, разбор `request_timeout` были скопированы в `telegram.py` и
  `max.py`; `messenger-post-format-v1` объединил форму поста, но не эти
  мелочи.
- **Дубли в `SurfaceService`.** `retract()` собирал `PublicationReceipt` из
  строки заново, хотя `_previous_receipt` делает ровно это; `_resolve_body`
  дважды повторял чтение override; `check_account` подменял `CredentialCheck`
  анонимным `type("V", …)`.
- **`edit_weekly_digest` был обёрнут `@synchronized` дважды.** Безвредно
  (RLock), но это след спешки, который однажды перестанет быть безвредным.

## Что меняется

- `TelegramPublisher.retract` проверяет `ensure_retract_window(…, hours=48)`
  до вызова `deleteMessage` — как MAX и Дзен.
- `SURFACE_ACTIONS[published]` получает `schedule`; `unschedule` возвращает
  строку в `published`, когда у неё есть `external_id`, иначе в `idle`.
- `app/surfaces/messenger.py` получает `plain_text`, `request_timeout`,
  `api_error`; `telegram.py` и `max.py` используют их. `visible_length`
  остаётся у каждого адаптера — единица измерения разная.
- `SurfaceService.retract` использует `_previous_receipt`; `_resolve_body`
  читает override один раз; `check_account` строит `CredentialCheck`.
- `edit_weekly_digest` — один `@synchronized`.

## Что не меняется

Формат поста, лимит 700, общая версия Telegram/MAX, порядок снятия (ответы,
затем пост), политика повторов и всё поведение `dispatch_one`.

## Проверка

`tests/test_telegram_render.py` (окно 48 ч в обе стороны),
`tests/test_messenger_render.py` (общие helper'ы),
`tests/test_surface_publications.py` (`unschedule` → `published` / `idle`),
и полный прогон `pytest`.
