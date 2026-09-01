# Спецификация сервиса v1: Web AI News Service (Stage 1 MVP)

## 1. Назначение

Документ фиксирует фактически реализованный нормативный baseline Stage 1 MVP. Возможности, явно помеченные `planned/future`, не являются требованиями к текущей реализации.

Цель сервиса:
- готовить и публиковать ежедневные тематические AI-посты по рабочим дням;
- формировать, хранить и отдавать через отдельный API воскресный недельный дайджест;
- обеспечивать обязательную ручную модерацию;
- хранить историю и анти-дубли в БД;
- локально работать через FastAPI/Docker Compose и разворачиваться в production
  на Yandex Cloud VM с отдельным frontend на REG.RU.

## 2. Зафиксированные решения

- Канал публикации: публичная web-лента.
- Доступ к модераторскому и ops API: по подписанной cookie-сессии после login/password или по заголовку `X-Moderator-Token`.
- Виджет `Daily brief`: только для авторизованного модератора.
- Время публикации по умолчанию: `09:00` (`Europe/Moscow`).
- Число новостей по умолчанию: `10`.
- При нарушении SLA модерации: `skip` (автопубликация запрещена).
- Стиль по умолчанию: `brief`, стиль юмористической темы: `light`; применение этих параметров генератором — `planned/future`.
- Тематическая модель: детерминированное соответствие Пн-Пт первым пяти элементам `daily_topics`.
- HTTP-порт приложения и Docker Compose: `8000`.

## 3. Scope v1

- Ежедневный контент Пн-Пт: отбор новостей, аналитический пост, изображение.
- Суббота: публикация по расписанию отсутствует; ручной внеплановый пост создаётся и публикуется модератором.
- Воскресенье: сохранение недельного дайджеста по опубликованным постам окна Пн-Сб в `weekly_summaries`, вместе с собственной обложкой.
- Отдельная перегенерация обложки (`regenerate_image`) для черновика дня и для воскресного дайджеста.
- Гейт модерации: публикация только после ручного `approved`.
- Конфигурируемые темы, время, квоты, провайдеры и параметры модерации в пределах полей `Settings`.
- Персистентное хранение в SQLite для новостей, дедупликации, черновиков, успешных модерационных действий, публикаций и дайджестов.
- Внешние уведомления и случайная недельная ротация тем — `planned/future`.

## 4. Функциональные требования (проверяемый формат)

### 4.1 Расписание публикаций

- **WHEN** выполняется scheduler tick рабочего дня до `publish_time - draft_lead_time_hours`,
  **THEN** сервис возвращает `waiting_draft_window` с полем `draft_window_opens_at` и не создаёт ежедневный черновик.
- **WHEN** выполняется scheduler tick рабочего дня в окне `[publish_time - draft_lead_time_hours, publish_time)`,
  **THEN** сервис находит или создаёт черновик дня и возвращает `daily_draft_prepared` вместе с его `state`, но не публикует его.
- **WHEN** выполняется первый scheduler tick рабочего дня в `publish_time` или позже,
  **THEN** сервис находит или создаёт черновик дня и пытается опубликовать его только при статусе `approved`.
- **WHEN** воскресный scheduler tick выполняется до `publish_time`,
  **THEN** сервис возвращает `waiting_publish_time` и не строит дайджест.
- **WHEN** scheduler повторно выполняется после ручного `approved` в `publish_time` или позже,
  **THEN** approved-черновик публикуется; само действие `approve` публикацию не запускает.
- **WHEN** авторизованный оператор вызывает `POST /ops/publish-approved`,
  **THEN** это немедленный override: сервис вызывает публикацию approved-черновика без проверки `publish_time`.
- **WHEN** наступает суббота,
  **THEN** scheduler возвращает `skip_day` и публикация не выполняется, даже если субботний черновик уже `approved` — при условии, что модератор не назначил ему собственный момент публикации.
- **WHEN** модератор вызывает `POST /api/moderation/{draft_id}/schedule` для черновика в статусе `approved`,
  **THEN** переданный локальный момент сохраняется в `post_drafts.scheduled_publish_at` как naive UTC и трактуется в часовом поясе сервиса.
- **AND** момент в прошлом, момент дальше 90 суток и неразбираемое значение возвращают `422`, а статус, отличный от `approved`, — `409`.
- **WHEN** scheduler tick выполняется при наличии у черновика назначенного момента, который ещё не наступил,
  **THEN** автопубликация по `publish_time` для этого черновика не выполняется, и tick возвращает `waiting_manual_publish_time`.
- **WHEN** scheduler tick выполняется в назначенный момент или позже,
  **THEN** черновик публикуется, `scheduled_publish_at` обнуляется, а tick возвращает его идентификатор в `scheduled_published`.
- **AND** назначенный момент исполняется до применения календарных правил, поэтому публикация происходит и в пропускаемую субботу (`action = scheduled_published`).
- **AND** `post_date` публикации берётся из `scheduled_post_date` черновика и не смещается вслед за назначенным моментом.
- **WHEN** модератор вызывает `POST /api/moderation/{draft_id}/unschedule`,
  **THEN** момент снимается, черновик остаётся `approved` и снова публикуется по `publish_time`; вызов без назначенного момента возвращает `409`.
- **AND** момент также снимается публикацией и любым выходом черновика из `approved` (`reject`, `reopen`, `regenerate`, `superseded`).
- **WHEN** модератор вызывает `POST /api/moderation/generate` с `allow_skipped_day=true` в субботу,
  **THEN** создаётся черновик на эту дату с `metadata_json.manual_day_post="true"`, который публикуется только вручную.
- **AND** без этого флага вызов возвращает `409`, а в воскресенье флаг не действует.
- **WHEN** выполняется воскресный scheduler tick в `publish_time` или позже,
  **THEN** сервис строит дайджест по опубликованным постам окна Пн-Сб, сохраняет его в `weekly_summaries` вместе с обложкой и статусом `awaiting_moderation/unpublished`.
- **AND** дайджест не создаёт запись в `published_posts` и не появляется в ежедневном `/feed`;
  в public API он появляется только после отдельных действий `approve` и `publish`.
- **WHEN** черновик дня создан до `publish_time`,
  **THEN** `moderation_deadline_at` равен моменту публикации этого дня, а не `created_at + moderation_sla_minutes`.
- **WHEN** модератор вызывает `POST /api/moderation/generate` и черновик на эту дату уже существует,
  **THEN** сервис заново собирает источники, дописывает новую версию черновика с `parent_draft_id`
  и `regenerate_attempts + 1`, возвращает `previous_draft_id` и переводит заменённую версию в `superseded`.
- **AND** заменённая версия переводится в `superseded` только после успешного сохранения новой:
  при ошибке генерации текущий черновик дня не меняется.
- **AND** при отказе image-провайдера новая версия наследует обложку заменяемой
  (`metadata_json.image_fallback = inherited_parent_cover`).
- Параметр `draft_lead_time_hours` реализован: он открывает окно подготовки черновика и ограничен снизу `00:00` того же дня (перенос на предыдущие сутки — `planned/future`).

### 4.2 Ротация тем

- **WHEN** определяется тема рабочего дня,
  **THEN** используется индекс дня недели: Пн=`daily_topics[0]`, Вт=`daily_topics[1]`, ..., Пт=`daily_topics[4]`.
- **WHEN** список содержит больше пяти тем,
  **THEN** Stage 1 всё равно использует в будни только первые пять.
- Случайная перестановка тем по неделям, хранение предыдущего порядка и требование отличия последовательностей — `planned/future`.

### 4.3 Контент ежедневного поста

- **WHEN** формируется ежедневный пост,
  **THEN** целевое число новостей равно `items_per_post=10` (параметризуемо, диапазон `1..30`).
- **WHEN** формируется ежедневный пост Пн-Пт,
  **THEN** тема дня берется из конфигурации `.env` (`daily_topics`) и используется как обязательный контекст отбора.
- **WHEN** сервис выбирает новости для темы дня,
  **THEN** первичный отбор релевантности выполняет LLM на основе RSS/GNews источников, заданных в `.env`;
  при недоступности LLM используется fallback по ключевым словам темы с фиксацией причины в `metadata_json` черновика.
- **WHEN** новости отобраны,
  **THEN** сервис формирует `body_ru` длиной 900–1400 символов как самостоятельный аналитический материал на русском и удаляет служебные Markdown-маркеры модели до сохранения.
- **WHEN** `body_ru` сформирован,
  **THEN** источники сохраняются как `{title, url}` и выводятся нумерованным блоком, где `title` является текстом гиперссылки.
- **AND** UI сразу показывает не более трёх источников; остальные скрыты в свёрнутом выпадающем списке (`details`, «Ещё N источников») с продолжением нумерации; при трёх и менее источниках выпадающий список не показывается. Полный список остаётся в API и хранилище.
- **AND** список `source_links` поста и дайджеста уникален: один canonical URL и один нормализованный заголовок встречаются не более одного раза; при конфликте сохраняется первое вхождение.
- **WHEN** в текущей выборке или в агрегате недельного дайджеста встречаются дубли RSS/GNews (тот же permalink или тот же заголовок),
  **THEN** повтор не попадает в сохранённый и отображаемый список источников.
- Статус реализации текста: DeepSeek/GigaChat получают prompt на аналитический пост; `_generate_post_local()` возвращает детерминированный RU-текст без URL, без bullet-карточек и без мета-фраз вроде `Тема дня:`.
- **WHEN** формируется черновик,
  **THEN** все использованные content/image prompts сохраняются в `post_drafts.metadata_json.prompt_logs_json` и доступны авторизованному модератору через UI и API для анализа.
- **WHEN** пост отображается в публичной ленте,
  **THEN** мета-строка публикации имеет вид `Публикация: HH:MM · D месяц YYYY · Язык: RU` (месяц — русское название) и дополняется подписью нейросетей `ИИ: <текстовая LLM>/<image-провайдер>`, например `ИИ: DeepSeek/YandexART`.
- **WHEN** отображается недельный дайджест,
  **THEN** его мета-строка несёт вид публикации, охваченную неделю, время публикации и ту же подпись нейросетей, что и ежедневный пост.
- **WHEN** черновик или дайджест сформирован,
  **THEN** фактически сработавшие провайдеры сохраняются в `metadata_json.content_provider` и `metadata_json.image_provider`; при уходе в local fallback записывается `local`.
- **WHEN** публикация создана до появления этой фичи и провайдеры в metadata отсутствуют,
  **THEN** подпись не выводится, а сама публикация отображается без изменений.
- **WHEN** модератор выбирает провайдеров в `Editorial desk -> Нейросети генерации`,
  **THEN** выбор сохраняется в `runtime_settings`, переживает рестарт, имеет приоритет над `.env` и применяется к следующей генерации текста и обложки.
- **WHEN** модератор выбирает провайдера без настроенного API-ключа,
  **THEN** UI не даёт его выбрать, а API отвечает `409` и не меняет сохранённый выбор.
- **WHEN** заданы `RSS_URLS`,
  **THEN** collector забирает текущие элементы лент с permalink статьи и кратким описанием; URL самой ленты (`/feed`, `/rss.xml`) в `source_links` не попадают.
- **WHEN** `SOURCE_PROVIDER=local` или `SOURCE_PROVIDER=auto` при пустых `RSS_URLS` и `GNEWS_API_KEY`,
  **THEN** source collector возвращает встроенный демо-корпус статей с реалистичными заголовками и permalink; служебные строки `RSS item from {url}` и URL вида `{feed}/article` не допускаются.
- **WHEN** при `SOURCE_PROVIDER=local` или `auto` заданы непустые `RSS_URLS` и/или `GNEWS_API_KEY`,
  **THEN** collector использует живые материалы (как при `auto` с credentials); `SOURCE_PROVIDER=real` всегда ходит в сеть.
- **WHEN** выбран offline image provider,
  **THEN** `image_url` является отображаемым inline SVG (`data:image/svg+xml;base64,...`), а не нерезолвящимся URL `https://images.local/...`.
- **WHEN** финальный `body_ru` готов,
  **THEN** сервис выполняет отдельный вызов выбранного text LLM (`DeepSeek` или `GigaChat`), передавая текст поста вместе со специализированным system prompt для подготовки промпта изображения.
- **WHEN** text LLM вернул image prompt,
  **THEN** этот prompt вместе с настроенным style нормализуется и сокращается до лимита YandexART 500 символов, после чего передаётся для генерации тематического изображения; прямое построение production image prompt только строковым шаблоном не соответствует требованию.
- Статус реализации: перед YandexART сервис выполняет отдельный вызов выбранного DeepSeek/GigaChat по полному `body_ru`; результат без изменений передаётся image provider. При отсутствии или ошибке text LLM YandexART не вызывается, а обязательный image gate блокирует публикацию. Локальная шаблонная сборка применяется только offline image provider.
- **WHEN** обязательное изображение к посту не сгенерировано,
  **THEN** новый неполный черновик не сохраняется; неуспешная regenerate не меняет состояние исходного черновика.
- **WHEN** свежая обложка при regenerate не сгенерирована, но исходный draft или его сохранённая публикация имеет валидный `image_url`,
  **THEN** новый draft наследует эту обложку, а metadata сохраняет `image_fallback=inherited_parent_cover`, `image_inherited_from` и фактическую ошибку provider. Локальная заглушка вместо production-изображения не используется.
- **WHEN** нет ни новой, ни наследуемой обложки,
  **THEN** regenerate возвращает фактическую причину ошибки image provider и атомарно сохраняет исходное состояние.
- **WHEN** legacy-черновик уже сохранён без `image_url`,
  **THEN** approve или publish повторно запускает YandexART, сохраняет полученное изображение до смены статуса, а при ошибке возвращает понятную диагностику и не публикует неполный пост.
- **WHEN** YandexART вернул asynchronous operation ID,
  **THEN** сервис опрашивает `https://llm.api.cloud.yandex.net/operations/{id}` до готового изображения, ошибки операции или настроенного timeout.
- **WHEN** пост публикуется,
  **THEN** `body_ru` содержит 900–1400 символов, а после текста присутствует нумерованный блок уникальных заголовков-гиперссылок на статьи-источники: первые три видны сразу, остальные — в выпадающем списке.
- **WHEN** качественного контента недостаточно,
  **THEN** допускается отклонение от целей с фиксацией причины в `metadata_json` черновика.

### 4.4 Языковая квота источников

- **WHEN** формируется набор итоговых карточек новостей поста,
  **THEN** целевая квота составляет `70% RU / 30% EN`.
- **WHEN** соблюсти квоту без потери качества невозможно,
  **THEN** сервис сохраняет причину fallback в `metadata_json` черновика.

### 4.5 Модерация и SLA

- **WHEN** черновик сформирован,
  **THEN** он переводится в `awaiting_moderation` и появляется в web-кабинете модератора.
- **WHEN** черновик создаётся,
  **THEN** `moderation_deadline_at = created_at + moderation_sla_minutes`; дедлайн не вычисляется от `publish_time`.
- **WHEN** при scheduler tick целое число оставшихся минут точно совпадает со значением из `moderation_reminders_minutes`,
  **THEN** напоминание выводится в stdout в строке scheduler; доставка во внешний канал — `planned/future`.
- **WHEN** модератор запрашивает `regenerate`,
  **THEN** без лимита создаётся новый вариант текста и источников с новым `draft_id`, выполняется попытка создать новую обложку с описанным выше безопасным наследованием; исходный draft становится `superseded` только после успеха.
- **WHEN** текущее UTC-время превышает `moderation_deadline_at` для `awaiting_moderation`,
  **THEN** пост переводится в `expired_sla` без автопубликации, но остаётся доступным для ручного approve/reopen/regenerate.
- **WHEN** материал попадает в ленту редакционного стола,
  **THEN** он числится за календарным днём
  `COALESCE(published_posts.post_date, post_drafts.scheduled_post_date, локальная дата post_drafts.created_at)`,
  где локальная дата вычисляется в поясе `TIMEZONE`.
- **AND** назначенный момент публикации (`scheduled_publish_at`) на этот день не влияет: он меняет время выхода, а не календарную принадлежность.
- **WHEN** модератор запрашивает `GET /api/moderation/dates`,
  **THEN** сервис отдаёт по одной записи на день, в котором есть материалы, от новых дат к старым, с `total` и разбивкой по статусам, не более 730 записей,
  а также `timezone` и `today`, вычисленные в поясе сервиса.
- **WHEN** `GET /api/moderation/pending` или `GET /api/moderation/publications` вызван с `?date=YYYY-MM-DD`,
  **THEN** ответ содержит только материалы этого дня и поля `date`/`timezone`; ограничение в 200 строк не применяется.
- **AND** без параметра `date` ответ прежний — до 200 самых новых материалов по всем дням, `date: null`.
- **AND** неразбираемая дата возвращает `422` с detail `date must be in YYYY-MM-DD format`.
- **WHEN** модератор открывает вкладку «Редакция»,
  **THEN** лента сгруппирована по календарному дню и загружена ровно за один день — за сегодняшний, даже если он пуст;
  посты за предыдущие даты загружаются отдельным запросом при выборе конкретной даты.
- **WHEN** модератор выбирает день в списке дат,
  **THEN** выбор фиксируется по нажатию, а не по отпусканию кнопки мыши, и лента перезагружается за этот день.
- **AND** повторный выбор уже открытого дня перезагружает его, а не остаётся без действия.
- **AND** список дат прокручивается целыми строками, поэтому ни один день не остаётся обрезанным краем списка.
- **AND** при смене дня индекс дат перезагружается вместе с лентой, поэтому счётчик на дне совпадает с числом материалов в списке за этот день.
- **AND** день, материалы которого не удалось загрузить, показывается как ошибка загрузки, а не как пустой день, и счётчик за него не выводится.
- **WHEN** правая колонка кабинета выше окна браузера,
  **THEN** она ограничена высотой окна и прокручивается собственной полосой прокрутки, независимо от страницы,
  так что очередь проверки в её нижней части остаётся достижимой.
- **AND** достижение любого края колонки не начинает прокрутку страницы под ней, а вложенный список дат прокручивается в тех же границах.
- **AND** в одноколоночной раскладке (ширина не более 1100px) ограничение снимается, и колонка растёт вместе со страницей.

### 4.6 Доступ и авторизация

- **WHEN** пользователь не авторизован,
  **THEN** ему доступен только раздел `Публичная лента`.
- **WHEN** пользователь отправляет корректные `moderator_login` и пароль,
  **THEN** локальный профиль сравнивает пароль из env, production-профиль проверяет PBKDF2-SHA256 hash и создаёт подписанную expiring HttpOnly cookie на `session_ttl_minutes`.
- **AND** подписанная сессия не хранится в памяти процесса и остаётся валидной после рестарта при неизменном `session_secret`; внешний identity provider и серверный revoke-list — `planned/future`.
- **WHEN** запрос содержит валидную cookie-сессию или заголовок `X-Moderator-Token`, равный `moderator_token`,
  **THEN** ему доступны `Editorial desk`, `Release control`, `Daily brief` и логи промптов генерации контента.
- **WHEN** запрос к защищённому API не содержит ни валидной сессии, ни валидного токена,
  **THEN** он отклоняется с HTTP `401`; Stage 1 не сохраняет такое событие в `moderation_events` или отдельном аудит-хранилище.

### 4.7 Состояния поста

Сервис обязан поддерживать состояния и переходы:

- `draft_created -> awaiting_moderation`
- `awaiting_moderation -> approved | rejected | expired_sla | superseded`
- `approved -> published | awaiting_moderation | rejected | superseded`
- `published -> awaiting_moderation` при unpublish; строка публикации сохраняется с `visibility=unpublished`
- `published -> superseded` после успешного создания замены через regenerate
- `rejected | expired_sla | skipped | superseded -> awaiting_moderation` при reopen
- `approved` дополнительно допускает действия `schedule` и `unschedule`: они назначают и снимают ручной момент публикации, не меняя статус
- `unschedule` присутствует в `allowed_actions` при любой видимости публикации, пока момент назначен, и отсутствует, когда он снят
- повторное действие текущего статуса возвращает `409` с понятным сообщением; UI получает `allowed_actions` и отключает соответствующую кнопку
- Матрица применяется и к `weekly_summaries.state`; для daily и digest одинаково доступны Approve, Publish, Reject, Unpublish, Hide from site, Restore, Reopen, Regenerate и Regenerate cover согласно текущим `state`/`visibility`.

Примечание по персистентности v1:
- `draft_created` является внутренним (transient) состоянием;
- в SQLite первый персистентный статус для `post_drafts` — `awaiting_moderation`.

### 4.8 Хранение и аудит

- **WHEN** выполняется успешное действие `approve`, `reject`, `regenerate`, `regenerate_image`, `unpublish`, `hide`, `restore`, `schedule` или `unschedule`,
  **THEN** оно сохраняется в `moderation_events` с уникальным `request_id` и комментарием модератора, если он передан.
- **AND** все действия над дайджестом (`approve`, `publish`, `reject`, `unpublish`, `hide`, `restore`, `reopen`, `regenerate_digest`, `regenerate_digest_image`) сохраняются там же с `draft_id` вида `digest:<week_key>`.
- **WHEN** авторизация не пройдена или модерационное действие завершилось до вставки события,
  **THEN** отдельная audit-запись Stage 1 не создаётся.
- **WHEN** выполняется анти-дубликация в v1,
  **THEN** используются правила `canonical_url` + exact `dedup_signature`.
- **AND** текущая in-memory выборка перед генерацией поста схлопывается по `canonical_url` и нормализованному заголовку.
- **AND** сохранённые `source_links` ежедневного поста и воскресного дайджеста не содержат повторов URL или заголовка.
- **WHEN** поступает повторный запрос модерации с тем же `request_id`,
  **THEN** он не должен менять финальный статус черновика повторно.

Минимальные доменные сущности:
- `sources`
- `news_raw`
- `news_normalized`
- `post_drafts`
- `moderation_events`
- `published_posts`
- `weekly_summaries`

### 4.9 Недельный дайджест

- **WHEN** воскресный scheduler строит непустой дайджест,
  **THEN** `week_key` равен ISO-дате этого воскресенья (`YYYY-MM-DD`), а строка получает `state=awaiting_moderation`, `visibility=unpublished`.
- **WHEN** scheduler повторно видит уже сохранённый дайджест,
  **THEN** он не перезаписывает вручную согласованный контент и возвращает действие с текущим state.
- **WHEN** за окно Пн-Сб нет строк `published_posts` с `visibility=public`,
  **THEN** новый дайджест не создаётся, существующий получает `visibility=unpublished`, а scheduler возвращает `digest_no_posts`.
- **WHEN** видимость daily-поста меняется после создания дайджеста,
  **THEN** дайджест недели пересобирается только из текущих public-постов Пн-Сб, сохраняет обложку и возвращается в `awaiting_moderation/unpublished` до повторных Approve/Publish.
- **AND** если сам дайджест имеет `visibility=hidden`, его скрытый snapshot не перезаписывается до явного Restore или Regenerate.
- **WHEN** модератор вызывает `POST /api/moderation/digests/{week_key}/regenerate`,
  **THEN** текст и обложка дайджеста собираются заново из публичных постов недели, а state/visibility становятся `awaiting_moderation/unpublished`.
- **WHEN** модератор вызывает `POST /api/moderation/digests/{week_key}/regenerate-image`,
  **THEN** заменяется только `weekly_summaries.image_url`, а `body_ru` остаётся прежним.
- **AND** при отказе провайдера изображения прежняя обложка сохраняется, а причина пишется в `weekly_summaries.metadata_json.image_generation_error`.
- **WHEN** модератор выполняет approve/publish/reject/unpublish/hide/restore/reopen,
  **THEN** дайджест проходит те же state/visibility-переходы, что daily-пост, и public API отдаёт его только при `visibility=public`.
- **WHEN** дайджест отображается в публичной ленте или в разделе дайджестов кабинета,
  **THEN** заголовком карточки служит заголовок недели — строка `body_ru`/`body_en` после маркера `Недельный AI digest:`, — а вид публикации и охваченная неделя уходят в подзаголовок: `Воскресный дайджест · за неделю 24 августа — 30 августа 2026 · 23:44 · 30 августа 2026` (EN: `Sunday digest · for the week of 24 August — 30 August 2026 · ...`).
- **AND** public API дайджеста отдаёт этот заголовок в `title_ru`/`title_en`, а границы окна — в `window_start`/`window_end`; ни маркер, ни `week_key` заголовком не становятся.
- **AND** текст карточки начинается после заголовка: маркер и строка заголовка в теле не повторяются.
- **WHEN** тело дайджеста ещё не собрано,
  **THEN** заголовком служит нейтральное `Недельный дайджест` (EN: `Weekly digest`).

### 4.10 Недельный архив и видимость публикаций

- Страница архива имеет ключ `week_key` — ISO-дата воскресенья и включает public daily-посты Пн-Сб плюс public Sunday digest.
- Daily-посты в `posts[]` упорядочены по `post_date` от более новых к более старым, чтобы актуальные публикации отображались выше.
- Публичная недельная страница показывает карточки по тому же правилу актуальности, включая воскресный дайджест: чем ближе календарная дата материала к текущей дате, тем выше он на странице. Ключ daily-поста — `post_date`; ключ дайджеста — `week_key` (ISO-дата воскресенья). Поэтому public digest недели стоит выше всех её daily-постов Пн-Сб.
- **WHEN** гость открывает публичную карточку daily-поста или воскресного дайджеста,
  **THEN** справа в строке мета видна иконка «Поделиться» без текстовой подписи на кнопке; отдельная строка под мета не добавляется.
- **WHEN** гость нажимает «Поделиться» на устройстве с системным share sheet (сенсор + `navigator.share`),
  **THEN** открывается системный лист с заголовком материала и клиентским URL; отмена листа не показывается как ошибка.
- **WHEN** системный share недоступен,
  **THEN** URL копируется в буфер обмена, а UI показывает toast об успехе или о неудаче.
- **AND** копируемый URL сохраняет путь локали (`/` или `/en/`), добавляет `?week={week_key}` и якорь `#post-{id}` для daily-поста или `#digest` для дайджеста; поле API `public_url` (`/news/{id}`, `/news/digest/{week_key}`) в ссылку не подставляется.
- **WHEN** гость открывает такую ссылку,
  **THEN** UI загружает указанную неделю через `GET /api/public/weeks/{week_key}` и прокручивает к карточке с совпадающим `id`.
- **WHEN** неделя или якорь больше не соответствуют public-материалу,
  **THEN** UI показывает toast «Публикация недоступна» и не раскрывает скрытый или снятый текст.
- `GET /api/public/weeks/current` возвращает текущую неделю при наличии публикаций, иначе ближайшую предыдущую непустую неделю (или ближайшую следующую, если истории ещё нет). При полностью пустом архиве endpoint возвращает единственный empty state без навигации.
- `GET /api/public/weeks/{week_key}` возвращает только неделю с public daily-постом или public digest; пустая неделя недоступна (`404`).
- `previous_week_key` и `next_week_key` указывают на ближайшие непустые недели, пропуская календарные недели без публикаций; на границах архива имеют значение `null`.
- `published_posts.visibility` и `weekly_summaries.visibility` принимают `public | unpublished | hidden`. Все публичные API возвращают только `public`; остальные варианты недоступны даже по прямому ID/key (`404`).
- `unpublish` возвращает draft в `awaiting_moderation`, но не удаляет строку. `hide` скрывает публикацию без изменения контента; `restore` обратимо возвращает её в public.
- Частичный уникальный индекс гарантирует не более одной строки `visibility=public` на `post_date`. Publish или restore автоматически переводит прежнюю public-строку дня в `unpublished`.
- Regenerate опубликованного или исторического draft использует `scheduled_post_date`, иначе `published_posts.post_date`, и читает только сохранённый корпус `news_normalized`/`news_raw` календарного дня в timezone сервиса. Live RSS/GNews не вызываются; пустой корпус возвращает явную ошибку.
- `regenerate_image` доступен во всех статусах, где доступен `regenerate`, не меняет статус и не создаёт новый `draft_id`: перезапускается только image-флоу по неизменённому `body_ru`. Если у draft есть публикация, её `image_url` синхронизируется. При отказе провайдера прежняя обложка сохраняется, причина пишется в `metadata_json.image_generation_error`, а событие в `moderation_events` не записывается.

## 5. Нефункциональные требования и ограничения

- Язык постов: русский.
- Среда выполнения backend: `Python 3.11`.
- UI-канал: web-интерфейс (публичная зона + auth-зона модератора).
- Источники: `RSS + GNews API`.
- LLM-слой: `DeepSeek` или `GigaChat`.
- Генерация изображения: `YandexART` через Yandex Foundation Models API.
- Хранилище: `SQLite` + персистентный volume.
- Runtime scheduler: собственный `SchedulerRuntime` на daemon-thread с интервалом `scheduler_interval_seconds`; APScheduler не используется.
- Локальный контейнер: `Docker Compose`, порт `8000`, volume `./data:/app/data`.
- Текущий CI: `GitHub Actions` запускает `pytest`, собирает frontend и выполняет
  Docker smoke; для `main` публикует тег `${github.sha}` в `GHCR`.
- Production runtime: одна реплика API на Yandex Cloud VM за Caddy; workflow
  выполняет автоматический SSH deploy с backup/rollback и SFTP deploy frontend
  на REG.RU.
- Публичный frontend `https://ainewsdesk.ru` публикует canonical SEO metadata,
  `robots.txt`, `sitemap.xml` и PNG-favicon `/icon-192.png` (`rel="icon"`, 256×256)
  для сниппета в поиске; API-домен закрыт от индексации.
- Таймзона: `Europe/Moscow`.

## 6. Параметры конфигурации v1 (default)

- `publish_time = "09:00"`
- `timezone = "Europe/Moscow"`
- `items_per_post = 10`
- `moderation_required = true`
- `moderation_sla_minutes = 30`
- `on_moderation_timeout = "skip"`
- `draft_lead_time_hours = 3` — окно подготовки черновика открывается в `publish_time` минус это значение (не раньше `00:00` того же дня)
- `moderation_reminders_minutes = [60, 30]`
- `max_regenerate_attempts = 0` — legacy-настройка; ручная regenerate не ограничивается
- `post_body_min_chars = 900`
- `post_body_max_chars = 1400`
- `ru_ratio = 0.7`
- `en_ratio = 0.3`
- `default_style = "brief"` — читается, применение генератором `planned/future`
- `humor_topic_style = "light"` — читается, применение генератором `planned/future`
- `post_without_image_allowed = false`
- `image_required = true`
- `daily_topics = ["llm_and_agents","ai_in_business","ai_in_development","robotics_and_hardware","ai_regulation_and_security"]`
- `topic_keywords = {"topic":[...]}`
- `topic_selection_min_items = 3`
- Источники: `rss_urls=[]`, `gnews_api_key=""`, `gnews_language="en"`, `gnews_query="artificial intelligence"`, `gnews_max_items=20`.
- DeepSeek: `deepseek_api_key=""`, `deepseek_base_url="https://api.deepseek.com/v1/chat/completions"`, `deepseek_model="deepseek-chat"`.
- GigaChat: `gigachat_api_key=""`, `gigachat_base_url="https://gigachat.devices.sberbank.ru/api/v1/chat/completions"`, `gigachat_oauth_url="https://ngw.devices.sberbank.ru:9443/api/v2/oauth"`, `gigachat_scope="GIGACHAT_API_PERS"`, `gigachat_model="GigaChat-2-Max"`.
- YandexART: `yandex_art_api_key=""`, `yandex_art_base_url="https://llm.api.cloud.yandex.net/foundationModels/v1/imageGenerationAsync"`, `yandex_art_operations_url="https://llm.api.cloud.yandex.net/operations"`, `yandex_art_folder_id=""`, `yandex_art_model="yandex-art/latest"`, `yandex_art_prompt_max_chars=500`, `yandex_art_poll_timeout_seconds=120`, `yandex_art_poll_interval_seconds=3`, `yandex_art_style="digital illustration"`.
- Провайдеры: `content_provider="auto"` (`auto|local|deepseek|gigachat`), `image_provider="auto"` (`auto|local|yandexart`), `source_provider="auto"` (`auto|local|real`).
- `content_provider` и `image_provider` дополнительно переопределяются модератором
  из кабинета (`Editorial desk -> Нейросети генерации`). Выбор хранится в
  `runtime_settings`, переживает рестарт и имеет приоритет над `.env`; значение
  `auto` снимает override. Provider без настроенного API-ключа выбрать нельзя.
  `source_provider` из кабинета не меняется.
- Scheduler: `scheduler_enabled=false`, `scheduler_interval_seconds=30`, `scheduler_auto_publish_approved=true`.
- Auth: `moderator_login="moderator"`, `moderator_password="stage1-demo"` (plain local password), `session_cookie_name="ai_news_session"`, `session_ttl_minutes=480`, `moderator_token="change-me-token"`.
- Хранилище: `sqlite_path="data/service.sqlite3"`.
- Порт `8000` задан командой запуска/Docker Compose и не является полем `Settings`.
- Все поля `Settings` читаются из одноимённых переменных окружения в верхнем
  регистре. `moderator_password_hash` и `session_secret` обязательны для
  production hardening; отсутствующий в `Settings` параметр `web_base_url` не
  поддерживается.
- Проверенный режим Stage 1 требует `image_required=true` и `post_without_image_allowed=false`; сквозная публикация без изображения не реализована.
- `moderation_required` читается из окружения, но Stage 1 всегда применяет ручной moderation gate; отключение gate — `planned/future`.
- `on_moderation_timeout` в Stage 1 принимает только значение `skip`.

## 7. Этапы разработки, внедрения и критерии перехода

### Этап 1. Локальная реализация и тестирование

Цель этапа:

Построить и подтвердить работоспособность локального цикла:
`ingestion -> генерация общего поста -> web-модерация -> web-публикация -> фиксация в БД`.

Минимальные проверки:
- публичная лента доступна без авторизации;
- модераторские разделы закрыты авторизацией;
- `Daily brief` и логи промптов доступны только модератору;
- публичная мета-строка daily-поста содержит `post_date`, время публикации в
  `Europe/Moscow`, язык `RU` и подпись нейросетей `ИИ: <текстовая LLM>/<image-провайдер>`
  (например `ИИ: DeepSeek/YandexART`); дайджест помечается как воскресный и
  несёт ту же подпись;
- у каждой публичной карточки daily-поста и воскресного дайджеста справа в строке мета есть иконка «Поделиться» без текстовой подписи; ссылка открывает ту же неделю и ту же карточку через
  `?week={week_key}` и якорь `#post-{id}` / `#digest`, а не через логический `public_url`;
- `body_ru` — аналитический материал без мета-фраз вроде `Тема дня:`;
- scheduler публикует только после `approved` и не раньше `publish_time`;
- `/ops/publish-approved` может немедленно опубликовать approved-черновик как явный операционный override;
- публикация выполняется только при наличии изображения;
- в посте есть ссылки на статьи-источники; сразу видны не более трёх, остальные открываются из выпадающего списка.

### Этап 2. Развертывание в Yandex Cloud

Статус: deployment-конфигурация и автоматизация реализованы; фактическая
приёмка конкретной VM выполняется оператором по `docs/deployment/`.

Цель: перенести локально валидированный сервис в production-среду Yandex Cloud и подтвердить стабильную работу расписания, модерации и публикации web-ленты.

### Этап 3. Автоматизированный CI/CD

Статус: реализовано.

GitHub Actions запускает тесты и Docker smoke, публикует immutable image в GHCR
для `main`, разворачивает его на VM и загружает frontend на REG.RU. Yandex
Container Registry не используется.
