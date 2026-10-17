# Tasks: discovery-selection-v1

Шаги — `docs/discovery/stage2/plan.md` §3, волна 3. Шаг — один коммит со строкой
`Registry: DS-<шаг>`.

## Волна 3

- [x] DS-3.1. Эмбеддинги: AI Studio `textEmbedding`, `-doc` и `-query`, 256 измерений; ограничитель
      8 RPS, не больше 2 повторов, кэш; строка леджера — не реже чем каждые 50 запросов (Р-Д28);
      запасной адаптер — GigaChat. Роль 7; M; после DS-2.9. Проверка: кэш; строки; `copy_context`.
      Сделано: `app/discovery/embeddings.py` — один клиент на процесс (`AINewsService.embeddings`),
      вызывающих пока нет (их подключат прогон DS-2.9 и оценка DS-3.3). Сверено по proto
      `yandex-cloud/cloudapi` (`5978476`): `POST /foundationModels/v1/textEmbedding`, поля `modelUri`,
      `text`, `dim` и ответ `embedding`, `numTokens`, `modelVersion`; хост — по реестру эндпоинтов
      (`llm.api.cloud.yandex.net`); авторизация — `Api-Key` сервисного аккаунта, каталог — только в
      `emb://<каталог>/<модель>/latest`. 256 значений: модели v2 получают `dim`, ответ любой модели
      проверяется на длину. Кэш — `embeddings` файла поиска (`vectors`, `put_vectors`, `keep_vectors`),
      3 дня от последнего использования, 30 у выбранных (`keep_selected`), удаляет ретенция задания;
      векторы граней брифа — только в памяти владельца. Ограничитель 8 в секунду, до 4 запросов сразу в
      пуле `paid.paid_pool` через `submit_in_context`, предохранитель поиска. Модель — параметр платформы
      `runtime_settings.discovery_embedding` (`python -m app.discovery.embeddings`); GigaChat
      (`Embeddings`, токен — обменом v1) без ставки выключен (`require_billing`), форма цены — только
      вход; в ограниченных темах не используется. `tests/discovery/test_embeddings.py`.
- [x] DS-3.2. Сюжеты: URL → SimHash-64 → косинус → серая зона; `rel=canonical` — только для склейки, не
      адрес ссылки; `canonicalize_url` не менять. Роль 7; M; после DS-3.1. Проверка: синтетика.
      Сделано: `app/discovery/stories.py` — чистая функция `build_stories` над кандидатами прогона и их
      векторами DS-3.1, без сети и замков; сюжеты прогона — в `stories` файла поиска (`save_stories`,
      `DiscoveryStore.put_stories`, 14 дней). Слой 0 — свой ключ адреса `url_key` (без схемы, зеркал
      `www.`, `m.`, `amp.`, сегмента `amp`, меток `utm_*`, `yclid`, `gclid`, `fbclid`, `ysclid`, `from`,
      `_openstat`, фрагмента; запрос упорядочен) и `rel=canonical` вторым ключом; ссылки сюжета — адреса
      загрузки. `canonicalize_url` не тронут. Слой 1 — SimHash-64 по словам заголовка и лида, по тексту,
      если у обоих ≥ 500 знаков (первые 5 000), Хэмминг ≤ 3; меньше восьми разных слов — без отпечатка.
      Слой 2 — косинус векторов одной серии (провайдер, модель, длина, версия): технический дубль при
      `t_dup` = max(квантиль 0,995; 0,92), затем средняя связь при `t_story` = max(квантиль 0,99; 0,80),
      у пары RU-EN — `t_story` − 0,05; пары дальше 72 ч не связываются. Серая зона [t − 0,05; t) не
      решается: пары сюжетов — `GreyPair` для оценки DS-3.3. Пороги — константы `05` §2.3 с
      комментарием (`StoryParams`), их снимок — в результате (`Thresholds`). Без векторов сюжеты — слои
      0–1. `tests/discovery/test_stories.py`.
- [x] DS-3.3. Оценка L3 и ранжирование:
      - оценка: K = clamp(3k, 20, 40), пакеты по 10, случайные id, обратный проход у 10 % прогонов,
        защита L7;
      - отбор: гейт × формула → MMR λ = 0,7, не больше 3 на домен, квота 0–100 % (Р-Д35), честный
        недобор; k — из профиля.

      Роль 7; L; после DS-3.2. Проверка: чужие id; меньше 80 % id → повтор; флаги только добавляются;
      MMR и квота. Сделано: промпты `candidate_grades` и `story_pairs` v1 — `app/prompts/grades.py`,
      в каталоге и снимке; чистая часть — `app/discovery/ranking.py` (формула, чтение ответа, `select`,
      параметры `runtime_settings.discovery_ranking` и профиль `account_settings.discovery_profile`,
      `python -m app.discovery.ranking`); прогон — `app/discovery/scoring.py` (`RunScoring`,
      коллаборатор `DayRuns`): векторы лидов, граней брифа, `hyde_texts` плана (в памяти владельца) и
      опубликованного владельцем; порядок страниц по формуле; оценка с открытия окна (выдача
      прочитана или за 25 мин до среза), пакетами по 10, отметка «спрошено» до запроса, не больше двух
      вопросов карточке; обратный проход у 10 % прогонов — замер, не ранг; серая зона — общие имена и
      числа, затем пакет `story_pairs`, один на прогон, до 10 пар; срез без сети — `select`, пул в его
      порядке со `story_id`, баллом и «почему», `provisional_rank` заменён (остался запасной порядок на
      дефект ранжирования). Деньги — `discovery_billing(payer=run.payer, budget=False)`,
      `usage_owner("discovery_run")`, `check_run_caps` перед каждым шагом. Тесты —
      `tests/discovery/test_ranking.py`, `tests/discovery/test_scoring.py`.
- [x] DS-3.5. Тонкий день (`99` C8): лестница; меньше трёх подходящих — ждём решения модератора.
      Роли 7, 6; M; после DS-3.3. Проверка: каждая ступень.
      Сделано: ступени пишутся кодами в `counters_json.ladder` прогона (`app/discovery/runs.py`,
      `app/discovery/scoring.py`, словарь — `app/discovery/ranking.py`): `pool` (`enough`/`short`),
      `round` (`not_in_mix`, `not_needed`, `sent`, `skipped` с `round_code`, `not_sent`, `late`,
      `undecided`), `site` (партия `site:` дня как прошла), `window` (`not_needed`, `extended`,
      `no_gain`, `widest`, `not_tried`), `found`, `k`, `need` = 3, `outcome` (`full`, `short`, `thin`);
      моменты — в трассе (`shortfall_round`, `shortfall_round_not_needed`, `shortfall_round_late`,
      `window_extended`, `thin_day`). Раунд недобора — только `search_on_shortfall`: поиск плана,
      придержанный при заявке, решается один раз от `S` — когда выдача дня прочитана и оценки верхних K
      получены (`RunScoring.evaluate`), не позже чем за 5 минут до закрытия У-1; уходит обычной партией
      (`_send`: потолки, дневной лимит, реестры, I-D9, плательщик прогона) с окном `PERIOD_2_WEEKS`;
      его истории получают пакет оценок сверх K и запаса (`ROUND_SLACK`), а в окно проходят только с
      датой страницы (`undated` — вне выпуска). Окно 72 часа — повторный отбор на срезе только для этого
      прогона, если даёт больше; материалы старше окна профиля — с отметкой `window_extended`; чтобы они
      были оценены, предварительный порядок (страницы и K) считает материалы до 72 часов
      (`Card.reachable`). Контракт для 3.6b и 3.7: состояние прогона — по его работе, пул записан;
      `DayRuns.pooled` отдаёт пул вместе с прогоном (`PooledDay.thin_day`, `PooledDay.issue`,
      `run.ladder`); при `thin_day` тик черновик не пишет. Тесты — `tests/discovery/test_thin_day.py`.
- [x] DS-3.6a. Тесты-ожидания шва тика, `xfail(strict=True)`:
      - счётчики `news_*` не меняются;
      - перегенерация v1 владельца B не видит URL пула владельца A;
      - тень не создаёт черновиков и не трогает поверхности (I-D5).

      Роль 11; S; после DS-3.3. Сделано: `tests/discovery/test_tick_seam.py` — десять ожиданий
      `xfail(strict=True, raises=AssertionError)`, каждое падает сейчас на утверждении: черновик `live`
      из пула `ready` и `partial` (`ingest_and_prepare` с `persist_raw_items=False`, мимо
      `normalize_items`, `select_items_with_ratio`, `select_items_for_topic`, `expand_topic_pool`, без
      лент и GNews v1, `news_*` не меняются); `daily_waiting_discovery`, пока прогон идёт и `now < G +
      20 мин`, — генерация прохода свободна; запасной путь `v1` у ниши ИИ с причиной в ключе
      `metadata`, который начинается с `discovery`, и `thin_day` (`discovery_profile.fallback`) — без
      черновика, причина на столе; `DISCOVERY_LIVE_ENABLED=true` — из пула; перегенерация v1 владельца B
      не видит URL пула A; лид автору — из полного текста, пока он хранится, затем лид пула; в журнале
      промптов — не больше 300 знаков подряд одного источника. Стражи, верные и до шва: тень — день по
      v1, прогон тени не пишет черновиков и не трогает поверхности (I-D5); `DISCOVERY_LIVE_ENABLED=false`
      — как тень; v1 без v2 прежний; `no_topics` и одна генерация прохода — до шва. Снимает ожидания
      шаг DS-3.6b.
- [ ] DS-3.6b. Шов тика, только `live`:
      - проверки `no_topics` и `allow_generation` — до шва;
      - пул `ready` или `partial` → `ingest_and_prepare` с `persist_raw_items=False` и уже отобранными
        элементами;
      - прогон идёт и `now < G + grace` → `daily_waiting_discovery`;
      - иначе `fallback`;
      - `DISCOVERY_LIVE_ENABLED=false` → как `shadow`;
      - лиды автору — из полного текста, в журнал промптов — не больше 300 знаков на источник.

      Роли 5, 3; M; после DS-3.6a. Проверка: ожидания DS-3.6a сняты;
      `tests/test_scheduler_tick.py:145-149` без правок; `tests/test_owner_scheduler.py`.
- [ ] DS-3.7. Перегенерация и синхронные пути — только в эффективном `live`:
      - перегенерация из пула — только у черновика с `discovery_run_id`, со сверкой владельца, без
        нового поиска; у остальных — как v1;
      - «Собрать черновик дня» без пула (Р-Д13) — синхронный добор до 5 запросов до `generation_lock`;
      - «Искать заново» (M5), «Собрать всё равно» (`12` Д3).

      Роли 5, 8; M; после DS-3.6b. Проверка: в `shadow` и `off` — поведение v1, платных вызовов v2 нет;
      перегенерация без поиска; добор не держит замок.

## Выкладка

- [ ] Шаги волны 3 выложены до включения по §13: в проде `DISCOVERY_ENABLED=false`, пока не пройдены
      G-S2 и проверки шага DS-3.11 (change `discovery-modes-v1`).
