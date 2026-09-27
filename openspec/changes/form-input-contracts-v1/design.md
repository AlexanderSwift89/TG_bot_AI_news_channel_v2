# Design: form-input-contracts-v1

Статус: предложение. Замечание владельца OR-2, ветка `owner-remarks` (Р-П10), релиз R1. Шаги — в
`tasks.md`; вёрстка тех же форм на телефоне и планшете — `responsive-forms-v1`.

## Что не меняется

- Машина состояний материала (`draft_created → awaiting_moderation → approved | rejected |
  expired_sla → published | skipped`), расписание будни/суббота/воскресенье, SLA модерации, RU/EN-квота,
  публикация, поверхности и планировщик не затрагиваются. Правило 0 = «генерация запрещена» остаётся:
  тик пропускает такого владельца с `budget_exhausted`, как любого с исчерпанным лимитом.
- Данные. Лимит — `moderator_accounts.monthly_budget_rub_micros INTEGER` в микрорублях (`MICRO =
  1 000 000`), курс — текст в `runtime_settings.budget_fx_usd_rub`. Формат денег в API — фиксированная
  точка с шестью знаками (`format_micros`: `"300.500000"`), его закрепляет `tests/test_owner_budget.py`.
  Снимка схемы, строки в `deploy/db_counters.py` и акта счётчиков изменение не требует.
- Маршруты не добавляются: счётчики `tests/test_auth_matrix.py` и `tests/test_owner_isolation.py`
  прежние. Новых кодов ошибок нет: лимит и курс отказывают `budget_invalid` (правило
  `monthly budget must…` в `app/api/errors.py`), границы полей — стандартным списком 422 pydantic.

## Правила разбора

### Лимит на месяц (`app/budget.py`, `rub_micros_from_text`)

Проверки по порядку, каждая останавливает разбор:

1. Нормализация: обрезать края; удалить пробелы U+0020, U+00A0, U+2009, U+202F; снять один
   завершающий `₽`; заменить одну запятую точкой.
2. Пусто → `monthly budget must be a number of roubles`.
3. Ведущий минус (`-5`, `-0`, `-0.01`) → `monthly budget must not be negative` (прежний текст).
4. Нет полного совпадения с `[0-9]+(\.[0-9]+)?` — только цифры ASCII, без знака, экспоненты,
   подчёркиваний, `NaN`/`Infinity` и полноширинных цифр; вторая запятая или точка тоже сюда →
   `monthly budget must be a number of roubles, like 1500.50`.
5. Больше двух знаков после точки, не считая нулей в конце дробной части, → `monthly budget must
   have at most two decimal places`. Нули в конце — не точность: ответ бюджета отдаёт шесть знаков
   (`"1500.000000"`), и этот текст должен сохраняться обратно; `300.505` и `300.5050001` по-прежнему
   отклоняются (поправка по ревью R1).
6. Больше `MAX_MONTHLY_BUDGET_RUB = 10 000 000` → `monthly budget must not exceed 10000000 roubles`.
7. Результат — `int(Decimal(text) * MICRO)`: после проверок умножение точное, `ArithmeticError`
   наружу не выходит.

Каждый текст начинается с `monthly budget must` (→ `budget_invalid`, 422) и не содержит
` must be at most … characters` (правило `field_too_long`). `1,500.50` и `1.500,50` не угадываются, а
отклоняются: после замены запятой в них две точки.

### Курс USD→RUB (`fx_from_text` — ввод, `parse_fx` — чтение)

- Ввод строгий: та же нормализация, полное совпадение, не больше `FX_FRACTION_DIGITS = 4` знаков,
  диапазон `FX_MIN_USD_RUB = 1` … `FX_MAX_USD_RUB = 1000`; нули в конце дробной части в знаки не
  входят. Хранится каноничный текст: точка, без ведущих нулей и без нулей в конце дробной части
  (`92,5` → `92.5`, `92.500000` → `92.5`). Отказ — `monthly budget must be measured with a rate from 1 to 1000
  roubles per dollar, at most four decimals` (→ `budget_invalid`, как закрепляет
  `tests/test_owner_budget.py` для курса `0`). Кабинет знает, какую форму отправил, и выбирает текст
  под полем курса сам, поэтому отдельный код не нужен.
- Чтение терпимое: курс, сохранённый до правила, продолжает работать, если это конечное число больше
  0 и не больше 1 000 000. Всё остальное — пусто, не число, `Infinity`, `NaN`, `1e999999` — «курса
  нет»: `fx.usd_rub = null` (и `fx.updated_at = null`), долларовый расход идёт в `unconverted`,
  конечный лимит при доступном DeepSeek требует нового курса (`budget_fx_required`). Проверка
  `is_finite()` стоит первой: сравнение `NaN` с нулём само бросает `InvalidOperation`. Верхняя граница
  чтения нужна потому, что `Decimal(micros) * 1e999999` переполняет контекст `decimal`, а
  неправдоподобный курс делает сумму бессмысленной.

### Цена тарифа (`app/usage_rate_sync.py`, `_micros`)

Шесть знаков остаются: цена за миллион токенов бывает меньше копейки. Добавляются две проверки:
значение конечно (`Infinity` иначе падало в `int()` с `OverflowError`), и ненулевая цена не меньше
одной микроединицы (иначе `0.0000001` молча становилась бесплатной). `validate_rate_fields`
перехватывает `ArithmeticError`, `ValueError` и `TypeError`, так что `InvalidOperation` и
`OverflowError` становятся отказом `price must be a non-negative number…` (422 ручной цены, неудачная
проверка страницы DeepSeek или фида).

### Параметры пресета (`app/generation_profile.py`, `_clean_number`)

После проверки типа число приводится к `float` внутри `try` (целое из 400 цифр даёт
`OverflowError`) и проверяется `math.isfinite`. Отказ — на русском, как у соседних проверок, потому что
`validate_profile_payload` показывает причину модератору как есть: «пресет «…»: параметр «…» должен
быть конечным числом». Сырой JSON `NaN` и `Infinity` иначе проходил сравнения с границами, сохранялся и
ломал ответ профиля (`JSONResponse` не сериализует `NaN`).

## Пределы полей

Один предел — одна константа на сервере; кабинет держит копию в `FIELD_LIMITS`, и
`tests/test_form_limits.py` сверяет их.

| Поле | Предел | Источник на сервере |
|---|---|---|
| Месячный лимит | 0 … 10 000 000 ₽, ≤ 2 знаков; в поле `maxlength` 16 | `app/budget.py`: `MAX_MONTHLY_BUDGET_RUB`, `BUDGET_FRACTION_DIGITS` |
| Курс USD→RUB | 1 … 1000, ≤ 4 знаков; в поле `maxlength` 12 | `app/budget.py`: `FX_MIN_USD_RUB`, `FX_MAX_USD_RUB`, `FX_FRACTION_DIGITS` |
| Цена тарифа | 0 … 1 000 000 единиц, ≤ 6 знаков, конечная, ненулевая ≥ 0,000001; текст ≤ 32 | `usage_rate_sync._PRICE_LIMIT_MICROS`, `UsageRateRequest.price` |
| Параметр пресета | конечное число в границах `ParameterSpec` | `app/generation_profile.py` |
| Заметка модератора `comment_text` | 4000 | `MAX_MODERATOR_NOTE_CHARS` (`app/material.py`) |
| Текст правки RU/EN | 20 000 | `MAX_MANUAL_BODY_CHARS` |
| Рекомендации к тексту и обложке, промпт обложки | 4000 | `MAX_MODERATOR_NOTE_CHARS` |
| Версия для поверхности: заголовок / текст / адрес обложки | 200 / 20 000 / 2048 | `app.surfaces.dzen.MAX_TITLE_CHARS`, `MAX_MANUAL_BODY_CHARS`, константа `app/api/surfaces.py` |
| Учётные данные поверхности: название / число полей / ключ / значение / секрет | 120 / 32 / 1 … 64 / 2048 / 4096 | `SurfaceAccountRequest`, константы `app/api/surfaces.py` |
| Время публикации (стол и поверхности) | ≤ 40 символов, от «сейчас» до +90 дней; вне окна и нечитаемое — `publish_time_invalid` (422) на обоих маршрутах | `MAX_PUBLISH_AT_CHARS`, `MAX_MANUAL_SCHEDULE_DAYS` |
| Идентификатор запроса `request_id` (решения, публикация и циклы поверхности) | 128 | `MAX_REQUEST_ID_CHARS` (`app/api/requests.py`) |
| Каналы одной публикации `surface_ids` | ≤ 64 × ≤ 64 | `SURFACE_IDS_MAX`, `SURFACE_ID_MAX` (`app/api/surfaces.py`) |
| Логин | 3 … 64, `^[a-z0-9._-]{3,64}$` после `strip().lower()` | `CreateAccountRequest.login`, `auth_accounts.LOGIN_PATTERN` |
| Электронная почта | 320 | `EmailChallengeRequest.email`, `CreateAccountRequest.email` |
| Пароль: новый / текущий / вход | 12 … 256 / ≤ 256 / ≤ 1024 | `MIN_`/`MAX_PASSWORD_LENGTH`, `CredentialsChangeRequest`, `LoginRequest` |
| Код подтверждения | 6 в поле, ≤ 16 на сервере | `LoginVerifyRequest.code` |
| Название пресета / модель пресета / ручная модель тарифа / заметка к цене / заметка к заявке на доступ | 40 / 64 / 128 / 200 / 500 | `GenerationPresetRequest`, `UsageRateRequest`, `AccessRequest` |
| Тема: название / ключевые слова / идентификатор | 80 / ≤ 30 × ≤ 60 / 40 | `app/topic_plan.py`, `TopicDefinitionRequest.slug` |
| История сеансов: `date_from`, `date_to` / `account_id` | 32 / 64 | параметры `admin_sessions` |
| Языковая квота / раунды редактуры | целое 1 … 99 / целое 1 … 5 | `LanguageQuotaRequest`, `MAX_MANUAL_REVIEW_ROUNDS` |

## Прежние значения

- Лимит, сохранённый с долями копейки, не переписывается и не мигрирует: API отдаёт его как есть
  (`"300.505000"`), кабинет показывает до копейки с округлением половины вверх (`300,51`) и так же
  подставляет в поле. Повторное сохранение подставленного значения меняет потолок меньше чем на
  копейку; это видно в журнале (`account_budget_set`). Лимит выше нового потолка тоже остаётся до
  следующей правки.
- Курс — правило терпимого чтения выше. Значение вроде `1e2` продолжает работать, `Infinity`
  становится «курса нет» вместо 500.
- До выкладки владелец или SRE снимает на ВМ только для чтения (P-4a плана серии):
  `SELECT value FROM runtime_settings WHERE key = 'budget_fx_usd_rub'` и
  `SELECT COUNT(*) FROM moderator_accounts WHERE monthly_budget_rub_micros IS NOT NULL AND
  (monthly_budget_rub_micros % 10000 != 0 OR monthly_budget_rub_micros > 10000000000000)`;
  результат — строкой журнала реестра.

## Ревизия мест ввода

Кабинет — `app/static/index.html` и поля, которые строит `app/static/app.js`; сайт —
`app/static/business/`, `privacy/`. «Шаг» — номер шага плана серии (FORMS n, ACCESS n, TOPICS n,
AUTH n, SHOWCASE n); строки 46–51 — поля, которые добавляют или убирают другие потоки серии;
строки 52–54 — остатки ревизии, найденные ревью фронтенда R1 (шаг «R1»).

| № | Место | Клиент сейчас | Сервер сейчас | Вердикт | Шаг |
|---|---|---|---|---|---|
| 1 | `#comment` (`index.html:196`), `#digestComment` (491) | `textarea` без `maxlength` | `comment_text` без предела (`requests.py:29, 40, 54, 67`) | предел 4000 с обеих сторон | FORMS 6, 8 |
| 2 | `#editBodyRu`, `#editBodyEn` (227, 232), `#digestEditBodyRu`, `#digestEditBodyEn` (522, 527) | без `maxlength` | 20 000 (`requests.py:106-107`) | `maxlength=20000`; переполнение сейчас — «[object Object]» | FORMS 8 |
| 3 | `#editTextGuidance`, `#editImageGuidance`, `#editImagePrompt` (237–247), то же у дайджеста (532–542) | без `maxlength` | 4000 (`requests.py:108-110`) | `maxlength=4000` | FORMS 8 |
| 4 | `#reviewRoundsInput` (290), `#digestReviewRoundsInput` (585) | `number` 1…5, `parseInt` (`app.js:7210, 8175`) | целое 1…5 (`requests.py:77`) | `2.5` сейчас уходит как `2`; целое без обрезки | FORMS 9 |
| 5 | Раунды формы правки (`app.js:7579`) | `parseInt` | целое 1…5 (`requests.py:112`) | то же | FORMS 9 |
| 6 | `#surfaceReviewRoundsInput` (1352) | `Number` + `Number.isInteger` (`app.js:3149`) | целое 1…5 (`surfaces.py:59`) | в порядке | — |
| 7 | `#scheduleAtInput` (311) | `datetime-local` без `min`/`max` | 10…40 символов, будущее, ≤ 90 дней (`requests.py:65`, `site_publisher.py:193`) | `min`/`max` из окна сервиса как подсказка выбора | FORMS 9 |
| 8 | `#surfaceBulkAt` (342), `#digestSurfaceBulkAt` (613) | `datetime-local` без `min` | `publish_at` без предела длины и без окна; прошлое — 400 без кода (`surfaces.py:73, 394-403`) | ≤ 40 и окно 90 дней (`publish_time_invalid`); `min` в кабинете | FORMS 6, 9 |
| 9 | `#deskDateInput` (446) | `date` без `min`/`max` | день просмотра стола | в порядке: выбор дня только читает | — |
| 10 | `#publishTimeHourSelect`, `#publishTimeMinuteSelect` (701, 706) | селекты 00–23 и 00–59 | 5 символов, `normalize_publish_time` | в порядке | — |
| 11 | `#quotaInput` (738) | `number` 1…99, `parseInt` (`app.js:5674`) | целое 1…99 (`settings.py:46`) | `50.7` сейчас уходит как `50`; целое без обрезки | FORMS 9 |
| 12 | `#usageBudgetLimitInput` (821) | текст, `inputmode=decimal`, без `maxlength`, уходит как есть; в поле возвращаются 6 знаков | `Decimal` любой точности; запятая — отказ; `NaN`, `Infinity`, огромное — 500 | **OR-2**: правило лимита выше; форма с ошибкой под полем | FORMS 3, 7 |
| 13 | `#usageBudgetFxInput` (828) | текст без `maxlength` | 1…32 символа; `Infinity` и `1e-30` принимаются, сохранённый `Infinity` ломает бюджет | 1…1000, ≤ 4 знаков, терпимое чтение | FORMS 3, 7 |
| 14 | `#usageChartFrom`, `#usageChartTo` (877, 881) | `datetime-local` без `min`/`max` | 2024-01-01 … завтра (`usage.py:240-265`) | `min`/`max` как подсказка | FORMS 9 |
| 15 | `#usageRateModelCustom` (937) | `maxlength=128` | 128 + `MODEL_PATTERN` | в порядке: узор проверяет сервер | — |
| 16 | `#usageRatePrice` (957) | `maxlength=32`, только проверка на пустоту (`app.js:9607`) | `Infinity` — 500, меньше 1 µ — молча 0 | конечная цена, ненулевая ≥ 1 µ; проверка до отправки (6 знаков) | FORMS 4, 9 |
| 17 | `#usageRateFrom` (959) | `date` без `min`/`max` | 2024-01-01 … завтра (`usage_rate_sync.py`) | `min`/`max` как подсказка | FORMS 9 |
| 18 | `#usageRateNote` (961) | `maxlength=200` | 200 (`usage.py:56`) | в порядке | — |
| 19 | `#adminInviteLogin` (1052) | без `maxlength` и правила | 3…64 + `LOGIN_PATTERN` после `strip().lower()` | `maxlength=64`; правило логина по `trim().toLowerCase()`; `ab` сейчас — «[object Object]» | FORMS 8 |
| 20 | `#adminInviteEmail` (1056) | `email` без `maxlength` | 3…320 | `maxlength=320` | FORMS 8 |
| 21 | `#adminInviteRole` (1060) | селект | роль проверяет сервис | в порядке | — |
| 22 | `#adminSessionFrom`, `#adminSessionTo` (1127, 1131) | `datetime-local` | параметры запроса без предела (`accounts.py:1665-1667`) | `date_from`/`date_to` ≤ 32, `account_id` ≤ 64 | FORMS 6 |
| 23 | `#accessRequestNote` (1154) | `maxlength=500` | 500 (`accounts.py:203`) | в порядке | — |
| 24 | `#securityEmailInput` (1172) | `email` без `maxlength` | 320 (`accounts.py:157`) | `maxlength=320` | FORMS 8 |
| 25 | `#securityEmailCodeInput` (1179), `#securityCredentialsCodeInput` (1260), `#authCodeInput` (1496) | `numeric`, `maxlength=6` | 1…16 (`accounts.py:153, 216`) | в порядке; `pattern` не ставится — мешает вставить код с пробелом | — |
| 26 | `#securityYandexPassword` (1222), `#securityCurrentPassword` (1241) | `password` без `maxlength` | ≤ 256 (`accounts.py:167, 223`) | `maxlength=256`: текущий пароль вводится, а не создаётся | FORMS 8 |
| 27 | `#securityNewLogin` (1245) | без `maxlength` и правила | 64 + `LOGIN_PATTERN` (`accounts.py:168`) | `maxlength=64`, правило логина | FORMS 8 |
| 28 | `#securityNewPassword`, `#securityNewPasswordRepeat` (1249, 1253) | только совпадение (`app.js:4815`) | 12…256, края без пробелов | без `maxlength` (обрезал бы вставку); `minlength`, строка правила и индикатор — `moderator-password-policy-v1` | AUTH 11 |
| 29 | `#surfaceEditBody` (1337) | без `maxlength`; счётчик лимита канала только визуальный (`app.js:2732-2744`) | `SurfaceContentRequest` без пределов (`surfaces.py:50-52`) | текст 20 000, заголовок 200, адрес обложки 2048; `maxlength=20000` | FORMS 6, 8 |
| 30 | `#surfaceAccountName` (1379) | без `maxlength` | 1…120 (`surfaces.py:40`) | `maxlength=120` | FORMS 8 |
| 31 | Поля учётных данных поверхности `surfaceField_*` (`app.js:2996-3009`) | без `maxlength` | `config`/`secrets` без размера и длины (`surfaces.py:42-43`) | ≤ 32 полей, ключ 1…64, значение ≤ 2048, секрет ≤ 4096 — у значений только верхняя граница: пустые необязательные поля MAX/Telegram/Дзена сохраняются | FORMS 6, 8 |
| 32 | `#tuningNameInput` (1416) | `maxlength=40` | 40 (`settings.py:67`) | в порядке | — |
| 33 | Параметры пресета `tuningParam-*` (`app.js:5935-5962`) | `number` с `min`/`max`/`step`; `parseInt`/`parseFloat` (`app.js:5825-5826, 5929`) | `_clean_number`: `NaN` проходит, огромное целое — 500 | конечные числа на сервере; `Number` вместо `parseInt` в кабинете | FORMS 4, 9 |
| 34 | Ручной идентификатор модели пресета (`app.js:6050-6053`) | `maxLength=64` | 64 (`settings.py:69, 71`) | в порядке | — |
| 35 | Названия темы RU/EN (`app.js:6825-6888`) | без `maxlength` | ≤ 80 (`topic_plan.py:54`) | `maxLength = FIELD_LIMITS.topicLabel`; поведение полей — поток TOPICS | FORMS 8 |
| 36 | Ключевые слова темы (`app.js:6889-6893`) | одна строка через запятую без предела | ≤ 30 слов × ≤ 60 символов (`topic_plan.py:53, 55`), отказ на русском | сервер отказывает понятно; подсказка длины в поле — открытый пункт потока TOPICS | — |
| 37 | Идентификатор темы (`app.js:6907`) | ввод со своим узором (`app.js:6766-6778`) | ≤ 40 + узор (`topic_plan.py`) | поле убирает `topic-rename-new-entity-v1`: идентификатор выводится из названия и показывается текстом; `FIELD_LIMITS.topicSlug` нужен `uniqueTopicSlug` | TOPICS 4, 5 |
| 38 | `#loginInput` (1442) | `required`, без `maxlength` | вход ≤ 64, регистрация 3…64 (`accounts.py:145, 197`) | `maxlength=64`; в шаге «Забыли пароль?» — 320 (строка 46) | FORMS 8 |
| 39 | `#passwordInput` (1447) | `required`, без пределов | вход ≤ 1024; регистрация 12…256 (`accounts.py:148, 199`) | `maxlength=1024` для входа; режим регистрации снимает его и ставит `minlength` | FORMS 8, AUTH 11 |
| 40 | `#authRegisterEmail` (1469) | `email` без `maxlength` | 320 | `maxlength=320` | FORMS 8 |
| 41 | `#authInvitePassword` (1474) | без пределов | 12…256 | новый пароль: без `maxlength`, `minlength=12`, правило | AUTH 11 |
| 42 | Селекты: владелец (95), провайдеры и пресет (407–416), вид поверхности (764), шаг графика и поля тарифа (885–955), приглашение, сеансы, журнал, заявки, расписание тем (`app.js:6983`), размер страницы (`app.js:8715`), статус заявки (`app.js:5122`) | выбор из списка | перечисление или узор на сервере | в порядке | — |
| 43 | Переключатели: правка (252, 256, 547, 551), автовыпуск (718), 2FA (1199), страница «Для бизнеса» (1079), канал включён (1385), замки движков пресета | `checkbox` | логическое значение (`StrictBool` у страницы) | в порядке | — |
| 44 | Форма заявки `/business/` (`business/index.html:424-461`) | `maxlength` 80 / 80 / 320 / 40, узор телефона, согласие, ловушка | `LeadRequest` (`requests.py:133-143`) | в порядке; образец ошибки под полем и разбора списка 422 (`landing.js`) | — |
| 45 | `/privacy/` | полей нет | — | — | — |
| 46 | Шаг «Забыли пароль?»: «Логин или почта» — тот же `#loginInput` | `maxlength` 64 | идентификатор ≤ 320 | `maxlength` переключается на 320 и обратно; ошибка через `setFieldError` | AUTH 12 |
| 47 | `#authResetPassword` (новый пароль по ссылке) | — | 12…256 (потолок pydantic 1024, чтобы длинный пароль получил `password_too_long`) | без `maxlength`, `minlength=12`, `passwordrules`, строка правила | AUTH 11, 12 |
| 48 | Генератор пароля: длина (ползунок 12–64), наборы символов, готовые уровни | — | в запрос не уходит | в порядке: значения ограничены самими элементами | AUTH 11 |
| 49 | Витрина канала: адрес `#showcaseSlug` | — | 3…40, `[a-z0-9-]`, отказ `showcase_slug_invalid` | `maxlength = FIELD_LIMITS.channelShowcaseSlug` (40), ошибка через `setFieldError` | SHOWCASE 7 |
| 50 | Витрина канала: ссылка (только чтение), переключатель `#showcaseEnabled` | — | логическое значение | в порядке | SHOWCASE 7 |
| 51 | «Взять темы из шаблона» | кнопка без поля | — | заполняет строки тем, к ним применяются строки 35–37 | TOPICS 13 |
| 52 | `#scheduleAtInput` (строка 7): год, который зона не сдвигает в UTC (`0001-01-01T00:00`, `9999-12-31T23:59-12:00`) | `datetime-local` с `min`/`max` | `OverflowError` вместо `ValueError` — 500 (`site_publisher.py`, `schedule_publication`) | `422 publish_time_invalid`, как у публикации в поверхности (`surfaces.py`, `_publication_moment`) | R1 |
| 53 | `#usageChartFrom`, `#usageChartTo` (строка 14): тот же год, последний день 9999 года, конец у 1 года при начале по умолчанию | `datetime-local` с `min`/`max` | `OverflowError` — 500 (`usage.py`, `_usage_range_bounds`) | `422` с текстом неверного формата | R1 |
| 54 | Фильтры журнала «Доступа»: тип события и исход | селекты | `event_type` и `outcome` без предела длины; тип сверяется с `EVENT_TYPES`, исход уходит в запрос как есть (`accounts.py`, `/api/security/events`) | `event_type` ≤ 64, `outcome` ≤ 16, отказ pydantic до обработчика | R1 |

### Сквозные находки

- Список ошибок pydantic (`detail` — массив) превращается в `ApiError` с сообщением «[object Object]»
  (`app.js:524-546`, `611`): так выглядит любой отказ по длине или типу. Исправляется в FORMS 5 до
  того, как FORMS 6 добавит серверные границы, иначе новые отказы тоже показались бы «[object Object]».
- В кабинете нет общего помощника ошибки поля: каждая форма пишет в свой тост или строку статуса;
  `aria-invalid` ставит только поле идентификатора темы. Помощники — FORMS 5, ниже.
- Английский `detail` без кода у маршрутов входа, учётных записей, ручной цены и публикации в
  поверхности — вне объёма (продолжение N-34, бэклог).

## API помощников кабинета для других потоков

Раздел `// --- form fields: limits, parsing, errors ---` в `app/static/app.js` сразу после
`apiFetch` (FORMS 5); им пользуются ACCESS, TOPICS, AUTH и SHOWCASE.

- `ApiError.fields` — имена полей из списка pydantic: `loc[1]` после `body`/`query`/`path`, как
  `fieldsFromDetail` в `landing.js`, без повторов. Сообщение — `error.validation` («Значение не
  принято — проверьте поле: {fields}») для одного поля и `error.validationMany` («Значения не
  приняты — проверьте поля: {fields}») для нескольких; имя поля берётся из словаря `field.<name>`, поле без такого
  ключа не называется (идентификатор API — не слово читателя); без названных полей —
  `error.validationGeneric`. `detail` остаётся списком: глобального обработчика
  `RequestValidationError` нет, потому что лендинг и `tests/test_leads_api.py` опираются на список.
- `setFieldError(input, message, {focus} = {})` — узел `<p class="md-field__support field-error"
  id="<id поля>Error">` последним в обёртке поля (`.auth-field`, `.publish-time-unit`,
  `.publish-time-field`, `.review-field`, `.usage-chart-field`); обёртка-`<label>` получает узел
  после себя — внутри `<label>` строка стала бы частью имени поля; поле без обёртки — сразу после
  себя. Не после обёртки-`div`: в строке фильтров (`.security-filters`) узел стал бы лишней ячейкой.
  По той же причине поле, которому бывает отказ, не сидит в обёртке-`<label>`: цена тарифа была
  `<label>`-ячейкой сетки `.usage-rate-fields`, и на 681–1100 px отказ вставал соседней ячейкой
  рядом с полем, сдвигая «Действует с» (поправка по ревью фронтенда R1). Лимит, курс и цена — `div`
  с `<label for>`; тест сверяет каждое поле, которому кабинет отказывает, с разметкой. `aria-invalid="true"`,
  свой id дописывается в `aria-describedby` к уже стоящим (id подсказки остаётся). Поле без id
  получает `field-<n>`. По умолчанию фокус переводится в поле, чтобы ошибку, пришедшую после ответа
  сервера, прочитал экранный диктор. Видимость — классом `hidden`, не атрибутом: в `styles.css` нет
  глобального правила `[hidden]`, и авторский `display` его перебивает.
- `clearFieldError(input)` снимает `aria-invalid`, убирает из `aria-describedby` только свой id и
  прячет узел; `clearFieldErrors(root)` — для каждого `[aria-invalid="true"]` внутри `root`.
- `parseDecimalField(raw, {fraction, min, max})` → `{ok: true, value: "1500.50"}` или `{ok: false,
  error: "empty" | "number" | "decimals" | "range"}`; строковая арифметика, `Number` — только для
  сравнения с границами; `0` → `"0"`, `000` → `"0"`, `0,5` → `"0.5"`; нули в конце дробной
  части знаками не считаются, как на сервере (`1500,000000` → `"1500"`); дробь в пределах
  знаков остаётся как введена (`1 500,50` → `"1500.50"`); минус в поле с нижней границей 0 —
  `range`, `-0` тоже.
- `parseIntegerField(raw, {min, max})` — только `[0-9]+`: `2.5`, `1e1` и пустая строка отклоняются,
  форма ответа та же (`error: "empty" | "integer" | "range"`).
- `moneyInputValue(fixed, locale)` — `"300.505000"` → `"300,51"` (половина вверх, перенос в целую
  часть) для поля, без группировки разрядов, чтобы значение читалось обратно на обоих языках;
  отображение суммы — `Intl.NumberFormat` с двумя знаками, как плитки расходов.
- `fieldProblem(error, params)` → `t("form.error." + error, params)`. Отказ `number` называет
  пример своего поля — параметр `example` в записи читателя (`decimalExample`): лимит `1500,50`,
  курс `92,5`, цена `1380,50` (EN — с точкой). Общий пример «1500,50» под курсом был вне его
  пределов 1…1000, и последовавший ему получал второй отказ (поправка по ревью фронтенда R1).
- `FIELD_LIMITS` — единственный объект констант кабинета (`Object.freeze`); потоки дописывают свои
  ключи: AUTH — `passwordMin`, SHOWCASE — `channelShowcaseSlug`. `CONSOLE_LOGIN_PATTERN =
  /^[a-z0-9._-]{3,64}$/` проверяется по `value.trim().toLowerCase()` (`isConsoleLogin`), потому
  что сервер так же нормализует логин до проверки.
- Красная граница поля — `.auth-input[aria-invalid="true"]` после правила `:focus-visible` и его
  вариант для поля в фокусе: иначе фокус, в который помощник переводит поле, перекрасил бы ошибку в
  основной цвет.

## Отклонённые альтернативы

| Альтернатива | Почему нет |
|---|---|
| Округлять лимит до копейки молча | Сумма, которую ввёл человек, меняется без его ведома; отказ под полем честнее и дешевле |
| Мигрировать сохранённые лимиты с долями копейки | R1 — релиз без записи данных (Р-П10); ради разницы меньше копейки |
| `type=number` для денег | В части локалей не принимает запятую и отдаёт пустую строку на неверный ввод |
| Глобальный обработчик 422 с кодом и списком полей | Лендинг (`landing.js`) и `tests/test_leads_api.py` опираются на список в `detail` |
| Отдельный код ошибки для курса | Кабинет знает, какую форму отправил; `budget_invalid` уже закреплён тестом |
| Строгое чтение сохранённого курса (отказ вместо «курса нет») | Значение уже лежит в базе: строгость остановила бы генерацию всех владельцев с долларовым расходом |
| Лимит администратора на собственный стол (`account_id` в ответе бюджета) | Продуктовое изменение вне OR-2: лимит 0 или исчерпанный лимит остановил бы выпуск сайта и единственного прод-канала MAX. Бэклог реестра; «Мой стол» по-прежнему отказывает `usage.budget.pickOwner` |

## Проверка

- Сервер: `tests/test_owner_budget.py`, `tests/test_usage_rates_sync.py`,
  `tests/test_generation_profile.py`, `tests/test_request_bounds.py`; коды — `tests/test_api_error_codes.py`.
- Кабинет: `tests/test_form_fields_ui.py`, `tests/test_form_limits.py`, `tests/test_api_error_ui.py`,
  `tests/test_owner_console_ui.py`; гейты `tests/test_bilingual_ui.py`, `tests/test_frontend_gates.py`,
  `tests/test_material_console_gates.py`.
- Стенд (никогда не из корня репозитория): `1 500,50` сохраняется и возвращается как `1 500,50`,
  `300,505` — ошибка под полем без запроса в сети, сохранённый `Infinity` — карточка отвечает, USD
  «не пересчитан».
