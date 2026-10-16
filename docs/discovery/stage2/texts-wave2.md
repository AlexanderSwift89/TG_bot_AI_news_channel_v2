# Тексты волны 2 на утверждение владельцу

Волна 2 этапа 2 Discovery v2 (`docs/discovery/stage2/plan.md`, шаги 2.2, 2.3b, 2.8–2.10; change `openspec/changes/discovery-retrieval-v1`), коммиты `d6a2756..17e20a6`, и исправления по красной команде шлюза G-S2 (ветка `w2-fix-product`; цена сборки — ветка `w2-fix-money`). Здесь всё, что волна показывает людям: окно «Каталог источников» во вкладке «Тематики», новые коды ошибок, то, что видно после правила «трёх снятых запросов подряд», события журнала входов, страница робота `/bot` для издателей и строка `llms.txt` — на русском и английском, с кодом и местом показа. Тексты выписаны из кода как есть: словарь кабинета — `app/static/i18n.js`, место показа — по `app/static/app.js` и `app/static/index.html`; страница робота — `app/static/bot/index.html` и словарь публичных страниц `app/static/landing.i18n.js`, из которого сборка делает английское издание `/en/bot/`. Строк `CHANGELOG.md` здесь нет: они для оператора.

Пока `DISCOVERY_ENABLED=false` (по умолчанию и в проде), раздел «Темы своими словами» скрыт, а с ним и окно каталога. Страница `/bot` и строка `llms.txt` публичны с выкладки волны — и при выключенном поиске.

**Как утверждать.** В колонке «Утверждено» владелец ставит «да» или пишет правку. Рекомендации первой редакции документа внесены в код до утверждения — владелец ещё отвечает, и их можно поменять. В колонке «Предложение» такие строки помечены «Внесено по рекомендации» с номером пункта «Что решить»; «Новый ключ» — текст, которого в первой редакции не было; пустая колонка — текст не менялся и предложений нет. Правка текста кабинета — правка `app/static/i18n.js` (оба языка) и сборка фронтенда. Правка страницы робота — `app/static/bot/index.html` и `landing.i18n.js` вместе (`tests/test_landing_build.py` держит их равными) и сборка.

Подстановки: `{label}` — название темы на языке кабинета; `{date}` — дата и время по часам браузера; `{price}` — рубли с копейками в записи языка кабинета («4,56» и «4.56»); `{used}`, `{limit}`, `{left}` — счётчики и пределы суток (сборок темы — 2, добавлений — 10, мест в каталоге — 40); `{members}`, `{feeds}`, `{noFeed}`, `{failing}`, `{pending}`, `{total}`, `{counted}`, `{found}`, `{count}` — числа источников; `{queries}`, `{documents}` — сколько запросов и страниц выдачи назвали сайт; `{host}` — домен; `{name}` — название источника с его сайта, без него — адрес; `{text}` — собранная строка «почему»; `{detail}` — текст ошибки сервиса; `{gates}` — коды гейтов через запятую.

Это снимок на 2026-10-14 для утверждения, а не второй источник текстов: после утверждения правда — код, правки вносятся туда, а этот файл остаётся записью решения.

## Что решить в первую очередь

Все восемь пунктов первой редакции внесены в код по рекомендации — владелец подтверждает их или правит. По каждому: что внесено и что по-прежнему за владельцем.

1. **Слово вместо «тень»: «тестовый режим» и «рабочий режим» (EN test mode, live mode).** Внесено по рекомендации (а). Режим называется от кабинета, не от темы: «Пока поиск по темам в кабинете работает в тестовом режиме, сборки каталога оплачивает платформа» (`sourceCatalog.rebuildPayerPlatform`, раздел 7); в `error.live_not_available` волны 1 «Боевой режим» стал «Рабочий режим» (раздел 10). **За владельцем:** подтвердить слово — с волны 3 оно войдёт в стол (блок сравнения); объяснения режимов в кабинете по-прежнему нет, интерфейс режимов — в бэклоге этапа.
2. **Что окно обещает, пока выпуски собираются по-прежнему.** Внесено по рекомендации (а): в тестовом режиме первая строка окна — `sourceCatalog.testMode` «В тестовом режиме выпуски собираются как раньше; каталог и исключения действуют на подбор, который сервис покажет для сравнения»; `sourceCatalog.lede` и `sourceCatalog.excludedLede` больше не обещают действия на выпуски. Прежний механизм не менялся: исключение сайта в каталоге на выпуски тестового режима не действует (`tests/discovery/test_catalog_exclusions_v1.py`). **За владельцем:** вариант (б) — исключения и на прежний механизм — остаётся отдельным шагом, если понадобится.
3. **Цена (Р-Д48).** Внесено: состав цены словами — `sourceCatalog.priceParts` («до 16 запросов отложенного поиска Яндекса, до 3 запросов Wordstat и до двух вызовов модели плана запросов, каждый по самой дорогой ставке в силе»); цена первой сборки — в тестовом режиме видна, хотя сборку начинает и оплачивает платформа (`firstBuildPendingPrice`), в рабочем режиме первая сборка ждёт подтверждения цены — кнопка «Собрать каталог — до N ₽» (`firstBuildAvailable`, `firstBuildButton`, `firstBuildConfirm`); идущая сборка называет цену, больше которой не потратит (`buildPrice`); выросшая после подтверждения цена подтверждается заново (`priceChanged`); счётчик — «Сборок сегодня»; раздел окна — «Сборка каталога». Расчёт цены — обе попытки модели плана по самым дорогим ставкам в силе — исправление F-2 ветки `w2-fix-money`. **За владельцем:** комиссия платформы — отдельной строкой цены, когда появится в коде; шаг 3.8b плана («цену тени видит только администратор») расходится с Р-Д48 — сверить при планировании волны 3.
4. **Обещания страницы `/bot`.** Внесено (раздел 13): «к одному хосту», сроки хранения точно, новый абзац `bot.refuse.snippets` о заголовке и фрагменте выдачи Яндекса при запрете в `robots.txt`, уточнение про записи лент в `bot.refuse.noai`, строки «Обычно отвечаем в течение рабочего дня» больше нет. В коде отказ издателя теперь действует и на прежний сбор дня — ленты `RSS_URLS` и «Источники дня», GNews в любом режиме, перегенерация (`tests/discovery/test_publisher_refusal_v1.py`), — а порядок действий администратора описан в `docs/deployment/deployment-guide.ru.md` §10.3; поэтому `bot.contact.text` не сужен. **За владельцем:** кнопка отказа и снятие отказа у администратора (бэклог); решение роли 12 о кандидатах под `Disallow` и о `noai` при ленте с полным текстом; новое предложение — просить издателя писать с адреса на домене сайта (раздел 13.1).
5. **Тема после «трёх снятых запросов подряд».** Внесено (раздел 11): модератору — нейтральная причина без запросов («Тему проверит администратор: автоматическая проверка поиска остановила несколько запросов подряд») на карточке, в окне темы и в окне каталога; ожидание сборки — «ждёт решения администратора» вместо «попробуем снова в течение часа»; администратору в очереди — причина, коды гейтов и время; в журнале входов — событие `topic_held_for_review` (оно есть в фильтре журнала). Ниша, которую так вернули, больше не меняет пост v1 модератора и географию тем: они берут её последнюю разрешённую версию. **За владельцем:** формулировки.
6. **Названия состояний источника.** Внесено: сводка — «с перебоями», чип «Не найден заново» → «Выпал при пересборке», свои чипы «Исключён вами» и «Издатель отказался» со своими строками вместо «Не прошёл проверку … через неделю», EN «Feed trouble» (разделы 2–4). **За владельцем:** формулировки.
7. **Пределы платформы словами модератора.** Внесено: ожидание денег — по плательщику: `wait.platform_limit` в тестовом режиме, `wait.month_limit` в рабочем (без «через несколько часов»), без курса доллара — `wait.fx_missing` «временно недоступен», цену не посчитать — `wait.price_unknown` (раздел 2); `error.platform_limit_reached` — без «исчерпан» (раздел 10). **За владельцем:** называть ли модератору сам предел платформы (300 ₽ в сутки) — тексты его не называют.
8. **Коды событий в «Журнале входов».** Внесено: названия RU и EN для `catalog_*` и `publisher_refused`, новое событие `topic_held_for_review` (раздел 12). **За владельцем:** показывать ли модератору события каталога в его журнале — сейчас показываются, теперь с названиями.

Кроме восьми пунктов, исправления изменили два текста по коду: подсказку поля «Добавить свой» — адрес ленты читается как лента, ссылка на статью добавляет её сайт (раздел 5, находка P-7) — и строки сборки: «Каталог собирается…» — только пока сборка идёт, повтор сайта — в его строке (раздел 2, находка P-6).

## 1. Кнопка «Источники» и шапка окна

Окно открывается из вкладки «Тематики». Администратор открывает каталог модератора, выбрав его кабинет. Кнопка «Закрыть» внизу и крестик — `topicIntake.close` волны 1.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.open` | Раздел «Темы своими словами» — кнопка на карточке ниши и на каждой описанной теме; у рубрики без описания кнопки нет | Источники | Sources |  | |
| `sourceCatalog.titleTopic` | Заголовок окна темы; без названия — идентификатор темы | Источники темы «{label}» | Sources of “{label}” |  | |
| `sourceCatalog.titleNiche` | Заголовок окна ниши | Источники ниши канала | Sources of the channel niche |  | |
| `sourceCatalog.title` | Заголовок окна в разметке; при открытии его сразу заменяет `titleTopic` или `titleNiche` | Каталог источников | Source catalogue |  | |
| `sourceCatalog.lede` | Под заголовком окна — пояснение | Сайты, из которых поиск по описанию темы берёт новости: ленты читаются весь день, сайты без ленты ищутся поиском по сайту. Каталог собирается по карточке темы и поиску Яндекса — уберите лишнее и добавьте своё. | The sites the topic’s search by description takes news from: feeds are read all day, and a site without a feed is searched by its address. The catalogue is built from the topic card and Yandex search — remove what doesn’t fit and add your own. | Внесено по рекомендации (п. 2): говорит о поиске по описанию, не о выпусках | |
| `sourceCatalog.newTab` | После каждой ссылки на сайт и ленту — только для экранного диктора, глазом не видно | (откроется в новой вкладке) | (opens in a new tab) |  | |

## 2. Как стоит сборка: сводка над списком

Сводка — строки над списком источников. Строка ожидания (`wait.*`) стоит на месте строки о поиске сайтов. Строки ожидания и условий выделены тоном поддержки, не красным. Полоса «Каталог собирается…» и чтение каталога раз в полминуты — только пока сборка идёт: её поиск вот-вот уйдёт или отправлен, или источники, которые она принесла, ещё не прошли первую проверку. Сборка, чей поиск ждёт (деньги, лимит, решение по теме, реестры, ключ), полосы не показывает; новый источник, который ждёт первой проверки, перечитывается без полосы.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.loading` | Полоса прогресса вверху окна — при открытии и после «Попробовать ещё раз» | Загружаем каталог… | Loading the catalogue… |  | |
| `sourceCatalog.building` | Полоса прогресса, пока сборка идёт | Каталог собирается… | The catalogue is being built… |  | |
| `sourceCatalog.testMode` | Первая строка сводки, пока режим кабинета — тестовый | В тестовом режиме выпуски собираются как раньше; каталог и исключения действуют на подбор, который сервис покажет для сравнения. | In test mode the issues are assembled as before; the catalogue and the exclusions act on the selection the service will show for comparison. | Новый ключ (п. 2) | |
| `sourceCatalog.noneNotAllowed` | Сводка: каталога ещё нет, тема не может выходить — на одобрении, на правке, не одобрена, приостановлена или ждёт проверки по новой версии правил | Каталог появится, когда тему одобрят или она пройдёт проверку по правилам тематик. | The catalogue appears once the topic is approved or passes a check against the topic rules. | Внесено по рекомендации | |
| `sourceCatalog.noneOff` | Сводка: каталога нет, режим кабинета — `off` | Поиск новостей по описанию темы для этого кабинета выключен — каталог не собирается. | Topic search by description is off for this desk — the catalogue is not built. |  | |
| `sourceCatalog.notAllowed` | Сводка: каталог есть, но тема сейчас не может выходить | Тема сейчас не выходит — её состояние на карточке во вкладке «Тематики»: источники каталога не проверяются и не читаются. | The topic doesn’t go out now — its state is on its card on the Topics tab: the catalogue’s sources are neither checked nor read. | Внесено по рекомендации | |
| `sourceCatalog.held` | Сводка вместо `notAllowed`: тему вернули гейты её плана (раздел 11) | Тему проверит администратор: автоматическая проверка поиска остановила несколько запросов подряд. До его решения источники каталога не проверяются и не читаются. | An administrator will check the topic: the automatic check of the search stopped several queries in a row. Until they decide, the catalogue’s sources are neither checked nor read. | Новый ключ (п. 5) | |
| `sourceCatalog.awaiting` | Сводка: сборка ждёт подтверждения цены владельцем — первая в рабочем режиме или подорожавшая (раздел 7) | Сборка ждёт вашего подтверждения цены — внизу окна. Примеры из карточки темы проверяем уже сейчас. | The build is waiting for you to confirm its price — at the bottom of the window. The examples from the topic card are being checked already. | Новый ключ (п. 3) | |
| `sourceCatalog.stageStarting` | Сводка: сборка ещё не началась — первая начинается в ближайший ход задания | Сборка начнётся в ближайшие минуты. | The build starts in the next few minutes. |  | |
| `sourceCatalog.stageSearchDue` | Сводка: поиск сайтов ещё не отправлен | Поиск сайтов по теме уйдёт в ближайшие минуты. | The search for the topic’s sites goes out in the next few minutes. |  | |
| `sourceCatalog.stageSearchSending` | Сводка: поиск сайтов уходит — в том числе досчитанный после рестарта | Поиск сайтов по теме отправляется — ответ обычно приходит за 5–30 минут. | The search for the topic’s sites is going out — the answer usually takes 5–30 minutes. | Новый ключ (п. 3) | |
| `sourceCatalog.stageSearchSent` | Сводка: поиск сайтов отправлен; `{date}` — когда | Поиск сайтов по теме отправлен {date}: ответ обычно приходит за 5–30 минут. | The search for the topic’s sites went out on {date}: the answer usually takes 5–30 minutes. |  | |
| `sourceCatalog.buildPrice` | Сводка, пока поиск сборки не ответил: цена, больше которой сборка не потратит — подтверждённая владельцем или цена в силе на старте | Эта сборка стоит не больше {price} ₽. | This build costs at most {price} ₽. | Новый ключ (п. 3) | |
| `sourceCatalog.stageChecking` | Сводка: источники сборки на первой проверке; `{total}` — на проверке и в каталоге вместе | Проверяем источники: осталось {pending} из {total}. | Checking sources: {pending} of {total} left. |  | |
| `sourceCatalog.ready` | Сводка: каталог собран; `{date}` — когда закончилась сборка | Каталог собран {date}. | The catalogue was built on {date}. |  | |
| `sourceCatalog.readyNoDate` | То же без даты | Каталог собран. | The catalogue is built. |  | |
| `sourceCatalog.counts` | Сводка, когда в каталоге есть источники | Источников в каталоге: {members} — с лентой {feeds}, без ленты {noFeed}, с перебоями {failing}. | Sources in the catalogue: {members} — {feeds} with a feed, {noFeed} without, {failing} with feed trouble. | Внесено по рекомендации (п. 6) | |
| `sourceCatalog.found` | Сводка после поиска сайтов | Поиск по теме добавил сайтов: {found}. | Sites added by the topic search: {found}. |  | |
| `sourceCatalog.capacity` | Сводка — всегда, кроме «каталога нет» | Занято мест: {counted} из {limit}, считая источники на проверке. | Places taken: {counted} of {limit}, counting sources being checked. |  | |
| `sourceCatalog.officialOnly` | Сводка — у темы, одобренной с условием «Только официальные источники» | Условие одобрения — только официальные источники: поиск сайтов не идёт, в каталоге — официальные примеры из карточки темы. | Approval condition — official sources only: no sites are searched, and the catalogue holds the official examples from the topic card. |  | |
| `sourceCatalog.nicheShared` | Сводка в окне темы, если у кабинета описана ниша | Для этой темы читаются и источники ниши канала — они в окне ниши. | The channel niche’s sources are read for this topic too — they are in the niche’s window. |  | |
| `sourceCatalog.wait.platform_limit` | Сводка: поиск сайтов ждёт дневного предела платформы — тестовый режим; повтор через 6 ч | Поиск сайтов ждёт: дневной предел платформы на тестовый режим исчерпан. Попробуем снова через несколько часов. | The search for sites is waiting: the platform’s daily limit for test mode is used up. We’ll try again in a few hours. | Новый ключ (п. 7) | |
| `sourceCatalog.wait.month_limit` | Сводка: поиск сайтов ждёт месячного лимита кабинета — рабочий режим | Поиск сайтов ждёт: месячный лимит расходов кабинета исчерпан — сборка продолжится, когда лимит поднимут или начнётся новый месяц. | The search for sites is waiting: the desk’s monthly spending limit is used up — the build goes on once the limit is raised or a new month starts. | Новый ключ (п. 7) | |
| `sourceCatalog.wait.fx_missing` | Сводка: не задан курс доллара — цену не посчитать (У-2); повтор через 6 ч | Поиск сайтов временно недоступен: без курса доллара сервис не может посчитать его цену, курс задаёт администратор. Попробуем снова через несколько часов. | The search for sites is temporarily unavailable: without the dollar rate the service cannot work out its price, and the administrator sets the rate. We’ll try again in a few hours. | Новый ключ (п. 7) | |
| `sourceCatalog.wait.price_unknown` | Сводка: нет ставки поиска или модели либо курса доллара — цену сборки не посчитать | Поиск сайтов ждёт: цену сборки сейчас не посчитать — цены поиска и курс доллара задаёт администратор во вкладке «Расходы». | The search for sites is waiting: the build’s price can’t be worked out now — the administrator sets the search prices and the dollar rate on the Spend tab. | Новый ключ (п. 3) | |
| `sourceCatalog.wait.search_limit` | Сводка: 150 запросов поиска кабинета за сутки исчерпаны; повтор через 6 ч | Поиск сайтов ждёт: дневной лимит поисковых запросов исчерпан. Попробуем снова через несколько часов. | The search for sites is waiting: the daily limit of search queries is used up. We’ll try again in a few hours. |  | |
| `sourceCatalog.wait.build_limit` | Сводка: две сборки темы за сутки уже были, считая первую (`{limit}`); повтор через 6 ч | Сегодня лимит сборок каталога темы исчерпан ({limit} в сутки) — поиск сайтов продолжится завтра. | Today’s limit of catalogue builds for the topic is used up ({limit} a day) — the search for sites continues tomorrow. |  | |
| `sourceCatalog.wait.not_configured` | Сводка: у сервиса нет ключа поиска; повтор через час, без полосы «собирается» | Поиск сайтов на сервисе пока не подключён: в каталоге — примеры из карточки темы и ваши источники. | Site search is not connected on the service yet: the catalogue holds the examples from the topic card and your own sources. |  | |
| `sourceCatalog.wait.registers_stale` | Сводка: обязательный реестр не обновлялся 72 часа (I-D11) | Поиск сайтов ждёт: списки реестров для правил тематик обновляются. | The search for sites is waiting: the registers for the topic rules are being updated. |  | |
| `sourceCatalog.wait.topic` | Сводка: тема не может выходить, или её версия устарела | Поиск сайтов ждёт новой проверки темы по правилам тематик. | The search for sites is waiting for the topic to be checked against the topic rules again. |  | |
| `sourceCatalog.wait.held` | Сводка: поиск сборки остановлен возвратом темы администратору (`held_for_review`, раздел 11) | Поиск сайтов ждёт решения администратора по теме. | The search for sites is waiting for an administrator’s decision on the topic. | Новый ключ (п. 5) | |
| `sourceCatalog.wait.off` | Сводка: режим кабинета стал `off` | Поиск новостей по описанию темы выключен — сборка ждёт. | Topic search by description is off — the build is waiting. |  | |
| `sourceCatalog.wait.other` | Сводка: любой другой код — сбой отправки, предохранитель поиска, часовой предел; повтор через час | Поиск сайтов не отправился — попробуем снова в течение часа. | The search for sites did not go out — we’ll try again within an hour. |  | |

## 3. Строка источника

Строка — название, адрес ссылкой и язык, строка «Почему», строка ленты, у ленты — её адрес ссылкой. Чип состояния красным не бывает: у «Перебои» и «Не отвечает» — тон предупреждения.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.sourcesTitle` | Заголовок списка источников | Источники | Sources |  | |
| `sourceCatalog.sourcesState` | Справа от заголовка — счётчики | в каталоге: {members} · на проверке: {pending} | in the catalogue: {members} · being checked: {pending} |  | |
| `sourceCatalog.groupMembers` | Подзаголовок группы источников каталога | В каталоге: {count} | In the catalogue: {count} |  | |
| `sourceCatalog.groupPending` | Подзаголовок группы источников на проверке | На проверке: {count} | Being checked: {count} |  | |
| `sourceCatalog.emptySources` | Список пуст, каталог собран | Источников в каталоге нет: добавьте свои или пересоберите каталог после правки карточки темы. | The catalogue has no sources: add your own or rebuild it after editing the topic card. |  | |
| `sourceCatalog.emptyBuilding` | Список пуст, сборка идёт или ждёт | Источники появятся здесь по мере проверки. | Sources appear here as they are checked. |  | |
| `sourceCatalog.state.active` | Чип: лента найдена и читается | Лента | Feed |  | |
| `sourceCatalog.state.no_feed` | Чип: ленты нет — прогоны ищут сайт запросом `site:` | Без ленты | No feed |  | |
| `sourceCatalog.state.failing` | Чип: лента молчит 14 дней, не читается или сайт трижды не ответил | Перебои | Feed trouble | Внесено по рекомендации (п. 6): EN | |
| `sourceCatalog.state.candidate` | Чип: источник ждёт проверки | Проверяется | Being checked |  | |
| `sourceCatalog.state.probing` | Чип: на сайте ищется лента | Проверяется | Being checked |  | |
| `sourceCatalog.state.refused` | Чип в «Не вошли в каталог»: правила тематик, адрес, `robots.txt`, условие «только официальные» | Не прошёл проверку | Failed the check |  | |
| `sourceCatalog.chip.ownerExcluded` | Чип в «Не вошли в каталог»: сайт исключён вами — в теме или в нише | Исключён вами | Excluded by you | Новый ключ (п. 6) | |
| `sourceCatalog.chip.publisherRefused` | Чип в «Не вошли в каталог»: издатель сайта отказался (раздел 13) | Издатель отказался | Publisher refused | Новый ключ (п. 6) | |
| `sourceCatalog.state.unreachable` | Чип в «Не вошли в каталог»: сайт трижды не ответил | Не отвечает | Not answering |  | |
| `sourceCatalog.state.rejected` | Чип в «Не вошли в каталог»: вы отметили «Не подходит» | Не подходит | Not a fit |  | |
| `sourceCatalog.state.superseded` | Чип в «Не вошли в каталог»: пересборка не нашла сайт поиском, или пример убран из карточки темы | Выпал при пересборке | Dropped by a rebuild | Внесено по рекомендации (п. 6) | |
| `sourceCatalog.why` | Строка под адресом; `{text}` — части ниже через « · », в конце — пояснение примера из карточки темы словами модели или человека | Почему: {text} | Why: {text} |  | |
| `sourceCatalog.whyOwner` | Часть «Почему»: источник добавлен через «Добавить свой» или возвращён в каталог | вы добавили сами | you added it |  | |
| `sourceCatalog.whyBrief` | Часть «Почему»: ваш пример в поле «Примеры источников» | ваш пример в карточке темы | your example in the topic card |  | |
| `sourceCatalog.whyModel` | Часть «Почему»: пример, который предложила модель при разборе | предложен при разборе описания темы | suggested when the topic description was analysed |  | |
| `sourceCatalog.whySearch` | Часть «Почему»: сайт найден поиском сборки | часто встречается в поиске по теме (запросов: {queries}, страниц: {documents}) | comes up often in the topic search (queries: {queries}, pages: {documents}) |  | |
| `sourceCatalog.whySearchPlain` | То же, когда чисел нет | найден в поиске по теме | found in the topic search |  | |
| `sourceCatalog.tier1` | Часть «Почему»: тип примера — официальный источник или компания | первоисточник | primary source |  | |
| `sourceCatalog.tier2` | Часть «Почему»: тип примера — отраслевое издание или исследование | профильный источник | specialist outlet |  | |
| `sourceCatalog.feedOk` | Строка у «Лента»; `{date}` — последняя запись ленты, «—», если даты нет | Лента читается · последняя запись {date} | The feed is read · latest entry {date} |  | |
| `sourceCatalog.feedOkSitemap` | То же, когда лента — новостная карта сайта | Новостная карта сайта читается · последняя статья {date} | The site’s news sitemap is read · latest article {date} |  | |
| `sourceCatalog.feedSilent` | Строка у «Перебои»: лента молчит; `{date}` — последняя запись | Лента молчит: последняя запись {date}. Проверяем раз в сутки; после трёх проверок поищем на сайте другую. | The feed is silent: latest entry {date}. We check it daily; after three checks we look for another one on the site. |  | |
| `sourceCatalog.feedSilentNoDate` | То же без даты | Лента молчит больше 14 дней. Проверяем раз в сутки; после трёх проверок поищем на сайте другую. | The feed has been silent for over 14 days. We check it daily; after three checks we look for another one on the site. |  | |
| `sourceCatalog.feedBroken` | Строка у «Перебои»: лента не читается | Лента не читается. Проверяем раз в сутки; после трёх проверок поищем на сайте другую. | The feed can’t be read. We check it daily; after three checks we look for another one on the site. |  | |
| `sourceCatalog.feedNone` | Строка у «Без ленты» | Ленты нет: новости сайта ищем поиском по сайту. | No feed: the site’s news is found by searching the site. |  | |
| `sourceCatalog.feedProbing` | Строка у «Проверяется»: идёт поиск ленты | Ищем ленту на сайте… | Looking for the site’s feed… |  | |
| `sourceCatalog.feedCandidate` | Строка у «Проверяется»: новый источник | Ждёт проверки — обычно несколько минут. | Waiting to be checked — usually a few minutes. |  | |
| `sourceCatalog.feedRetry` | Строка у «Проверяется»: сайт или догадка о ленте не ответили; `{date}` — следующая попытка | Сайт не ответил — проверим снова {date}. | The site did not answer — we’ll check again on {date}. |  | |
| `sourceCatalog.feedRediscover` | Строка у «Проверяется»: после трёх суток перебоев ищется другая лента | Прежняя лента перестала работать — ищем на сайте другую. | The old feed stopped working — looking for another one on the site. |  | |
| `sourceCatalog.reject` | Кнопка строки в каталоге и на проверке: источник уходит в «Не вошли в каталог», сборки его не вернут | Не подходит | Not a fit |  | |
| `sourceCatalog.excludeSite` | Кнопка строки: подставляет сайт в поле «Исключить сайт» и раскрывает раздел исключённых | Исключить сайт… | Exclude site… |  | |

## 4. «Не вошли в каталог»

Раскрывающийся раздел под полем «Добавить свой источник»; виден, когда в нём есть источники, число — справа от заголовка. Не прошедшие проверку и не отвечающие проверяются снова через неделю; отмеченные «Не подходит» и исключённые вами не проверяются.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.outTitle` | Заголовок раздела | Не вошли в каталог | Not in the catalogue |  | |
| `sourceCatalog.outLede` | Текст раздела | Источники, которые не прошли проверку, не отвечают, исключены вами или по просьбе издателя, отмечены «Не подходит» или выпали при пересборке. Не прошедшие проверку и не отвечающие проверяются снова через неделю. | Sources that failed a check, don’t answer, were excluded by you or at their publisher’s request, were marked “Not a fit” or were dropped by a rebuild. Those that failed a check or don’t answer are checked again in a week. | Внесено по рекомендации (п. 6) | |
| `sourceCatalog.outRejected` | Строка у «Не подходит» | Вы отметили «Не подходит» — сборки его не вернут. | You marked it “Not a fit” — builds won’t bring it back. |  | |
| `sourceCatalog.outSuperseded` | Строка у «Выпал при пересборке» | После пересборки его нет ни в карточке темы, ни в поиске. | After the rebuild it is neither in the topic card nor in the search. | Внесено по рекомендации (п. 6) | |
| `sourceCatalog.outUnreachable` | Строка у «Не отвечает» | Сайт не отвечает — проверим снова через неделю. | The site does not answer — we’ll check again in a week. |  | |
| `sourceCatalog.outSiteExcluded` | Строка у «Исключён вами»: в теме или в нише | Сайт исключён — в этой теме или во всей нише. | The site is excluded — in this topic or in the whole niche. |  | |
| `sourceCatalog.outPublisher` | Строка у «Издатель отказался» | Издатель сайта попросил не использовать его материалы: сайт исключён у всех. | The site’s publisher asked us not to use its materials: the site is excluded for everybody. | Новый ключ (п. 6) | |
| `sourceCatalog.outNotOfficial` | Строка у «Не прошёл проверку»: условие «Только официальные источники» | Не официальный источник, а для темы действует условие «только официальные источники». | Not an official source, and the topic has the condition “official sources only”. |  | |
| `sourceCatalog.outRobots` | Строка у «Не прошёл проверку»: `robots.txt` закрыт для робота | Сайт закрыл доступ нашему роботу в robots.txt. | The site closed itself to our robot in robots.txt. |  | |
| `sourceCatalog.outPolicy` | Строка у «Не прошёл проверку»: реестры правил и ручной список администратора, соцсеть или площадка пользователей | Сайт исключают правила тематик, или это соцсеть либо площадка публикаций пользователей. | The topic rules exclude the site, or it is a social network or a platform of users’ posts. |  | |
| `sourceCatalog.outAddress` | Строка у «Не прошёл проверку»: адрес закрыт для загрузки — частная сеть, чужой порт, логин в адресе | По этому адресу сайт загрузить нельзя. | The site can’t be fetched at this address. |  | |
| `sourceCatalog.outOther` | Строка у «Не прошёл проверку»: другая причина | Не прошёл проверку — проверим снова через неделю. | It failed the check — we’ll check again in a week. |  | |
| `sourceCatalog.returnSource` | Кнопка у «Не подходит» и «Выпал при пересборке»: возвращает источник как добавленный вами — одно из добавлений суток; выключена, если мест или добавлений нет | Вернуть в каталог | Back to the catalogue |  | |

## 5. «Добавить свой»

Поле под списком источников. Отказ сервиса по адресу (`catalog_address_invalid`, `source_excluded`, `catalog_site_excluded`) показывается под полем, адрес остаётся в поле (раздел 10). Адрес файла — `example.ru/rss.xml`, `…/export/news.rss` — добавляет сайт, а сам адрес проверяется первым как лента; раздел без косой черты в конце тоже сначала проверяется как лента; ссылка на статью добавляет её сайт.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.addLabel` | Подпись поля | Добавить свой источник | Add your own source |  | |
| `sourceCatalog.add` | Кнопка рядом с полем; Enter в поле — то же | Добавить | Add |  | |
| `sourceCatalog.addSupport` | Подсказка под полем; `{left}` — сколько добавлений осталось сегодня | Адрес сайта, раздела или ленты, например example.ru/auto/ или example.ru/rss.xml. Ссылка на статью добавит её сайт. Сегодня можно добавить ещё {left} из {limit}. | A site’s, a section’s or a feed’s address, for example example.ru/auto/ or example.ru/rss.xml. A link to an article adds its site. You can add {left} more of {limit} today. | Изменено по коду (P-7): лента и статья | |
| `sourceCatalog.addFull` | Подсказка вместо неё, когда заняты 40 мест; кнопка выключена | Каталог заполнен ({limit} мест, считая источники на проверке): уберите лишние, чтобы добавить свой. | The catalogue is full ({limit} places, counting sources being checked): remove some to add your own. |  | |
| `sourceCatalog.addSpent` | Подсказка, когда 10 добавлений суток исчерпаны; кнопка выключена | Лимит добавлений на сегодня исчерпан ({limit} в сутки) — следующие можно добавить завтра. | Today’s limit of additions is used up ({limit} a day) — you can add more tomorrow. |  | |
| `sourceCatalog.addressEmpty` | Ошибка под пустым полем «Добавить свой источник» или «Исключить сайт» | Укажите адрес сайта, например example.ru. | Enter a site’s address, for example example.ru. |  | |

## 6. Исключённые сайты

Раскрывающийся раздел; число исключённых — справа от заголовка. Исключение для ниши отменяется из окна любой её темы. После исключения выбор снова «Только в этой теме».

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.excludedTitle` | Заголовок раздела | Исключённые сайты | Excluded sites |  | |
| `sourceCatalog.excludedLede` | Текст раздела | С исключённого сайта и его поддоменов поиск по описанию темы ничего не загружает. Исключение для ниши действует во всех её темах. | The topic’s search by description fetches nothing from an excluded site or its subdomains. An exclusion for the niche applies to all of its topics. | Внесено по рекомендации (п. 2): о поиске по описанию, не о выпусках | |
| `sourceCatalog.excludedEmpty` | Список пуст | Исключённых сайтов нет. | No sites are excluded. |  | |
| `sourceCatalog.scope.topic` | Чип строки исключённого сайта | В этой теме | In this topic |  | |
| `sourceCatalog.scope.niche` | Чип строки исключённого сайта | Во всей нише | In the whole niche |  | |
| `sourceCatalog.excludedAt` | Строка исключённого сайта; `{date}` — когда исключён | Исключён {date} | Excluded on {date} |  | |
| `sourceCatalog.restoreSite` | Кнопка строки: исключение отменяется, источники сайта проверяются снова | Вернуть | Restore |  | |
| `sourceCatalog.excludeLabel` | Подпись поля исключения | Исключить сайт | Exclude a site |  | |
| `sourceCatalog.excludeSupport` | Подсказка под полем | Домен, например example.ru: исключается весь сайт с поддоменами. | A domain, for example example.ru: the whole site and its subdomains are excluded. |  | |
| `sourceCatalog.excludeScope` | Заголовок выбора; в окне ниши выбора нет — исключение всегда для всей ниши | Где исключить | Where to exclude it |  | |
| `sourceCatalog.scopeTopic` | Вариант выбора, отмечен по умолчанию и после каждого исключения | Только в этой теме | In this topic only |  | |
| `sourceCatalog.scopeNiche` | Вариант выбора | Во всех темах ниши | In every topic of the niche |  | |
| `sourceCatalog.exclude` | Кнопка; Enter в поле — то же | Исключить | Exclude |  | |

## 7. Сборка и цена

Раздел внизу окна. Цена — верхняя граница: до 16 запросов отложенного поиска, до 3 запросов Wordstat и до двух вызовов модели плана запросов (ответ и один повтор), каждый по самой дорогой из ставок в силе, доллары — по курсу администратора, округление вверх до копейки (`CatalogDesk.rebuild_price`, исправление F-2). Кто платит — по эффективному режиму кабинета (`plan.md` §2.6): в тестовом режиме — платформа, в рабочем — владелец; рабочий режим закрыт всем до шага 4.4b. Первая сборка в тестовом режиме начинается сама, а окно показывает её цену; в рабочем — ждёт подтверждения цены тем же маршрутом, что и пересборка. Пересборка доступна после правки примеров источников, географии или языков в карточке темы (охват меняет только новый разбор описания), если сборка не идёт, тема может выходить, цену можно посчитать и за сутки было меньше двух сборок — первая тоже в счёте.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.rebuildTitle` | Заголовок раздела | Сборка каталога | Building the catalogue | Изменено (п. 3): в разделе и первая сборка | |
| `sourceCatalog.firstBuildAvailable` | Текст раздела: первая сборка ждёт подтверждения цены — рабочий режим | Каталог ещё не собирался: первая сборка — поиск сайтов и план запросов — стоит не больше {price} ₽. | The catalogue has not been built yet: the first build — the search for sites and its query plan — costs at most {price} ₽. | Новый ключ (п. 3) | |
| `sourceCatalog.firstBuildPendingPrice` | Текст раздела: первая сборка начнётся сама, цена видна — тестовый режим | Каталог ещё не собирался — первая сборка начнётся сама; она стоит не больше {price} ₽. | The catalogue has not been built yet — the first build starts by itself; it costs at most {price} ₽. | Новый ключ (п. 3) | |
| `sourceCatalog.priceChanged` | Текст раздела: цена выросла после подтверждения, сборка ждёт нового | Цена сборки выросла после подтверждения — сменились ставки или курс доллара: теперь до {price} ₽. Поиск уйдёт, когда вы подтвердите новую цену. | The price of the build rose after you confirmed it — the rates or the dollar rate changed: now up to {price} ₽. The search goes out once you confirm the new price. | Новый ключ (п. 3) | |
| `sourceCatalog.rebuildAvailable` | Текст раздела, когда пересборка доступна и платная; `{used}` — сборки темы сегодня, первая тоже | Карточка темы изменилась после сборки — каталог можно пересобрать: до {price} ₽ за поиск сайтов и план запросов. Сборок сегодня: {used} из {limit}. | The topic card changed after the build — the catalogue can be rebuilt: up to {price} ₽ for the search for sites and its query plan. Builds today: {used} of {limit}. | Внесено по рекомендации (п. 3) | |
| `sourceCatalog.rebuildAvailableFree` | То же у темы с условием «Только официальные источники»: поиска нет, цена 0 | Карточка темы изменилась после сборки — каталог можно пересобрать по её примерам, без поиска и бесплатно. Сборок сегодня: {used} из {limit}. | The topic card changed after the build — the catalogue can be rebuilt from its examples, with no search and free of charge. Builds today: {used} of {limit}. | Внесено по рекомендации (п. 3) | |
| `sourceCatalog.rebuildPayerPlatform` | После цены, когда режим кабинета не рабочий — сейчас у всех | Пока поиск по темам в кабинете работает в тестовом режиме, сборки каталога оплачивает платформа. | While topic search on this desk runs in test mode, the platform pays for the catalogue’s builds. | Внесено по рекомендации (п. 1, 3) | |
| `sourceCatalog.rebuildPayerOwner` | То же в рабочем режиме — закрыт до шага 4.4b | Стоимость сборки войдёт в ваш месячный лимит расходов. | The cost of a build counts towards your monthly spending limit. | Изменено (п. 3): сборка, не только пересборка | |
| `sourceCatalog.priceParts` | После плательщика — состав цены | Цена — верхняя граница: до 16 запросов отложенного поиска Яндекса, до 3 запросов Wordstat и до двух вызовов модели плана запросов, каждый по самой дорогой ставке в силе; доллары — по курсу администратора, с округлением вверх до копейки. | The price is an upper bound: up to 16 deferred Yandex search queries, up to 3 Wordstat requests and up to two calls of the query plan’s model, each at the dearest rate in force; dollars at the administrator’s rate, rounded up to the kopeck. | Новый ключ (п. 3) | |
| `sourceCatalog.firstBuildButton` | Кнопка раздела у первой сборки; та же цена | Собрать каталог — до {price} ₽ | Build the catalogue — up to {price} ₽ | Новый ключ (п. 3) | |
| `sourceCatalog.rebuildButton` | Кнопка раздела у пересборки; та же цена | Пересобрать — до {price} ₽ | Rebuild — up to {price} ₽ |  | |
| `sourceCatalog.rebuildButtonFree` | Кнопка бесплатной пересборки | Пересобрать | Rebuild |  | |
| `sourceCatalog.firstBuildConfirm` | Окно подтверждения браузера у первой сборки; «Отмена» ничего не отправляет | Собрать каталог темы? Сборка стоит не больше {price} ₽ и войдёт в ваш месячный лимит расходов. | Build the topic’s catalogue? The build costs at most {price} ₽ and counts towards your monthly spending limit. | Новый ключ (п. 3) | |
| `sourceCatalog.rebuildConfirm` | Окно подтверждения браузера у пересборки; «Отмена» ничего не отправляет | Пересобрать каталог по новой карточке темы? Пересборка стоит не больше {price} ₽. Примеры и сайты, которых новая карточка и поиск больше не называют, выйдут из каталога; добавленные вами останутся. | Rebuild the catalogue from the new topic card? The rebuild costs at most {price} ₽. Examples and sites that the new card and the search no longer name will leave the catalogue; the ones you added stay. | Внесено по рекомендации (п. 3) | |
| `sourceCatalog.rebuildConfirmFree` | То же у бесплатной пересборки | Пересобрать каталог по новой карточке темы? Примеры, которых карточка больше не называет, выйдут из каталога; добавленные вами останутся. | Rebuild the catalogue from the new topic card? Examples the card no longer names will leave the catalogue; the ones you added stay. |  | |
| `sourceCatalog.firstBuildStarted` | Строка внизу окна после подтверждения первой сборки | Сборка начата: поиск сайтов уйдёт в ближайшие минуты. | The build has started: the search for sites goes out in the next few minutes. | Новый ключ (п. 3) | |
| `sourceCatalog.rebuildStarted` | Строка внизу окна после подтверждения платной пересборки | Пересборка начата: поиск сайтов уйдёт в ближайшие минуты. | The rebuild has started: the search for sites goes out in the next few minutes. |  | |
| `sourceCatalog.rebuildStartedFree` | То же после бесплатной | Пересборка начата: примеры из карточки проверим в ближайшие минуты. | The rebuild has started: the card’s examples will be checked in the next few minutes. |  | |
| `sourceCatalog.rebuildReason.brief_unchanged` | Текст раздела вместо кнопки: карточка не менялась после сборки | Пересобрать каталог можно после правки примеров источников, географии или языков в карточке темы. | The catalogue can be rebuilt after you edit the source examples, geography or languages in the topic card. | Внесено по рекомендации | |
| `sourceCatalog.rebuildReason.build_in_progress` | То же: сборка ещё идёт | Пересборка станет доступна, когда каталог соберётся. | A rebuild becomes available once the catalogue is built. |  | |
| `sourceCatalog.rebuildReason.first_build_pending` | То же: первой сборки ещё не было, цену не посчитать | Каталог ещё не собирался — первая сборка начнётся сама. | The catalogue has not been built yet — the first build starts by itself. |  | |
| `sourceCatalog.rebuildReason.limit_reached` | То же: две сборки темы сегодня уже были | Сегодня лимит сборок каталога темы исчерпан ({limit} в сутки) — пересобрать можно будет завтра. | Today’s limit of catalogue builds for the topic is used up ({limit} a day) — you can rebuild tomorrow. |  | |
| `sourceCatalog.rebuildReason.price_unknown` | То же: нет ставки поиска или модели либо курса доллара | Цену пересборки сейчас не посчитать, поэтому пересборка недоступна. Цены поиска и курс доллара задаёт администратор во вкладке «Расходы». | The price of a rebuild can’t be worked out now, so it is unavailable. The administrator sets the search prices and the dollar rate on the Spend tab. |  | |
| `sourceCatalog.rebuildReason.topic_not_allowed` | То же: тема не может выходить | Пересборка недоступна, пока тема не выходит. | A rebuild is unavailable while the topic doesn’t go out. | Внесено по рекомендации | |
| `sourceCatalog.rebuildReason.discovery_off` | То же: режим кабинета — `off` | Поиск новостей по описанию темы для этого кабинета выключен. | Topic search by description is off for this desk. |  | |
| `sourceCatalog.rebuildReason.other` | То же: иная причина | Пересборка сейчас недоступна. | A rebuild is unavailable now. |  | |

## 8. Итог действия — строка внизу окна

Строка стоит внизу окна рядом с «Закрыть» и видна под длинным списком. Красной она бывает только при сбое.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.saving` | Пока действие идёт | Сохраняем… | Saving… |  | |
| `sourceCatalog.added` | После «Добавить»; `{host}` — домен | {host} добавлен: проверим его в ближайшие минуты. | {host} added: we’ll check it in the next few minutes. |  | |
| `sourceCatalog.alreadyThere` | После «Добавить» или «Вернуть в каталог», если источник уже в каталоге | {host} уже есть в каталоге. | {host} is already in the catalogue. |  | |
| `sourceCatalog.rejectedNotice` | После «Не подходит» | «{name}» убран из каталога. Вернуть его можно в разделе «Не вошли в каталог». | “{name}” is out of the catalogue. You can bring it back under “Not in the catalogue”. |  | |
| `sourceCatalog.returned` | После «Вернуть в каталог» | «{name}» снова в каталоге — проверим его в ближайшие минуты. | “{name}” is back in the catalogue — we’ll check it in the next few minutes. |  | |
| `sourceCatalog.excludedTopic` | После «Исключить» в теме; `{count}` — сколько источников вышло из каталога | Сайт {host} исключён в этой теме; из каталога вышло источников: {count}. | {host} is excluded in this topic; sources that left the catalogue: {count}. |  | |
| `sourceCatalog.excludedNiche` | После «Исключить» для ниши | Сайт {host} исключён во всех темах ниши; из каталогов вышло источников: {count}. | {host} is excluded in every topic of the niche; sources that left the catalogues: {count}. |  | |
| `sourceCatalog.restoredSite` | После «Вернуть» у исключения темы; `{count}` — сколько источников снова на проверке | Сайт {host} возвращён в этой теме; источников снова на проверке: {count}. | {host} is restored in this topic; sources being checked again: {count}. |  | |
| `sourceCatalog.restoredSiteNiche` | То же у исключения ниши | Сайт {host} возвращён во всех темах ниши; источников снова на проверке: {count}. | {host} is restored in every topic of the niche; sources being checked again: {count}. |  | |
| `sourceCatalog.changedMeanwhile` | После действия, когда источник или исключение уже исчезли (`not_found`); окно перечитывает каталог | Каталог успел измениться — показываем, каким он стал. | The catalogue changed meanwhile — here it is as it stands now. |  | |

## 9. Загрузка окна и сбои

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.loadFailed` | Вместо каталога, красным, если он не загрузился | Не удалось загрузить каталог: {detail} | Could not load the catalogue: {detail} |  | |
| `sourceCatalog.notFound` | Вместо каталога при `not_found`: описания темы больше нет | Каталог этой темы не найден — возможно, описание темы удалено. | This topic’s catalogue was not found — its description may have been removed. |  | |
| `sourceCatalog.off` | Текст ошибки `discovery_off` — при загрузке, при обновлении и после действия | Поиск новостей по описанию темы для этого кабинета выключен — каталог не собирается и не меняется. | Topic search by description is off for this desk — the catalogue is neither built nor changed. |  | |
| `sourceCatalog.retry` | Кнопка под ошибкой загрузки | Попробовать ещё раз | Try again |  | |
| `sourceCatalog.refreshFailed` | Строка внизу окна, красным, если не удалось перечитать каталог; окно пробует снова через полминуты всегда, не только во время сборки | Не удалось обновить каталог: {detail} Попробуем снова через полминуты. | Could not refresh the catalogue: {detail} We’ll try again in half a minute. |  | |

## 10. Коды ошибок волны 2

Новые коды маршрутов каталога (`app/api/discovery.py`, правила — `app/api/errors.py`) и дневных лимитов (`app/discovery/limits.py`). Текст кода — строка словаря `error.<код>`.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `error.catalog_full` | Код `catalog_full` (409) — строка внизу окна после «Добавить» и «Вернуть в каталог» (40 источников) или «Исключить» (100 сайтов), не красная; окно перечитывает каталог | Каталог темы заполнен: в нём не больше 40 источников, считая те, что на проверке, и не больше 100 исключённых сайтов. Уберите лишнее и повторите. | The topic’s catalogue is full: it holds at most 40 sources, counting those being checked, and at most 100 excluded sites. Remove some and try again. | Внесено по рекомендации | |
| `error.catalog_address_invalid` | Код `catalog_address_invalid` (422) — под полем «Добавить свой источник» или «Исключить сайт» | Это не адрес сайта: укажите домен (например, example.ru), а для раздела или ленты — домен с путём (example.ru/auto/, example.ru/rss.xml). | This is not a site’s address: give a domain (for example, example.ru), and for a section or a feed the domain with its path (example.ru/auto/, example.ru/rss.xml). | Изменено по коду (P-7): раздел или лента | |
| `error.source_excluded` | Код `source_excluded` (409) — под полем «Добавить свой источник»: сайт закрыт правилами тематик, ручным реестром (отказ издателя) или это соцсеть либо площадка пользователей | Этот сайт не может быть источником: его исключают правила тематик, или это соцсеть либо площадка публикаций пользователей. | This site cannot be a source: the topic rules exclude it, or it is a social network or a platform of users’ posts. |  | |
| `error.catalog_site_excluded` | Код `catalog_site_excluded` (409) — под полем «Добавить свой источник»; после «Вернуть в каталог» — красной строкой внизу окна | Этот сайт исключён из темы или из всей ниши. Сначала верните его в списке исключённых сайтов. | This site is excluded from the topic or from the whole niche. Restore it in the list of excluded sites first. |  | |
| `error.catalog_rebuild_unavailable` | Код `catalog_rebuild_unavailable` (409) — строка внизу окна после «Пересобрать» или «Собрать каталог», если сборка стала недоступна; окно перечитывает каталог | Пересобрать каталог сейчас нельзя: он ещё собирается, тема не выходит, в карточке темы не менялись примеры источников, география и языки или цену пересборки не посчитать. | The catalogue cannot be rebuilt now: it is still being built, the topic doesn’t go out, the topic card’s source examples, geography and languages have not changed, or the price of the rebuild can’t be worked out. | Внесено по рекомендации | |
| `error.catalog_price_changed` | Код `catalog_price_changed` (409) — строка внизу окна после «Пересобрать» или «Собрать каталог», если цена выросла с показа; окно показывает новую | Цена пересборки изменилась — посмотрите новую цену и подтвердите ещё раз. | The price of the rebuild has changed — look at the new price and confirm again. |  | |
| `error.search_limit_reached` | Код `search_limit_reached` (409). Окно каталога — строка внизу после «Добавить» и «Вернуть в каталог» (10 добавлений темы в сутки) и «Пересобрать» (2 сборки темы). Окно темы — «Не получилось: …» после «Разобрать тему» (20 разборов в сутки) и «Сохранить тему» (10 сохранений) | Дневной лимит этого действия исчерпан — оно снова станет доступно завтра. | The daily limit for this action is used up — it is available again tomorrow. |  | |
| `error.platform_limit_reached` | Код `platform_limit_reached` (409) — окно темы, «Не получилось: …» при разборе и сохранении в тестовом режиме: платформа потратила дневной предел (300 ₽) или не задан курс доллара | Поиск по темам в тестовом режиме временно недоступен: платформа сейчас не оплачивает его шаги. Он снова заработает завтра или раньше, по решению администратора. | Topic search in test mode is temporarily unavailable: the platform does not pay for its steps right now. It works again tomorrow, or sooner if the administrator decides so. | Внесено по рекомендации (п. 7): без «исчерпан», верно и без курса доллара | |
| `error.live_not_available` | Код `live_not_available` (409) волны 1 — администратору, когда он ставит владельцу рабочий режим до шага 4.4b | Рабочий режим поиска по темам пока недоступен никому, в том числе администратору: он откроется после проверки пометок в постах. | The live mode of topic search is not available to anyone yet, the administrator included: it opens once the marks in posts are checked. | Внесено по рекомендации (п. 1): «Рабочий режим» вместо «Боевой» | |

Прежние коды, которые волна 2 тоже отдаёт, своих текстов в ней не получили:

- `not_found` (404) — чужой каталог, источник или исключение. Окно говорит своими строками `sourceCatalog.notFound` и `sourceCatalog.changedMeanwhile`, а не `error.not_found`.
- `discovery_off` (409) — окно показывает `sourceCatalog.off`, а не `error.discovery_off` волны 1.
- `discovery_disabled` (409) — текст волны 1 `error.discovery_disabled`.
- `budget_exhausted` (409) — в окне каталога не приходит: сборка ждёт (`sourceCatalog.wait.platform_limit`, `wait.month_limit`, `wait.fx_missing`); в окне темы — `topicIntake.budget` волны 1.

## 11. Тема после «трёх снятых запросов подряд» (DS-2.9)

Правило `07` §1.2: если гейты снимают три запроса плана темы подряд, версия брифа в силе возвращается «на одобрение» (`BriefDesk.hold_for_review`, `app/discovery/brief.py`); вызывает его планировщик (`app/discovery/planner.py`) и для прогона, и для сборки каталога. Одобренная после этого версия по тому же правилу не возвращается.

Что видно теперь (п. 5): модератору — чип «На одобрении» со строкой `topics.heldNote` вместо `topics.statusPendingNote`, в окне темы — блок «Тему проверит администратор» с `topicIntake.heldText`, в окне каталога — `sourceCatalog.held` и `sourceCatalog.wait.held` (раздел 2); вердикт модератору остаётся «разрешено» с ожиданием `held`, ни запросов, ни кодов гейтов ему не отдаётся — как и отказ, строка не подсказывает формулировку. Администратору — `adminTopics.whyHeld` в очереди и в разделе «Почему на одобрении» окна рассмотрения, ниже — `adminTopics.heldGates`; сами запросы — в журнале поиска. В журнале входов — событие `topic_held_for_review` (раздел 12). Ниша, которую так вернули, больше не меняет пост v1 модератора: издание и география тем берутся из её последней разрешённой версии.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `topics.heldNote` | Строка карточки темы вместо `topics.statusPendingNote`, когда версию вернули гейты её плана | Тему проверит администратор: автоматическая проверка поиска остановила несколько запросов подряд. До его решения новости по описанию не ищутся. | An administrator will check the topic: the automatic check of the search stopped several queries in a row. Until they decide, no news is searched by the description. | Новый ключ (п. 5) | |
| `topicIntake.heldText` | Окно темы («Изменить»): блок ожидания под заголовком `topicIntake.reviewTitle` «Тему проверит администратор» | Автоматическая проверка поиска остановила несколько запросов по этой теме подряд. До решения администратора новости по описанию не ищутся. Если поправить описание, новая версия пройдёт проверку заново. | The automatic check of the search stopped several queries of this topic in a row. Until an administrator decides, no news is searched by the description. An edited description is checked again as a new version. | Новый ключ (п. 5) | |
| `adminTopics.whyHeld` | Очередь администратора — строка под названием темы; окно рассмотрения — раздел «Почему на одобрении» | Вернулась на проверку: гейты сняли три поисковых запроса её плана подряд | Back for a check: the gates stopped three search queries of its plan in a row | Новый ключ (п. 5) | |
| `adminTopics.heldGates` | Окно рассмотрения, раздел «Почему на одобрении»: коды гейтов и когда тема вернулась | Гейты: {gates} · вернулась {date}. Запросы — в журнале поиска. | Gates: {gates} · sent back on {date}. The queries are in the search journal. | Новый ключ (п. 5) | |

## 12. События журнала входов

Журнал — вкладка «Доступ», карточка «Журнал входов». Модератор видит свои события, администратор — и чужие, выбрав «Все учётные записи». События каталога и отказа издателя не входят в фильтр журнала (`EVENT_TYPES`), но теперь показываются названием; `topic_held_for_review` — в фильтре, как приостановка ввода тем.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `event.catalog_source_added` | Журнал модератора — «Добавить свой» и «Вернуть в каталог» | Источник добавлен в каталог темы | Source added to a topic’s catalogue | Внесено по рекомендации (п. 8) | |
| `event.catalog_source_rejected` | Журнал модератора — «Не подходит» | Источник отмечен «Не подходит» | Source marked “Not a fit” | Внесено по рекомендации (п. 8) | |
| `event.catalog_site_excluded` | Журнал модератора — «Исключить» | Сайт исключён из темы или ниши | Site excluded from a topic or the niche | Внесено по рекомендации (п. 8) | |
| `event.catalog_site_restored` | Журнал модератора — «Вернуть» у исключённого сайта | Исключение сайта отменено | Site exclusion cancelled | Внесено по рекомендации (п. 8) | |
| `event.catalog_rebuild_requested` | Журнал модератора — сборка или пересборка по подтверждённой цене | Запрошена сборка каталога темы | Catalogue build requested | Внесено по рекомендации (п. 8): «сборка» — и первая тоже | |
| `event.publisher_refused` | Журнал администратора — отказ издателя (раздел 13.2) | Отказ издателя: сайт исключён, тексты удалены | Publisher’s refusal: site excluded, texts deleted | Внесено по рекомендации (п. 8) | |
| `event.topic_held_for_review` | Журнал модератора и администратора — тему вернули гейты её плана (раздел 11), без кодов гейтов | Тема вернулась на проверку администратору (автоматическая проверка поиска) | Topic sent back to an administrator (automatic check of the search) | Новый ключ (п. 5) | |

## 13. Страница робота `/bot` (DS-2.3b)

Адрес — `https://ainewsdesk.ru/bot/`, английское издание — `/en/bot/`; его называет User-Agent робота. Общие части — ссылка «К содержанию», переключатель языка, плашка cookie и подвал — ключи `landing.*` страницы «Для бизнеса», волна 2 их не меняла. Без перевода в обоих изданиях: строка User-Agent `AINewsDeskBot/1.0 (+https://ainewsdesk.ru/bot)`, образец `robots.txt` (`User-agent: AINewsDeskBot` / `Disallow: /`) и адрес `ainewsdesk4u@gmail.com`.

### 13.1. Тексты страницы

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `bot.meta.title` | Вкладка браузера, `og:title`, `twitter:title` | AINewsDeskBot — робот AI News Desk | AINewsDeskBot — the crawler of AI News Desk |  | |
| `bot.meta.description` | Описание для поисковиков и превью ссылки | Кто такой AINewsDeskBot, какие страницы он загружает и как запретить ему ваш сайт через robots.txt. | Who AINewsDeskBot is, which pages it loads and how to keep it off your site with robots.txt. |  | |
| `bot.meta.ogImageAlt` | Подпись картинки превью ссылки | Логотип AI News Desk | AI News Desk logo |  | |
| `bot.nav.chip` | Метка в шапке рядом с названием сервиса | Робот | Crawler |  | |
| `bot.h1` | Заголовок страницы | AINewsDeskBot — робот AI News Desk | AINewsDeskBot — the crawler of AI News Desk |  | |
| `bot.lead` | Вводный абзац | Если вы видите AINewsDeskBot в журнале своего сервера, это наш робот. Ниже — кто мы, что он загружает и как его остановить. | If you see AINewsDeskBot in your server's log, it is our crawler. Below: who we are, what it loads and how to stop it. |  | |
| `bot.who.h2` | Заголовок раздела | Кто мы | Who we are |  | |
| `bot.who.text` | Раздел «Кто мы» | AI News Desk (ainewsdesk.ru) — сервис для отраслевых новостных каналов. Робот читает открытые страницы новостных сайтов, чтобы отобрать новости по теме редакции. Пост по ним готовит сервис, а публикует только после одобрения редактора-человека; в посте есть ссылка на источник. | AI News Desk (ainewsdesk.ru) is a service for industry news channels. The crawler reads open pages of news sites to select the news of an editorial team's topic. The service drafts a post from them and publishes it only after a human editor approves it; the post links to its source. |  | |
| `bot.agent.h2` | Заголовок раздела | Как узнать робота | How to recognise the crawler |  | |
| `bot.agent.text` | Раздел «Как узнать робота»; ниже — строка User-Agent | Робот называет себя в заголовке User-Agent каждого запроса: | The crawler names itself in the User-Agent header of every request: |  | |
| `bot.agent.from` | Раздел «Как узнать робота» | Запросы приходят с серверов сервиса в Yandex Cloud, в России, — напрямую, без прокси и VPN. | Requests come directly from the service's servers in Yandex Cloud, in Russia, never through a proxy or a VPN. |  | |
| `bot.take.h2` | Заголовок раздела | Что робот загружает | What the crawler loads |  | |
| `bot.take.item1` | Раздел «Что робот загружает», пункт 1 | Открытые страницы новостей, ленты RSS и Atom, карты сайта для новостей и файл robots.txt. | Open news pages, RSS and Atom feeds, news sitemaps and the robots.txt file. |  | |
| `bot.take.item2` | Раздел «Что робот загружает», пункт 2 | К одному хосту — например, news.example.ru — не чаще одного запроса в секунду; страница — не больше 2 МиБ и не дольше 10 секунд. | At most one request a second to one host, such as news.example.ru; a page of at most 2 MiB, loaded within 10 seconds. | Внесено по коду (п. 4): частота — к хосту | |
| `bot.take.item3` | Раздел «Что робот загружает», пункт 3 | Не входит под логином, не обходит платный доступ и блокировки, не загружает изображения и видео. | It does not sign in, does not get around paywalls or blocks, and does not load images or video. |  | |
| `bot.take.item4` | Раздел «Что робот загружает», пункт 4 | Текст страницы нужен, чтобы отобрать новость и проверить факты. Целиком он не публикуется. Полный текст хранится не дольше 7 суток, фрагмент до 600 знаков — до 14 дней; заголовок, ссылка и выдержка до 300 знаков из источников поста хранятся вместе с постом. | The text of a page serves to select the news and to check the facts. It is never published in full. The full text is kept for no more than 7 days, a fragment of up to 600 characters for up to 14 days; the headline, the link and an excerpt of up to 300 characters of a post’s sources are kept with the post. | Внесено по рекомендации (п. 4) | |
| `bot.refuse.h2` | Заголовок раздела | Как запретить | How to refuse it |  | |
| `bot.refuse.robots` | Раздел «Как запретить»; ниже — образец `robots.txt` | Добавьте в файл robots.txt своего сайта группу с именем робота: | Add a group with the crawler's name to your site's robots.txt: |  | |
| `bot.refuse.part` | Раздел «Как запретить» | Чтобы закрыть только раздел, укажите его путь — например, «Disallow: /private/». Если отдельной группы для робота нет, он соблюдает правила для всех роботов (User-agent: *). | To close a section only, give its path — for example, “Disallow: /private/”. Without a group of its own, the crawler follows the rules for all robots (User-agent: *). |  | |
| `bot.refuse.delay` | Раздел «Как запретить» | Робот перечитывает robots.txt не реже раза в сутки, поэтому запрет начинает действовать в течение 24 часов. | The crawler reads robots.txt again at least once a day, so a refusal takes effect within 24 hours. |  | |
| `bot.refuse.snippets` | Раздел «Как запретить», после срока действия запрета | Запрет в robots.txt останавливает загрузку страниц, но заголовок и короткий фрагмент из выдачи поиска Яндекса со ссылкой на страницу могут попасть в подбор новостей. Чтобы сервис не использовал сайт совсем, напишите нам — адрес ниже. | A refusal in robots.txt stops the loading of pages, but the title and a short snippet of a Yandex search result, with a link to the page, may still get into the selection of news. To keep the service off your site entirely, write to us — the address is below. | Новый ключ (п. 4) | |
| `bot.refuse.noai` | Раздел «Как запретить» | Текст страницы с директивой noai — в метатеге robots или в заголовке X-Robots-Tag — и страницы за платным доступом (isAccessibleForFree: false в разметке schema.org) робот не использует: в отбор попадают только заголовок и фрагмент из выдачи поиска или из записи ленты. | The crawler does not use the text of a page marked noai — in its robots meta tag or in the X-Robots-Tag header — or of a page behind a paywall (isAccessibleForFree: false in its schema.org markup): only the title and the snippet of the search result or of the feed entry go into the selection. | Внесено по рекомендации (п. 4) | |
| `bot.contact.h2` | Заголовок раздела | Связаться с нами | Contact us |  | |
| `bot.contact.text` | Раздел «Связаться с нами»; за текстом — адрес почты ссылкой. Строка «Обычно отвечаем в течение рабочего дня» снята (п. 4) | Напишите нам — исключим ваш сайт и удалим сохранённые тексты его страниц: | Write to us and we will exclude your site and delete the stored texts of its pages: | Предложение: RU: Напишите нам — лучше с адреса на домене сайта: исключим ваш сайт и удалим сохранённые тексты его страниц: EN: Write to us — preferably from an address on the site’s domain — and we will exclude your site and delete the stored texts of its pages: — так администратор быстрее проверит отправителя (§10.3 руководства) | |

### 13.2. Обещания страницы и что делает код

| Обещание | Что делает код | Совпадает | Что осталось |
|---|---|---|---|
| `bot.agent.text`: робот называет себя в User-Agent каждого запроса | `USER_AGENT` в `app/discovery/fetcher.py` стоит у каждого запроса загрузчика: страницы, ленты, новостные карты, `robots.txt`, страницы сайта при поиске ленты | да | — |
| `bot.agent.from`: напрямую, без прокси и VPN | Загрузчик ходит без прокси (шаг 2.3a, п. 9) | да | — |
| `bot.take.item2`: к одному хосту — 1 запрос в секунду, 2 МиБ, 10 секунд | `HOST_INTERVAL_SECONDS` — по хосту, `PAGE_BYTES`, `DEADLINE_SECONDS`; у ленты предел 10 МиБ (`FEED_BYTES`) | да, у ленты свой предел | — |
| `bot.take.item3`: без логина, пейвола, изображений и видео | Адрес с логином отклоняется, cookie нет; пейвол — только заголовок и фрагмент; типы ответа — только HTML и XML | да | — |
| `bot.take.item4`: полный текст до 7 суток, фрагмент до 600 знаков до 14 дней, выдержка до 300 знаков с постом | Полный текст — по Р-Д7, не дольше 7 суток; фрагмент — 14 дней в кандидатах прогона (`LEAD_MAX_CHARS`, Р-Д29); с волны 3 выдержка источников поста хранится с постом (I-D7). Как в политике конфиденциальности (`privacy.models.retention.search`) | да | — |
| `bot.refuse.robots`, `bot.refuse.part`, `bot.refuse.snippets`: запрет в `robots.txt` и что он не останавливает | Правила RFC 9309 для `AINewsDeskBot`, иначе для `*` (`app/discovery/robots.py`). Закрытую страницу робот не загружает, кандидат остаётся в отборе с заголовком и фрагментом выдачи (`STATUS_TITLE_ONLY` для `robots_disallowed` в `app/discovery/runs.py`) | да | Решение роли 12: оставлять ли такие кандидаты |
| `bot.refuse.delay`: запрет действует в течение 24 часов | Ответ `robots.txt` держится сутки (`ROBOTS_HOLDS`); сбой или 5xx закрывают сайт на час (`ROBOTS_RETRY`) | да | — |
| `bot.refuse.noai`: при `noai` и пейволе — только заголовок и фрагмент выдачи или записи ленты | Страница не читается, у кандидата остаются заголовок и фрагмент из выдачи поиска или из записи ленты; прежние тексты адреса удаляются (`app/discovery/extract.py`) | да | Решение роли 12: `noai` страницы при ленте с полным текстом |
| `bot.contact.text`: исключим ваш сайт и удалим сохранённые тексты | Маршрут администратора `POST /api/admin/discovery/publisher-refusals` (`app/discovery/publishers.py`): сайт — в ручной реестр правил, его не берут загрузчик, каталоги всех владельцев и гейт Q6 поиска; из файла поиска сразу уходят тексты, кандидаты, кэш лент и `robots.txt`. Прежний сбор дня ленту сайта не запрашивает, а его статьи из других лент, GNews в любом режиме и сохранённой выдачи перегенерации не берёт (`app/discovery/policy/manual_sites.py`). Остаются опубликованные посты со ссылками, записи прежнего механизма о новостях, собранных до отказа, и выдержки в журнале промптов — страница этого не обещает | да | — |
| Там же: отказ проводится по письму | Порядок действий администратора — `docs/deployment/deployment-guide.ru.md` §10.3: проверка отправителя, вызов маршрута из консоли кабинета, что проверить после. Кнопки в кабинете нет; снять отказ — только правкой строки реестра в базе | да, процесс описан | Кнопка и снятие отказа у администратора — бэклог |

## 14. `llms.txt` и `sitemap.xml`

| Файл | Строка | Утверждено |
|---|---|---|
| `app/static/llms.txt`, список ссылок сервиса | - Робот сервиса AINewsDeskBot — кто он и как ему запретить: https://ainewsdesk.ru/bot/ (English: https://ainewsdesk.ru/en/bot/) | |

`sitemap.xml` получил два адреса — `/bot/` и `/en/bot/` с `hreflang`, приоритет 0.2; видимого текста там нет. Страницы «Для бизнеса» и политики конфиденциальности волна 2 не меняла: в `landing.i18n.js` добавлены только ключи `bot.*`.

## 15. Чего в волне 2 нет

- Объяснения тестового и рабочего режимов в кабинете: интерфейс режимов отложен (бэклог этапа); слово встречается в строке тестового режима окна каталога и у плательщика (разделы 2 и 7).
- Кнопки отказа издателя у администратора и снятия отказа: маршрут вызывается из консоли кабинета по §10.3 руководства, снять отказ можно только правкой базы (раздел 13.2).
- Блока сравнения на столе, цены прогона и отметок источников — шаги 3.8b и 4.2. По плану цену тени видит только администратор (3.8b); это нужно сверить с Р-Д48.
- Комиссии платформы в цене: появится — отдельной строкой цены.
