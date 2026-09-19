# 04. Системный аналитик — находки Stage 1.1

Дата 2026-09-18 · База `main` @ `2d959cb` · Режим: read-only
Инструменты: `openspec` CLI 1.6.0 (только `list`, `show`, `validate`, `instructions`), пакет фактов
`facts/openspec-validate*.txt`, скрипт подсчёта заголовков дельт (scratchpad, в репозиторий не входит).
Все числа ниже — результат подсчёта по `grep`/скрипту, не оценка на глаз.

## Резюме

**Единого источника требований по-прежнему нет, и за две недели он стал дальше, а не ближе.**
39 дельт `openspec/changes/*/specs/service-v1/spec.md` несут **215 требований** (187 `ADDED`,
27 `MODIFIED`, 1 `REMOVED`, 0 `RENAMED`); канонический `openspec/specs/service-v1/spec.md`
не создан. Из 27 `MODIFIED` **17 не имеют базового `ADDED`** (было 12 из 18), ещё 6 привязаны
к базе только через суффикс «(из <change>)» в заголовке, который инструмент не разрешает; буквально
совпадают с базой **4 из 27**. Одно требование Stage 1.1 (`messenger-post-format-v1:43`, источники
отдельным сообщением) **отменено следующим change без `REMOVED`** — в слитой спеке оно даст прямое
противоречие с `messenger-adaptation-editorial-v1:159`, а код (`app/surfaces/messenger.py:128`)
делает второе. Главный риск: слияние «как есть» произведёт спеку с дубликатами и противоречиями,
и каждый следующий change будет писать дельту к несуществующей базе.

**Валидатор падает на 19 из 39 по двум причинам, и они требуют разных решений.** 13 changes —
русский свободный формат (`### Требование:`, `#### Сценарий:`, без `SHALL`): переименование
заголовков не спасёт, все 65 требований тут же упадут на «must contain SHALL or MUST» — это
вопрос правила проекта. 6 changes — прозаические `MODIFIED` без `SHALL` и без сценария:
правится переоформлением за час.

**Спека ↔ код по 14 changes Stage 1.1 — трассируемость по-прежнему высокая.** 31 проверенное
требование сошлось с кодом и тестами; расхождения — три, все в сторону «спека отстаёт от кода»:
мёртвое требование про ответ с источниками, действие `retry` в `SURFACE_ACTIONS` без спеки,
маршрута, кнопки и теста, и задача O3 (`publication-surfaces-v1/tasks.md:138`), открытая при
уже реализованных поверхностях для дайджеста.

**Главный шаг плана:** до любого слияния — один change `spec-consolidation-v1` (переоформление
17 сиротских `MODIFIED`, 6 суффиксных заголовков, 1 `REMOVED`), затем создание
`openspec/specs/service-v1/spec.md` слиянием в хронологическом порядке порциями по датам,
`validate` после каждой порции, архивация порции только после зелёного `validate`.

## Вердикты по §4

| Пункт | Вердикт | Комментарий |
|---|---|---|
| 4.1 Stage 1.1 не существует как определение | подтверждено (в части аналитика) | Ни одного упоминания «Stage 1.1» в `openspec/`; `config.yaml:11,18-25` растягивает «Stage 1 MVP» на леджер; `service-spec-v1.md:707-716` держит этапы 2–3 «реализовано». Куда переносить модель этапов от роли 2 — в «Находки» 04-1.1-09 |
| 4.9 Документация как проза | подтверждено частично | Зона аналитика: спека поверхностей и леджера живёт в дельтах + README + `docs/deployment/07,08`; в канонических `service-spec-v1.md` и `04-external-scenarios-and-api-contracts.md` — 0 упоминаний `surface`, `/usage`, `/feeds` при 27 новых маршрутах. Единственное место, куда Stage 1.1 «просочился» в канон, — авто-адаптация в `service-spec-v1.md:87-89`, ссылающаяся на сущности, которых канон не определяет |
| 4.10 OpenSpec: 39 / 0 в архиве / 19 не валидируются | подтверждено и уточнено | Падений два класса, не четыре: язык свободного формата (13) и прозаические `MODIFIED` (6). Кириллица в идентификаторах и «отсутствие сценариев» отдельными классами не являются — см. 04-1.1-02 |
| 4.4 (г) O3 — поверхности для дайджеста | не подтверждено как незакрытая задача | Реализовано `messenger-post-format-v1:149` + `desk-publication-reliability-v1:77`, код `app/surface_service.py:84`, `app/service.py:3386`, тест `tests/test_desk_publication_reliability.py:316`. Открыта только строка в `tasks.md:138` старого change — см. 04-1.1-06 |
| 4.14 Сильные стороны | подтверждено | «Статус и границы» в каждой дельте Stage 1.1 называет защищающие тесты поимённо; 700 знаков — одна константа `MESSENGER_BODY_LIMIT` |

## Сверка прошлых находок

| ID прошлой | Статус | Подтверждение |
|---|---|---|
| АН-01 (R-31) `validate` 15/25 | открыто, выросло | `facts/openspec-validate.txt`: 20 passed, 19 failed из 39. Те же 13 changes с русскими заголовками + 6 новых прозаических `MODIFIED` (4 из них — Stage 1.1) |
| АН-02 (R-31) `show` падает на всех | частично | `openspec show <change>` без флагов теперь печатает сырой файл; `--json --deltas-only` по-прежнему `Change must have a Why section` на всех 39 (воспроизведено на `generation-spend-ledger-v1`, `desk-publication-reliability-v1`). `## Почему` по-прежнему предписан `config.yaml:158` |
| АН-03 блок `general:` отбрасывается | открыто | `openspec instructions specs --change generation-spend-ledger-v1` → строка 2: `Unknown artifact ID in rules: "general"`; `config.yaml:176-180` не тронут |
| АН-04 (R-32) единого источника нет | открыто, выросло | `openspec/specs/service-v1/spec.md` не существует; требований в дельтах 215 (было 131); в `openspec/specs/**` заголовков `### Requirement` по-прежнему 0 |
| АН-05 (R-32) `MODIFIED` без базы 12/18 | открыто, выросло → 04-1.1-01 | 17 из 27 по нормализованному заголовку; `RENAMED` не использован ни разу; `moderator-pinned-…:182` по-прежнему `MODIFIED` под чужим именем |
| АН-06 (R-55) семь устаревших утверждений | открыто — все семь | `config.yaml:75` «SSH-деплой planned/future» (файл правился 2026-09-15, строка не тронута; инжектится в `<project_context>` — воспроизведено, строка 83 вывода `instructions`); `service-architecture-stage1.md:45, :199, :213, :217` без изменений с `efb7bbd`; `service-spec-v1.md:658` «роли `admin` и `moderator`»; `config.yaml:9-10` ссылаются на файлы, `openspec/archive/source_spec/` пуст |
| АН-07 (R-54) архивация 21 готов | открыто, выросло → 04-1.1-03 | 34 из 39 на 100 %, `openspec/changes/archive/` пуст; `opsx-bulk-archive.md:58` даст конфликт «39 на 39» |
| АН-08 структура `openspec/` | открыто | `openspec/specs/stage_2/`, `stage_3/` — пустые каталоги в рабочей копии; плоский `specs/` без `<capability>/spec.md` |
| R-30 (совместно с 13) документ архитектуры противоречит себе | открыто | `service-architecture-stage1.md:45` против `03-mod-moderator-user.md:5` — без изменений |

## Находки

### 04-1.1-01 · S2 · `openspec/changes/*/specs/service-v1/spec.md` (39 файлов)

**Факт.** Подсчёт по 39 дельтам (`grep "^## \|^### "` + нормализация заголовков):

| Метрика | Значение |
|---|---:|
| Требований `###` всего | 215 |
| `ADDED` / `MODIFIED` / `REMOVED` / `RENAMED` | 187 / 27 / 1 / 0 |
| `### Requirement:` (26 changes) / `### Требование:` (13 changes) | 150 / 65 |
| `#### Scenario:` / `#### Сценарий:` | 450 / 201 |
| `MODIFIED` без базового `ADDED` (по нормализованному заголовку) | **17 из 27** |
| `MODIFIED` с базой только через суффикс «(из <change>)» | 6 |
| `MODIFIED` с буквально совпадающей базой | 4 |
| Заголовков, встречающихся в двух и более changes | 11 |
| Одно и то же имя `MODIFIED` дважды без `ADDED` | 2 («соблюдение языковой квоты», «отбор новостей для темы дня») |

Сироты Stage 1.1 (новые с прошлого ревью): `desk-publication-reliability-v1:21, :43, :56` —
оформлены как `MODIFIED`, но изменяют не требования дельт, а разделы `service-spec-v1.md`
(§3 суббота, §4.1 дайджест), которые для инструмента спекой не являются. Суффиксные:
`messenger-adaptation-editorial-v1:140, :159, :174`, `messenger-post-format-v1:164`,
`messenger-reader-link-v1:41`, `surface-actions-after-publication-v1:67`. У
`messenger-reader-link-v1:41-42` заголовок **переносится на вторую строку**, так что парсер видит
имя «Дайджест в мессенджерах (из messenger-post-format-v1 /».

**Риск.** `opsx-sync` (`.cursor/commands/opsx-sync.md:59-61`: «Find the requirement in main spec»)
не найдёт базу для 23 из 27 `MODIFIED` и по правилу `:57` («treat as implicit MODIFIED» только для
`ADDED`) либо остановится, либо добавит их как новые — слитая спека получит дубликаты
с расходящимся текстом. Каждый следующий change усугубляет: за две недели сирот стало на 5 больше.

**Рекомендация.** Отдельный change `spec-consolidation-v1` (без изменения кода), в котором:
(1) 17 сирот переоформить — 3 из `desk-publication-reliability-v1` в `ADDED` с явной ссылкой
на заменяемый абзац `service-spec-v1.md`; `moderator-pinned-…:182` — в `RENAMED` от
`moderator-auth-audit-v1:32`; остальные 13 — в `ADDED` (базы нет) либо привязать к найденной базе;
(2) у 6 суффиксных снять «(из …)» из заголовка и перенести ссылку в первую строку тела;
(3) `messenger-reader-link-v1:41` собрать заголовок в одну строку. Только после этого — 04-1.1-04.

**Оценка** M · **Этап** `Подготовка к следующему этапу` · **Зависимости** решение по 04-1.1-02
(язык заголовков) · **Тест вперёд?** нет (документы); проверка — `openspec validate --all`.

### 04-1.1-02 · S2 · `facts/openspec-validate-details.txt`, `openspec/config.yaml:16, 167-170`

**Факт.** 19 падений `validate` образуют два класса, не четыре (классификация по тексту ошибок
в пакете фактов, каждая строка проверена):

| Класс | Changes | Ошибка валидатора | Чем правится |
|---|---:|---|---|
| **A. Русский свободный формат** | 13: `admin-session-history`, `gigachat-source-quota`, `manual-editorial-cycles`, `moderator-auth-audit`, `moderator-auth-hardening`, `moderator-credentials-2fa`, `moderator-language-quota`, `moderator-pinned-admin…`, `moderator-publish-time`, `moderator-roles-admin`, `moderator-yandex-id`, `post-source-relevance`, `publish-time-picker-24h` | `no requirement entries parsed` → `No deltas found`; 65 заголовков `### Требование:`, 201 `#### Сценарий:` | **Только правилом проекта.** Переименование заголовков недостаточно: в этих 13 файлах 0 вхождений `SHALL`/`MUST` (проверено на `moderator-auth-audit-v1`, `admin-session-history-v1`), и валидатор тут же даст 65 × «must contain SHALL or MUST» — та самая проверка, что сработала в классе B |
| **B. Прозаический `MODIFIED`** | 6: `headline-prefix:70`, `source-language-pool:50`, `messenger-post-format:164`, `messenger-reader-link:41`, `messenger-adaptation-editorial:174`, `surface-actions-after-publication:67` | `must contain SHALL or MUST` (6) + `must include at least one scenario` (5; у `messenger-adaptation-editorial:174` сценарий есть) | **Переоформлением**, ~10 минут на блок: одна фраза с `SHALL` и один сценарий `WHEN/THEN`. Это «уточняющие» дельты, написанные абзацем |

«Кириллица в идентификаторах» отдельным классом не является: 26 changes с `### Requirement:` и
русскими названиями требований проходят валидатор. «Отсутствие сценариев» встречается только внутри
класса B.

**Риск.** Пока класс A не решён, 13 changes для инструмента «без дельт»: любое слияние через CLI
перенесёт из них ноль требований молча. Это 65 требований, среди них вся модель ролей и аудита.

**Рекомендация — правило проекта.** Валидатор важнее свободного формата **для spec-артефакта**,
потому что только он делает слияние и архивацию инструментальными; свободный русский остаётся для
proposal/design/tasks и для тел требований. Текст для `openspec/config.yaml`, раздел `rules.specs`
(заменить строку 168):

```yaml
  specs:
    - "Заголовки требований и сценариев — только в форме парсера: `### Requirement: <название по-русски>`
       и `#### Scenario: <название по-русски>`; формы `### Требование:` и `#### Сценарий:` запрещены —
       валидатор их не видит, и change считается пустым."
    - "Первая фраза каждого требования содержит модальность SHALL или SHALL NOT (латиницей); остальной
       текст, названия и сценарии — на русском."
    - "Каждое требование, включая MODIFIED, содержит хотя бы один сценарий WHEN/THEN."
    - "MODIFIED допустим только для требования, которое уже есть в openspec/specs/service-v1/spec.md
       под тем же заголовком; переименование — через RENAMED (FROM/TO), отмена — через REMOVED.
       Ссылка на исходный change пишется первой строкой тела, а не в заголовке."
    - "Дельта без ни одного ADDED/MODIFIED/REMOVED/RENAMED недопустима: change без изменения
       требований оформляется по правилу «рефакторинг без спеки» (см. rules.tasks)."
```

и в `context:` строку 16 дополнить: «…на русском языке; ключевые слова парсера OpenSpec
(`Requirement`, `Scenario`, `SHALL`, `WHEN`/`THEN`/`AND`) остаются латиницей». Класс A после этого
правится массово (13 файлов, механическая замена заголовков + 65 фраз с `SHALL`) в том же
`spec-consolidation-v1`.

**Оценка** S (правило) + M (переоформление 13 + 6) · **Этап** `Stage 1.1 / закрытие` (правило),
`Подготовка к следующему этапу` (переоформление) · **Зависимости** нет · **Тест вперёд?** нет;
критерий — `openspec validate --all` → 39 passed.

### 04-1.1-03 · S2 · `openspec/changes/archive/` пуст; `.cursor/commands/opsx-bulk-archive.md:58`

**Факт.** 34 из 39 changes выполнены на 100 % (`openspec list --json`), 5 держат 13 задач.
Все 39 пишут в одну capability `service-v1`, поэтому массовый выбор в `opsx-bulk-archive` даёт
конфликт «39 на 39» по определению `:58`. `opsx-archive.md:65` архивирует независимо от выбора
«sync/без sync», `:34-48` пропускает незакрытые задачи по подтверждению — барьеров у процедуры нет,
кроме `validate` (04-1.1-02).

**Порядок архивации** — хронологический по первому коммиту change (`git log --diff-filter=A --
proposal.md`; для 11 changes с `.openspec.yaml` даты `created` совпадают), порциями по дню,
с учётом четырёх цепочек `MODIFIED`; после каждой порции — `opsx-sync` в
`openspec/specs/service-v1/spec.md` и `openspec validate --specs`:

| Порция | Changes (в порядке слияния) | Примечание |
|---|---|---|
| 0 | `ai-news-web-service-v1` (2026-08-04) | база: 9 `ADDED`; **сначала** решение по 5 открытым пунктам (ниже) |
| 1 | `editorial-review-agents-v1`, `bilingual-ru-en-v1`, `source-titles-en-v1` (08-31) | |
| 2 | `post-structure-contract-v1` → `manual-publish-schedule-v1`, `editorial-desk-date-grouping-v1` (09-01) | `post-structure-contract:125` модифицирует `editorial-review-agents:9` |
| 3 | `moderator-publish-time-v1`, `manual-editorial-cycles-v1`, `post-source-relevance-v1`, `moderator-topic-plan-v1` (09-02) | |
| 4 | `moderator-language-quota-v1`, `gigachat-source-quota-v1`, `publish-time-picker-24h-v1` (09-03) | `publish-time-picker:24` → `moderator-publish-time:32` |
| 5 | `headline-prefix-v1`, `source-language-pool-v1`; затем `moderator-auth-audit-v1` → `moderator-auth-hardening-v1` → `moderator-roles-admin-v1` → `moderator-credentials-2fa-v1` → `moderator-yandex-id-v1` → `moderator-pinned-admin-and-self-registration-v1` → `admin-session-history-v1` (09-04) | `headline-prefix:70` → `post-structure-contract:11`; `pinned:182` — `RENAMED` от `auth-audit:32` |
| 6 | `headline-topic-echo-v1`, `alice-ai-art-images-api-v1` (09-05) | `topic-echo:77` → `headline-prefix:9` |
| 7 | `publication-surfaces-v1` (09-08), `cover-gallery-dirty-save-v1`, `generation-tuning-presets-v1` (09-09), `generation-preset-independence-v1` (09-10) | |
| 8 | `max-surface-v1`, `digest-editorial-corrections-v1`, `generation-preset-filled-defaults-v1` (09-11) | |
| 9 | `messenger-post-format-v1` → `surface-actions-after-publication-v1` → `surface-week-consolidation-v1` → `messenger-adaptation-editorial-v1` → `messenger-reader-link-v1` (09-14, порядок коммитов `93e94c8`→`60f988a`→`716388c`→`31b157e`→`1b51aa0`) | три `MODIFIED` подряд на «Дайджест в мессенджерах»; `REMOVED` для `:43` (04-1.1-05) |
| 10 | `generation-spend-ledger-v1`, `desk-publication-reliability-v1` (09-15) | |

**Пять незакрытых** — не архивировать с открытыми пунктами и не держать бессрочно, а перенести
задачи туда, где у них есть владелец, и архивировать:
- `ai-news-web-service-v1` T15 + 4 пункта DoD (`tasks.md:85,147-150`) — это критерии закрытия
  этапа, а не change; переносятся в документ закрытия Stage 1/1.1 (роль 2/9), change архивируется
  как база спеки;
- `bilingual-ru-en-v1` T32, T33 и `source-titles-en-v1` T18 — ручная приёмка с реальными
  провайдерами и индексация: перенос в `docs/manual-scenarios-checklist.md` (R-03 прошлого реестра
  ровно об этом);
- `publication-surfaces-v1` O1 (`caddy validate`) — в чеклист деплоя (роль 11); O2 — внешнее
  предусловие, не задача репозитория; **O3 — закрыть как выполненное** (04-1.1-06);
- `generation-spend-ledger-v1` T3 (цены GigaChat) — операционная задача, переносится в чеклист
  проверки цен; T13 — ручной сценарий, туда же, куда T15.

**Риск.** Пока архив пуст, `config.yaml:7` делает все 39 дельт нормативными одновременно — включая
отменённые требования (04-1.1-05) и обе редакции модели ролей.

**Оценка** L (порциями, каждая ≤ S) · **Этап** `Подготовка к следующему этапу` · **Зависимости**
04-1.1-01, 04-1.1-02, 04-1.1-05 · **Тест вперёд?** нет.

### 04-1.1-04 · S2 · `openspec/specs/service-v1/spec.md` — отсутствует; `openspec/specs/service-spec-v1.md:16`

**Факт.** Единый источник требований сегодня — три несогласованных слоя: (а) 215 требований
в 39 дельтах; (б) `service-spec-v1.md` (92 КБ, «Stage 1 MVP»), в который Stage 1.1 попал
выборочно — авто-адаптация `:87-89` ссылается на `surface_content`, `adapt_error`, поверхности,
которые документ нигде не вводит, при этом `:16` по-прежнему «Канал публикации: публичная
web-лента»; (в) README (EN) и `docs/deployment/07,08` (RU). В каноническом контракте
`04-external-scenarios-and-api-contracts.md` — 0 упоминаний `surface`, `/usage`, `/feeds`
при 27 новых маршрутах (13 поверхностей + 3 `feeds.py` + 7 `usage` + 4 `generation/profile`,
`facts/routes-*.txt`), хотя правки дайджеста и галерея обложек (`:642`, `:658`, `:697`) в него
внесены.

**Процедура получения канонической спеки** (ответ на вопрос §5.4 «Ответить»):
1. `spec-consolidation-v1` (04-1.1-01 + класс B из 04-1.1-02) — дельты становятся
   разрешимыми.
2. Создать `openspec/specs/service-v1/spec.md` пустым с разделом `## Requirements`
   (`opsx-sync.md:73-76` это предусматривает).
3. Слияние — **агентом по `opsx-sync`, порциями из 04-1.1-03**, а не скриптом: `opsx-sync.md:113-118`
   объявляет дельту «намерением», а не заменой, и `MODIFIED` без полного текста требует чтения.
   Скрипт годится только для проверки после слияния: число `### Requirement:` в каноне =
   187 `ADDED` − 1 `REMOVED` − дубликаты, разрешённые в шаге 1.
4. После каждой порции — `openspec validate --specs`, архивация порции.
5. `service-spec-v1.md` после слияния перестаёт быть источником требований: §4 переносится
   в канон (там, где требование уже есть в дельте, — удаляется из `service-spec-v1.md`, иначе —
   оформляется `ADDED` в `spec-consolidation-v1`), остаются §1–§3, §5–§7 как описательные.
6. Поддержание: правило из 04-1.1-02 («`MODIFIED` только к существующему заголовку канона»)
   делает следующее слияние однозначным; архивация — часть DoD каждого change.

**Риск.** Без канона ответ «что требуется от сервиса» собирается вручную из 39 файлов + README,
и роли 3/5/8 при рефакторинге проверяют поведение против README, а не против спеки.

**Оценка** L (шаги 1–4 по ≤ M) · **Этап** `Подготовка к следующему этапу` · **Зависимости**
04-1.1-01, 04-1.1-02 · **Тест вперёд?** нет.

### 04-1.1-05 · S2 · `openspec/changes/messenger-post-format-v1/specs/service-v1/spec.md:43`

**Факт.** Требование `ADDED` «Список источников отдельным сообщением» (три сценария, `:43-63`:
`followups[0]` начинается с `Источники:`, длинный список режется на несколько ответов) отменено
`messenger-adaptation-editorial-v1:159` («Новые публикации SHALL не отправлять ответы»,
`:140` «`RenderedPost.followups` SHALL быть пуст»), но ни `REMOVED`, ни `MODIFIED` для `:43`
не оформлено. Код: `app/surfaces/messenger.py:128` — `followups=()` безусловно; тесты
`tests/test_messenger_render.py:93, 100, 134` закрепляют пустые `followups`. README `:918`
и `07-surfaces.ru.md:603` согласны с кодом.

**Риск.** В слитой спеке два требования с противоположными `SHALL`; исполнитель, читающий
`messenger-post-format-v1` целиком (а «Статус и границы» `:11-14` говорит, что его требования
«остаются в силе»), реализует ответ с источниками заново.

**Рекомендация.** В `spec-consolidation-v1`: `## REMOVED Requirements` → `### Requirement:
Список источников отдельным сообщением` с одной строкой причины; в `messenger-adaptation-editorial-v1:159`
заголовок `MODIFIED` оставить, суффикс убрать (04-1.1-01).

**Оценка** S · **Этап** `Stage 1.1 / закрытие` · **Зависимости** нет · **Тест вперёд?** нет
(тесты уже закрепляют поведение кода).

### 04-1.1-06 · S3 · `openspec/changes/publication-surfaces-v1/tasks.md:138`

**Факт.** O3 «Поверхности для недельного дайджеста: модель данных готова, кабинет и адаптация —
нет» открыта, тогда как: `messenger-post-format-v1:149` «Дайджест в мессенджерах» (кабинет
показывает блок во вкладке дайджеста, `entity_kind=digest`), `desk-publication-reliability-v1:77`
(авто-адаптация после сборки дайджеста); код `app/surface_service.py:84` (`ENTITY_DIGEST`),
`app/service.py:3386` (`request_auto_adaptation(ENTITY_DIGEST, …)`); тесты
`tests/test_desk_publication_reliability.py:316`
(`test_a_digest_build_adapts_the_digest`). §4.4 (г) документа ревью опирается на эту строку как
на незакрытую задачу.

**Риск.** Старый change держится «в работе» из-за задачи, закрытой другим change; в реестре
ревью появляется ложный пункт «O3 не сделано».

**Рекомендация.** `- [x] O3 … — закрыто `messenger-post-format-v1`, `desk-publication-reliability-v1``.
Правило на будущее (в `rules.tasks`): «задача, закрытая другим change, помечается `[x]`
со ссылкой на него в том же коммите».

**Оценка** S · **Этап** `Stage 1.1 / закрытие` · **Зависимости** нет · **Тест вперёд?** нет.

### 04-1.1-07 · S4 · `app/surface_service.py:230`; `app/static/index.html:4502, 5352`

**Факт.** `SURFACE_ACTIONS[STATE_FAILED]` содержит `"retry"`. Действия `retry` нет ни в одной
дельте (`grep retry openspec/changes/*/specs` — только про `allow_insecure_retry`), нет маршрута
(`facts/routes-build_app.txt`: `unschedule`, `retract`, `publish`, `adapt`, `review`, `content`),
нет обработчика в `SurfaceService`, нет кнопки — карта кнопок `index.html:6858-6864` знает
`adapt/edit/publish/unschedule/retract`; ключи `surfaces.retry` (`:4502`, `:5352`) не используются.
Тест `tests/test_surface_publications.py:500` проверяет только подмножество `{adapt, edit, publish}`.
Аналогично `"schedule"` в `SURFACE_ACTIONS[STATE_RETRACTED]` (`:231`) не описан ни в
`surface-actions-after-publication-v1:28-30` (`retracted` → `publish, adapt, edit`), ни в
`surface-week-consolidation-v1:27-29` (`schedule` добавлен только в `published`).

Остальная машина состояний сошлась: `idle → scheduled → claimed → published | failed`
(`:1254, :1347, :1420, :1447`), `claimed → failed` по лизингу без `next_attempt_at` (`:1318-1320`,
спека `publication-surfaces-v1:98-102`, README `:1021-1027`), `scheduled → published | idle` по
`unschedule` (`:1273`, спека `surface-week-consolidation-v1:27-38`), `published → retracted`
(`:1551`), окно отзыва Telegram 48 ч до вызова API (`app/surfaces/telegram.py:218-222`, тест
`tests/test_telegram_render.py:247-266`).

**Риск.** Клиент API, доверяющий `describe()["actions"]`, получит действие, которого сервис
не принимает. Косметика, но это единственное место, где контракт `actions` шире спеки.

**Рекомендация.** Убрать `"retry"` из `:230` и два ключа i18n; либо описать `retry` в дельте
(тогда это новая функциональность — вне ревью). `"schedule"` для `retracted` — дописать в
`surface-week-consolidation-v1:28` одной фразой.

**Оценка** S · **Этап** `Технический долг` · **Зависимости** нет · **Тест вперёд?** да —
тест равенства `SURFACE_ACTIONS` со спекой (сейчас проверяется подмножество).

### 04-1.1-08 · S3 · `openspec/specs/glossary-identifiers-and-keys.md` (0 из 13 сущностей)

**Факт.** Ни одна из 13 сущностей Stage 1.1 не описана: `grep -c` по `surface_account`,
`surface_content`, `surface_publication`, `retract`, `adaptation`, `messenger`, `generation_usage`,
`usage_rate`, `preset`, `profile`, `post_image`, `post_image_link`, «поверхност» — везде 0. Файл
правился в Stage 1.1 один раз (`1b51aa0`, 2026-09-14) — только ссылка «Читать на {host}» в
`published_posts.id` и `week_key`. Раздел «Связанные спецификации» `:242-250` не знает о дельтах
Stage 1.1. Терминология: в коде и API — `surface` (единообразно, `app/surfaces/`, 13 маршрутов
`/api/surfaces`, `/…/surfaces`); в UI RU — «поверхность» (17 ключей `I18N`) и «канал» (2 ключа, оба
о канале Telegram/MAX как чате); README — `surface` 46 / `channel` 15; `07-surfaces.ru.md` —
«поверхность» 24 / «канал» 50. Смешение объяснимо (канал = чат площадки), но нигде не определено.

**Риск.** Нарушений глоссария нет (как и в прошлом ревью — пробел покрытия), но ключи
`entity_key`, `surface_id`, `call_id`, `owner_kind/owner_id`, `idempotency_key` публикаций и
`request_id` — четыре разных идентификатора идемпотентности в одной системе без словаря.

**Рекомендация.** Дополнить глоссарий 13 статьями по образцу `request_id` `:27-42`
(что это, где используется, пример); ввести пару определений «поверхность (surface) — сущность
`surface_accounts`; канал — чат площадки, куда поверхность публикует». Источник фактов — «Статус
и границы» дельт и `db.py:183-242, :358-407`.

**Оценка** M · **Этап** `Stage 1.1 / закрытие` · **Зависимости** нет · **Тест вперёд?** нет.

### 04-1.1-09 · S3 · `openspec/config.yaml:11, 18-25, 75`; `openspec/specs/service-spec-v1.md:1, 5, 680-716`

**Факт.** Модель этапов (содержательно — роль 2) оформляется в двух местах, и оба сейчас
противоречат факту: `config.yaml:11` «нормативный baseline — фактически реализованный Stage 1
MVP», `:18-25` «Реализовано в Stage 1 MVP» включает леджер (2026-09-15), `:75` «SSH-деплой —
planned/future» при `deploy.yml`; `service-spec-v1.md:1, :5` «Stage 1 MVP», `:707-716` этапы 2–3
«реализовано». Ни «Stage 1.1», ни модели следующих этапов нет.

**Куда переносить решение роли 2** (только структура, без содержания):
- `config.yaml` `context:` — заменить блок `:11` и `:18-25` на два блока: «Этапы» (перечень этапов
  с датами и списком changes каждого — Stage 1 = changes до `8516f30`, Stage 1.1 = 14 changes
  из §1 + `efb7bbd`; критерий закрытия — ссылка на документ приёмки) и «Реализовано» без привязки
  к номеру этапа (сейчас номер этапа — единственное, что устаревает в каждой строке). `:75` —
  удалить. `:9-10` — удалить (файлов нет с `b838fc9`). Блок `general:` `:176-180` — распределить
  по `proposal/design/specs/tasks` (АН-03).
- `service-spec-v1.md` §7 `:680-716` — удалить целиком: «этапы разработки» описывают путь
  к Stage 1, пройденный в августе; заменить одной строкой-ссылкой на модель этапов в
  `config.yaml`. Заголовок `:1` и `:5` — снять «Stage 1 MVP». Статусы `:709-710`, `:716`
  переносить некуда — это констатации, а не требования.
- `pyproject.toml:8` и `README.md:1` — «Stage 1 MVP» → техписатель.

**Оценка** S (после решения роли 2) · **Этап** `Stage 1.1 / закрытие` · **Зависимости** решение
роли 2 по 4.1 · **Тест вперёд?** нет.

### 04-1.1-10 · S3 · `openspec/config.yaml:7`, `docs/review/refactoring-log.md` §8 — правило оформления рефакторинга без изменения спеки

**Факт.** Буквального правила «каждое изменение — отдельный change» в `config.yaml` нет; оно
следует из `:7` («нормативны только `config.yaml`, `changes/**`, `specs/**`»). Прецедент уже
есть и работает: `efb7bbd` «refactor(stage-1): move covers out of SQLite, add schema migrations,
narrow the publication lock» оформлен **без change**, с записью в `refactoring-log.md` §8.2-8.3,
и это единственная работа Stage 1.1, у которой есть журнал «правка → ревью правки». При этом
валидатор отвергает change без дельты (`No deltas found`, `facts/openspec-validate-details.txt:10`),
то есть «change с пустой дельтой» как форма невозможен.

**Правило (версия аналитика; роль 1 даёт свою, сведение — у оркестратора).** Три вида работ:

| Вид | Признак | Оформление |
|---|---|---|
| **Функциональное изменение** | меняется хотя бы одно требование канона или добавляется новое | OpenSpec change с дельтой (`ADDED/MODIFIED/REMOVED/RENAMED`), как сейчас |
| **Рефакторинг** | ни одно требование не меняется; меняются модули, маршруты внутри тех же путей, схема без изменения наблюдаемого поведения | без change. Коммит `refactor(<зона>): …`; запись в `docs/review/refactoring-log-stage1.1.md`: цель, находка реестра (`ID`), что защищает (тесты поимённо), что сознательно не трогали. В дельте ближайшего change — ничего |
| **Рефакторинг, задевающий спеку** | переименование маршрута, таблицы, поля ответа, статуса — то, что канон называет по имени | change с дельтой `RENAMED`/`MODIFIED` только на затронутые требования + запись в журнале; код и дельта в одном коммите |

Текст для `config.yaml`, `rules.tasks` (добавить):

```yaml
    - "Работа, не меняющая ни одного требования (рефакторинг, вынос модулей, тесты, документация),
       OpenSpec change не получает: коммит с префиксом refactor/test/docs и запись в
       docs/review/refactoring-log-stage1.1.md с указанием находки реестра и защищающих тестов.
       Если рефакторинг переименовывает то, что спека называет по имени (маршрут, таблица, поле,
       статус), оформляется change с дельтой RENAMED/MODIFIED только на затронутые требования."
```

Критерий различения для спорных случаев: если `openspec validate` change'а падает на «No deltas
found» — это рефакторинг, и change не нужен.

**Оценка** S · **Этап** `Stage 1.1 / закрытие` · **Зависимости** сведение с ролью 1 ·
**Тест вперёд?** нет.

### 04-1.1-11 · S3 · `openspec/specs/stage_1/service-architecture/` — шесть документов Stage 1 без поверхностей и леджера

**Факт.** `04-external-scenarios-and-api-contracts.md` (899 строк, последняя правка `52fbe5d`
2026-09-17) обновлялся в Stage 1.1 (правки дайджеста `:642`, галерея `:658`, `:697`), но 27
маршрутов поверхностей, лент, леджера и профиля генерации в нём отсутствуют; `service-architecture-stage1.md`
не правился с `efb7bbd` и несёт четыре ложных утверждения (АН-06). Отдельных архитектурных
документов для поверхностей и леджера нет; их роль исполняют `design.md` дельт
(`publication-surfaces-v1/design.md` §1–§8 — восемь решений с «почему») и `docs/deployment/07, 08`.

**Ответ на вопрос 7 чеклиста.** Новые документы уровня `service-architecture-stage1.md` не нужны:
`design.md` changes уже содержат решения, и дублировать их — повторить ошибку R-28 («список
маршрутов в пяти местах»). Нужно одно: **§5 контракта дополнить** тремя подразделами (5.5
Поверхности: 13 маршрутов + `feeds.py` 3; 5.6 Расходы: 7; 5.7 Профиль генерации: 4) в том же
формате, что 5.4g/5.4h, со ссылкой на дельту как источник требования. Машина состояний
`surface_publications` — одной таблицей «состояние → допустимые действия → переход» там же
(сейчас она есть только в коде `surface_service.py:225-232` и абзацем в README `:1013-1027`).

**Оценка** M · **Этап** `Подготовка к следующему этапу` · **Зависимости** 04-1.1-07 (что именно
описывать) · **Тест вперёд?** нет.

## Спека ↔ код по 14 changes Stage 1.1 — выборочная сверка

По 2–3 требования на change, ссылки в обе стороны. «✓» — сошлось полностью.

| Change | Требование (дельта) | Код | Тест | Итог |
|---|---|---|---|---|
| `publication-surfaces-v1` | `:86-107` идемпотентность, лизинг `claimed` | `surface_service.py:1305-1323` (`_release_expired_claims`, `next_attempt_at = NULL`), `:1326-1353` (`_claim` CAS) | `tests/test_surface_dispatch.py`, `test_surface_lock_contention.py` (по «Статус и границы» `:5-8`) | ✓ |
| | `:73-84` доставка вне `db.lock` | `runtime_scheduler.py:31-38` | `tests/test_surface_lock_contention.py` | ✓ |
| | `:131-142` admin на учётные данные, moderator на публикацию | `moderation_api.py` гейты (роль 10) | `tests/test_auth_matrix.py` | ✓ |
| `surface-actions-after-publication-v1` | `:17-30` действия по состояниям | `surface_service.py:225-232` | `tests/test_surface_publications.py:497-500` (подмножество) | ✓ с избытком `retry`, `schedule@retracted` → 04-1.1-07 |
| | `:32-49` переопубликация снимает прежнее сообщение, отказ снятия не блокирует | `surface_service.py:1364-1380` (`_previous_receipt`), `:1415` | `test_surface_publications.py` «after publication…» | ✓ |
| `surface-week-consolidation-v1` | `:12-25` окно отзыва 48 ч до API | `surfaces/telegram.py:214-222`; `TELEGRAM_SPEC.retract_window_hours=48` `base.py:114` | `test_telegram_render.py:236-266` | ✓ |
| | `:27-38` `unschedule` → `published`/`idle` | `surface_service.py:1271-1278` | `test_surface_publications.py:630-632` | ✓ |
| | `:40-48` общие helper'ы | `surfaces/messenger.py:43, 55, 71`; импорт `telegram.py:34-36`, `max.py:41-43` | `test_messenger_render.py` | ✓ |
| `max-surface-v1` | `:24-53` Bot API `platform-api2.max.ru`, `attachments`, лимит 4000 | `surfaces/max.py:48, 240-245`; `config.py:288, 494-496`; `base.py:168` | `tests/test_max_render.py`, `test_max_api.py` | ✓ |
| `messenger-post-format-v1` | `:20-41` 700 видимых знаков, ссылка и авторство вне бюджета | `base.py:81` `MESSENGER_BODY_LIMIT = 700` → `messenger.py:126`; `base.py:92, :169` `adapt_budget`; промпт `content_generation.py:925-935` `{limit}` | `test_messenger_render.py:110-121` (`limit == 700`, «701 из 700») | ✓ — число в одном месте |
| | `:43-63` источники отдельным сообщением | `messenger.py:128` `followups=()` | `test_messenger_render.py:93` | **✗ мёртвое требование** → 04-1.1-05 |
| | `:92-119` общая версия с Telegram, MAX 400 | `surface_service.py:1180-1189` (`_resolve_body`, `shared_from`) | `test_surface_api.py` | ✓ |
| `messenger-adaptation-editorial-v1` | `:20-40` ≤ 3 раундов, одобрение не отменяет проверок | `config.py:67` (`le=3`); `content_generation.py:1790`; `editorial_review.py:1355` | `test_messenger_editorial.py:207, 274, 486, 518` | ✓ |
| `messenger-reader-link-v1` | `:14-21` `/?week=…#post-{id}`, `#digest` | `surface_service.py:273, :361` | `test_messenger_render.py` | ✓ |
| `generation-spend-ledger-v1` | `:92-108` актор/триггер/владелец | `usage_tracking.py:90-126, 140-161`; `service.py:2058` (`actor=ACTOR_SCHEDULER`); `moderation_api.py:718` (`moderator_api_user`) | `test_usage_ledger.py:586, 601, 612, 684` | ✓ |
| | `:131-148` доступ: токен 403, модератор — свои | (роль 10) | `test_usage_ledger.py:734, 794, 811` | ✓ |
| | `:150-158` в леджере нет текстов, `error` ≤ 200 | `usage_tracking.py:203-221` (`error_code`: только `HTTP NNN` или класс исключения) | `test_usage_ledger.py:192, 203` | ✓ (строже спеки: не 200 символов, а код) |
| `generation-tuning-presets-v1` | `:96-104` ≤ 25 пресетов | `generation_profile.py:48, 793-794` | `test_generation_profile.py:296` | ✓ |
| | `:106-122` стандартный пресет не хранится, сброс удаляет строку | `generation_profile.py` | `test_generation_profile.py:320, 372` | ✓ |
| `generation-preset-independence-v1` | `:102-125` thinking удлиняет таймаут автора, не редактора | `content_generation.py:586-600` | `test_generation_profile.py:843, 865, 886, 908` | ✓ |
| `generation-preset-filled-defaults-v1` | `:48-73` гидратация при записи, не при чтении | `generation_profile.py:574, 772-779, 887` | `test_generation_profile_ui.py:200` | ✓ |
| `cover-gallery-dirty-save-v1` | `:46-70` превью без `select-image`, сохранение вызывает его | маршрут `moderation_api.py:3262` | `tests/test_draft_editing_ui.py:127, 155, 202, 222`; контракт `test_cover_selection.py:96, 219` | ✓ (UI-часть — подстрочные тесты, роль 6/8) |
| `digest-editorial-corrections-v1` | `:16-30` `POST /digests/{week_key}/edit` тем же контрактом | `moderation_api.py:4295`; `service.py:3922` | `tests/test_digest_editing.py` | ✓ |
| `desk-publication-reliability-v1` | `:77-98` авто-адаптация после генерации и сборки дайджеста, выключатель | `service.py:2386, 3386, 4438`; `surface_service.py:956`; `config.py:263` | `test_desk_publication_reliability.py:271, 296, 316, 367` | ✓ |
| | `:21-73` суббота, одобренная версия дня, дайджест с упавшей обложкой | `service.py:2060` (`run_scheduler_tick`) | `test_manual_saturday_post.py`, `test_desk_publication_reliability.py` | ✓ (по «Статус и границы» `:5-12`) |

**Что первично при расхождении** (правило `STAGE1-DOCS-INDEX.md:68` — код и тесты): во всех трёх
расхождениях код первичен; правится документ (`:43` → `REMOVED`, O3 → `[x]`) или мёртвый токен
в коде (`retry`).

## План работ в зоне

| Шаг | Что | Закрывает | Оценка | Зависит от | Тест вперёд | Риск для прода | Отдельный change? |
|---|---|---|---|---|---|---|---|
| 1 | Правило `rules.specs` (форма заголовков, `SHALL`, `MODIFIED` только к канону) и правило рефакторинга в `rules.tasks`; `general:` → по артефактам | 04-1.1-02, 04-1.1-10, АН-03 | S | сведение с ролью 1 | нет | нет | нет (`config.yaml`, документ) |
| 2 | `config.yaml:9-10, :75` — удалить; АН-06 семь утверждений — исправить (совместно с ролью 13) | R-55, 04-1.1-09 (часть) | S | — | нет | нет | нет |
| 3 | `publication-surfaces-v1/tasks.md:138` O3 → `[x]` со ссылкой | 04-1.1-06 | S | — | нет | нет | нет |
| 4 | Change `spec-consolidation-v1`: класс B (6 блоков), `REMOVED` для `messenger-post-format:43`, суффиксы (6), перенос заголовка `messenger-reader-link:41`, 17 сирот, `RENAMED` для ролей | 04-1.1-01, 04-1.1-05, класс B 04-1.1-02 | M | шаг 1 | нет | нет | да — один |
| 5 | Тот же change: класс A — 13 файлов, 65 заголовков + `SHALL`, 201 заголовок сценариев | класс A 04-1.1-02, R-31 | M | шаг 1, 4 | нет | нет | тот же |
| 6 | `openspec validate --all` → 39/39; `openspec show --json` — проверить `## Почему` после шага 1 (если CLI требует `## Why`, решение по `rules.proposal:158` — отдельно) | R-31, АН-02 | S | шаг 5 | нет | нет | — |
| 7 | Создать `openspec/specs/service-v1/spec.md`; слить порцию 0 (`ai-news-web-service-v1`) через `opsx-sync`; открытые T15/DoD перенести по 04-1.1-03; архивировать | 04-1.1-04, R-32 (начало), R-54 (начало) | M | шаг 6, решение роли 2 по DoD | нет | нет | нет (архивация) |
| 8 | Порции 1–6 (Stage 1, 25 changes) по таблице 04-1.1-03, `validate --specs` после каждой | R-32, R-54 | L (6 × S) | шаг 7 | нет | нет | нет |
| 9 | Порции 7–10 (Stage 1.1, 14 changes); перенос O1, T3, T13, T18, T32, T33 по 04-1.1-03 | R-32, R-54, 04-1.1-03 | M | шаг 8, роли 2/9/11 принимают перенесённые задачи | нет | нет | нет |
| 10 | `service-spec-v1.md` §4 → канон, §7 → удалить, заголовок без «Stage 1 MVP»; `config.yaml` блок этапов по решению роли 2 | 04-1.1-09, R-01 (оформление) | M | шаг 9, решение роли 2 | нет | нет | часть `spec-consolidation-v1` или следующий |
| 11 | Глоссарий: 13 статей + пара «поверхность/канал» | 04-1.1-08 | M | — | нет | нет | нет |
| 12 | §5 контракта: 5.5–5.7 (27 маршрутов) + таблица состояний `surface_publications` | 04-1.1-11, R-28 (часть) | M | шаг 13 | нет | нет | нет |
| 13 | `surface_service.py:230-231` — убрать `retry`, описать `schedule@retracted`; тест равенства `SURFACE_ACTIONS` со спекой | 04-1.1-07 | S | — | да | нет (мёртвый токен) | нет (рефакторинг по правилу шага 1) |
| 14 | Удалить пустые `openspec/specs/stage_2/`, `stage_3/` | АН-08 | S | шаг 10 | нет | нет | нет |

Шаги 1–3 — немедленно, независимо от волны 2. Шаги 4–9 — один исполнитель последовательно
(параллельная архивация двумя агентами даст конфликт в одном файле канона). Шаг 13 — после
пробы на тестовом канале не требует: меняется только таблица действий, не диспетчер.

## Сильные стороны

- **«Статус и границы» в каждой дельте Stage 1.1** (`publication-surfaces-v1:3-19`,
  `messenger-post-format-v1:3-16`, `desk-publication-reliability-v1:3-17`, `generation-spend-ledger-v1:3-18`)
  называет защищающие тесты поимённо и перечисляет, какие требования прежних changes остаются
  в силе. Это лучше, чем в Stage 1 (23 из 39 дельт имеют раздел), и это готовый вход для
  характеризационной сети роли 8. При переоформлении (04-1.1-01) раздел сохранять дословно.
- **Число 700 — одна константа** `MESSENGER_BODY_LIMIT` (`base.py:81`), от которой считаются
  `adapt_budget` обеих поверхностей, лимит рендера и `{limit}` в промпте адаптации; спека,
  код и тест называют одно число. Не разносить.
- **Спека идемпотентности и лизинга** (`publication-surfaces-v1:86-107`) читается как транскрипт
  `_release_expired_claims`/`_claim` — тот же уровень дисциплины, что у `post-structure-contract-v1`
  в прошлом ревью. `design.md` §4 объясняет, почему прерванная отправка не повторяется.
- **Леджер строже спеки** там, где это безопасно: `error_code()` (`usage_tracking.py:203-221`)
  хранит только код, а не «≤ 200 символов», и тест `:203` это закрепляет.
- `desk-publication-reliability-v1` и `surface-week-consolidation-v1` — образец «уточняющего»
  change: короткий, с явной ссылкой на уточняемые changes и без переписывания их требований.

## Наблюдения

- Дельты Stage 1.1 всё чаще ссылаются друг на друга в заголовках («(из messenger-post-format-v1)»)
  — это признак того, что автору не хватало канона, к которому писать `MODIFIED`; после шага 7
  плана потребность исчезнет сама.
- `openspec show --json` требует `## Why`, а `config.yaml:158` предписывает «Почему»; если CLI
  не настраивается, единственный выход — англоязычный заголовок с русским текстом, как и для
  `Requirement:`. Проверить `openspec` 1.6.0 на поддержку локализованных заголовков не удалось
  без записи в репозиторий.
- `ai-news-web-service-v1` продолжает редактироваться в Stage 1.1 (`52fbe5d`, `b17829e`) как
  «живой» документ базовых требований — то есть де-факто исполняет роль канона, которого нет.
  После слияния такие правки должны идти в `openspec/specs/service-v1/spec.md` через change.
- Четыре идентификатора идемпотентности (`request_id`, `idempotency_key` публикаций,
  `call_id` леджера, `editorial_review_request_id`) — тема для глоссария, не дефект.

## Передать роли X

- **Роли 1:** правило рефакторинга — моя версия в 04-1.1-10, критерий различения «падает на No
  deltas found → change не нужен»; архивацию и слияние вести одним исполнителем (шаги 4–9).
- **Роли 2:** куда класть модель этапов — 04-1.1-09; T15 и четыре пункта DoD
  `ai-news-web-service-v1` — нужен владелец до архивации порции 0; O3 закрыт.
- **Роли 3:** `SURFACE_ACTIONS[failed]` содержит мёртвый `retry` (04-1.1-07); машина состояний
  `surface_publications` нигде не нарисована таблицей.
- **Роли 5:** `retry` в `surface_service.py:230` — удалить или реализовать; `schedule` для
  `retracted` — задокументировать.
- **Роли 8:** `tests/test_surface_publications.py:500` проверяет подмножество `SURFACE_ACTIONS`;
  нужен тест равенства со спекой.
- **Роли 9/11:** перенос O1 (`caddy validate`), T3, T13, T18, T32, T33 в чеклисты при архивации
  (04-1.1-03).
- **Роли 13:** АН-06 — все семь утверждений живы; `service-spec-v1.md:16` «канал публикации —
  web-лента» устарел; §5 контракта без 27 маршрутов (04-1.1-11); глоссарий (04-1.1-08).
- **Роли 14:** ключи `surfaces.retry` (`index.html:4502, 5352`) не используются.
