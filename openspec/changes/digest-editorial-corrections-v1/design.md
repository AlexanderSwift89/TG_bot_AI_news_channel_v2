# Design: digest-editorial-corrections-v1

## Context

Ежедневный пост уже имеет полный контур правок: `edit_draft` пишет текст и
стоячие инструкции в `post_drafts.metadata_json`, `select_draft_cover` переставляет
`image_url` по связи в `post_image_links`, консоль ведёт dirty-state кнопки
«Сохранить правки» и локальное превью галереи (`cover-gallery-dirty-save-v1`).

Недельный дайджест живёт в `weekly_summaries`, не в `post_drafts`. Машина состояний
та же (`awaiting_moderation` → `approved|rejected|expired_sla` → `published|skipped`,
плюс `superseded` / `reopen`). Воскресенье занято дайджестом; будни и суббота этот
change не трогают. `review` и `regenerate-image` дайджеста уже читают
`moderator_text_guidance` / `moderator_image_guidance` / `moderator_image_prompt`,
но записать их нечем: `serialize_moderation_digest` вырезает `edit` и `select_image`
из `allowed_actions`, чтобы UI не рисовал кнопки без маршрутов.

RU/EN-квота относится к отбору карточек ежедневного поста и на дайджест не
действует. SLA модерации и автопубликация не меняются: правка не публикует
материал и не двигает дедлайн.

## Goals / Non-Goals

**Goals:**

- Дать дайджесту тот же контракт правок, что у ежедневного поста.
- Показать галерею обложек недели на вкладке Weekly digest; смена кадра — локальное
  превью, persist по Save.
- Кнопка «Сохранить правки» явно отражает dirty-state.

**Non-Goals:**

- Новые таблицы, колонки, объединение `edit` и `select-image` в один запрос.
- Расписание публикации и внешние поверхности для дайджеста.
- Диалог несохранённых правок при смене недели.
- Перенос текстовой рекомендации в `generate_weekly_digest` при полном regenerate.
- Изменение SLA, квоты и календарного правила будни/суббота/воскресенье.

## Decisions

### 1. Носитель — `weekly_summaries`, не новый черновик

Альтернатива — завести `post_drafts` для дайджеста. Отклонена: public API и кабинет
уже читают одну строку `weekly_summaries`; дублирование создало бы второй источник
истины. Ключи metadata те же, что у черновика. Отдельного `UPDATE published_posts`
нет: публикации дайджеста в этой таблице не существует.

Полный regenerate дайджеста пересобирает ту же строку. Стоячие инструкции
сохраняются (`build_weekly_digest` уже применяет image-guidance к новой обложке).
Текстовая рекомендация в авторский вызов полного regenerate не уходит — как у
daily, где `regenerate` создаёт новый черновик без заметок.

### 2. Зеркало `edit_draft`, не общая mega-функция

`edit_weekly_digest` повторяет семантику `edit_draft` (дословный текст, пустое тело
= «не трогать», пустая рекомендация = отозвать, commit до review/cover, сбой
генерации → `200` + `ok:false`). Вынесены только `_apply_digest_review` и
`_apply_digest_cover` без записи события в журнал — чтобы `edit` с флагами не
плодил второе `review_digest` / `regenerate_digest_image`.

Фактчекер сверяется с телами публичных постов окна Пн-Сб, как уже делает
`review_weekly_digest_again`. Ручной текст не прогоняется через
`ensure_prefixed_headline` / `enforce_body_length`.

### 3. `select_digest_cover` — pointer move по `owner_kind=digest`

Граница авторизации — `image_link_for_owner(image_id, 'digest', week_key)`. Картинка
поста или другой недели — 404. Провайдер не вызывается. Prompt/provider с выбранной
связи копируются в metadata дайджеста, как у daily.

События `edit` и `select_image` пишутся с `draft_id=digest:{week_key}` (как
`approve`/`publish`; суффикс `_digest` остаётся у rebuild-действий).

### 4. Матрица статусов как у daily

`edit` доступен там же, где `review`; `select_image` — там же, где
`regenerate_image`, включая published и hidden. Правка опубликованного дайджеста
сразу видна в public API. Это сознательное совпадение с daily, а не новый
модерационный обход: gate на первичную публикацию не снимается.

Будни: change не действует. Суббота: change не действует. Воскресенье: дайджест
этой недели — единственный материал, к которому применяются новые маршруты.

### 5. Консоль — фабрика, не вторая копия dirty-save

Daily-контур `cover-gallery-dirty-save-v1` переводится на `createCorrectionEditor`
в `app/static/index.html`. Дайджест получает свои DOM id (`digestEditBodyRu`,
`digestCoverHistory`, …) и те же правила: Save inactive на чистой форме; клик по
галерее — локальное превью; persist на Save; flush pending перед Approve / Publish
/ Regenerate / regenerate-image / review на той же неделе; смена недели сбрасывает
pending без диалога.

## Risks / Trade-offs

- **[Risk] Save текста прошёл, select-image нет (или наоборот).** → Сначала
  обложка (без провайдера), затем `/edit`. Частичный успех в статусе формы;
  повторный Save дожимает оставшееся.
- **[Risk] Модератор выбирает обложку и Approve без Save.** → Flush pending в
  начале решения, как у daily.
- **[Risk] Чужой `image_id` на дайджесте.** → Связь в `post_image_links` обязательна;
  тест на картинку поста и другой недели.
- **[Risk] Правка опубликованного дайджеста меняет public без повторного Approve.**
  → Сознательно, как у daily. Документируется в runbook.
- **[Trade-off] Полный regenerate сохраняет заметки.** → Дайджест — одна строка,
  не новый черновик. Image-guidance уже применялся; текстовая рекомендация на
  авторский вызов regenerate по-прежнему не влияет.
- **[Trade-off] Фабрика JS трогает daily-контур.** → Цена одной реализации
  dirty-save. Регрессию ловят существующие `tests/test_draft_editing_ui.py`.

## Migration Plan

Новых данных нет. Откат — убрать маршруты и форму; старые дайджесты читаются без
guidance-ключей. `.env` не меняется.

## Open Questions

Нет. Решение «published дайджест правится сразу в public» зафиксировано как
аналог daily.
