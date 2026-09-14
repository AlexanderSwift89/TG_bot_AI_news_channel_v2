# Design: messenger-adaptation-editorial-v1

## Принцип

Проверка адаптации обслуживает модератора, а не заменяет его. Цикл не отклоняет
версию и не блокирует «Опубликовать»: он приводит короткую форму в порядок и
кладёт вердикт рядом с текстом, который уйдёт в канал. Сбой редактора деградирует
до текста автора, а не до отсутствия версии.

Сайтная рубрика (`QUALITY_CRITERIA`, блоки «Что это значит для индустрии:») к
мессенджеру не применима. Отдельный профиль живёт в `app/editorial_review.py`
рядом с сайтным: те же `parse_review` / `is_ready` / `pick_best`, другие критерии,
промпты и нормализатор вёрстки.

## Границы модулей

| Модуль | Ответственность |
|---|---|
| `editorial_review.py` | `MESSENGER_QUALITY_CRITERIA`, `normalize_messenger_layout`, проверки, промпты редактора и ревизии канала |
| `ContentGenerator.adapt_for_surface` | Авторский rewrite; для telegram/max — `clean_messenger_text`, затем цикл |
| `ContentGenerator.run_messenger_editorial_review` | Цикл, который тратит вызовы LLM; пишет `last_editorial_review` |
| `SurfaceService` | Сохраняет тело и протокол в `surface_content`; `review` — доп. циклы по override |
| `moderation_api` | `POST …/surfaces/{id}/review`; `describe` отдаёт `editorial_review` |
| `messenger.py` | Один пост: заголовок, тезисы через `\n\n`, ссылка, credit; `followups=()` |
| Адаптеры TG/MAX | Не шлют ответы. Retract по `followup_ids` остаётся для уже опубликованных |

## Цикл адаптации

1. Автор (`surface_adapt_telegram` / `surface_adapt_max`, один промпт).
2. `clean_messenger_text` = снять Markdown + `normalize_messenger_layout`. Не
   `normalize_structure`: он склеивает соседние строки тезисов в абзац.
3. До `MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS` (default 3): editor → при grounding
   fact-check против канонического `body_ru` → revision автора.
4. `pick_best`; trim только если итог всё ещё длиннее 700.

Дзен остаётся single-shot с `clean_editorial_text`. `content_provider=local` и
`EDITORIAL_REVIEW_ENABLED=false` — без редактора.

Доп. циклы работают по сохранённому override, не пересобирают с канона. Нет
override — 409. MAX с общим текстом — тот же отказ, что у adapt/edit. Провайдер
без редактора — 409, теми же формулировками, что у сайтного `/review`.

## Вёрстка тезисов

`normalize_messenger_layout`:

- первая непустая строка — заголовок;
- остальные непустые — тезисы; несколько эмодзи-тезисов в одной строке режутся
  по границе эмодзи;
- сборка `headline + "\n\n" + "\n\n".join(theses)`.

Рендер по-прежнему соединяет непустые строки тезисов через `\n\n`, так что
сохранённый и опубликованный вид совпадают.

## Источники

Список источников больше не является частью контракта мессенджера. Ссылка
«Читать на {host}» ведёт на материал сайта, где они уже показаны. `render_sources`
удаляется вместе с тестами нарезки, чтобы контракт не дрейфовал.

Retract удаляет `receipt.followup_ids` и затем пост: у публикаций до этого
change в канале ещё есть ответы.

## Хранение и аудит

`save_override` пишет `metadata_json`: `editorial_review_json`, плоские ключи
вердикта, `prompt_logs_json`. Логи адаптации больше не остаются на генераторе
(иначе они утекали в следующий черновик сайта). Ручное сохранение текста снимает
ключи вердикта: протокол относился к другой версии.

Идемпотентность доп. циклов — `request_id` в metadata версии, без
`moderation_events` (та таблица привязана к `draft_id`).

## Безопасность

- Потолок раундов (3 автомат, 5 за ручной запрос) ограничивает счёт LLM и
  время удержания кабинета.
- Фактчекер сверяет только переданный канонический текст, без обхода URL.
- HTML в канале по-прежнему `html.escape`.
- Адаптация и review — вне `db.lock`.
- Протокол не содержит токенов поверхностей.
