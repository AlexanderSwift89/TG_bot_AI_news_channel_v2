# Design: desk-publication-reliability-v1

## 1. Планировщик: какую версию дня публиковать

`run_scheduler_tick()` разделяет два вопроса, которые раньше отвечались одним
запросом.

- «Есть ли черновик, чтобы его модерировать?» — по-прежнему
  `_existing_daily_draft()`: самая новая версия дня, не `superseded`. Она же
  создаётся при отсутствии и она же называется в `daily_draft_prepared` до
  `publish_time`.
- «Есть ли что публиковать?» — новый `_approved_daily_draft()`: самая новая
  версия дня в статусе `approved`. В `publish_time` или позже tick подменяет
  `draft_id` на неё, если она есть и отличается от самой новой. Дальше
  действует прежняя логика: назначенный момент → `waiting_manual_publish_time`,
  уже опубликовано → `already_published`, иначе `publish_if_approved`.

Более новая версия при этом не трогается: `_publish_if_approved_locked()` и
раньше переводил в `superseded` только *опубликованную* ранее версию той же
даты, и это поведение сохранено. Модератор видит опубликованную версию в
очереди и рядом с ней — ту, что ждала модерации.

## 2. Суббота

Календарное решение `should_skip_day` сохранено (генерации в субботу нет),
но перед `skip_day` tick вызывает `_manual_day_publication()`:

```
scheduled_published в этом tick        → action = scheduled_published
scheduler_auto_publish_approved=false  → None → skip_day
опубликовано на дату                   → already_published
нет approved                           → None → skip_day
approved + назначенный момент          → waiting_manual_publish_time
approved, now < publish_time           → waiting_publish_time (+draft_id)
approved, now ≥ publish_time           → publish_if_approved → daily_published
```

Порядок важен: наступивший момент исполняется до календаря (как и раньше), и
если он только что опубликовал пост, tick отвечает `scheduled_published`, а не
`already_published`.

## 3. Дайджест без обложки

`build_weekly_digest()` читает у постов окна ещё `draft_id` и `image_url`.
Когда провайдер не ответил и `image_url` дайджеста пуст, `_latest_post_cover()`
берёт обложку самого свежего публичного поста (порядок `post_date, id`), а
`_link_inherited_cover()` привязывает её к дайджесту в `post_image_links` —
так же, как перегенерированный черновик наследует обложку родителя. В
метаданных остаются и причина (`image_generation_error`), и происхождение
(`image_fallback`, `image_inherited_from`); успешная генерация собственной
обложки (`_apply_digest_cover`, повторная сборка) снимает оба ключа.

Исключение `digest image generation failed` бросается только тогда, когда
заимствовать нечего и обложка обязательна: тогда, как и раньше, следующий tick
попробует снова.

## 4. Автоматическая адаптация

### Где ставится в очередь

Внутри `db.lock`, в точках, где появляется новый текст: конец
`_create_daily_draft()` (scheduler и `generate`), ветка `regenerate` в
`moderate_with_result()`, конец `build_weekly_digest()` (scheduler,
`regenerate`, `_refresh_digest_for_date`). Actor берётся из области
`usage_scope` (scheduler или модератор), чтобы ledger расходов приписал
вызовы тому, кто запустил генерацию; trigger — `surface_auto_adapt`.

### Почему рабочий поток, а не синхронно

Генерация уже держит `db.lock` минуты; адаптация — ещё столько же вызовов
модели на каждую поверхность, а мессенджерный редакторский цикл — до трёх
раундов. Синхронный вариант удлинил бы `POST /api/moderation/generate` и
tick, и — важнее — кабинет не смог бы показать прогресс: `describe_all()`
ждёт тот же lock. Рабочий поток `ai-news-surface-adapt` берёт lock только на
чтение материала и на запись версии (`adapt()` устроен так с
`publication-surfaces-v1`), поэтому первый вызов модели уходит уже после
того, как генерация отпустила lock.

Один поток на процесс, очередь `deque`, задания по порядку. `_adapt_call`
сериализует сами вызовы модели: генератор хранит состояние вызова
(`last_editorial_review`, журнал промптов), и ручное «Адаптировать» не должно
перемежаться с автоматическим. Ручной вызов ждёт не дольше одной поверхности.

### Состояние

`AdaptationJob` — в памяти, по одному на материал (`_adapt_jobs[(kind, key)]`).
Новое задание для того же материала вытесняет старое: если старое ещё в
очереди, оно при старте видит, что уже не актуально, и завершается без
вызовов. `describe()` добавляет `adapt_error` и `adapted_at`;
`GET /api/moderation/{entity_key}/surfaces` — поле `adaptation`.

`adapt_inline=True` (тесты, скрипты) выполняет задание на вызывающем потоке;
`wait_for_adaptations(timeout)` ждёт пустую очередь.

### Что не покрыто

Перезапуск процесса в середине задания: недоделанные поверхности остаются на
общем тексте, кнопка «Адаптировать» их закрывает. Таблица заданий пережила бы
рестарт только чтобы ответить «доделал?», что и так видно в `surface_content`.

## 5. Кабинет

- `createSurfaceProgress()` — один labelled `<progress>`; `value=null` снимает
  атрибут и делает бар бегущим. Три экземпляра: панель поста, панель
  дайджеста, диалог версии.
- `renderAdaptation()` в панели: pending/running → определённый бар и
  опрос `/surfaces` каждые `SURFACE_ADAPT_POLL_MS` (3 с), пока материал на
  экране; done/failed → строка результата, но только если этот же вид видел
  задание в работе (`watchedKey`) — материал, открытый спустя час после
  адаптации, показывает версии, а не устаревшее «выполнено». Ручное
  «Адаптировать» ставит `keepNotice`, чтобы строка результата пережила
  перезагрузку панели.
- Пресеты: `change` списка только перерисовывает строку и кнопку;
  `applyChosenPreset()` спрашивает `confirm` и вызывает `activateTuningPreset()`,
  который теперь сначала гарантирует `tuningDraft` (причина потерянного
  выбора) и после ответа перечитывает `/providers`. `renderPresetChoice()` пишет
  «Активный пресет: «…». Текст: … Обложка: …» из `active_preset`.
- `serialize_provider_settings()` добавляет `model` на каждую опцию:
  `generator.active_model(<сеть>)`; для `auto` — модель сети, к которой
  разрешается конфигурация; для `local` — пусто. `providerOptionLabel()`
  рисует «DeepSeek · deepseek-v4-flash».
- `defaultDraftForDay()`: публичный пост → `published` → `approved` →
  `awaiting_moderation` → `expired_sla` → первый в списке.
