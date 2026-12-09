# Локальный Runbook и диагностика

Этот runbook описывает полный локальный цикл для `ai-news-web-service` Stage 1 MVP: подготовка окружения, запуск, проверка, диагностика и типовые сбои.

Значения по умолчанию:
- Web UI: `http://127.0.0.1:8000/`
- API: `http://127.0.0.1:8000`
- Токен модератора: `change-me-token` (`X-Moderator-Token`; замените вне локальной разработки)
- Планировщик: выключен (`SCHEDULER_ENABLED=false`)
- Локальная БД: `data/service.sqlite3` (SQLite)

---

## 1) Предварительные требования

Обязательно:
- Python `3.11+`
- `pip`
- `git`

Опционально (для контейнерного сценария):
- Docker Desktop (или Docker Engine)
- Docker Compose plugin (`docker compose`)

Быстрая проверка:

```bash
python --version
pip --version
docker --version
docker compose version
```

---

## 2) Подготовка проекта

Из корня репозитория:

```bash
cp .env.example .env
pip install -U pip
pip install .[dev]
```

Если команда `cp` недоступна в вашей оболочке (вариации терминалов Windows), создайте `.env` вручную на основе `.env.example`.

---

## 3) Настройка `.env` (минимум для локальной работы)

Сервис автоматически читает переменные из `.env` (через `pydantic-settings`).

Минимально рекомендуемые значения:

```dotenv
MODERATOR_LOGIN=moderator
MODERATOR_PASSWORD=stage1-demo
SESSION_COOKIE_NAME=ai_news_session
MODERATOR_TOKEN=change-me-token
SCHEDULER_ENABLED=false
SOURCE_PROVIDER=local
DAILY_TOPICS=["llm_and_agents","ai_in_business","ai_in_development","robotics_and_hardware","ai_regulation_and_security"]
TOPIC_KEYWORDS={"llm_and_agents":["llm","agent","copilot","gpt","claude","prompt","агент","агенты","агентов","ии-агент*","ai-агент*","агентн*","промпт*","нейросет*","языков* модел*"],"ai_in_business":["startup","funding","enterprise","productivity","рынок","рынк*","бизнес","бизнеса","бизнесу","бизнесе","стартап*","внедрен*","корпоративн*"],"ai_in_development":["open source","open-source","framework","model release","api","benchmark","sdk","фреймворк*","релиз*","открытый код","открытым кодом","открытого кода","разработчик*"],"robotics_and_hardware":["robot*","drone","chip","npu","gpu","edge ai","робот*","дрон","дроны","дронов","чип","чипы","чипов","железо","нейроморф*"],"ai_regulation_and_security":["safety","regulation","compliance","ethics","privacy","risk","регулирован*","этика","этики","этике","безопасност*","конфиденциальн*","риск*"]}
RSS_URLS=[]
GNEWS_API_KEY=
SQLITE_PATH=data/service.sqlite3
```

Пояснения:
- `MODERATOR_LOGIN` и `MODERATOR_PASSWORD` используются в `POST /api/auth/login`.
- `MODERATOR_TOKEN` — единый токен для всех canonical moderation endpoint'ов и legacy/ops-вызовов из скриптов через `X-Moderator-Token`. В командах ниже используется значение из `.env.example`: `change-me-token`.
- Cookie-сессии stateless: payload подписан `SESSION_SECRET`, хранится в HttpOnly
  cookie и истекает через `SESSION_TTL_MINUTES`. При неизменном секрете сессия
  переживает рестарт процесса; server-side session store отсутствует.
- `RSS_URLS` должен быть в корректном формате списка.
- `DAILY_TOPICS` и `TOPIC_KEYWORDS` должны быть корректным JSON (`topic_keywords` обязан содержать ключи для каждой темы из `daily_topics`).
- `SOURCE_PROVIDER=local` или `auto` при пустых `RSS_URLS` и `GNEWS_API_KEY` включает встроенный демо-корпус. Если заданы `RSS_URLS` или ключ GNews, collector забирает **текущие статьи** из лент даже при `local`/`auto`: заголовок, описание и permalink статьи, а не URL самой ленты.
- Ежедневный тематический отбор выполняется через LLM; при недоступности LLM используется fallback по ключевым словам, причина сохраняется в metadata драфта.
- `SOURCE_PROVIDER=auto` использует демо-корпус, только если одновременно пусты `RSS_URLS` и `GNEWS_API_KEY`. Если заданы ленты или ключ GNews, берутся живые материалы; `real` всегда ходит в сеть.
- `PUBLISH_TIME` должен быть в формате `HH:MM` (сутки `00:00`–`23:59`). Это посевное значение: модератор меняет время во вкладке **Контроль выпуска**, и сохранённое значение перекрывает переменную.
- `RU_RATIO + EN_RATIO` должно быть равно `1.0`.
- `IMAGE_REQUIRED=true` и `POST_WITHOUT_IMAGE_ALLOWED=false` лучше не менять, если не тестируете крайние случаи.

### 3.1 Профиль реальной внешней проверки (источники + доступность провайдеров)

Используйте этот профиль, если нужен максимально реалистичный локальный прогон с внешними источниками и реальными API-вызовами провайдеров.

```dotenv
MODERATOR_LOGIN=moderator
MODERATOR_PASSWORD=stage1-demo
SESSION_COOKIE_NAME=ai_news_session
MODERATOR_TOKEN=change-me-token
RSS_URLS=["https://techcrunch.com/category/artificial-intelligence/feed/","https://venturebeat.com/category/ai/feed/","https://www.technologyreview.com/topic/artificial-intelligence/feed/","https://rss.arxiv.org/rss/cs.ai","https://openai.com/news/rss.xml","https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru","https://habr.com/ru/rss/flows/ai_and_ml/articles/?fl=ru","https://habr.com/ru/rss/hubs/machine_learning/articles/?fl=ru","https://nplus1.ru/rss"]
GNEWS_API_KEY=<REAL_GNEWS_API_KEY>
DEEPSEEK_API_KEY=<REAL_DEEPSEEK_API_KEY>
GIGACHAT_API_KEY=<REAL_GIGACHAT_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_API_KEY=<REAL_YANDEX_ART_API_KEY_OR_GATEWAY_TOKEN>
YANDEX_ART_FOLDER_ID=<REAL_YANDEX_FOLDER_ID>
SOURCE_PROVIDER=real
CONTENT_PROVIDER=auto
IMAGE_PROVIDER=auto
SCHEDULER_ENABLED=true
```

Канонический sample live RSS (тот же список, что в закомментированном примере `.env.example`). Для разовых smoke-проверок допустимы меньшие наборы, но этот список — общий reference для real-профиля.

Важно:
- Источники подчиняются точному правилу `SOURCE_PROVIDER=auto` выше; поведение `auto` для текста и изображений зависит от их credentials.
- `CONTENT_PROVIDER=auto` сначала использует DeepSeek, затем GigaChat, затем локальный fallback.
- `IMAGE_PROVIDER=auto` выбирает Alice AI ART при наличии ключа и каталога; ошибка внешней генерации не подменяется локальной заглушкой.
- Публикуемая статья укладывается в диапазон длины, под который написана: владельца («Контроль выпуска» → «Объём статьи»), разовый из «Сгенерировать сейчас», иначе `POST_BODY_MIN_CHARS`–`POST_BODY_MAX_CHARS`, по умолчанию 900–1400 символов (`openspec/changes/post-body-length-range-v1`); источники выводятся нумерованным блоком, где заголовок статьи является гиперссылкой на permalink. Сразу видны первые три источника, остальные — в выпадающем списке; API отдаёт полный список.
- Служебные Markdown-маркеры модели удаляются до сохранения; web-UI безопасно формирует абзацы и короткие подзаголовки без отображения `**`, `__`, `#` и backticks.
- Вёрстка текста восстанавливается до сохранения: `normalize_structure()` отделяет подзаголовок от приклеенного к нему абзаца, превращает пункты списка в отдельные блоки и вытаскивает строку `Что это значит для индустрии:` из предложения, которое её проглотило. Функция только переносит границы блоков и не переписывает текст.
- Обязательная Alice AI ART-цепочка: `body_ru -> отдельный вызов DeepSeek/GigaChat для image prompt -> ограничение итогового positive prompt до 500 символов -> Alice AI ART`. Реализация выполняет второй вызов по полному тексту статьи; smoke-check должен зафиксировать оба text-LLM вызова и prompt, переданный Alice AI ART. Локальный prompt используется только offline image provider.
- Реальная публикация в локальном контуре означает: драфт прошёл approve и publish, после чего виден в `GET /feed` и на локальном веб-сайте.

### 3.2 Smoke-check реальных провайдеров (вне app-stub)

Выполняйте проверки на той же машине, где запущены локальные app/web.

DeepSeek (chat completion):

```bash
curl -sS https://api.deepseek.com/v1/chat/completions \
  -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-flash","messages":[{"role":"user","content":"Return exactly: OK-DEEPSEEK"}],"temperature":0}'
```

GigaChat (chat completion):

`curl` проверяет цепочку и может упасть там, где сервис проходит: OAuth и chat
GigaChat при отсутствии НУЦ Минцифры повторяются без проверки. Для проверки,
совпадающей с приложением, используйте `python -m scripts.check_sources`.

```bash
curl -sS https://api.giga.chat/v1/chat/completions \
  -H "Authorization: Bearer <GIGACHAT_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"model":"GigaChat-2-Max","messages":[{"role":"user","content":"Return exactly: OK-GIGACHAT"}],"temperature":0}'
```

Alice AI ART (синхронная генерация изображения):
- задайте `YANDEX_ART_FOLDER_ID`: это половина URI `art://<folder>/<model>`, без него `IMAGE_PROVIDER=auto` откатывается на `local`;
- оставьте `YANDEX_ART_MODEL=aliceai-image-art-3.0`. Yandex отключил старую модель и асинхронный API `imageGenerationAsync` + `Operation` 07.09.2026; `.env`, написанный до миграции, всё ещё фиксирует `yandex-art/latest` и требует правки — переменная молча перекрывает значение по умолчанию из кода, поэтому ошибка проявится только отказом обложек;
- проверьте контракт, не генерируя черновик: `python scripts/check_sources.py` отправляет ровно тот же запрос, что и сервис, и печатает эндпоинт, модель и размер полученного изображения. `404` означает неверный `YANDEX_ART_IMAGES_URL`, `400` называет проблемное поле;
- затем выполните один запрос через app-flow (секция 7) и проверьте `image_url` в БД/ленте. Байты обложки уходят в `post_images`; в строке материала лежит `/api/images/<id>`, а в ответе API ссылка становится абсолютной. Alice AI ART возвращает JPEG — это и записано в `media_type`. Legacy-черновик без `image_url` автоматически восстанавливается при следующем approve/publish; причина неуспешной попытки сохраняется в `metadata_json.image_generation_error` и показывается модератору;
- выбирать режим больше нечем: асинхронный контракт удалён, `YANDEX_ART_API_MODE` не читается.

### 3.3 Настройка планировщика для полноценного локального прогона

Включите планировщик в `.env`:

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_INTERVAL_SECONDS=30
SCHEDULER_AUTO_PUBLISH_APPROVED=true
```

Поведение:
- Приложение использует собственный внутрипроцессный `SchedulerRuntime`: daemon-thread вызывает `run_scheduler_tick()` с заданным интервалом. Это не APScheduler; durable/distributed job storage отсутствует.
- Окно подготовки черновика открывается в `PUBLISH_TIME` минус `DRAFT_LEAD_TIME_HOURS` (с ограничением снизу на `00:00` того же дня). До него tick возвращает `waiting_draft_window` и поле `draft_window_opens_at`. Внутри окна tick создаёт/использует daily-драфт и возвращает `daily_draft_prepared` вместе с `state` черновика; публикация по-прежнему ждёт `PUBLISH_TIME`. Чтобы подготовить черновик ещё раньше, нажмите **Generate today's draft** в очереди модератора или вызовите `POST /api/moderation/generate`; планировщик затем переиспользует этот черновик и не создаёт второй.
- **Generate today's draft** можно вызывать повторно: наличие черновика не блокирует генерацию. Каждый запуск заново опрашивает источники и дописывает новую версию (`parent_draft_id` — заменённый черновик, `regenerate_attempts` + 1). Предыдущая версия переходит в `superseded` только после того, как новая сохранена, и остаётся доступной через `reopen`, поэтому упавшая генерация не ломает текущий черновик. Если image-провайдер не ответил, новая версия наследует обложку предыдущей (`metadata_json.image_fallback = inherited_parent_cover`).
- У черновика, подготовленного до `PUBLISH_TIME`, `moderation_deadline_at` равен моменту публикации, а не `created_at + MODERATION_SLA_MINUTES`: ранняя подготовка не должна «просрочить» черновик за часы до публикации. Черновик, созданный в момент или после `PUBLISH_TIME`, сохраняет полное окно SLA.
- Пн-Пт: планировщик создаёт/использует daily-драфт с момента открытия окна, а в момент или после publish time при `SCHEDULER_AUTO_PUBLISH_APPROVED=true` публикует его после `approved`.
- Назначенный модератором момент публикации отменяет `PUBLISH_TIME` для своего черновика. Задаётся в блоке **Редакция -> Время публикации** или вызовом `POST /api/moderation/{draft_id}/schedule` (`{"publish_at":"2026-09-02T18:45"}`, локальное время в `TIMEZONE`). До наступления момента tick возвращает `waiting_manual_publish_time` и ничего не публикует; в момент или позже — публикует и возвращает `scheduled_published`. Наступившие моменты исполняются до применения календарных правил, поэтому запланированный пост выходит и в субботу. **Отменить план** (`/unschedule`) возвращает черновик к календарному правилу; публикация, `reject`, `reopen` и `regenerate` снимают момент сами.
- Сб: генерации нет. Одобренный ручной субботний черновик tick публикует в момент или после `PUBLISH_TIME`, как обычный пост будня (`daily_published`; до этого часа — `waiting_publish_time`). Назначенный модератором момент и здесь имеет приоритет над `PUBLISH_TIME`. Без одобренного черновика день остаётся `skip_day`.
- В момент или после `PUBLISH_TIME` tick публикует **одобренную** версию дня, даже если она не последняя (модератор вернул в работу и одобрил старую версию, а более новая ещё ждёт модерации). Новая версия при этом не трогается.
- Вс: собирается digest по окну Пн-Сб этой недели со стартовым состоянием `awaiting_moderation/unpublished`. В `week_key` сохраняется ISO-дата воскресенья. При настроенных DeepSeek/GigaChat `body_ru` — это сгенерированный моделью обзор опубликованных постов недели; offline-провайдер сохраняет детерминированную сборку тел постов. Оба варианта начинаются одной строкой `Недельный дайджест: <название>` (название выведено из текстов постов); она же — заголовок карточки, а сама неделя уходит в подзаголовок (`window_start`/`window_end` в public API). У дайджеста есть собственная обложка в `weekly_summaries.image_url`; если провайдер изображений не ответил при первой сборке, дайджест сохраняет текст и берёт обложку самого свежего публичного поста недели (`metadata_json.image_fallback = inherited_post_cover`, причина — в `image_generation_error`; кабинет показывает пояснение рядом с **Обновить обложку**). `digest_generation_failed` с причиной tick возвращает только для недели, у постов которой обложек нет вовсе. В public API он появляется только после **Approve** и **Publish**, после чего `week_key` ставит его выше daily-постов недели.
- Если генерация упала (чаще всего это ошибка провайдера на обязательной обложке), строка черновика не создаётся. Tick возвращает `daily_generation_failed` с причиной от провайдера, та же причина отдаётся в поле `last_error` и в упавшей стадии `scheduler` через `GET /api/pipeline/status/latest`. Причина хранится только в памяти процесса и теряется при рестарте.
- Напоминания о модерации выводятся только в stdout процесса.
- Связь weekday→topic задаётся планом тематик владельца (см. 7.8). Пока администратор не сохранил свой план, она выводится из `.env`: Пн-Пт используют `DAILY_TOPICS[0]`—`[4]`; у модератора без сохранённого плана тем нет, и черновик дня не собирается. Ручной субботний пост берёт тему пятницы, так как индекс дня ограничен количеством дней расписания.
- **Generate today's draft** в субботу сначала возвращает `409 daily post is not scheduled`. UI запрашивает подтверждение и повторяет вызов с `{"allow_skipped_day": true}`, что создаёт ручной внеплановый черновик с `metadata_json.manual_day_post="true"`. Воскресенье остаётся за дайджестом и флаг не принимает.

### 3.4 Ожидаемый вид local-демо в веб-UI

Локальный профиль по умолчанию (`SOURCE_PROVIDER=local` или `auto` при пустых RSS/GNews, `CONTENT_PROVIDER=auto` без ключей text LLM, `IMAGE_PROVIDER=auto` без Alice AI ART) должен выглядеть как ежедневный обзор, а не как дамп source collector.

После `POST /ops/ingest` → approve → `POST /ops/publish-approved` (или tick планировщика после approve) публичная лента должна показывать:
- русскоязычный заголовок вида `<тема дня>: <факт или вопрос>` (первая строка `body_ru`), без мета-фразы `Тема дня:` и без `RSS item from ...`; название рубрики стоит в этой строке ровно один раз — `ИИ в городской среде: Технологии: ИИ в городской среде` считается дефектом заголовка;
- аналитический `body_ru` по **содержанию текущих статей** (заголовок + описание из RSS/GNews), свёрстанный блоками через пустую строку: строка-заголовок, вводный абзац, 2–4 блока с подзаголовком отдельной строкой и двоеточием в конце, затем блок `Что это значит для индустрии:` и абзац вывода — не сплошное полотно и не нумерованный список URL лент;
- мета-строку вида `2026-09-06 · 08:30 · RU` — дата, время публикации и код показанной локали, без имён нейросетей; с offline-провайдерами (оба `local`) строки раскрытия ИИ у карточки нет, а текст или обложка модели завершают карточку этой строкой после источников (`ai-content-disclosure-v1`);
- нумерованный блок `Source articles` с уникальными заголовками-гиперссылками на актуальные permalink статей, без повторов и без отображаемых сырых URL; сразу видны первые три ссылки, остальные скрыты под «Ещё N источников»;
- видимую обложку (inline SVG для offline image provider), отдаваемую по `/api/images/<id>`.

После входа модератора виджет `Daily brief` заполняется из metadata последнего драфта через `GET /api/pipeline/status/latest`:
- **Topic** — подпись темы, например `LLM и агенты`, а не `n/a` и не первая строка `body_ru`;
- **Sources** — `RSS: N · GNews: M · Selected: K`;
- **Language quota** — доли, под которые собран материал, плюс `met` или `fallback`,
  а при отклонении — сколько карточек каждого языка запрошено и сколько нашлось;
  рядом — `selected` / `pool` / `feed` RU/EN, чтобы отличить сломанный split от пустого RU-пула;
- **Moderation** — фактический статус драфта (`Awaiting decision`, `Published` и т.д.).

Также модератору доступны логи промптов генерации:
- в кабинете модератора для выбранного черновика;
- в разделе pipeline для последнего черновика;
- через `GET /api/moderation/{draft_id}/prompts` и поле `prompt_logs` в pending/pipeline ответах.

Опубликованные строки сохраняются с `visibility=public|unpublished|hidden`. Публикация или восстановление поста автоматически снимает с публикации другой public-пост той же даты. Публичные API и прямые ссылки отдают только `public`.

---

## 4) Сценарий запуска A: локальный Python-процесс (рекомендуется для разработки)

Запуск API с autoreload:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Ожидаемый результат старта:
- Uvicorn запускается без ошибок валидации `Settings`.
- Файл `data/service.sqlite3` создаётся автоматически, если отсутствует.
- Схема таблиц создаётся при старте.
- Web UI доступен по адресу `http://127.0.0.1:8000/` (бренд **AI News Desk**).
  Гость видит публичную ленту без полей логина. Кабинет открывается ссылкой
  **Вход для редакции** в подвале или якорем `/#desk`
  в диалоге логином и паролем из `.env` (по умолчанию `moderator` / `stage1-demo`;
  это посев первой учётной записи, дальше пароль меняется в кабинете).
  В поле пароля справа есть кнопка показа введённых символов.

Остановка: `Ctrl+C`.

---

## 5) Сценарий запуска B: Docker Compose

Сборка и запуск:

```bash
docker compose up --build -d
docker compose logs -f ai-news-web-service
```

Остановка:

```bash
docker compose down
```

Проверка персистентности БД:
1. Запустите контейнер и один раз обратитесь к API.
2. Остановите контейнер: `docker compose down`.
3. Убедитесь, что файл `data/service.sqlite3` существует на хосте.
4. Поднимите контейнер снова: `docker compose up -d`.
5. Убедитесь, что состояние БД сохранилось.

---

## 6) Smoke-проверки API

Полный canonical API:
- public: `GET /api/public/weeks/current`, `GET /api/public/weeks/{week_key}`, `GET /api/public/posts/latest`, `GET /api/public/posts/{post_id}`, `GET /api/public/digest/latest`, `GET /api/public/digest/{week_key}`;
- auth: `GET /api/auth/session`, `POST /api/auth/login`, `POST /api/auth/logout`;
- moderation: `POST /api/moderation/generate`, `GET /api/moderation/dates`, `GET /api/moderation/pending[?date=YYYY-MM-DD]`, `GET /api/moderation/publications[?date=YYYY-MM-DD]`, `GET /api/moderation/{draft_id}/events`, `GET /api/moderation/{draft_id}/prompts`, `POST /api/moderation/{draft_id}/approve`, `/reject`, `/regenerate`, `/regenerate-image`, `/reopen`, `/publish`, `/unpublish`, `/hide`, `/restore`;
- модерация дайджеста: `GET /api/moderation/digests`, `POST /api/moderation/digests/{week_key}/approve`, `/publish`, `/reject`, `/unpublish`, `/hide`, `/restore`, `/reopen`, `/regenerate`, `/regenerate-image`;
- pipeline: `GET /api/pipeline/status/latest`, `GET /api/pipeline/status/{run_id}`.

Текущее ограничение pipeline: маршрут `{run_id}` возвращает переданный ID, но восстанавливает стадии по самому новому драфту. Stage 1 не сохраняет pipeline runs и не ищет статус по run ID.

Compatibility/ops-маршруты: `GET /feed`, `GET /moderation/drafts`, `GET /moderation/events/{draft_id}`, `POST /moderation/decision`, `POST /ops/ingest`, `POST /ops/publish-approved`, `POST /ops/scheduler/tick`.

### 6.0 Доступность Web UI

```bash
curl -i http://127.0.0.1:8000/
```

Ожидаемо: `200 OK` и HTML с брендом **AI News Desk**, диалогом `authDialog` и без полей логина в шапке. Favicon: `/icon-192.png` (PNG 192×192 для поисковой выдачи), `/favicon.ico` (32×32).

### 6.1 Базовая доступность

```bash
curl -i http://127.0.0.1:8000/api/public/posts/latest
```

Ожидаемо: `200 OK` и JSON с полем `item`.

### 6.2 Проверка авторизации и moderation endpoint

Сначала логин:

```bash
curl -i -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -c cookies.txt \
  -d '{"login":"moderator","password":"stage1-demo"}'
```

Ожидаемо: `200 OK` и установленная cookie-сессия.

Без авторизации (ожидается отказ):

```bash
curl -i -X POST http://127.0.0.1:8000/api/moderation/non-existent/approve \
  -H "Content-Type: application/json" \
  -d '{"request_id":"req-1"}'
```

Ожидаемо: `401 Unauthorized`.

С cookie-сессией:

```bash
curl -i -X POST http://127.0.0.1:8000/api/moderation/non-existent/approve \
  -H "Content-Type: application/json" \
  -b cookies.txt \
  -d '{"request_id":"req-2"}'
```

Ожидаемо: `400` с `draft not found` (значит авторизация и сессия работают корректно).

### 6.3 Ops-endpoint'ы (ручной триггер для реального прогона)

Создание сегодняшнего запланированного daily-драфта по требованию, не дожидаясь `PUBLISH_TIME`:

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/generate \
  -H "X-Moderator-Token: change-me-token"
```

Ожидаемо: `200` с `draft_id`, `state=awaiting_moderation` и `post_date` в текущей дате сервисного
часового пояса. Повторный вызов на ту же дату разрешён и тоже возвращает `200`: в ответе появляется
`previous_draft_id`, новый драфт становится текущей версией дня, а предыдущий переходит в
`superseded` и остаётся доступным для `reopen`. `409` означает, что дата приходится на
субботу/воскресенье, для которых daily-поста по расписанию нет. `400` возвращает ошибку провайдера,
из-за которой генерация остановилась; в этом случае ранее созданный драфт остаётся текущим.

Только для субботы: создать ручной внеплановый пост, который модератор решил выпустить.

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/generate \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" \
  -d '{"allow_skipped_day": true}'
```

Ожидаемо: `200` с `manual_day_post=true`. После одобрения tick в момент или после `PUBLISH_TIME`
публикует черновик (`daily_published`); до этого часа он возвращает `waiting_publish_time`, а без
одобренного черновика — `skip_day`. `POST /api/moderation/{draft_id}/publish` по-прежнему публикует
сразу. В воскресенье флаг ничего не меняет: день остаётся за дайджестом, вызов возвращает `409`.

Перегенерация только обложки черновика без изменения согласованного текста:

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/$DRAFT_ID/regenerate-image" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" \
  -d '{"request_id":"manual-cover-1"}'
```

Ожидаемо: `200` с новым `image_url` и неизменным `state`. Ошибка провайдера возвращает `400` с
причиной и оставляет прежнюю обложку.

Пересборка воскресного дайджеста или только его обложки:

```bash
curl -sS "http://127.0.0.1:8000/api/moderation/digests" -H "X-Moderator-Token: change-me-token"
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/digests/2026-08-09/regenerate" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" -d '{"request_id":"manual-digest-1"}'
curl -sS -X POST "http://127.0.0.1:8000/api/moderation/digests/2026-08-09/regenerate-image" \
  -H "X-Moderator-Token: change-me-token" \
  -H "Content-Type: application/json" -d '{"request_id":"manual-digest-cover-1"}'
```

Ожидаемо: `200` с пересобранным дайджестом в `item`,
`state=awaiting_moderation` и `visibility=unpublished`. Чтобы показать его на
сайте, вызовите для того же prefix сначала `/approve`, затем `/publish`.
Действия `/reject`, `/unpublish`, `/hide`, `/restore`, `/reopen` следуют той же
state/visibility-логике, что daily-пост. `422` — `week_key` не воскресенье,
`409` — действие недоступно или на неделе нет публичных постов, `404` —
дайджест за эту неделю ещё не создан.

Создание незапланированного драфта из реальных источников через compatibility-endpoint:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: change-me-token"
```

Ручной запуск одного scheduler tick:

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/scheduler/tick \
  -H "X-Moderator-Token: change-me-token"
```

---

## 7) Сквозной локальный сценарий с реальными источниками и реальной публикацией (ingest -> moderate -> publish -> feed)

Эта секция проверяет явный operations-flow. `POST /ops/ingest` создаёт незапланированный draft (поле `scheduled_post_date` пустое), поэтому scheduler lookup не опубликует его; используйте вместе с немедленным override `/ops/publish-approved` ниже. Scheduler-only публикация проверяется отдельным сценарием в `docs/manual-scenarios-checklist.md`.

### 7.1 Создание драфта из источников

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/ingest \
  -H "X-Moderator-Token: change-me-token"
```

Ожидаемо:
- В ответе присутствует `draft_id`.
- Состояние: `awaiting_moderation`.

Сохраните `draft_id` для следующих шагов.

### 7.2 Approve драфта через API

```bash
curl -sS -X POST http://127.0.0.1:8000/api/moderation/<DRAFT_ID>/approve \
  -H "Content-Type: application/json" \
  -b cookies.txt \
  -d '{"request_id":"req-approve-1"}'
```

Ожидаемое состояние в ответе: `approved`.

### 7.3 Публикация approved драфта

**Ручной локальный override:** `/ops/publish-approved` публикует approved-драфт немедленно и не проверяет `PUBLISH_TIME`. Используйте его только для явной локальной/операционной проверки; штатный путь публикует через tick в момент или после publish time.

```bash
curl -sS -X POST http://127.0.0.1:8000/ops/publish-approved \
  -H "Content-Type: application/json" \
  -H "X-Moderator-Token: change-me-token" \
  -d '{"draft_id":"<DRAFT_ID>"}'
```

Ожидаемо: в ответе состояние `published`.

### 7.4 Проверка в публичной ленте

```bash
curl -sS http://127.0.0.1:8000/api/public/posts/latest
```

Ожидаемо: поле `item` содержит новый пост с `body_ru` и `image_url`.

### 7.5 Проверка публикации на локальном веб-сайте

Откройте `http://127.0.0.1:8000/` и убедитесь, что тот же пост виден не только через API.

Минимальная проверка:
1. Обновите страницу после шага 7.4.
2. Убедитесь, что текст опубликованного поста отображается.
3. Убедитесь, что ссылки на источники и изображение отрисованы.
4. На карточке daily-поста и, если есть, воскресного дайджеста нажмите иконку **Поделиться** справа в строке мета (текста на кнопке нет; на десктопе копируется ссылка, toast подтверждает). Вставьте URL в новую вкладку: должна открыться та же неделя и та же карточка (`?week=` и `#post-{id}` / `#digest`), а не путь `/news/...`.
5. Если UI и `/feed` расходятся, сохраните оба вывода и считайте это регрессией публикации.
6. Для этого сценария с реальными провайдерами убедитесь, что текст не является локальным шаблоном с мета-фразой `Тема дня:`, а у сохранённой обложки в `post_images` media type `image/jpeg`, а не `image/svg+xml` офлайн-провайдера.

### 7.6 Проверки модерации через встроенный UI

1. Выполните login в UI логином и паролем из `.env`.
2. Откройте вкладку **Editorial desk** и загрузите `awaiting_moderation` драфты.
3. Выберите драфт и выполните `Approve`/`Reject`/`Regenerate`.
4. Убедитесь, что состояние и история модерации обновляются и в UI, и через API.

`regenerate` без лимита создаёт новый вариант текста и источников и запрашивает новую обложку. Он использует только сохранённый корпус новостей за исходный календарный день в timezone сервиса и явно завершается ошибкой при пустом корпусе. При временной ошибке image provider новый draft наследует существующую обложку родителя и сохраняет причину в metadata; если наследовать нечего, UI показывает фактическую ошибку provider. Исходный draft становится `superseded` только после успешного создания дочернего. `regenerate_image` — узкий вариант: он сохраняет `draft_id`, `body_ru` и `source_links` и перезапускает только image-флоу, поэтому обложку можно заменить без повторной модерации текста; при ошибке остаётся прежняя обложка. Ручные publish-now, unpublish, hide, restore и reopen не зависят от scheduler, `publish_time` или SLA.

### 7.7 Выбор нейросетей генерации в кабинете

1. Войдите в кабинет и откройте вкладку **Editorial desk**: блок `Нейросети
   генерации` находится вверху правой колонки, над кнопкой **Generate today's draft**.
2. Выберите LLM для текста (`Auto|DeepSeek|GigaChat|Local`) и провайдера обложки
   (`Auto|Alice AI ART|Local`), нажмите `Сохранить выбор`.
3. Провайдер без настроенного API-ключа помечен `— ключ не настроен` и недоступен
   для выбора; прямой API-вызов с ним возвращает `409`. Для `yandexart`
   дополнительно нужен `YANDEX_ART_FOLDER_ID`.
4. Проверьте через API:

```bash
curl -sS "$BASE_URL/api/moderation/providers" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/providers"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"content_provider":"deepseek","image_provider":"yandexart"}'
```

5. Сгенерируйте черновик и опубликуйте его: публичные карточки поста и
   дайджеста кончаются строкой «Текст и обложка подготовлены с помощью ИИ и
   могут содержать неточности» после источников, а карточка черновика в
   кабинете называет сети (`DeepSeek/Alice AI ART`).

Выбор хранится в таблице `runtime_settings` и переживает рестарт процесса; он
имеет приоритет над `CONTENT_PROVIDER`/`IMAGE_PROVIDER` из `.env`, а значение
`Auto` снимает override. Выбор применяется к следующей генерации (ручная
генерация черновика, `regenerate`, `regenerate_image`, пересборка дайджеста,
scheduler tick) и не переписывает уже созданные публикации. В метаданных
сохраняется фактически сработавший провайдер: если выбранный LLM недоступен и
сработал local fallback, подпись будет `Local`.

---

### 7.8 План тематик недели

1. Войдите в кабинет и откройте вкладку **Тематики**. Слева — справочник рубрик,
   справа — расписание недели Пн-Пт.
2. Переименуйте рубрику, поправьте её ключевые слова или нажмите
   `Добавить тему`. Идентификатор — не поле, а строка текста рядом с «Удалить»:
   кабинет выводит его из русского названия. Новое русское название сохранённой
   рубрики — новая рубрика с новым идентификатором (строка «Новое название — новая
   тема…»), дни недели переходят на неё, а материалы прежней остаются в архиве под
   прежним идентификатором (решение 13, change `topic-rename-new-entity-v1`).
   Возврат прежнего названия до сохранения возвращает прежний идентификатор; правка
   только английского названия или ключевых слов его не меняет.
3. Ключевые слова определяют, какие источники попадут в пост: материал без
   упоминания темы не цитируется. Если за день таких материалов меньше
   `TOPIC_SELECTION_MIN_ITEMS`, пул добирается только до этого минимума и только
   другими AI-материалами. Причина короткого отбора видна в сводке дня рядом со
   счётчиками источников.
4. Назначьте рубрики на дни недели и нажмите `Сохранить план`.
5. Проверьте через API:

```bash
curl -sS "$BASE_URL/api/moderation/topics" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/topics"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"topics":[{"slug":"ai_ethics","label_ru":"Этика ИИ","label_en":"AI ethics","keywords":["ethics","bias"]}],"schedule":{"0":"ai_ethics","1":"ai_ethics","2":"ai_ethics","3":"ai_ethics","4":"ai_ethics"}}'
```

6. Сгенерируйте черновик на назначенный день: в карточке материала будет новая
   тема, а в логах промптов (блок `topic_selection`) — её название и ключевые слова.
   Убедитесь, что каждый источник в готовом посте относится к теме.

План хранится у каждого владельца отдельно — таблица `account_settings`, ключ
`topic_plan` — и переживает рестарт процесса. Сохранённая редакция действует для всех последующих недель,
пока модератор её не изменит: еженедельно подтверждать тематики не нужно.
Изменение применяется к следующей генерации — уже созданный материал сохраняет
тему, названия и ключевые слова, записанные в его `metadata_json`, поэтому
переименование рубрики не переписывает архив. Перегенерация, раунды редактуры и
обложка уже созданного черновика идут под его рубрикой (правило —
`topic-rename-new-entity-v1/design.md`).

Пока администратор ничего не сохранил, его план выводится из `DAILY_TOPICS` и
`TOPIC_KEYWORDS`, и поведение сервиса совпадает с прежним. Кнопка
`Вернуть из конфигурации` (`POST /api/moderation/topics/reset`) есть только у него:
она удаляет сохранённый план и возвращает к этим значениям. Суббота повторяет тему
пятницы, воскресенье занято недельным дайджестом.

Модератор начинает с пустого плана (решение 14, change
`moderator-empty-topic-plan-v1`). Чтобы проверить это локально, войдите
модератором, заведённым после первого старта:

1. Во вкладке **Тематики** — подсказка «План пуст…» и кнопка
   `Взять темы из шаблона`; `Вернуть из конфигурации` нет.
2. `Собрать черновик дня` отвечает сообщением «В плане нет ни одной темы…»
   (`409 topic_plan_empty`) — источники не опрашиваются, строки в «Расходах» нет.
   Включить `Автовыпуск по расписанию` нельзя с тем же сообщением.
3. `Взять темы из шаблона` заполняет форму темами `.env`; `Сохранить план` —
   и черновик дня собирается, автовыпуск включается.

Модератор, заведённый до первого старта версии с этим правилом, получает темы
`.env` своим планом один раз (подпись «План сохранил system:configuration, …»,
отметка `runtime_settings.topic_plan_moderators_seeded`).

---

### 7.9 Дополнительные циклы редактуры

1. Откройте вкладку **Редакция** и выберите материал.
2. В блоке `Дополнительные циклы` укажите, сколько циклов потратить (1–5), и нажмите
   `Прогнать ещё раз`. Число — верхняя граница: цикл остановится раньше, если
   редактор одобрит текст.
3. Дождитесь итога в строке под кнопкой: сколько циклов пройдено, вердикт редактора,
   переписан текст или оставлен как есть.
4. Проверьте через API:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/review"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"rounds":3}'
```

5. Откройте логи промптов черновика: в каждом раунде — записи `editorial_review` и
   `editorial_fact_check` с номером раунда, а при правке — `editorial_revision`; панель
   проверки показывает те же раунды в ленте «Цепочка проверки».

Циклы идут по сохранённому тексту и сверяются с теми источниками, из которых материал
был написан: список источников и обложка не меняются. Изменённый русский текст тянет за
собой английскую версию; если перевод не удался, редактура всё равно сохраняется, а в
ответе приходит `translation_error`.

Прогон требует провайдера с редактором. На `local` и при `EDITORIAL_REVIEW_ENABLED=false`
запрос отклоняется с `409` — молчаливый возврат исходного текста читался бы как
пройденное ревью. Каждый запуск пишется в историю решений как `review`, а суммарное
число ручных циклов копится в `metadata_json.editorial_review_manual_cycles`.

Тот же блок есть во вкладке **Недельный дайджест**: дайджест сверяется с постами недели,
из которых собран.

---

### 7.9a Правки модератора в черновике

Всё, что описано в 7.9, — это просьба к машине попробовать ещё раз. Эта карточка про
обратное: модератор уже знает, что не так, и говорит это прямо.

1. Откройте **Editorial desk**, выберите черновик и найдите карточку `Правки черновика`.
   Поля заполняются из черновика: русский текст, английский текст, под каждым — сноска
   издания, рекомендации по тексту, рекомендации по обложке и промпт изображения. В поле промпта показывается
   *ваш* промпт, а не тот, что написала модель, — модельный виден в галерее ниже.
2. Правьте любые из них. `Сохранить правки` неактивна, пока поле, чекбокс или выбранная
   обложка не отличаются от последнего сохранённого снимка; после успешного сохранения
   без новых отличий она снова неактивна. Она отправляет только изменённые поля: текст, к
   которому вы не притрагивались, остаётся как есть, а очищенная рекомендация
   отзывается. `Вернуть сохранённое` возвращает поля и обложку к тому, что хранит сервер.
   После сохранения заголовок над обложкой занимает ширину карточки, как у постов в
   **Public feed**, а не собирается в узкую колонку слева.
3. Галочка `Прогнать по workflow: писатель -> редактор -> фактчекер` отправляет
   сохранённый текст в цикл; число циклов берётся из карточки `Дополнительные циклы`
   выше. Галочка `Пересобрать обложку` перегенерирует обложку по только что сохранённым
   рекомендациям и промпту. Обе выполняются **после** сохранения текста.
4. То же самое через API:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/edit"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"body_ru":"Технологии: свой заголовок\n\nСвой текст.","text_guidance":"убрать оценочные формулировки","run_review":true,"rounds":1}'
```

Ответ остаётся `200`, даже если генерация после сохранения не удалась: тогда `ok` равен
`false`, а причина лежит в `review_error`, `translation_error` или `image_error`.
Набранный вами текст уже сохранён — потерять его из-за упавшего провайдера было бы хуже,
чем сама ошибка. Повторить только генерацию можно кнопками `review` и
`regenerate-image`.

Текст, набранный руками, сохраняется дословно: без добивки до `POST_BODY_MIN_CHARS` и
без ремонта структуры. Сохранённый вердикт `editorial_review_*` удаляется — он описывал
другой текст, — а английская редакция пересобирается, если вы не передали её сами.

Рекомендации и промпт живут дольше одного запроса. Они лежат в `metadata_json` как
`moderator_text_guidance`, `moderator_image_guidance` и `moderator_image_prompt`, и
действуют при каждой следующей редактуре и пересборке обложки этого черновика — в том
числе запущенной обычными кнопками, — пока вы не очистите поле. `regenerate` создаёт
новый черновик и эти инструкции не переносит.

Проверить сохранённое:

```bash
python -c "import sqlite3,json;c=sqlite3.connect('data/service.sqlite3');c.row_factory=sqlite3.Row;r=c.execute('SELECT metadata_json FROM post_drafts ORDER BY created_at DESC LIMIT 1').fetchone();m=json.loads(r['metadata_json']);print({k:v for k,v in m.items() if k.startswith('moderator_') or k.startswith('manual_edit')})"
```

Каждое сохранение попадает в историю решений как `edit`. Действие доступно там же, где
`review`, включая опубликованный пост. Та же карточка есть во вкладке **Недельный дайджест**:
пять полей и галерея обложек стоят между generation и дополнительными циклами, сохранения
идут в `POST /api/moderation/digests/{week_key}/edit`, инструкции живут в
`weekly_summaries.metadata_json`.

### 7.9b Обложки, сгенерированные для поста

Под формой правок консоль показывает все обложки, которые когда-либо генерировались для
этого поста, от свежей к старой, с промптом каждой и указанием, кто этот промпт написал:
модель (`llm`), модератор (`moderator`) или офлайн-шаблон (`local`). Четвёртое значение,
`inherited`, помечает обложку, которую пост не заказывал: если `regenerate` не смог
получить свежую, он оставляет родительскую, и она привязывается к новому черновику тоже
— именно её увидят читатели. Промпт такой обложки принадлежит тексту родителя, а не
этому. Кнопка
`Взять промпт` переносит его в поле редактирования — в этом и смысл галереи: неудачная
обложка это промпт, который можно прочитать и исправить, а не повод жать regenerate ещё
раз.

У каждой обложки, кроме действующей, есть кнопка **Сделать обложкой**. Клик по карточке
(или по кнопке) сразу меняет превью над формой и бейдж в галерее — без перезагрузки и
без перехода на другой черновик. Кнопка **Сохранить правки** становится активной.
На сервер выбор ещё не уходит.

**Сохранить правки** фиксирует выбор. Тогда консоль вызывает:

```bash
curl -sS -X POST "$BASE_URL/api/moderation/$DRAFT_ID/select-image"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"image_id":42}'
```

Провайдер при этом не вызывается: байты лежат в базе с момента генерации, и переключение
это перестановка ссылки. Заменяемая обложка остаётся в списке, поэтому вернуться можно
тем же действием. После сохранения проверьте, что значок `Сейчас на посте` стоит на
выбранной карточке, что **Сохранить правки** неактивна до следующей правки, а
опубликованный пост показывает новую обложку без повторного согласования. Approve /
Publish / Regenerate на том же черновике сначала сохраняют pending-обложку, чтобы
решение шло по картинке на экране.

**Сохранить правки** неактивна, когда поля, выбранная обложка и чекбоксы совпадают с
последним сохранённым снимком. Правка текста, «Взять промпт», другой кадр или включённый
чекбокс снова включают её. **Вернуть сохранённое** откатывает и текст, и обложку.

Выбрать можно только обложку из истории этого поста: идентификатор ищется в
`post_image_links` в пределах поста, и этот поиск и есть проверка прав. Чужой
идентификатор отвечает `404` — так же, как несуществующий.

Промпт выбранной обложки, его источник и провайдер переносятся на пост: они описывают
действующую обложку, а провайдер питает `generated_by` и раскрытие ИИ. Метки
`image_generation_error`, `image_fallback` и `image_inherited_from` снимаются, а
`image_selected_at` / `image_selected_by` записываются — обложка, выбранная человеком, не
является fallback. Переключение попадает в историю решений как `select_image`.

```bash
curl -sS "$BASE_URL/api/moderation/$DRAFT_ID/images"   -H "X-Moderator-Token: $MODERATOR_TOKEN" | python -m json.tool
```

У недельного дайджеста история та же, и галерея стоит на карточке недели
(`GET /api/moderation/digests/{week_key}/images`, `POST .../select-image`). Клик по кадру
меняет превью локально; persist — по **Сохранить правки**. Идентификатор daily-поста или
другой недели отвечает `404`.

Связи лежат в `post_image_links` отдельно от байтов обложек в `post_images`: байты общие
у черновика и его публикации и хранятся один раз, а связь своя у каждого материала и
переживает замену обложки. База, созданная до появления таблицы, получает связи из
существующих колонок `image_url` миграцией `2`; у таких строк промпта нет, потому что он
никогда не сохранялся.

```bash
python -c "import sqlite3;c=sqlite3.connect('data/service.sqlite3');print(c.execute('SELECT owner_kind, COUNT(*) FROM post_image_links GROUP BY owner_kind').fetchall());print('user_version', c.execute('PRAGMA user_version').fetchone()[0])"
```

---

### 7.9c Правки модератора на недельном дайджесте

Вкладка **Недельный дайджест** повторяет 7.9a и 7.9b для выбранной недели, со своими
полями (`digestEditBodyRu` … `digestCoverHistory`), чтобы стол редакции и дайджест не
делили одну форму.

1. Откройте неделю, у которой уже есть дайджест и хотя бы две обложки. Перепишите
   предложение в русском тексте и кликните старый кадр. Превью `#digestCover` и бейдж в
   галерее меняются сразу; неделя в списке не переключается; `POST .../select-image` ещё
   не уходит; **Сохранить правки** становится активной.
2. Нажмите **Сохранить правки**. Проверьте новый текст в `#digestBody` (заголовок карточки
   по-прежнему первая строка), значок `Сейчас на посте` на выбранном кадре и что
   **Сохранить правки** неактивна до следующей правки. Включите `Прогнать по workflow` и
   сохраните ещё раз — цикл автор → редактор → фактчекер идёт по публичным постам недели.
3. Смена недели в списке сбрасывает несохранённый кадр без диалога подтверждения.

```bash
curl -sS -X POST "$BASE_URL/api/moderation/digests/$WEEK_KEY/edit"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"request_id":"manual-digest-edit-1","body_ru":"Недельный дайджест: свой заголовок\n\nСвой обзор."}'
```

---

### 7.10 Общее время публикации

1. Войдите в кабинет и откройте вкладку **Контроль выпуска**: блок `Время публикации`
   находится вверху правой колонки.
2. Задайте время выхода постов пикером часов (`00`–`23`) и минут (`00`–`59`) —
   любые сутки с `00:00` до `23:59` — и нажмите `Сохранить время`. Значение общее
   для всех плановых публикаций.
3. Подсказка под полем называет действующее время, пояс, момент открытия окна
   подготовки черновика, а после сохранения — кто и когда его задал.
4. Проверьте через API:

```bash
curl -sS "$BASE_URL/api/moderation/schedule" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/schedule"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"publish_time":"18:00"}'
```

5. `Вернуть из конфигурации` (`POST /api/moderation/schedule/reset`) удаляет сохранённое
   значение и возвращает `PUBLISH_TIME` из `.env`.

Значение хранится в таблице `runtime_settings` под ключом `publish_time` и переживает
рестарт процесса. Правило корректности одно с `.env` — `normalize_publish_time()` в
`app/calendar_logic.py`, — поэтому `25:00` и `9:00` отклоняются с `422` и в кабинете, и
в конфигурации; действующее время при этом не меняется. Пикер в кабинете — два списка,
часы `00`–`23` и минуты `00`–`59`: сутки с `00:00` до `23:59`, без 12-часовых часов
операционной системы.

Окно подготовки черновика смещается вместе со временем публикации: оно открывается в
`publish_time` минус `DRAFT_LEAD_TIME_HOURS`, но не раньше `00:00` того же дня.
Изменение действует на планировщик со следующего tick и на дедлайн модерации черновиков,
созданных после него. Пост, которому модератор уже назначил собственный момент выхода
(**Редакция -> Время публикации**), эту настройку игнорирует.

---

### 7.11 Языковая квота

1. Войдите в кабинет и откройте вкладку **Контроль выпуска**: блок `Языковая квота`
   находится в правой колонке под временем публикации.
2. Задайте долю русских источников в процентах (1–99) и нажмите `Сохранить квоту`.
   Английская доля — дополнение до 100 и отдельно не задаётся.
3. Подсказка называет обе доли и то, сколько это новостей каждого языка при текущем
   `ITEMS_PER_POST`, а после сохранения — кто и когда задал квоту.
4. Проверьте через API:

```bash
curl -sS "$BASE_URL/api/moderation/quota" -H "X-Moderator-Token: $MODERATOR_TOKEN"
curl -sS -X POST "$BASE_URL/api/moderation/quota"   -H "X-Moderator-Token: $MODERATOR_TOKEN" -H "Content-Type: application/json"   -d '{"ru_percent":40}'
```

5. Соберите черновик дня и откройте сводку: строка `Языковая квота` покажет квоту, под
   которую собран материал, и `(met)` либо `(fallback)` с причиной, плюс счётчики
   `selected` / `pool` / `feed` RU/EN. Английские заголовки в EN-locale не доказывают
   EN-only пул — смотрите `source_links[].language`.

Квота хранится в таблице `runtime_settings` под ключом `language_quota` и переживает
рестарт процесса. `Вернуть из конфигурации` (`POST /api/moderation/quota/reset`) удаляет
сохранённое значение и возвращает `RU_RATIO`/`EN_RATIO` из `.env`.

Границы 1–99 повторяют ограничения `.env`, где обе доли строго между 0 и 1: пост здесь
двуязычный по определению, и полностью отключить один язык нельзя.

Отбор берёт `round(ITEMS_PER_POST * доля)` первых русских карточек в порядке релевантности —
ранжирование модели, затем ключевые слова темы (`source-relevance-order-v1`) — и добирает
остаток английскими. Если материала одного языка не хватает, пост всё равно
собирается до `ITEMS_PER_POST` за счёт другого, а причина — сколько запрошено и сколько
было доступно по каждому языку — попадает в `metadata_json.quota_fallback_reason` и в
сводку дня. Действовавшая квота записывается слепком в `metadata_json.quota_ru_percent`,
поэтому позднейшее изменение настройки не переписывает ярлык уже готового материала.

Семантический отбор DeepSeek/GigaChat только ранжирует ленту дня. Короткий или
одноязычный ответ модели добирается оставшимся тематическим материалом, и квота
считается по этому пулу: `(fallback)` значит, что языка не хватило в ленте, а не что
модель его не выбрала. При смешанной ленте сводка дня должна показывать
`Selected: 10` и `RU …% / EN …% (met)` одинаково для DeepSeek и для GigaChat: пайплайн
формирования поста у них общий, различаются только URL, модель и токен.


### 7.12 Расходы на генерацию

1. Войдите в кабинет и откройте вкладку **Расходы** (между **Контроль выпуска** и
   **Тематики**). Сверху четыре плитки — сегодня, эта неделя, этот месяц, этот год; под
   ними навигация по периодам, блок `График расходов` с полями `С` / `По` и `Агрегация`
   и блоки: `По часам` / `По дням` / `По месяцам` / `По годам` (название — по выбранной
   агрегации) — как расходы периода распределены по времени, строки в сумме дают итог
   периода; `По видам` (текст / обложки); `По провайдерам и моделям`; и — только у
   администратора — `По инициаторам` (планировщик, каждый модератор по логину,
   операционный токен). Справа — действующие тарифы и памятка `Как считаем`.
   **Период один на всё.** График и все блоки под ним считаются за диапазон в полях
   `С` / `По` с выбранной агрегацией. Плитка или стрелка подставляют в эти поля
   календарный период (день — по часам, неделя и месяц — по дням, год — по месяцам;
   текущий период заканчивается «сейчас», а период, начавшийся до первой строки леджера,
   — с её дня); кнопки быстрого периода (`24 часа` … `12 месяцев`) и `Показать`
   отправляют то, что в полях. В блоке по времени строки идут от новых к старым, по 5
   на страницу (переключатель 5 / 10 / 15 / 20 / 25 запоминается в браузере), кнопки
   `Новее` / `Старше` листают страницы.
2. Суммы всегда в валюте провайдера и показываются рядом: DeepSeek — в долларах,
   GigaChat и Alice AI ART — в рублях. Итога по курсу нет намеренно: любой курс без
   источника — выдуманная цифра.
3. Каждый платный HTTP-запрос к модели — строка в таблице `generation_usage`,
   записанная в момент ответа (не при сохранении черновика: упавшая сборка — тоже
   счёт). Повтор без `max_tokens` даёт вторую строку с тем же `call_id`; провайдер
   `local` строк не создаёт. Стоимость считается по таблице `usage_rates`
   (append-only, сеется из `app/usage_pricing.py` на старте) и хранится в целых
   микроединицах валюты. DeepSeek тарифицируется по окнам UTC (пик — будни
   01:00–04:00 и 06:00–10:00, остальное — половина цены); окно — часть ключа тарифа.
4. Модератор видит только вызовы, которые запустил вручную (регенерация, повторное
   ревью, адаптация, «Собрать черновик дня»); ежедневную генерацию планировщика он не
   видит. Маршруты `GET /api/moderation/usage/overview|summary|rates` требуют именной
   сессии — статический `X-Moderator-Token` получает `403`, это ожидаемо. Ручные
   `POST /ops/ingest` и `POST /ops/publish-approved` записываются на того, кто их вызвал
   (под токеном — операционный токен, `moderator_api_user`); `POST /ops/scheduler/tick` — на
   планировщик.
   `POST /api/moderation/usage/reprice` (`{"from":"YYYY-MM-DD","to":"YYYY-MM-DD"}`,
   не больше года) доступен только администратору, пересчитывает стоимость из
   сохранённых токенов после добавления тарифа и пишет `usage_repriced` в журнал
   безопасности.
5. Пометки честности: `без данных` — провайдер вернул 200 без `usage` (стоимость
   `NULL`, не ноль); `нет тарифа` — вызов с токенами или картинкой, для которого на его
   момент нет действующей цены; `ошибок: N` — запросы, завершившиеся ошибкой или
   таймаутом (провайдер мог списать, подтвердить нечем). Наведите курсор (или поставьте
   фокус) на пометку `нет тарифа` — всплывающая подсказка называет причину по каждой
   модели: в справочнике нет цены на такие-то единицы; цена действует только с даты
   позже вызовов; нет цены для окна `пик` / `вне пика`; провайдер вернул `usage` без
   числа токенов; цены входа и выхода в разных валютах — с числом вызовов, их
   временем и датой, не позже которой должна начинаться новая строка тарифа. У
   администратора пометка — кнопка: клик заполняет форму `Ввести цену вручную`
   (провайдер, модель, единица, окно, дата), остаётся ввести цену. Причины отдаёт
   `unpriced_reasons` в ответе `GET /api/moderation/usage/summary`.
6. Актуальность цен. Ни у одного провайдера нет API цен, поэтому планировщик раз в
   сутки (`USAGE_RATES_SYNC_HOURS`) делает лучшее из возможного: страницу тарифов
   DeepSeek скачивает и разбирает (`USAGE_PRICE_SOURCE_DEEPSEEK`), а для GigaChat и
   Alice AI ART читает JSON-фид, если владелец его настроил (`USAGE_PRICE_FEED_GIGACHAT`,
   `USAGE_PRICE_FEED_YANDEXART`; формат — в `app/usage_rate_sync.py`). Каждая попытка —
   строка в `usage_rate_checks`; в правой колонке у каждого провайдера один из статусов:
   `актуально` (источник подтвердил цены не позже `USAGE_RATES_STALE_HOURS` назад),
   `устарело`, `проверка не удалась` (с причиной) или `вручную` (источника нет).
   Изменившаяся цена добавляется новой строкой с момента проверки; изменившаяся
   структура страницы — это ошибка проверки, а не тихо неверная цена.
7. Ручной ввод. Администратор может запустить проверку кнопкой `Проверить цены сейчас`
   и, если источника нет или он не работает, ввести цену в форме `Ввести цену вручную`
   (провайдер, модель, единица, окно, валюта, цена, дата начала действия). Модель
   выбирается из списка: сначала модель из `.env` для этого провайдера, затем все id,
   которые леджер уже тарифицировал, и id из справочника цен; в конце — `любая модель
   провайдера (*)` и `другая модель…`, открывающая текстовое поле для id, которого ещё
   нигде нет (список приходит в `models` ответа `GET /api/moderation/usage/rates`).
   Смена провайдера подставляет единицу (`изображение` для Alice AI ART, иначе `вход`)
   и валюту (USD для DeepSeek, иначе RUB) — их можно поменять. Строка добавляется,
   леджер пересчитывается с этой даты, действие пишется в журнал как
   `usage_rate_added`. Если для той же модели есть строка с более поздней датой, форма
   предупредит: чтобы заменить текущую цену, ставьте сегодняшнюю дату. Цены GigaChat в
   справочнике из кода взяты из стороннего источника — провайдер показан как `вручную`,
   пока администратор не введёт проверенную цену.
8. График. Блок `График расходов` под плитками: линия или гистограмма за период из
   полей `С` / `По` (местное время редакции, быстрые кнопки 24 часа / 7 дней / 30 дней /
   12 месяцев) с агрегацией по часам, дням, месяцам или годам; валюта переключается,
   доллары и рубли на одной оси не рисуются. Наведение показывает точку, пустые
   интервалы — нули. Точки графика — это `by_period` той же сводки
   (`GET /api/moderation/usage/summary?from=…&to=…&bucket=…` либо
   `?granularity=…&anchor=…[&bucket=…]`; оба способа сразу — `422`); тот же ряд отдельно
   отдаёт `GET /api/moderation/usage/series`. Больше 1 000 точек (например, восемь
   месяцев по часам) сервер отклоняет с `422`.

Диагностика:

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); c.row_factory=sqlite3.Row; \
[print(dict(r)) for r in c.execute('select actor, trigger, kind, provider, model, status, input_tokens, input_cached_tokens, output_tokens, units, currency, cost_micros from generation_usage order by id desc limit 20').fetchall()]"
```

---

## 7a) Проверка двуязычия RUS/ENG

Русский текст — источник истины, английский собирается переводом уже готового
`body_ru` тем же провайдером и живёт в колонке `body_en` тех же таблиц
(`post_drafts`, `published_posts`, `weekly_summaries`).

1. Соберите черновик и убедитесь, что английская версия сохранилась:

```bash
sqlite3 data/service.sqlite3 "SELECT length(body_ru), length(body_en), json_extract(metadata_json,'\$.translation_provider') FROM post_drafts ORDER BY created_at DESC LIMIT 1;"
```

2. Публичный ответ отдаёт обе версии сразу — параметра `lang` у API нет:

```bash
curl -s http://127.0.0.1:8000/api/public/posts/latest | python -m json.tool | grep -E '"(body|title)_(ru|en)"'
```

3. В браузере переключатель `RU | EN` в шапке меняет и надписи интерфейса, и
   текст публикации без повторного запроса. Выбор сохраняется в `localStorage`,
   принудительно задаётся через `?lang=en` и определяется по пути `/en/`.
   Локальный сервер отдаёт `/en/` так же, как продовый статический артефакт:

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/en/
```

4. Пересборка только перевода (текст, обложка и состояние не меняются):

```bash
curl -s -X POST http://127.0.0.1:8000/api/moderation/<draft_id>/regenerate-translation \
  -H "X-Moderator-Token: change-me-token" -H "Content-Type: application/json" \
  -d '{"request_id":"manual-tr-1"}' | python -m json.tool
```

5. Записи, созданные до появления фичи, имеют `body_en = NULL`. Публичная
   карточка показывает русский текст с пометкой «только на русском», страница не
   падает. Восстановление — той же командой `regenerate-translation`.

6. Заголовки источников. Каждая ссылка хранит `language` — язык статьи по
   ссылке, а для неанглоязычного источника ещё и `title_en`:

```bash
curl -s http://127.0.0.1:8000/api/public/posts/latest \
  | python -c "import json,sys; [print(l['language'], '|', l.get('title_en','-')[:40], '|', l['title'][:40]) for l in json.load(sys.stdin)['item']['source_links']]"
```

   В английской версии страницы русскоязычный источник показывается переведённым
   заголовком с пометкой **Russian original**; англоязычный источник не
   переводится и пометки не получает. Пометка сообщает язык *статьи*, а не
   заголовка, поэтому остаётся верной и когда перевод получить не удалось —
   тогда виден исходный русский заголовок с той же пометкой.

   Перевод заголовков не блокирует выпуск: `TRANSLATION_REQUIRED` на них не
   распространяется. При `CONTENT_PROVIDER=local` заголовки не переводятся
   вовсе, и английская страница показывает оригиналы с пометкой — это ожидаемое
   поведение офлайн-профиля.

Важно:

- `TRANSLATION_REQUIRED=true` (по умолчанию) делает английскую версию
  обязательной наравне с обложкой: без неё черновик не сохраняется и не
  публикуется. Если провайдер перевода недоступен и выпуск встал, поставьте
  `TRANSLATION_REQUIRED=false` — черновик сохранится с
  `metadata_json.translation_error`.
- При `CONTENT_PROVIDER=local` перевод — детерминированная офлайн-заглушка,
  которая прямо сообщает, что собрана локально. Она нужна, чтобы локальный
  профиль и тесты работали при обязательной английской версии, и не должна
  попадать в production.
- Не путайте с `RU_RATIO`/`EN_RATIO`: это квота языка **статей-источников** при
  отборе, а не языка публикации.

## 7b) Проверка редакторской проверки (мультиагентный цикл)

После генерации тело читает агент-редактор: он оценивает материал по семи
критериям, а автор выпускает исправленную версию. Цикл ограничен
`EDITORIAL_REVIEW_MAX_ROUNDS` (по умолчанию 2, потолок 3).

1. Протокол проверки последнего черновика:

```bash
curl -s -H "X-Moderator-Token: change-me-token" http://127.0.0.1:8000/api/moderation/pending \
  | python -c "import json,sys; r=json.load(sys.stdin)['items'][0]['editorial_review']; print(json.dumps(r, ensure_ascii=False, indent=2))"
```

   `ready` — итог проверки, посчитанный сервисом, а не словом модели: он
   истинен, только если редактор ответил `approve`, не оставил замечаний уровня
   `blocker`/`major` и не выставил оценки ниже `EDITORIAL_REVIEW_MIN_SCORE`.

2. Переписка агентов целиком, с номерами раундов и ответами:

```bash
curl -s -H "X-Moderator-Token: change-me-token" http://127.0.0.1:8000/api/moderation/<draft_id>/prompts \
  | python -c "import json,sys; [print(i['kind'], '| раунд', i['round'] or '-', '|', len(i['response']), 'симв. ответа') for i in json.load(sys.stdin)['items']]"
```

   Те же карточки видны в кабинете: **Editorial desk → Промпты генерации**,
   виды `editorial_review`, `editorial_fact_check`, `editorial_revision`. Над
   ними — панель **Редакторская проверка** с вердиктом и оценками.

Важно:

- Цикл никогда не роняет генерацию. Недоступный провайдер, нечитаемый вердикт и
  пустая правка одинаково завершают цикл и оставляют текст, который в него
  вошёл; причина попадает в `metadata_json.editorial_review_error`, а панель
  показывает «Сбой проверки» с причиной (`structured-answers-v1`).
- Пустая **история решений** у нового черновика — это не провал проверки: автоцикл
  пишет протокол в `metadata_json` и в промпты, а не в `moderation_events`. Если
  текстовая сеть не ответила, тело собирает офлайн-шаблон, проверка не стартует,
  а причина видна в панели и в `content_generation_error`. Типичный случай на
  DeepSeek V4: включённое рассуждение (в форме по умолчанию `enabled`; у старого
  пресета omit тоже значит «включено») с 40-секундным таймаутом — `TimeoutError`, офлайн-шаблон
  и пропуск проверки; либо пресет с `thinking=enabled` и низким `max_tokens` —
  сеть отвечает 200, но `content` пустой (`finish_reason=length`), потому что
  бюджет ушёл в рассуждение. В карточке `post_summary` тогда будет
  `empty completion (finish_reason=length, reasoning_tokens=…)` без текста
  цепочки мыслей. Чтобы выключить рассуждение, в тонких настройках нужно явно
  выбрать `disabled`.
- `EDITORIAL_REVIEW_MAX_ROUNDS=0` полностью отключает цикл. Это аварийный
  выключатель, если генерация стала слишком долгой: каждый раунд добавляет 2–3
  вызова модели (редактор, фактчекер, правка), а генерация синхронна.
- `EDITORIAL_FACT_CHECK_ENABLED` включает фактчекера: он читает каждую версию,
  которую читает редактор (`openspec/changes/editorial-chain-handoff-v1`).
  Проверка идёт **по переданным источникам**: внешней верификации в
  сервисе нет, поэтому правдоподобная ошибка, переписанная из источника, не
  будет поймана. Сомнения из собственных знаний модели попадают в
  advisory-заметки и публикацию не блокируют.
- При `CONTENT_PROVIDER=local` проверка не выполняется вовсе и не пишет ни одной
  строки в лог промптов: офлайн-критика не существует, а заглушка вводила бы в
  заблуждение. Метаданные локального черновика не получают ключей
  `editorial_review_*`.
- Адаптация Telegram/MAX идёт **отдельным** циклом, ограниченным
  `MESSENGER_EDITORIAL_REVIEW_MAX_ROUNDS` (по умолчанию 3, потолок 3).
  Дополнительные циклы (1–5 за запрос) запускаются из диалога версии по
  сохранённому override. Дзен остаётся одним вызовом и этот бюджет не тратит.

## 8) Локальный прогон тестов (рекомендуется перед коммитами)

Все тесты:

```bash
pytest -q
```

Целевые тесты:

```bash
pytest -q tests/test_calendar_logic.py tests/test_dedup.py tests/test_state_machine.py
pytest -q tests/test_integration_pipeline.py tests/test_scheduler_tick.py
pytest -q tests/test_moderation_api_auth.py tests/test_moderation_idempotency.py
pytest -q tests/test_edge_cases.py tests/test_local_demo_content.py
pytest -q tests/test_publication_archive.py tests/test_deployment_artifacts.py
```

---

## 9) Диагностика базы данных

### 9.1 Быстрые количества строк по таблицам (cross-platform)

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
print('news_raw', c.execute('select count(*) from news_raw').fetchone()[0]); \
print('news_normalized', c.execute('select count(*) from news_normalized').fetchone()[0]); \
print('post_drafts', c.execute('select count(*) from post_drafts').fetchone()[0]); \
print('moderation_events', c.execute('select count(*) from moderation_events').fetchone()[0]); \
print('published_posts', c.execute('select count(*) from published_posts').fetchone()[0]); \
print('generation_usage', c.execute('select count(*) from generation_usage').fetchone()[0]); c.close()"
```

### 9.2 Проверка последних состояний драфтов

```bash
python -c "import sqlite3; c=sqlite3.connect('data/service.sqlite3'); \
rows=c.execute('select draft_id,state,skip_reason,moderation_deadline_at from post_drafts order by created_at desc limit 10').fetchall(); \
print(*rows, sep='\n'); c.close()"
```

На что смотреть:
- Драфты, застрявшие в `awaiting_moderation` после SLA.
- `skipped` с корректным `skip_reason`.
- Рост `regenerate_attempts` при повторной генерации.

---

## 10) Troubleshooting (типовые проблемы)

### Сервис падает на старте из-за валидации конфига

Симптом:
- Приложение завершается с `ValueError` из `Settings`.

Проверки:
- `PUBLISH_TIME` в формате `HH:MM` (сутки `00:00`–`23:59`).
- `TIMEZONE` — валидная IANA timezone (например, `Europe/Moscow`).
- `RU_RATIO + EN_RATIO == 1.0`.
- Длина `MODERATOR_TOKEN` не менее 8 символов.
- `POST_WITHOUT_IMAGE_ALLOWED` не может быть `true`, когда `IMAGE_REQUIRED=true`.

### Лента (`/feed`) пустая

Частые причины:
- Драфт не создан.
- Драфт не прошёл approve/publish.

Проверьте:
1. Выполните ingest-шаг из секции 7.1.
2. Убедитесь, что драфт появился в `post_drafts`.
3. Выполните approve и publish (секции 7.2-7.3).
4. Если нужен режим с реальными внешними провайдерами, повторно проверьте smoke-check из секции 3.2.

### Драфт не создаётся, таблица `post_drafts` пустая

Одинаковый симптом дают две независимые причины.

1. Ещё не открылось окно подготовки черновика: `PUBLISH_TIME` минус `DRAFT_LEAD_TIME_HOURS`.
   При `PUBLISH_TIME=18:00` и `DRAFT_LEAD_TIME_HOURS=3` tick до 15:00 по местному времени
   возвращает `waiting_draft_window` и ничего не делает, поэтому пустая очередь утром — штатное
   поведение. Точное время открытия окна печатается в стадии `scheduler` ответа
   `GET /api/pipeline/status/latest`. Измените время публикации во вкладке **Контроль выпуска** (или `PUBLISH_TIME` в `.env`, если сохранённого значения нет), увеличьте `DRAFT_LEAD_TIME_HOURS`
   (максимум 24 — окно откроется в `00:00`) либо нажмите **Generate today's draft** в очереди
   модератора / вызовите `POST /api/moderation/generate`.
2. Генерация запускалась и упала. Поскольку `IMAGE_REQUIRED=true` делает обложку обязательной,
   отказ image-провайдера отбрасывает весь драфт вместе с уже сгенерированным `body_ru`.
   Посмотрите `GET /api/pipeline/status/latest`: причина провайдера будет в `last_error` и в
   стадии `scheduler`. То же происходит, если обязательный перевод не получен
   (`TRANSLATION_REQUIRED=true`): выбранный внешний LLM не подменяется offline-заглушкой.

### GigaChat: `translation failed: gigachat returned no translation`

OAuth на `GIGACHAT_OAUTH_URL` не вернул access token. Раньше исключение (часто TLS без
сертификатов НУЦ Минцифры) глоталось: автор уходил в local, а перевод GigaChat не фолбэчится,
и тост врал про пустой перевод.

Сервис повторяет GigaChat OAuth и chat без проверки цепочки, как `scripts/check_sources.py`.
Если токен всё равно не выдан, в `last_error` будет транспортная причина (`HTTP 401`,
`URLError`, `gigachat oauth returned no access_token`), а не общая фраза про translation.

### Генерация изображения падает с `URLError: _ssl.c:1063: The handshake operation timed out`

Причина:
- TCP-соединение с `llm.api.cloud.yandex.net` устанавливается, но TLS-handshake не завершается.
  Это фильтрация на сети по SNI-имени хоста, а не проблема сервиса или ключей.

Проверка:

```bash
python -c "import socket,ssl;h='llm.api.cloud.yandex.net';s=socket.create_connection((h,443),timeout=15);print('tcp ok');ssl.create_default_context().wrap_socket(s,server_hostname=h);print('tls ok')"
```

Строка `tcp ok` с последующим таймаутом handshake подтверждает фильтрацию по SNI. Повторите
проверку из другой сети или через VPN: там та же команда печатает `tls ok`.

Обходные пути на время фильтрации:
- Запускать сервис из сети, из которой доступен Yandex Cloud (например, с production-ВМ в Yandex
  Cloud).
- Для локальной работы с UI и flow задать `IMAGE_PROVIDER=local` — детерминированная offline
  SVG-обложка. Для production-контента так делать нельзя.

### Лента показывает `RSS item from ...` или битую обложку

Причина:
- Старая опубликованная запись была собрана из служебных stub'ов (`RSS item from {feed}` + `https://images.local/...`). Новый код не переписывает уже опубликованные посты.

Решение:
1. Убедитесь, что в `.env` стоит `SOURCE_PROVIDER=local` либо `auto` с пустыми RSS/GNews.
2. Перезапустите приложение, чтобы подтянуть текущий код.
3. Выполните `POST /ops/ingest`, approve и `POST /ops/publish-approved`.
4. Обновите `http://127.0.0.1:8000/` и проверьте, что последний пост — аналитический материал с видимой SVG-обложкой и мета-строкой вида `<дата> · <время> · <локаль>`.

### В браузере виден "просто текст", а не макет

Причина:
- `/feed` — это API-эндпоинт и он намеренно отдаёт JSON.

Решение:
- Для визуального интерфейса открывайте встроенный Web UI: `http://127.0.0.1:8000/`.

### `401` на moderation endpoint

Причина:
- Отсутствует/протухла cookie-сессия или неверный токен в режиме совместимости.

Решение:
- Для browser/UI-flow сначала выполните `POST /api/auth/login`.
- Для script-flow значение заголовка должно совпадать с `MODERATOR_TOKEN` в `.env`.
- После изменений `.env` перезапустите сервис.

### `draft not found` на moderation endpoint

Причина:
- Некорректный `draft_id` или драфт не создан в текущей БД.

Решение:
- Создайте новый драфт и используйте актуальный `draft_id`.

### Поведение при дублировании moderation-запроса

`request_id` в `moderation_events` уникален.
- Повторная отправка того же `request_id` должна быть идемпотентной и не создавать дубликаты событий.

### Вкладка «Расходы» показывает «нет тарифа» или «без данных»

`нет тарифа` — в `usage_rates` нет строки для пары провайдер/модель (обычно после смены
`DEEPSEEK_MODEL` или пресета): добавьте `Rate` в `BUILTIN_RATES` (`app/usage_pricing.py`),
перезапустите сервис (посев идемпотентен) и выполните `POST /api/moderation/usage/reprice`
за нужный период. `без данных` — провайдер ответил `200` без объекта `usage`; строка
остаётся со стоимостью `NULL`, пересчёт её не оценит. Оба случая не входят в итог и показаны
отдельным предупреждением над блоками.

### Docker запустился, но API недоступен

Проверки:
- `docker compose ps`
- `docker compose logs ai-news-web-service`
- Порт `8000` не занят другим процессом.

---

## 11) Сброс локального состояния

Если нужна "чистая" БД:

```bash
rm -f data/service.sqlite3
```

После этого перезапустите процесс/контейнер — схема создастся заново.

Очистка контейнерного окружения (включая orphan-ресурсы):

```bash
docker compose down --remove-orphans
```

---

## 12) Финальный локальный чеклист перед push

Перед отправкой изменений:
1. Сервис стартует без ошибок конфигурации.
2. `GET /` и `GET /feed` отвечают `200`.
3. Сквозной сценарий из секции 7 проходит успешно.
4. Персистентность БД проверена для используемого режима запуска.
5. `pytest -q` проходит локально.
6. Пройдены проверки реальных провайдеров DeepSeek, GigaChat и Alice AI ART (секция 3.2), сохранены request/operation ID.

## Доступ, аудит и восстановление

Учётные записи модераторов лежат в SQLite. `MODERATOR_LOGIN` и `MODERATOR_PASSWORD_HASH`
из `.env` — **посев**: при первом старте из них создаётся одна запись с ролью `admin`, после
чего источником истины становится база и правка `.env` пароль больше не меняет.

Хеш пароля получают командой:

```bash
python -m app.manage_moderator hash-password
```

В контейнере локального `docker-compose.yml`: `docker compose exec api python -m
app.manage_moderator hash-password`. На продовой ВМ команда называет продовый файл compose:
`docs/deployment/deployment-guide.ru.md`, «Доступ, аудит и восстановление».
Пароль читается из терминала или stdin, но никогда из аргументов командной строки — они видны
в `ps` и попадают в историю оболочки.

Что доступно в кабинете, вкладка **Доступ**:

- действующие сессии с адресом и устройством, завершение любой из них;
- журнал входов с фильтрами (администратору — по всему сервису);
- подтверждение адреса почты и переключатель кода при входе;
- смена логина и пароля под кодом с почты (завершает все прочие сессии);
- привязка и отвязка Yandex ID;
- переключатель «Мои / Все» над списком сессий — только администратору;
- список пользователей, приглашения и роли — только администратору; роль `admin` из панели не
  выдаётся, назначаются только `moderator` и `guest`;
- история сессий всего сервиса с фильтрами по статусу, пользователю и периоду и завершением
  любой отдельной сессии — только администратору.

Модератор и гость видят строго свои сессии: их список отфильтрован по учётной записи, а отзыв
чужой сессии отвечает «сессия недоступна».

Расходы на генерацию (вкладка **Расходы**, `GET /api/moderation/usage/*`) — маршруты именной
учётной записи: администратор видит все вызовы и разрез по инициаторам, модератор — только
вызовы, которые запустил вручную; `X-Moderator-Token` получает `403`. Пересчёт стоимости
(`POST /api/moderation/usage/reprice`) — только администратор, факт пишется в журнал
безопасности событием `usage_repriced`.

**Забытый пароль локально.** Выставьте `PASSWORD_RESET_ENABLED=true` в `.env` и перезапустите
сервис: в окне входа появится «Забыли пароль?» (`GET /api/auth/session` сообщает
`"password_reset": true`). Запросите ссылку по логину или почте учётной записи не-администратора с
подтверждённым адресом; локальный отправитель печатает письмо со ссылкой
`{FRONTEND_BASE_URL}/#reset=<id>.<секрет>` в терминал сервиса (в production — никогда). Откройте
ссылку в браузере: окно откроется на шаге «Новый пароль»; после сохранения все сеансы учётной
записи завершены, входите новым паролем.

**Если войти не может никто** (вся лестница — `docs/deployment/06-access-manual-setup.ru.md` §8):

1. `python -m app.manage_moderator reset-password --login <логин>` задаёт новый пароль
   существующей учётной записи и завершает её сеансы — единственный путь администратора (в
   контейнере локального compose: `docker compose exec api python -m app.manage_moderator
   reset-password --login <логин>`).
2. `X-Moderator-Token` продолжает работать на операционных эндпойнтах.
3. `MODERATOR_BOOTSTRAP_RESET=true` при старте пересевает учётку из `.env` и завершает её
   сессии, с хешем от `python -m app.manage_moderator hash-password`. В production валидатор
   конфигурации этот флаг отвергает, поэтому его применение — осознанный двухшаговый манёвр.

**Замечания по эксплуатации:**

- Cookie прежнего формата не принимаются: после выката все входят заново, один раз.
- За обратным прокси обязателен `TRUSTED_PROXY_IPS`, иначе весь трафик попадает в одну корзину
  блокировки входа и один атакующий закрывает вход всей редакции.
- Ротация `SESSION_SECRET` остаётся аварийным рубильником «завершить все сессии сразу».
- Журнал безопасности содержит адреса и user-agent — персональные данные; срок хранения задаёт
  `SECURITY_AUDIT_RETENTION_DAYS`.
- История сессий живёт в тех же строках `moderator_sessions` и хранится по своему сроку —
  `SESSION_HISTORY_RETENTION_DAYS`. Персональные данные в ней те же, поэтому разводить два срока
  стоит осознанно.

---

## Публикация во внешние каналы (Telegram, Дзен, MAX)

Локально поверхности выключены (`SURFACES_ENABLED=false` в `.env.example`). Это
штатно: установка без каналов ведёт себя как до появления этой возможности.

Чтобы проверить публикацию локально:

1. `SURFACES_ENABLED=true`.
2. `SURFACE_SECRET_KEY` — одна строка из `python -m app.surface_secrets`.
3. Войти **администратором** и ввести учётные данные в блоке «Поверхности
   публикации» (не в `.env`).
4. На редакционном столе (и во вкладке «Недельный дайджест») публиковать
   независимо по карточке поверхности или синхронно через «Опубликовать везде»
   / «Запланировать везде». Карточка начинается с чипа вида (`TELEGRAM` /
   `MAX` / `ДЗЕН`); Telegram и MAX получают один и тот же пост до 700 знаков,
   источники остаются на сайте по ссылке в посте. С
   `CONTENT_PROVIDER=local` «Адаптировать» лишь обрезает текст до 700 и
   расставляет пустые строки между тезисами — эмодзи и цикл редактора даёт
   только LLM-провайдер.

Пошаговые инструкции, которые нельзя автоматизировать:

- все поверхности — `docs/deployment/07-surfaces.ru.md`;
- только MAX (бот, числовой `chat_id`, TLS Минцифры) —
  `docs/deployment/08-max-surface-manual.ru.md`.
