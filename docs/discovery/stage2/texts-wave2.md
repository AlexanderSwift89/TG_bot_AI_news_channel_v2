# Тексты волны 2 на утверждение владельцу

Волна 2 этапа 2 Discovery v2 (`docs/discovery/stage2/plan.md`, шаги 2.2, 2.3b, 2.8–2.10; change `openspec/changes/discovery-retrieval-v1`), коммиты `d6a2756..17e20a6`. Здесь всё, что волна показывает людям: окно «Каталог источников» во вкладке «Тематики», новые коды ошибок, то, что видно после правила «трёх снятых запросов подряд», события журнала входов, страница робота `/bot` для издателей и строка `llms.txt` — на русском и английском, с кодом и местом показа. Тексты выписаны из кода как есть: словарь кабинета — `app/static/i18n.js`, место показа — по `app/static/app.js` и `app/static/index.html`; страница робота — `app/static/bot/index.html` и словарь публичных страниц `app/static/landing.i18n.js`, из которого сборка делает английское издание `/en/bot/`. Строк `CHANGELOG.md` здесь нет: они для оператора.

Пока `DISCOVERY_ENABLED=false` (по умолчанию и в проде), раздел «Темы своими словами» скрыт, а с ним и окно каталога. Страница `/bot` и строка `llms.txt` публичны с выкладки волны — и при выключенном поиске.

**Как утверждать.** В колонке «Утверждено» владелец ставит «да» или пишет правку. Колонка «Предложение» заполнена только там, где текст, по-моему, неудачен: неточное обещание, внутренний код, разнобой названий; пустая — предложений нет. Правка текста кабинета — правка `app/static/i18n.js` (оба языка) и сборка фронтенда. Правка страницы робота — `app/static/bot/index.html` и `landing.i18n.js` вместе (`tests/test_landing_build.py` держит их равными) и сборка. Текст там, где его сейчас нет (разделы 11 и 12), — новый ключ словаря и правка `app/static/app.js`; предложение, которому нужна правка кода, так и помечено.

Подстановки: `{label}` — название темы на языке кабинета; `{date}` — дата и время по часам браузера; `{price}` — рубли с копейками в записи языка кабинета («4,56» и «4.56»); `{used}`, `{limit}`, `{left}` — счётчики и пределы суток (сборок темы — 2, добавлений — 10, мест в каталоге — 40); `{members}`, `{feeds}`, `{noFeed}`, `{failing}`, `{pending}`, `{total}`, `{counted}`, `{found}`, `{count}` — числа источников; `{queries}`, `{documents}` — сколько запросов и страниц выдачи назвали сайт; `{host}` — домен; `{name}` — название источника с его сайта, без него — адрес; `{text}` — собранная строка «почему»; `{detail}` — текст ошибки сервиса.

Это снимок на 2026-10-14 для утверждения, а не второй источник текстов: после утверждения правда — код, правки вносятся туда, а этот файл остаётся записью решения.

## Что решить в первую очередь

1. **Слово вместо «тень».** Модератор видит его в одном месте — `sourceCatalog.rebuildPayerPlatform`, раздел «Пересборка каталога»: «Пока тема в тестовом режиме, пересборку оплачивает платформа» (EN — trial mode). Пара для `live` в волне 1 — «Боевой режим» в `error.live_not_available` (его видит администратор). Объяснения режима в кабинете нет: интерфейс режимов — в бэклоге этапа. Текст привязывает режим к теме, а он у кабинета: `modes.mode_for` считает его по владельцу. С волны 3 слово войдёт в стол (блок сравнения), поэтому решать сейчас. Варианты: (а) «тестовый режим» и «рабочий режим», EN test mode и live mode; (б) «пробный режим» — но EN trial читается как пробный период подписки; (в) «режим сравнения» — точно для волны 3, но непонятно рядом с ценой пересборки. Рекомендую (а): «Боевой» в тексте волны 1 заменить на «Рабочий», режим называть от кабинета (раздел 7).
2. **Что окно обещает, пока выпуски собираются по-прежнему.** `sourceCatalog.lede` говорит «Сайты, откуда сервис берёт новости темы», `sourceCatalog.excludedLede` — «его новости не попадают в выпуски». В режимах `off` и тестовом пост пишет прежний механизм. Каталог, исключения и «Не подходит» читает только прогон поиска по описанию (`excluded_hosts` — в `app/discovery/runs.py`), поэтому до `live` исключённый сайт может попасть в выпуск через ленты и GNews. Варианты: (а) строка в окне для тестового режима: «В тестовом режиме выпуски собираются как раньше; каталог и исключения действуют на подбор, который сервис покажет для сравнения» (новый ключ); (б) исключения действуют и на прежний механизм — правка кода отдельным шагом; (в) оставить до `live`. Рекомендую (а).
3. **Цена пересборки (Р-Д48, решение владельца 2026-10-14).** Проверено: цена — верхняя граница, и все тексты, где она видна, так и говорят. Кнопка — «Пересобрать — до {price} ₽», строка раздела и подтверждение — «не больше {price} ₽». Код (`CatalogDesk.rebuild_price`) берёт 16 запросов отложенного поиска, 3 запроса Wordstat и самый длинный план запросов DeepSeek по дневной цене и округляет вверх до копейки. Цена видна и в тестовом режиме, и кто платит, сказано честно: в тестовом режиме — платформа, в `live` — «войдёт в ваш месячный лимит расходов». Расхождения с Р-Д48:
   - состав цены не назван, а текст говорит «поиск сайтов стоит», хотя в цене и Wordstat, и модель;
   - комиссии платформы нет ни в коде, ни в тексте: цена равна ставкам провайдеров из леджера; появится комиссия — её нужно показать отдельной строкой;
   - цену первой сборки окно не показывает: сборка начинается сама и стоит столько же, в `live` владелец заплатит не глядя;
   - «Пересборок сегодня: N из 2» считает и первую сборку — точнее «Сборок сегодня»;
   - шаг 3.8b плана: «Цену тени видит только администратор» — расходится с Р-Д48, если решение касается и цены прогона.

   Решить: нужен ли состав цены в окне (предложение — раздел 7) и показ цены первой сборки.
4. **Обещания страницы `/bot`.** С кодом совпадают имя робота, частота запросов, размер страницы, работа без прокси, срок перечитывания `robots.txt`, `noai` и пейвол. Расходятся (раздел 13.2):
   - запрет в `robots.txt` останавливает загрузку, но заголовок и фрагмент из выдачи Яндекса остаются в отборе — страница об этом молчит;
   - «хранится не дольше 7 суток» верно только для полного текста: фрагмент до 600 знаков живёт 14 дней, выдержка до 300 знаков — с постом; политика конфиденциальности это говорит;
   - «исключим ваш сайт»: маршрут отказа убирает сайт из поиска по описанию, но не из лент прежнего механизма — `RSS_URLS` и «Источники дня» читаются браузерным User-Agent без `robots.txt`; GNews снимает выдачу сайта только в режиме `enforce`;
   - кнопки отказа в кабинете нет: маршрут вызывается вручную, снять отказ можно только правкой базы;
   - «Обычно отвечаем в течение рабочего дня» держит один администратор.

   Решить: править тексты страницы (предложения — раздел 13) или до выкладки дополнить код и порядок действий.
5. **Тема после «трёх снятых запросов подряд» (DS-2.9).** Отдельного текста нет. Модератор видит то же, что у новой темы на одобрении: чип «На одобрении» и строку «Поиск новостей по описанию — после одобрения администратора», без причины и без уведомления. Администратор в очереди причины тоже не видит: она только в журнале решений (`query_review`), а у журнала нет интерфейса. Если правило сработало на поиске сборки, окно каталога противоречит себе: «Тема сейчас не выходит…» и «Поиск сайтов не отправился — попробуем снова в течение часа». Решить, говорить ли причину модератору (нейтрально, без запросов) и администратору; предложение — раздел 11.
6. **Названия состояний источника.** Чипы: «Лента», «Без ленты», «Перебои», «Проверяется», «Не прошёл проверку», «Не отвечает», «Не подходит», «Не найден заново». Под каждым чипом строка-пояснение, так что в окне они читаются. Без пояснения неясны три:
   - «Перебои» — в сводке то же состояние названо «лента молчит»;
   - «Не найден заново» — так же помечен пример, который вы сами убрали из карточки;
   - «Не прошёл проверку» — так же помечен сайт, который вы исключили, и сайт, от которого отказался издатель.

   Рекомендую: сводку — «с перебоями», «Не найден заново» → «Выпал при пересборке», остальное оставить («Лента» читается в паре с «Без ленты»).
7. **Пределы платформы словами модератора.** `error.platform_limit_reached` модератор видит в окне темы при разборе и сохранении в тестовом режиме: «Не получилось: Дневной предел расходов платформы на поиск исчерпан — шаги поиска за её счёт…». Тот же код приходит, когда администратор не задал курс доллара (У-2), — тогда «исчерпан» и «завтра» неверны. `sourceCatalog.wait.budget` не говорит, чей лимит: в тестовом режиме это дневной предел платформы, в `live` — месячный лимит кабинета, и для месяца «через несколько часов» неверно. Решить, насколько открыто говорить о пределе платформы; предложения — разделы 2 и 10.
8. **Коды событий в «Журнале входов».** Действия в окне каталога модератор видит в своём журнале на вкладке «Доступ» кодом: `catalog_source_added`, `catalog_source_rejected`, `catalog_site_excluded`, `catalog_site_restored`, `catalog_rebuild_requested`. Администратор так же видит `publisher_refused`. Так уже показываются события витрины и каналов. Решить: дать названия RU и EN (предложение — раздел 12) или не показывать эти события модератору.

## 1. Кнопка «Источники» и шапка окна

Окно открывается из вкладки «Тематики». Администратор открывает каталог модератора, выбрав его кабинет. Кнопка «Закрыть» внизу и крестик — `topicIntake.close` волны 1.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.open` | Раздел «Темы своими словами» — кнопка на карточке ниши и на каждой описанной теме; у рубрики без описания кнопки нет | Источники | Sources |  | |
| `sourceCatalog.titleTopic` | Заголовок окна темы; без названия — идентификатор темы | Источники темы «{label}» | Sources of “{label}” |  | |
| `sourceCatalog.titleNiche` | Заголовок окна ниши | Источники ниши канала | Sources of the channel niche |  | |
| `sourceCatalog.title` | Заголовок окна в разметке; при открытии его сразу заменяет `titleTopic` или `titleNiche` | Каталог источников | Source catalogue |  | |
| `sourceCatalog.lede` | Под заголовком окна — пояснение | Сайты, откуда сервис берёт новости темы: ленты читаются весь день, сайты без ленты ищутся поиском по сайту. Каталог собирается по карточке темы и поиску Яндекса — уберите лишнее и добавьте своё. | The sites the service takes the topic’s news from: feeds are read all day, and a site without a feed is searched by its address. The catalogue is built from the topic card and Yandex search — remove what doesn’t fit and add your own. | См. «Что решить», п. 2: в тестовом режиме выпуск собирается без каталога | |
| `sourceCatalog.newTab` | После каждой ссылки на сайт и ленту — только для экранного диктора, глазом не видно | (откроется в новой вкладке) | (opens in a new tab) |  | |

## 2. Как стоит сборка: сводка над списком

Сводка — строки над списком источников. Строка ожидания (`wait.*`) стоит на месте строки о поиске сайтов. Строки ожидания и условий выделены тоном поддержки, не красным. Пока каталог собирается, окно перечитывает его раз в полминуты.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.loading` | Полоса прогресса вверху окна — при открытии и после «Попробовать ещё раз» | Загружаем каталог… | Loading the catalogue… |  | |
| `sourceCatalog.building` | Полоса прогресса, пока каталог собирается | Каталог собирается… | The catalogue is being built… |  | |
| `sourceCatalog.noneNotAllowed` | Сводка: каталога ещё нет, тема не может выходить — на одобрении, на правке, не одобрена, приостановлена или ждёт проверки по новой версии правил | Каталог появится, когда тему можно будет выпускать: сейчас она ждёт одобрения или проверки по правилам тематик. | The catalogue appears once the topic may go out: it is waiting for approval or a check against the topic rules. | RU: Каталог появится, когда тему одобрят или она пройдёт проверку по правилам тематик. EN: The catalogue appears once the topic is approved or passes a check against the topic rules. — сейчас текст неверен для «Нужна правка», «Не одобрена» и «Приостановлена» | |
| `sourceCatalog.noneOff` | Сводка: каталога нет, режим кабинета — `off` | Поиск новостей по описанию темы для этого кабинета выключен — каталог не собирается. | Topic search by description is off for this desk — the catalogue is not built. |  | |
| `sourceCatalog.notAllowed` | Сводка: каталог есть, но тема сейчас не может выходить (те же случаи и возврат после «трёх снятых», раздел 11) | Тема сейчас не выходит — ждёт одобрения или проверки: источники каталога не проверяются и не читаются. | The topic doesn’t go out now — it is waiting for approval or a check: the catalogue’s sources are neither checked nor read. | RU: Тема сейчас не выходит — её состояние на карточке во вкладке «Тематики»: источники каталога не проверяются и не читаются. EN: The topic doesn’t go out now — its state is on its card on the Topics tab: the catalogue’s sources are neither checked nor read. | |
| `sourceCatalog.stageStarting` | Сводка: сборка ещё не началась — первая начинается в ближайший ход задания | Сборка начнётся в ближайшие минуты. | The build starts in the next few minutes. |  | |
| `sourceCatalog.stageSearchDue` | Сводка: поиск сайтов ещё не отправлен | Поиск сайтов по теме уйдёт в ближайшие минуты. | The search for the topic’s sites goes out in the next few minutes. |  | |
| `sourceCatalog.stageSearchSent` | Сводка: поиск сайтов отправлен; `{date}` — когда | Поиск сайтов по теме отправлен {date}: ответ обычно приходит за 5–30 минут. | The search for the topic’s sites went out on {date}: the answer usually takes 5–30 minutes. |  | |
| `sourceCatalog.stageChecking` | Сводка: источники на проверке; `{total}` — на проверке и в каталоге вместе | Проверяем источники: осталось {pending} из {total}. | Checking sources: {pending} of {total} left. |  | |
| `sourceCatalog.ready` | Сводка: каталог собран; `{date}` — когда закончилась сборка | Каталог собран {date}. | The catalogue was built on {date}. |  | |
| `sourceCatalog.readyNoDate` | То же без даты | Каталог собран. | The catalogue is built. |  | |
| `sourceCatalog.counts` | Сводка, когда в каталоге есть источники | В каталоге {members}: с лентой — {feeds}, без ленты — {noFeed}, лента молчит — {failing}. | In the catalogue: {members} — with a feed {feeds}, without a feed {noFeed}, with a silent feed {failing}. | RU: Источников в каталоге: {members} — с лентой {feeds}, без ленты {noFeed}, с перебоями {failing}. EN: Sources in the catalogue: {members} — {feeds} with a feed, {noFeed} without, {failing} with feed trouble. — одно имя состояния с чипом «Перебои», и есть существительное | |
| `sourceCatalog.found` | Сводка после поиска сайтов | Поиск по теме добавил сайтов: {found}. | Sites added by the topic search: {found}. |  | |
| `sourceCatalog.capacity` | Сводка — всегда, кроме «каталога нет» | Занято мест: {counted} из {limit}, считая источники на проверке. | Places taken: {counted} of {limit}, counting sources being checked. |  | |
| `sourceCatalog.officialOnly` | Сводка — у темы, одобренной с условием «Только официальные источники» | Условие одобрения — только официальные источники: поиск сайтов не идёт, в каталоге — официальные примеры из карточки темы. | Approval condition — official sources only: no sites are searched, and the catalogue holds the official examples from the topic card. |  | |
| `sourceCatalog.nicheShared` | Сводка в окне темы, если у кабинета описана ниша | Для этой темы читаются и источники ниши канала — они в окне ниши. | The channel niche’s sources are read for this topic too — they are in the niche’s window. |  | |
| `sourceCatalog.wait.budget` | Сводка: поиск сайтов ждёт денег плательщика — в тестовом режиме дневного предела платформы (или курса доллара, У-2), в `live` — месячного лимита кабинета; повтор через 6 ч | Поиск сайтов ждёт: лимит расходов на него сейчас исчерпан. Попробуем снова через несколько часов. | The search for sites is waiting: its spending limit is used up for now. We’ll try again in a few hours. | По режиму два текста (нужна ветка в `catalogWaitText`). Тестовый — RU: Поиск сайтов ждёт: дневной предел платформы на тестовый режим исчерпан. Попробуем снова через несколько часов. EN: The search for sites is waiting: the platform’s daily limit for test mode is used up. We’ll try again in a few hours. `live` — RU: Поиск сайтов ждёт: месячный лимит расходов кабинета исчерпан — сборка продолжится, когда лимит поднимут или начнётся новый месяц. EN: The search for sites is waiting: the desk’s monthly spending limit is used up — the build goes on once the limit is raised or a new month starts. | |
| `sourceCatalog.wait.search_limit` | Сводка: 150 запросов поиска кабинета за сутки исчерпаны; повтор через 6 ч | Поиск сайтов ждёт: дневной лимит поисковых запросов исчерпан. Попробуем снова через несколько часов. | The search for sites is waiting: the daily limit of search queries is used up. We’ll try again in a few hours. |  | |
| `sourceCatalog.wait.build_limit` | Сводка: две сборки темы за сутки уже были, считая первую (`{limit}`); повтор через 6 ч | Сегодня лимит сборок каталога темы исчерпан ({limit} в сутки) — поиск сайтов продолжится завтра. | Today’s limit of catalogue builds for the topic is used up ({limit} a day) — the search for sites continues tomorrow. |  | |
| `sourceCatalog.wait.not_configured` | Сводка: у сервиса нет ключа поиска; каталог остаётся «собирается», повтор через час | Поиск сайтов на сервисе пока не подключён: в каталоге — примеры из карточки темы и ваши источники. | Site search is not connected on the service yet: the catalogue holds the examples from the topic card and your own sources. |  | |
| `sourceCatalog.wait.registers_stale` | Сводка: обязательный реестр не обновлялся 72 часа (I-D11) | Поиск сайтов ждёт: списки реестров для правил тематик обновляются. | The search for sites is waiting: the registers for the topic rules are being updated. |  | |
| `sourceCatalog.wait.topic` | Сводка: тема не может выходить, или её версия устарела | Поиск сайтов ждёт новой проверки темы по правилам тематик. | The search for sites is waiting for the topic to be checked against the topic rules again. |  | |
| `sourceCatalog.wait.off` | Сводка: режим кабинета стал `off` | Поиск новостей по описанию темы выключен — сборка ждёт. | Topic search by description is off — the build is waiting. |  | |
| `sourceCatalog.wait.other` | Сводка: любой другой код — сбой отправки, предохранитель поиска, часовой предел, а также `held_for_review` после «трёх снятых» (раздел 11); повтор через час | Поиск сайтов не отправился — попробуем снова в течение часа. | The search for sites did not go out — we’ll try again within an hour. | Текст оставить; код `held_for_review` показывать текстом `wait.topic` — правка `CATALOG_WAIT_NOTES` | |

## 3. Строка источника

Строка — название, адрес ссылкой и язык, строка «Почему», строка ленты, у ленты — её адрес ссылкой. Чип состояния красным не бывает: у «Перебои» и «Не отвечает» — тон предупреждения.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.sourcesTitle` | Заголовок списка источников | Источники | Sources |  | |
| `sourceCatalog.sourcesState` | Справа от заголовка — счётчики | в каталоге: {members} · на проверке: {pending} | in the catalogue: {members} · being checked: {pending} |  | |
| `sourceCatalog.groupMembers` | Подзаголовок группы источников каталога | В каталоге: {count} | In the catalogue: {count} |  | |
| `sourceCatalog.groupPending` | Подзаголовок группы источников на проверке | На проверке: {count} | Being checked: {count} |  | |
| `sourceCatalog.emptySources` | Список пуст, каталог собран | Источников в каталоге нет: добавьте свои или пересоберите каталог после правки карточки темы. | The catalogue has no sources: add your own or rebuild it after editing the topic card. |  | |
| `sourceCatalog.emptyBuilding` | Список пуст, каталог собирается | Источники появятся здесь по мере проверки. | Sources appear here as they are checked. |  | |
| `sourceCatalog.state.active` | Чип: лента найдена и читается | Лента | Feed |  | |
| `sourceCatalog.state.no_feed` | Чип: ленты нет — прогоны ищут сайт запросом `site:` | Без ленты | No feed |  | |
| `sourceCatalog.state.failing` | Чип: лента молчит 14 дней, не читается или сайт трижды не ответил | Перебои | Trouble | EN: Feed trouble — одно Trouble не говорит, о чём речь | |
| `sourceCatalog.state.candidate` | Чип: источник ждёт проверки | Проверяется | Being checked |  | |
| `sourceCatalog.state.probing` | Чип: на сайте ищется лента | Проверяется | Being checked |  | |
| `sourceCatalog.state.refused` | Чип в «Не вошли в каталог»: правила тематик, адрес, `robots.txt`, условие «только официальные», сайт исключён вами или отказ издателя | Не прошёл проверку | Failed the check | См. «Что решить», п. 6 | |
| `sourceCatalog.state.unreachable` | Чип в «Не вошли в каталог»: сайт трижды не ответил | Не отвечает | Not answering |  | |
| `sourceCatalog.state.rejected` | Чип в «Не вошли в каталог»: вы отметили «Не подходит» | Не подходит | Not a fit |  | |
| `sourceCatalog.state.superseded` | Чип в «Не вошли в каталог»: пересборка не нашла сайт поиском, или пример убран из карточки темы | Не найден заново | Not found again | RU: Выпал при пересборке. EN: Dropped by a rebuild | |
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
| `sourceCatalog.feedRetry` | Строка у «Проверяется»: сайт не ответил; `{date}` — следующая попытка | Сайт не ответил — проверим снова {date}. | The site did not answer — we’ll check again on {date}. |  | |
| `sourceCatalog.feedRediscover` | Строка у «Проверяется»: после трёх суток перебоев ищется другая лента | Прежняя лента перестала работать — ищем на сайте другую. | The old feed stopped working — looking for another one on the site. |  | |
| `sourceCatalog.reject` | Кнопка строки в каталоге и на проверке: источник уходит в «Не вошли в каталог», сборки его не вернут | Не подходит | Not a fit |  | |
| `sourceCatalog.excludeSite` | Кнопка строки: подставляет сайт в поле «Исключить сайт» и раскрывает раздел исключённых | Исключить сайт… | Exclude site… |  | |

## 4. «Не вошли в каталог»

Раскрывающийся раздел под полем «Добавить свой источник»; виден, когда в нём есть источники, число — справа от заголовка. Не прошедшие проверку и не отвечающие проверяются снова через неделю; отмеченные «Не подходит» не проверяются.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.outTitle` | Заголовок раздела | Не вошли в каталог | Not in the catalogue |  | |
| `sourceCatalog.outLede` | Текст раздела | Источники, которые не прошли проверку, не отвечают, отмечены «Не подходит» или не найдены пересборкой. Не прошедшие проверку и не отвечающие проверяются снова через неделю. | Sources that failed a check, don’t answer, were marked “Not a fit” or were not found again by a rebuild. Those that failed a check or don’t answer are checked again in a week. | Если принят чип «Выпал при пересборке»: «…отмечены «Не подходит» или выпали при пересборке» (EN: …or were dropped by a rebuild) | |
| `sourceCatalog.outRejected` | Строка у «Не подходит» | Вы отметили «Не подходит» — сборки его не вернут. | You marked it “Not a fit” — builds won’t bring it back. |  | |
| `sourceCatalog.outSuperseded` | Строка у «Не найден заново» | Пересборка его больше не нашла. | A rebuild did not find it again. | RU: После пересборки его нет ни в карточке темы, ни в поиске. EN: After the rebuild it is neither in the topic card nor in the search. — сейчас неверно для примера, который убрали из карточки | |
| `sourceCatalog.outUnreachable` | Строка у «Не отвечает» | Сайт не отвечает — проверим снова через неделю. | The site does not answer — we’ll check again in a week. |  | |
| `sourceCatalog.outSiteExcluded` | Строка у «Не прошёл проверку»: сайт исключён вами — в теме или в нише | Сайт исключён — в этой теме или во всей нише. | The site is excluded — in this topic or in the whole niche. |  | |
| `sourceCatalog.outNotOfficial` | Строка у «Не прошёл проверку»: условие «Только официальные источники» | Не официальный источник, а для темы действует условие «только официальные источники». | Not an official source, and the topic has the condition “official sources only”. |  | |
| `sourceCatalog.outRobots` | Строка у «Не прошёл проверку»: `robots.txt` закрыт для робота | Сайт закрыл доступ нашему роботу в robots.txt. | The site closed itself to our robot in robots.txt. |  | |
| `sourceCatalog.outPolicy` | Строка у «Не прошёл проверку»: реестры правил, ручной реестр (в том числе отказ издателя), соцсеть или площадка пользователей | Сайт исключают правила тематик, или это соцсеть либо площадка публикаций пользователей. | The topic rules exclude the site, or it is a social network or a platform of users’ posts. |  | |
| `sourceCatalog.outAddress` | Строка у «Не прошёл проверку»: адрес закрыт для загрузки — частная сеть, чужой порт, логин в адресе | По этому адресу сайт загрузить нельзя. | The site can’t be fetched at this address. |  | |
| `sourceCatalog.outOther` | Строка у «Не прошёл проверку»: другая причина | Не прошёл проверку — проверим снова через неделю. | It failed the check — we’ll check again in a week. |  | |
| `sourceCatalog.returnSource` | Кнопка у «Не подходит» и «Не найден заново»: возвращает источник как добавленный вами — одно из добавлений суток; выключена, если мест или добавлений нет | Вернуть в каталог | Back to the catalogue |  | |

## 5. «Добавить свой»

Поле под списком источников. Отказ сервиса по адресу (`catalog_address_invalid`, `source_excluded`, `catalog_site_excluded`) показывается под полем, адрес остаётся в поле (раздел 10).

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.addLabel` | Подпись поля | Добавить свой источник | Add your own source |  | |
| `sourceCatalog.add` | Кнопка рядом с полем; Enter в поле — то же | Добавить | Add |  | |
| `sourceCatalog.addSupport` | Подсказка под полем; `{left}` — сколько добавлений осталось сегодня | Адрес сайта или раздела, например example.ru/auto/. Сегодня можно добавить ещё {left} из {limit}. | A site’s or a section’s address, for example example.ru/auto/. You can add {left} more of {limit} today. |  | |
| `sourceCatalog.addFull` | Подсказка вместо неё, когда заняты 40 мест; кнопка выключена | Каталог заполнен ({limit} мест, считая источники на проверке): уберите лишние, чтобы добавить свой. | The catalogue is full ({limit} places, counting sources being checked): remove some to add your own. |  | |
| `sourceCatalog.addSpent` | Подсказка, когда 10 добавлений суток исчерпаны; кнопка выключена | Лимит добавлений на сегодня исчерпан ({limit} в сутки) — следующие можно добавить завтра. | Today’s limit of additions is used up ({limit} a day) — you can add more tomorrow. |  | |
| `sourceCatalog.addressEmpty` | Ошибка под пустым полем «Добавить свой источник» или «Исключить сайт» | Укажите адрес сайта, например example.ru. | Enter a site’s address, for example example.ru. |  | |

## 6. Исключённые сайты

Раскрывающийся раздел; число исключённых — справа от заголовка. Исключение для ниши отменяется из окна любой её темы.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.excludedTitle` | Заголовок раздела | Исключённые сайты | Excluded sites |  | |
| `sourceCatalog.excludedLede` | Текст раздела | С исключённого сайта и его поддоменов для темы ничего не загружается, и его новости не попадают в выпуски. Исключение для ниши действует во всех её темах. | Nothing from an excluded site or its subdomains is fetched for the topic, and its news never reaches an issue. An exclusion for the niche applies to all of its topics. | См. «Что решить», п. 2: на выпуски в тестовом режиме исключение не действует | |
| `sourceCatalog.excludedEmpty` | Список пуст | Исключённых сайтов нет. | No sites are excluded. |  | |
| `sourceCatalog.scope.topic` | Чип строки исключённого сайта | В этой теме | In this topic |  | |
| `sourceCatalog.scope.niche` | Чип строки исключённого сайта | Во всей нише | In the whole niche |  | |
| `sourceCatalog.excludedAt` | Строка исключённого сайта; `{date}` — когда исключён | Исключён {date} | Excluded on {date} |  | |
| `sourceCatalog.restoreSite` | Кнопка строки: исключение отменяется, источники сайта проверяются снова | Вернуть | Restore |  | |
| `sourceCatalog.excludeLabel` | Подпись поля исключения | Исключить сайт | Exclude a site |  | |
| `sourceCatalog.excludeSupport` | Подсказка под полем | Домен, например example.ru: исключается весь сайт с поддоменами. | A domain, for example example.ru: the whole site and its subdomains are excluded. |  | |
| `sourceCatalog.excludeScope` | Заголовок выбора; в окне ниши выбора нет — исключение всегда для всей ниши | Где исключить | Where to exclude it |  | |
| `sourceCatalog.scopeTopic` | Вариант выбора, отмечен по умолчанию | Только в этой теме | In this topic only |  | |
| `sourceCatalog.scopeNiche` | Вариант выбора | Во всех темах ниши | In every topic of the niche |  | |
| `sourceCatalog.exclude` | Кнопка; Enter в поле — то же | Исключить | Exclude |  | |

## 7. Пересборка и цена

Раздел внизу окна. Пересборка доступна после правки примеров источников, географии, языков или охвата (`expected_breadth`) в карточке темы, если сборка не идёт, тема может выходить, цену можно посчитать и за сутки было меньше двух сборок — первая тоже в счёте. Цена — верхняя граница: 16 запросов отложенного поиска, 3 запроса Wordstat и план запросов DeepSeek наибольшей длины по дневной цене, округление вверх до копейки (`CatalogDesk.rebuild_price`). Поле «охват» в карточке темы не показано и не правится: оно меняется только новым разбором описания. Кто платит — по эффективному режиму кабинета (`plan.md` §2.6): сейчас `live` закрыт всем, поэтому модератор видит только «оплачивает платформа».

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `sourceCatalog.rebuildTitle` | Заголовок раздела | Пересборка каталога | Rebuilding the catalogue |  | |
| `sourceCatalog.rebuildAvailable` | Текст раздела, когда пересборка доступна и платная; `{used}` — сборки темы сегодня, первая тоже | Карточка темы изменилась после сборки — каталог можно пересобрать: поиск сайтов стоит не больше {price} ₽. Пересборок сегодня: {used} из {limit}. | The topic card changed after the build — the catalogue can be rebuilt: the search for sites costs at most {price} ₽. Rebuilds today: {used} of {limit}. | RU: Карточка темы изменилась после сборки — каталог можно пересобрать: до {price} ₽ за поиск сайтов и план запросов. Сборок сегодня: {used} из {limit}. EN: The topic card changed after the build — the catalogue can be rebuilt: up to {price} ₽ for the search for sites and its query plan. Builds today: {used} of {limit}. | |
| `sourceCatalog.rebuildAvailableFree` | То же у темы с условием «Только официальные источники»: поиска нет, цена 0 | Карточка темы изменилась после сборки — каталог можно пересобрать по её примерам, без поиска и бесплатно. Пересборок сегодня: {used} из {limit}. | The topic card changed after the build — the catalogue can be rebuilt from its examples, with no search and free of charge. Rebuilds today: {used} of {limit}. | «Пересборок сегодня» → «Сборок сегодня» (EN: Builds today), как в строке выше | |
| `sourceCatalog.rebuildPayerPlatform` | После `rebuildAvailable`, когда режим кабинета не `live` — сейчас у всех | Пока тема в тестовом режиме, пересборку оплачивает платформа. | While the topic is in the trial mode, the platform pays for the rebuild. | RU: Пока поиск по темам в кабинете работает в тестовом режиме, пересборку оплачивает платформа. EN: While topic search on this desk runs in test mode, the platform pays for the rebuild. — режим у кабинета, не у темы; слово — «Что решить», п. 1 | |
| `sourceCatalog.rebuildPayerOwner` | То же в `live` — закрыт до шага 4.4b | Стоимость войдёт в ваш месячный лимит расходов. | The cost counts towards your monthly spending limit. |  | |
| `sourceCatalog.rebuildButton` | Кнопка раздела; та же цена | Пересобрать — до {price} ₽ | Rebuild — up to {price} ₽ |  | |
| `sourceCatalog.rebuildButtonFree` | Кнопка бесплатной пересборки | Пересобрать | Rebuild |  | |
| `sourceCatalog.rebuildConfirm` | Окно подтверждения браузера после кнопки; «Отмена» ничего не отправляет | Пересобрать каталог по новой карточке темы? Поиск сайтов стоит не больше {price} ₽. Примеры и сайты, которых новая карточка и поиск больше не называют, выйдут из каталога; добавленные вами останутся. | Rebuild the catalogue from the new topic card? The search for sites costs at most {price} ₽. Examples and sites that the new card and the search no longer name will leave the catalogue; the ones you added stay. | «Поиск сайтов стоит не больше {price} ₽» → «Пересборка стоит не больше {price} ₽» (EN: The rebuild costs at most {price} ₽): в цене и план запросов | |
| `sourceCatalog.rebuildConfirmFree` | То же у бесплатной пересборки | Пересобрать каталог по новой карточке темы? Примеры, которых карточка больше не называет, выйдут из каталога; добавленные вами останутся. | Rebuild the catalogue from the new topic card? Examples the card no longer names will leave the catalogue; the ones you added stay. |  | |
| `sourceCatalog.rebuildStarted` | Строка внизу окна после подтверждения платной пересборки | Пересборка начата: поиск сайтов уйдёт в ближайшие минуты. | The rebuild has started: the search for sites goes out in the next few minutes. |  | |
| `sourceCatalog.rebuildStartedFree` | То же после бесплатной | Пересборка начата: примеры из карточки проверим в ближайшие минуты. | The rebuild has started: the card’s examples will be checked in the next few minutes. |  | |
| `sourceCatalog.rebuildReason.brief_unchanged` | Текст раздела вместо кнопки: карточка не менялась после сборки | Пересобрать каталог можно после правки примеров источников, географии, языков или охвата в карточке темы. | The catalogue can be rebuilt after you edit the source examples, geography, languages or breadth in the topic card. | RU: Пересобрать каталог можно после правки примеров источников, географии или языков в карточке темы. EN: The catalogue can be rebuilt after you edit the source examples, geography or languages in the topic card. — «охвата» в карточке нет | |
| `sourceCatalog.rebuildReason.build_in_progress` | То же: сборка ещё идёт | Пересборка станет доступна, когда каталог соберётся. | A rebuild becomes available once the catalogue is built. |  | |
| `sourceCatalog.rebuildReason.first_build_pending` | То же: первой сборки ещё не было | Каталог ещё не собирался — первая сборка начнётся сама. | The catalogue has not been built yet — the first build starts by itself. |  | |
| `sourceCatalog.rebuildReason.limit_reached` | То же: две сборки темы сегодня уже были | Сегодня лимит сборок каталога темы исчерпан ({limit} в сутки) — пересобрать можно будет завтра. | Today’s limit of catalogue builds for the topic is used up ({limit} a day) — you can rebuild tomorrow. |  | |
| `sourceCatalog.rebuildReason.price_unknown` | То же: нет ставки поиска или модели либо курса доллара | Цену пересборки сейчас не посчитать, поэтому пересборка недоступна. Цены поиска и курс доллара задаёт администратор во вкладке «Расходы». | The price of a rebuild can’t be worked out now, so it is unavailable. The administrator sets the search prices and the dollar rate on the Spend tab. |  | |
| `sourceCatalog.rebuildReason.topic_not_allowed` | То же: тема не может выходить | Пересборка недоступна, пока тема ждёт одобрения или проверки. | A rebuild is unavailable while the topic is waiting for approval or a check. | RU: Пересборка недоступна, пока тема не выходит. EN: A rebuild is unavailable while the topic doesn’t go out. — тема бывает и на правке, и не одобрена, и приостановлена | |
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
| `sourceCatalog.refreshFailed` | Строка внизу окна, красным, если не удалось обновление раз в полминуты | Не удалось обновить каталог: {detail} Попробуем снова через полминуты. | Could not refresh the catalogue: {detail} We’ll try again in half a minute. |  | |

## 10. Коды ошибок волны 2

Новые коды маршрутов каталога (`app/api/discovery.py`, правила — `app/api/errors.py`) и дневных лимитов (`app/discovery/limits.py`). Текст кода — строка словаря `error.<код>`.

| Код | Где показывается | RU | EN | Предложение | Утверждено |
|---|---|---|---|---|---|
| `error.catalog_full` | Код `catalog_full` (409) — строка внизу окна после «Добавить» и «Вернуть в каталог» (40 источников) или «Исключить» (100 сайтов), не красная; окно перечитывает каталог | Каталог темы заполнен: в нём до 40 источников и до 100 исключённых сайтов. Уберите лишние и добавьте снова. | The topic’s catalogue is full: it holds up to 40 sources and up to 100 excluded sites. Remove some and add again. | RU: Каталог темы заполнен: в нём не больше 40 источников, считая те, что на проверке, и не больше 100 исключённых сайтов. Уберите лишнее и повторите. EN: The topic’s catalogue is full: it holds at most 40 sources, counting those being checked, and at most 100 excluded sites. Remove some and try again. — «добавьте снова» не подходит к исключению | |
| `error.catalog_address_invalid` | Код `catalog_address_invalid` (422) — под полем «Добавить свой источник» или «Исключить сайт» | Это не адрес сайта: укажите домен (например, example.ru), а для раздела — домен с путём (example.ru/auto/). | This is not a site’s address: give a domain (for example, example.ru), and for a section the domain with its path (example.ru/auto/). |  | |
| `error.source_excluded` | Код `source_excluded` (409) — под полем «Добавить свой источник»: сайт закрыт правилами тематик, ручным реестром (отказ издателя) или это соцсеть либо площадка пользователей | Этот сайт не может быть источником: его исключают правила тематик, или это соцсеть либо площадка публикаций пользователей. | This site cannot be a source: the topic rules exclude it, or it is a social network or a platform of users’ posts. |  | |
| `error.catalog_site_excluded` | Код `catalog_site_excluded` (409) — под полем «Добавить свой источник»; после «Вернуть в каталог» — красной строкой внизу окна | Этот сайт исключён из темы или из всей ниши. Сначала верните его в списке исключённых сайтов. | This site is excluded from the topic or from the whole niche. Restore it in the list of excluded sites first. |  | |
| `error.catalog_rebuild_unavailable` | Код `catalog_rebuild_unavailable` (409) — строка внизу окна после «Пересобрать», если пересборка стала недоступна; окно перечитывает каталог | Пересобрать каталог сейчас нельзя: он ещё собирается, тема не одобрена или в карточке темы не менялись примеры источников, география, языки и охват. | The catalogue cannot be rebuilt now: it is still being built, the topic is not approved, or the topic card’s source examples, geography, languages and breadth have not changed. | RU: Пересобрать каталог сейчас нельзя: он ещё собирается, тема не выходит, в карточке темы не менялись примеры источников, география и языки или цену пересборки не посчитать. EN: The catalogue cannot be rebuilt now: it is still being built, the topic doesn’t go out, the topic card’s source examples, geography and languages have not changed, or the price of the rebuild can’t be worked out. | |
| `error.catalog_price_changed` | Код `catalog_price_changed` (409) — строка внизу окна после «Пересобрать», если цена выросла с показа; окно показывает новую | Цена пересборки изменилась — посмотрите новую цену и подтвердите ещё раз. | The price of the rebuild has changed — look at the new price and confirm again. |  | |
| `error.search_limit_reached` | Код `search_limit_reached` (409). Окно каталога — строка внизу после «Добавить» и «Вернуть в каталог» (10 добавлений темы в сутки) и «Пересобрать» (2 сборки темы). Окно темы — «Не получилось: …» после «Разобрать тему» (20 разборов в сутки) и «Сохранить тему» (10 сохранений) | Дневной лимит этого действия исчерпан — оно снова станет доступно завтра. | The daily limit for this action is used up — it is available again tomorrow. |  | |
| `error.platform_limit_reached` | Код `platform_limit_reached` (409) — окно темы, «Не получилось: …» при разборе и сохранении в тестовом режиме: платформа потратила дневной предел (300 ₽) или не задан курс доллара | Дневной предел расходов платформы на поиск исчерпан — шаги поиска за её счёт продолжатся завтра или после решения администратора. | The platform’s daily spending limit for search is reached — the steps it pays for resume tomorrow or once the administrator acts. | RU: Сегодня платформа больше не оплачивает поиск по темам в тестовом режиме — он продолжится завтра или раньше, по решению администратора. EN: The platform pays for no more topic search in test mode today — it resumes tomorrow, or sooner if the administrator decides so. — без «шагов» и без «исчерпан» там, где не задан курс | |

Прежние коды, которые волна 2 тоже отдаёт, своих текстов в ней не получили:

- `not_found` (404) — чужой каталог, источник или исключение. Окно говорит своими строками `sourceCatalog.notFound` и `sourceCatalog.changedMeanwhile`, а не `error.not_found`.
- `discovery_off` (409) — окно показывает `sourceCatalog.off`, а не `error.discovery_off` волны 1.
- `discovery_disabled` (409) — текст волны 1 `error.discovery_disabled`.
- `budget_exhausted` (409) — в окне каталога не приходит: сборка ждёт (`sourceCatalog.wait.budget`); в окне темы — `topicIntake.budget` волны 1.

## 11. Тема после «трёх снятых запросов подряд» (DS-2.9)

Правило `07` §1.2: если гейты снимают три запроса плана темы подряд, версия брифа в силе возвращается «на одобрение» (`BriefDesk.hold_for_review`, `app/discovery/brief.py`); вызывает его планировщик (`app/discovery/planner.py`) и для прогона, и для сборки каталога. Одобренная после этого версия по тому же правилу не возвращается.

**Отдельного текста нет — это вопрос владельцу.** Что видно сейчас:

- **Модератор, вкладка «Тематики».** На карточке темы — чип `topics.statusPending` «На одобрении» и строка `topics.statusPendingNote` «Поиск новостей по описанию — после одобрения администратора.» (тексты волны 1, `texts-wave1.md`, раздел 3). Это то же, что у новой темы на одобрении. Причины, уведомления и события в журнале входов нет. В окне темы («Изменить») блока ожидания тоже нет: он строится по вердикту версии, а вердикт не менялся — обычно это «разрешено».
- **Модератор, окно каталога.** `sourceCatalog.notAllowed` «Тема сейчас не выходит — ждёт одобрения или проверки…». Если правило сработало на поиске сборки, ниже — `sourceCatalog.wait.other` «Поиск сайтов не отправился — попробуем снова в течение часа.». Это неверно: до решения администратора сборка не пробует.
- **Администратор.** Тема — в очереди «Тематики» строкой `adminTopics.row`, с названием категории или «Проверка администратора» (`adminTopics.whyReview`). В окне рассмотрения причины нет: показан последний вердикт версии. Причина — только строка журнала решений `query_review` с кодами гейтов; интерфейса у журнала нет.

Предложение — новые ключи и правка `app.js`, сериализатор должен отдать причину возврата:

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topics.heldNote` (новый) | Строка карточки темы вместо `topics.statusPendingNote`, когда версия возвращена правилом | Автоматическая проверка поиска по этой теме вернула её администратору. До его решения новости по описанию не ищутся. | The automatic check of the topic’s search sent it back to an administrator. Until they decide, no news is searched by the description. | |
| `adminTopics.whyHeld` (новый) | Очередь администратора и раздел «Почему» в окне рассмотрения | Вернулась на проверку: три поисковых запроса подряд сняты правилами тематик. | Back for a check: three search queries in a row were stopped by the topic rules. | |
| `sourceCatalog.wait.topic` (есть) | Окно каталога вместо `wait.other` для кода `held_for_review` — правка `CATALOG_WAIT_NOTES`, без нового текста | Поиск сайтов ждёт новой проверки темы по правилам тематик. | The search for sites is waiting for the topic to be checked against the topic rules again. | |

Строка модератору не называет запросы и слова: как и отказ, она не подсказывает формулировку.

## 12. События журнала входов

Журнал — вкладка «Доступ», карточка «Журнал входов». Модератор видит свои события, администратор — и чужие, выбрав «Все учётные записи». События волны 2 не входят в фильтр журнала (`EVENT_TYPES`), а названия у них нет: строка показывает код. Так же сейчас показываются события витрины и каналов. Предложение — ключи `event.<код>` в `i18n.js`:

| Код | Где показывается | RU сейчас | EN сейчас | Предложение | Утверждено |
|---|---|---|---|---|---|
| `catalog_source_added` | Журнал модератора — «Добавить свой» и «Вернуть в каталог» | — (код) | — (код) | RU: Источник добавлен в каталог темы. EN: Source added to a topic’s catalogue | |
| `catalog_source_rejected` | Журнал модератора — «Не подходит» | — (код) | — (код) | RU: Источник отмечен «Не подходит». EN: Source marked “Not a fit” | |
| `catalog_site_excluded` | Журнал модератора — «Исключить» | — (код) | — (код) | RU: Сайт исключён из темы или ниши. EN: Site excluded from a topic or the niche | |
| `catalog_site_restored` | Журнал модератора — «Вернуть» у исключённого сайта | — (код) | — (код) | RU: Исключение сайта отменено. EN: Site exclusion cancelled | |
| `catalog_rebuild_requested` | Журнал модератора — пересборка по подтверждённой цене | — (код) | — (код) | RU: Запрошена пересборка каталога темы. EN: Catalogue rebuild requested | |
| `publisher_refused` | Журнал администратора — отказ издателя (раздел 13.2) | — (код) | — (код) | RU: Отказ издателя: сайт исключён, тексты удалены. EN: Publisher’s refusal: site excluded, texts deleted | |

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
| `bot.take.item2` | Раздел «Что робот загружает», пункт 2 | К одному сайту — не чаще одного запроса в секунду; страница — не больше 2 МиБ и не дольше 10 секунд. | At most one request a second to one site; a page of at most 2 MiB, loaded within 10 seconds. |  | |
| `bot.take.item3` | Раздел «Что робот загружает», пункт 3 | Не входит под логином, не обходит платный доступ и блокировки, не загружает изображения и видео. | It does not sign in, does not get around paywalls or blocks, and does not load images or video. |  | |
| `bot.take.item4` | Раздел «Что робот загружает», пункт 4 | Текст страницы нужен, чтобы отобрать новость и проверить факты. Он не публикуется и хранится не дольше 7 суток. | The text of a page serves to select the news and to check the facts. It is not published and is kept for no more than 7 days. | RU: Текст страницы нужен, чтобы отобрать новость и проверить факты. Целиком он не публикуется. Полный текст хранится не дольше 7 суток, фрагмент до 600 знаков — до 14 дней; заголовок, ссылка и выдержка до 300 знаков из источников поста хранятся вместе с постом. EN: The text of a page serves to select the news and to check the facts. It is never published in full. The full text is kept for no more than 7 days, a fragment of up to 600 characters for up to 14 days; the headline, the link and an excerpt of up to 300 characters of a post’s sources are kept with the post. | |
| `bot.refuse.h2` | Заголовок раздела | Как запретить | How to refuse it |  | |
| `bot.refuse.robots` | Раздел «Как запретить»; ниже — образец `robots.txt` | Добавьте в файл robots.txt своего сайта группу с именем робота: | Add a group with the crawler's name to your site's robots.txt: |  | |
| `bot.refuse.part` | Раздел «Как запретить» | Чтобы закрыть только раздел, укажите его путь — например, «Disallow: /private/». Если отдельной группы для робота нет, он соблюдает правила для всех роботов (User-agent: *). | To close a section only, give its path — for example, “Disallow: /private/”. Without a group of its own, the crawler follows the rules for all robots (User-agent: *). | Добавить абзац (новый ключ `bot.refuse.snippets`). RU: Запрет в robots.txt останавливает загрузку страниц, но заголовок и фрагмент из выдачи поиска Яндекса по-прежнему могут попасть в отбор, как у страниц с noai. Чтобы сервис не использовал сайт совсем, напишите нам — адрес ниже. EN: A refusal in robots.txt stops the loading of pages, but the title and the snippet of a Yandex search result may still go into the selection, as with noai pages. To keep the service off your site entirely, write to us — the address is below. | |
| `bot.refuse.delay` | Раздел «Как запретить» | Робот перечитывает robots.txt не реже раза в сутки, поэтому запрет начинает действовать в течение 24 часов. | The crawler reads robots.txt again at least once a day, so a refusal takes effect within 24 hours. |  | |
| `bot.refuse.noai` | Раздел «Как запретить» | Текст страницы с директивой noai — в метатеге robots или в заголовке X-Robots-Tag — и страницы за платным доступом (isAccessibleForFree: false в разметке schema.org) робот не использует: в отбор попадают только заголовок и фрагмент из выдачи поиска. | The crawler does not use the text of a page marked noai — in its robots meta tag or in the X-Robots-Tag header — or of a page behind a paywall (isAccessibleForFree: false in its schema.org markup): only the title and the snippet of the search result go into the selection. | «фрагмент из выдачи поиска» → «фрагмент из выдачи поиска или из записи ленты» (EN: the snippet of the search result or of the feed entry) | |
| `bot.contact.h2` | Заголовок раздела | Связаться с нами | Contact us |  | |
| `bot.contact.text` | Раздел «Связаться с нами»; за текстом — адрес почты ссылкой | Напишите нам — исключим ваш сайт и удалим сохранённые тексты его страниц: | Write to us and we will exclude your site and delete the stored texts of its pages: | См. 13.2: обещание шире кода | |
| `bot.contact.reply` | Раздел «Связаться с нами» | Обычно отвечаем в течение рабочего дня. | We usually reply within one working day. | Оставить, если владелец держит срок; иначе RU: Отвечаем в течение трёх рабочих дней. EN: We reply within three working days. — как у споров (POL-06) | |

### 13.2. Обещания страницы и что делает код

| Обещание | Что делает код | Совпадает | Что предлагаю |
|---|---|---|---|
| `bot.agent.text`: робот называет себя в User-Agent каждого запроса | `USER_AGENT` в `app/discovery/fetcher.py` стоит у каждого запроса загрузчика: страницы, ленты, новостные карты, `robots.txt`, страницы сайта при поиске ленты | да | — |
| `bot.agent.from`: напрямую, без прокси и VPN | Загрузчик ходит без прокси (шаг 2.3a, п. 9) | да | — |
| `bot.take.item2`: 1 запрос в секунду, 2 МиБ, 10 секунд | `HOST_INTERVAL_SECONDS`, `PAGE_BYTES`, `DEADLINE_SECONDS`; у ленты предел 10 МиБ (`FEED_BYTES`) | да, у ленты свой предел | — |
| `bot.take.item3`: без логина, пейвола, изображений и видео | Адрес с логином отклоняется, cookie нет; пейвол — только заголовок и фрагмент; типы ответа — только HTML и XML | да | — |
| `bot.take.item4`: текст не публикуется и хранится не дольше 7 суток | Полный текст — по Р-Д7, не дольше 7 суток. Фрагмент до 600 знаков от начала текста — 14 дней в кандидатах прогона (`LEAD_MAX_CHARS`, Р-Д29, вопрос Ю-5). С волны 3 выдержка до 300 знаков источников поста хранится с постом (I-D7), а цитата до 300 знаков может попасть в пост (`07` §2.2 п. 4). Политика конфиденциальности это говорит (`privacy.models.retention.search`) | частично | Текст из 13.1 — как в политике |
| `bot.refuse.robots`, `bot.refuse.part`: как запретить через `robots.txt` | Правила RFC 9309 для `AINewsDeskBot`, иначе для `*` (`app/discovery/robots.py`). Закрытую страницу робот не загружает, но кандидат остаётся в отборе с заголовком и фрагментом выдачи (`STATUS_TITLE_ONLY` для `robots_disallowed` в `app/discovery/runs.py`). Источник каталога с таким сайтом выходит из каталога и проверяется снова через неделю | частично: страница молчит | Абзац из 13.1 — или код: при `robots_disallowed` кандидата не оставлять |
| `bot.refuse.delay`: запрет действует в течение 24 часов | Ответ `robots.txt` держится сутки (`ROBOTS_HOLDS`); сбой или 5xx закрывают сайт на час (`ROBOTS_RETRY`) | да | — |
| `bot.refuse.noai`: при `noai` и пейволе — только заголовок и фрагмент выдачи | Страница не читается, у кандидата остаются заголовок и фрагмент из выдачи поиска или из записи ленты; прежние тексты адреса удаляются (`app/discovery/extract.py`) | да, с уточнением про ленты | Уточнение из 13.1 |
| `bot.contact.text`: исключим ваш сайт и удалим сохранённые тексты | Маршрут администратора `POST /api/admin/discovery/publisher-refusals` (`app/discovery/publishers.py`). Сайт — в ручной реестр правил: его не берут загрузчик, каталоги всех владельцев и гейт Q6 поиска. Из файла поиска сразу уходят тексты, кандидаты с фрагментами, кэш лент и `robots.txt`, в журнале загрузок остаются хеши; следующий ход задания чистит ещё раз. Не задеты: ленты прежнего механизма — `RSS_URLS` и «Источники дня» владельцев — читаются браузерным User-Agent без `robots.txt` и без реестра; выдача GNews по сайту снимается только в режиме `enforce` (`policy_gnews_mode`), в `log` остаётся; в основной базе остаются записи прежнего механизма о новостях сайта и выдержки в журнале промптов. Опубликованные посты и их ссылки остаются — страница этого и не обещает | частично | До выкладки: в порядок отказа добавить удаление лент сайта из списков прежнего механизма и перевести GNews в `enforce`; или сузить текст: «исключим ваш сайт из поиска новостей по темам и удалим сохранённые тексты его страниц» |
| Там же: отказ проводится по письму | Кнопки в кабинете нет: администратор вызывает маршрут вручную; снять отказ — только правкой строки реестра в базе (`CHANGELOG.md`) | процесс не описан | Порядок действий оператора — в руководство по развёртыванию, или кнопка у администратора во вкладке «Тематики» |
| `bot.contact.reply`: обычно отвечаем в течение рабочего дня | Срок держит один администратор; очереди писем в кабинете нет. `07` §2.2 п. 8 закладывал «в течение рабочего дня» | обещание процесса | Решение владельца; вариант — в 13.1 |

## 14. `llms.txt` и `sitemap.xml`

| Файл | Строка | Утверждено |
|---|---|---|
| `app/static/llms.txt`, список ссылок сервиса | - Робот сервиса AINewsDeskBot — кто он и как ему запретить: https://ainewsdesk.ru/bot/ (English: https://ainewsdesk.ru/en/bot/) | |

`sitemap.xml` получил два адреса — `/bot/` и `/en/bot/` с `hreflang`, приоритет 0.2; видимого текста там нет. Страницы «Для бизнеса» и политики конфиденциальности волна 2 не меняла: в `landing.i18n.js` добавлены только ключи `bot.*`.

## 15. Чего в волне 2 нет

- Цены первой сборки каталога: сборка начинается сама, когда тему можно выпускать; в `live` её оплатит владелец, не увидев цены («Что решить», п. 3).
- Объяснения тестового режима в кабинете: интерфейс режимов отложен (бэклог этапа), слово встречается один раз (раздел 7).
- Кнопки отказа издателя у администратора: маршрут вызывается вручную, снять отказ можно только правкой базы (раздел 13.2).
- Текста о возврате темы «на ручную проверку» (раздел 11) и названий событий журнала (раздел 12).
- Блока сравнения на столе, цены прогона и отметок источников — шаги 3.8b и 4.2. По плану цену тени видит только администратор (3.8b); это нужно сверить с Р-Д48.
