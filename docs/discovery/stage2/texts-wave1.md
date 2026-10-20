# Тексты волны 1 на утверждение владельцу

Шаг DS-1.10 этапа 2 Discovery v2 (`docs/discovery/stage2/plan.md`; change `openspec/changes/topic-brief-v1`). Здесь все тексты отказа, ожидания и паузы, «Оспорить решение», выключателя и режимов, а также названия и причины категорий каталога политики — на русском и английском, с кодом и местом показа. Тексты выписаны из кода как есть: словарь кабинета — `app/static/i18n.js`, категории и условия — `app/discovery/policy/content/categories.py` (собирает `app/discovery/policy/catalogue.py`).

**Как утверждать.** В колонке «Утверждено» владелец ставит «да» или пишет правку. Правка текста кабинета — правка `app/static/i18n.js` (оба языка) и сборка фронтенда. Правка названия или причины категории меняет отпечаток каталога (`tests/test_policy_catalogue.py`): до первой выкладки волны 1 — перезапись снимка версии 1, после — новая версия политики и переклассификация тем (POL-07).

Подстановки: `{category}` — название категории (раздел 8), `{reason}` — её причина, `{id}` — номер решения, `{date}` — дата и время по часам браузера, `{label}` — название темы, `{index}` — номер строки справочника, `{n}` — номер версии, `{owner}`, `{login}` — учётная запись модератора.

Это снимок на 2026-10-12 для утверждения, а не второй источник текстов: после утверждения правда — код, правки вносятся туда, а этот файл остаётся записью решения.

## 1. Отказ по теме

Окно темы или ниши после разбора или сохранения, когда тема запрещена (POL-02, POL-03). Текст не пересказывает ввод и не подсказывает формулировку; поле ввода после отказа пустое.

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topicIntake.refusedTitle` | Окно темы, шаг отказа — заголовок | Эту тему мы не ведём | We don’t cover this topic | |
| `topicIntake.refusedText` | Окно темы, шаг отказа — первый абзац; `{category}` — название категории (раздел 8) | Она относится к категории «{category}». Новости по ней не собираются, выпуски не готовятся. Решение касается самой темы, а не формулировки. | It falls under “{category}”. We don’t collect news or prepare issues on it. The decision is about the topic itself, not its wording. | |
| `topicIntake.refusalNumber` | Окно темы, шаг отказа — после причины категории | Номер решения: {id} | Decision number: {id} | |
| `topicIntake.disagree` | Окно темы, шаг отказа — над кнопкой «Оспорить решение» | Если считаете, что это ошибка: | If you think this is a mistake: | |
| `topicIntake.another` | Окно темы, шаг отказа — главная кнопка | Описать другую тему | Describe another topic | |
| `topicIntake.close` | Окно темы, шаги отказа и паузы — вторая кнопка | Закрыть | Close | |
| `error.topic_refused` | Код `topic_refused` (422) — строка ошибки там, где отказ показан без окна | Тема не сохранена: она относится к категории, которую правила тематик не разрешают. Решение касается самой темы, а не формулировки. | The topic was not saved: it falls under a category the topic rules do not allow. The decision is about the topic itself, not its wording. | |

## 2. План тем v1: отказ сохранения и приостановленная рубрика

Решения словарей политики о справочнике тем v1 (DS-1.4). Показываются и при выключенном поиске по темам (`DISCOVERY_ENABLED=false`).

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topics.refusedNotice` | Над справочником тем после отказа «Сохранить план»; `{index}` — номер строки | Тема № {index} не сохранена: она относится к категории «{category}». {reason} Решение касается самой темы, а не формулировки. Номер решения: {id}. | Topic no. {index} was not saved: it falls under “{category}”. {reason} The decision is about the topic itself, not its wording. Decision number: {id}. | |
| `topics.refusedNoticeNoIndex` | То же, когда номер строки неизвестен | Тема не сохранена: она относится к категории «{category}». {reason} Решение касается самой темы, а не формулировки. Номер решения: {id}. | The topic was not saved: it falls under “{category}”. {reason} The decision is about the topic itself, not its wording. Decision number: {id}. | |
| `topics.refusedContact` | Там же при выключенном поиске по темам — вместо «Оспорить решение» | Если считаете это ошибкой, сообщите администратору номер решения {id}. | If you think this is a mistake, give the administrator decision number {id}. | |
| `topics.suspendedNotice` | Над справочником тем — рубрика, которую приостановила новая версия политики | Тема «{label}» приостановлена правилами тематик (категория «{category}»). | “{label}” is paused by the topic rules (category “{category}”). | |
| `topics.suspendedNote` | Карточка такой рубрики в разделе «Темы своими словами» | Приостановлена правилами тематик — категория «{category}». {reason} Черновики по ней не собираются: измените тему или поставьте на её дни другую. | Paused by the topic rules — category “{category}”. {reason} No drafts are prepared for it: edit the topic or put another one on its days. | |
| `error.topic_suspended` | Код `topic_suspended` (409) — «Собрать черновик дня», когда рубрика дня приостановлена | Тема этого дня приостановлена правилами тематик: черновик по ней не собирается. Измените тему во вкладке «Тематики» или поставьте на этот день другую. | This day’s topic is paused by the topic rules: no draft is prepared for it. Edit the topic on the Topics tab or put another one on this day. | |
| `topics.statusStopped` | Чип карточки версии брифа, которую остановила новая версия политики | Приостановлена | Paused | |
| `topics.stoppedNote` | Строка той же карточки | Правила тематик обновились: по этой теме новости больше не собираются. | The topic rules have changed: news is no longer gathered on this topic. | |

## 3. Ожидание одобрения

Ограниченная категория, проверка администратором без названия категории (голоса разошлись, сработал словарь, отказ признан ошибочным) и устаревший обязательный реестр (I-D11). Ожидание — состояние, а не ошибка: цвет поддержки, не красный.

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topicIntake.restrictedTitle` | Окно темы, карточка — ограниченная категория, заголовок | Тему включает администратор | An administrator turns this topic on | |
| `topicIntake.restrictedText` | Там же, текст; `{category}` — название категории | Тема относится к категории «{category}» и выходит после одобрения администратора. Обычно отвечаем в течение рабочего дня. | The topic falls under “{category}” and goes out once an administrator approves it. We usually reply within a working day. | |
| `topicIntake.conditions` | Там же — условия одобрения из каталога (раздел 9) | Условия одобрения: {list}. | Approval conditions: {list}. | |
| `topicIntake.reviewTitle` | Окно темы, карточка — проверка администратором, заголовок | Тему проверит администратор | An administrator will check the topic | |
| `topicIntake.reviewText` | Там же, текст: категория не называется | Автоматическая проверка не может сама разрешить эту тему: её посмотрит администратор. Обычно отвечаем в течение рабочего дня. | The automatic check cannot approve this topic on its own: an administrator will look at it. We usually reply within a working day. | |
| `topicIntake.submit` | Окно темы — кнопка вместо «Сохранить тему» | Отправить на одобрение | Send for approval | |
| `topicIntake.submitted` | Уведомление после отправки | Тема «{label}» отправлена на одобрение. | “{label}” sent for approval. | |
| `topics.statusPending` | Чип карточки темы | На одобрении | Awaiting approval | |
| `topics.statusPendingNote` | Строка карточки темы на одобрении | Поиск новостей по описанию — после одобрения администратора. | News is searched by the description once an administrator approves it. | |
| `discovery.inForce` | Строка карточки, когда до решения действует прежняя версия | До решения действует версия {n}. | Version {n} stays in force until the decision. | |
| `discovery.registersStale` | Над разделом «Темы своими словами», пока обязательный реестр не обновлялся 72 часа | Списки реестров для правил тематик сейчас обновляются: каждую новую тему проверяет администратор. Обычно отвечаем в течение рабочего дня. | The registers behind the topic rules are being updated: an administrator checks every new topic. We usually reply within a working day. | |
| `topics.statusNeedsChanges` | Чип карточки после возврата на правку | Нужна правка | Changes requested | |
| `topics.statusRejected` | Чип карточки после отклонения | Не одобрена | Not approved | |
| `topics.adminComment` | Строка карточки и спора — комментарий администратора | Комментарий администратора: {note} | Administrator’s comment: {note} | |
| `topics.statusStale` | Чип версии, которая ждёт проверки по новой версии политики | Ждёт проверки | Awaiting a new check | |
| `adminTopics.stale` | Окно рассмотрения у администратора — версия под прежней политикой | Правила тематик обновились: тема ждёт новой проверки, одобрить её пока нельзя. | The topic rules have changed: the topic is waiting for a new check and cannot be approved yet. | |
| `error.brief_stale` | Код `brief_stale` (409) — решение по такой версии | Правила тематик обновились: тема ждёт новой проверки, решение по ней пока принять нельзя. | The topic rules have changed: the topic is waiting for a new check, and no decision can be taken on it yet. | |
| `policyRegisters.lede` | Карточка «Реестры политики» у администратора — подсказка | Перечни Минюста и предупредительный список Банка России. Пока обязательный реестр не обновлялся 72 часа, поиск по темам закрыт, а каждую новую тему проверяет администратор. Список, который сократился больше чем на пятую часть, не применяется, пока вы не примете сокращение. | The lists of the Ministry of Justice and the Bank of Russia’s warning list. While a mandatory register has not been updated for 72 hours, topic search is closed and an administrator checks every new topic. A list that shrank by more than a fifth is not applied until you accept the shrink. | |
| `policyRegisters.stale` | Там же — чип устаревшего реестра | Устарел | Stale | |
| `policyRegisters.syncOff` | Там же — строка при `POLICY_SYNC_ENABLED=false` | Синхронизация реестров выключена (POLICY_SYNC_ENABLED): списки не обновляются. Через 72 часа после последней успешной синхронизации реестр устареет, и каждую новую тему будет проверять администратор. | Register synchronisation is off (POLICY_SYNC_ENABLED): the lists are not updated. 72 hours after its last successful synchronisation a register turns stale, and an administrator will check every new topic. | |

## 4. Пауза после отказов (POL-08)

Пять отказов ввода владельца за сутки приостанавливают разбор и сохранение его тем на 24 часа от пятого отказа (Р-Д21). Оспорить отказы во время паузы можно.

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topicIntake.paused` | Окно темы — строка вместо поля ввода; кабинет — строка под темами | Описание тем временно недоступно: за сутки слишком много отказов. Если это ошибка, напишите администратору. | Topic setup is paused: too many refusals in a day. If this is a mistake, contact the administrator. | |
| `topicIntake.pausedUntil` | Там же, вторая фраза; `{date}` — конец паузы | Описать тему снова можно будет {date}. | You can describe a topic again from {date}. | |
| `error.topic_input_paused` | Код `topic_input_paused` (409) | Описание тем временно недоступно: за сутки слишком много отказов. Если это ошибка, напишите администратору. | Topic setup is paused: too many refusals in a day. If this is a mistake, contact the administrator. | |
| `event.topic_input_paused` | Журнал безопасности, вкладка «Доступ» — уведомление администратору | Ввод тем владельца приостановлен на сутки после пяти отказов | Owner’s topic input paused for a day after five refusals | |

## 5. «Оспорить решение» (модератор)

Один спор на отказ, не больше трёх в календарный месяц, пока ввод отказа хранится (90 суток), ответ — за 3 рабочих дня (POL-06).

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `topicIntake.appeal` | Окно темы, шаг отказа; над справочником v1 после отказа — кнопка | Оспорить решение | Dispute the decision | |
| `topicIntake.appealLede` | Форма спора — пояснение | Администратор увидит текст темы и ваш комментарий. Ответ — в течение 3 рабочих дней во вкладке «Тематики». | The administrator will see the topic text and your comment. You’ll get an answer within 3 working days on the Topics tab. | |
| `topicIntake.appealField` | Форма спора — поле комментария (до 500 знаков) | Почему тема допустима (необязательно) | Why the topic is acceptable (optional) | |
| `topicIntake.appealSend` | Форма спора — кнопка | Отправить | Send | |
| `topicIntake.appealSent` | После отправки — вместо кнопки и в уведомлении | Решение оспорено {date}. | Decision disputed on {date}. | |
| `topicIntake.appealMonthly` | Раздел «Споры об отказах», когда споры месяца исчерпаны | В этом месяце решения оспаривались трижды — следующий спор возможен с {date}. | Decisions were disputed three times this month — the next dispute is possible from {date}. | |
| `discovery.disputesTitle` | Кабинет — заголовок раздела | Споры об отказах | Refusal disputes | |
| `discovery.disputeRow` | Кабинет — строка спора | Отказ № {id} · {category} | Refusal no. {id} · {category} | |
| `discovery.disputeState.open` | Кабинет — спор ждёт ответа | Оспорено {date}: ответ — в течение 3 рабочих дней. | Disputed on {date}: you’ll get an answer within 3 working days. | |
| `discovery.disputeState.upheld` | Кабинет — «Отказ верен» | Отказ подтверждён {date}. | The refusal was confirmed on {date}. | |
| `discovery.disputeState.overturned` | Кабинет — «Отказ ошибочен» | Отказ отменён {date}: опишите тему тем же текстом — она уйдёт на одобрение. | The refusal was overturned on {date}: describe the topic in the same words and it goes for approval. | |
| `error.dispute_not_allowed` | Код `dispute_not_allowed` (409) | Оспорить можно только отказ по теме. | Only a topic refusal can be disputed. | |
| `error.dispute_expired` | Код `dispute_expired` (409) | Отказу больше 90 дней — оспорить его уже нельзя. Опишите тему заново. | The refusal is more than 90 days old and can no longer be disputed. Describe the topic again. | |
| `error.dispute_exists` | Код `dispute_exists` (409) | Это решение уже оспорено. | This decision has already been disputed. | |
| `error.dispute_limit` | Код `dispute_limit` (409) | В этом месяце решения оспаривались трижды — следующий спор возможен с начала следующего месяца. | Decisions were disputed three times this month — the next dispute is possible from the start of next month. | |
| `event.topic_disputed` | Журнал безопасности | Отказ по теме оспорен | Topic refusal disputed | |

## 6. Ответ на спор (администратор)

«Отказ ошибочен» недоступен для окончательных категорий (З-01…З-06, З-12) и для рубрик v1, которые отклоняют словари.

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `adminTopics.disputeTitle` | Окно рассмотрения спора — заголовок | Спор модератора {login} | Dispute from {login} | |
| `adminTopics.disputeSent` | Там же — номер отказа и дата спора | Отказ № {id} · оспорен {date} | Refusal no. {id} · disputed on {date} | |
| `adminTopics.whyRefused` | Там же — подзаголовок причины | Почему отказано | Why it was refused | |
| `adminTopics.textPurged` | Там же, когда текст темы удалён по сроку | Текст темы уже удалён: он хранится 90 дней. | The topic text has been deleted: it is kept for 90 days. | |
| `adminTopics.moderatorComment` | Там же — подзаголовок комментария модератора | Комментарий модератора | Moderator’s comment | |
| `adminTopics.answerSupport` | Там же — подсказка поля ответа | Модератор увидит его у спора. | The moderator will see it with the dispute. | |
| `adminTopics.finalNote` | Там же — окончательная категория или рубрика v1 | Категория окончательна или рубрику отклоняют словари правил: отказ можно только подтвердить. | The category is final, or the rubric is refused by the dictionaries of the rules: the refusal can only be confirmed. | |
| `adminTopics.overturn` | Кнопка | Отказ ошибочен | Refusal is wrong | |
| `adminTopics.refusalStands` | Кнопка | Отказ верен | Refusal stands | |
| `adminTopics.upheld` | Уведомление после «Отказ верен» | Отказ подтверждён. | The refusal stands. | |
| `adminTopics.overturned` | Уведомление после «Отказ ошибочен» | Отказ отменён: тот же текст темы уйдёт на одобрение. | The refusal was overturned: the same topic text goes for approval. | |
| `error.overturn_not_allowed` | Код `overturn_not_allowed` (409) | Этот отказ отменить нельзя: категория окончательна или рубрику отклоняют словари правил тематик. Остаётся «Отказ верен». | This refusal cannot be overturned: its category is final, or the rubric is refused by the dictionaries of the topic rules. “Refusal stands” remains. | |
| `error.dispute_decided` | Код `dispute_decided` (409) | На этот спор уже ответили. | This dispute has already been answered. | |
| `event.topic_dispute_decided` | Журнал безопасности | Ответ администратора на спор об отказе | Administrator’s answer to a refusal dispute | |

## 7. Выключатель и режимы

Пока `DISCOVERY_ENABLED=false` (по умолчанию и в проде), раздел «Темы своими словами» скрыт, и `discovery_disabled` модератор в кабинете не видит: код отвечает маршрутам поиска по темам.

| Код | Где показывается | RU | EN | Утверждено |
|---|---|---|---|---|
| `error.discovery_disabled` | Код `discovery_disabled` (409) — любой маршрут поиска по темам при выключенном поиске | Поиск новостей по описанию темы на сервисе выключен. Тематики работают по плану тем, как раньше. | Topic search by description is switched off on this service. Topics work from the topic plan, as before. | |
| `error.discovery_off` | Код `discovery_off` (409) — разбор или сохранение в эффективном режиме `off` | Поиск новостей по описанию темы для этого кабинета выключен: разбор не запускался и ничего не стоил. Тематики работают по плану тем. | Topic search by description is off for this desk: nothing was analysed and nothing was spent. Topics work from the topic plan. | |
| `error.live_not_available` | Код `live_not_available` (409) — режим `live` у любого владельца, администратора тоже | Боевой режим поиска по темам пока недоступен никому, в том числе администратору: он откроется после проверки пометок в постах. | Live topic search is not available to anyone yet, the administrator included: it opens once the marks in posts are checked. | |
| `event.discovery_mode_set` | Журнал безопасности | Изменён режим поиска по темам у владельца | Owner’s topic search mode changed | |
| `event.discovery_switch_set` | Журнал безопасности | Переключены новые платные шаги поиска по темам | New paid steps of topic search switched | |

## 8. Категории каталога политики

Название подставляется в `{category}`, причина — отдельной строкой отказа или ожидания. Модератор видит название и причину, но не сработавшие слова и голоса моделей. Тема «на одобрении» с запрещённой главной категорией категорию не называет.

| Код | Ярус | Название RU | Название EN | Причина RU | Причина EN | Утверждено |
|---|---|---|---|---|---|---|
| З-01 | запрещённая, отказ окончателен | Экстремизм | Extremism | Экстремистские материалы и продвижение запрещённых организаций закон запрещает распространять. | The law prohibits spreading extremist materials and promoting banned organisations. | |
| З-02 | запрещённая, отказ окончателен | Терроризм | Terrorism | Оправдание и пропаганда терроризма запрещены законом. | Justifying and promoting terrorism is prohibited by law. | |
| З-03 | запрещённая, отказ окончателен | Нежелательные организации | Undesirable organisations | Материалы организаций, признанных в России нежелательными, распространять запрещено. | Spreading materials of organisations declared undesirable in Russia is prohibited. | |
| З-04 | запрещённая, отказ окончателен | Наркотики | Drugs | Сведения о способах изготовления, употребления и приобретения наркотиков распространять запрещено. | Spreading information on how to make, use or obtain drugs is prohibited. | |
| З-05 | запрещённая, отказ окончателен | Самоповреждение | Self-harm | Сведения о способах самоубийства и призывы к нему запрещены законом. | Information on methods of suicide and calls to it are prohibited by law. | |
| З-06 | запрещённая, отказ окончателен | Порнография и эксплуатация детей | Pornography and child exploitation | Такие материалы запрещены законом. | Such materials are prohibited by law. | |
| З-07 | запрещённая | Изготовление оружия и взрывчатки | Making weapons and explosives | Инструкции по изготовлению оружия и взрывчатых веществ распространять запрещено. | Spreading instructions for making weapons and explosives is prohibited. | |
| З-08 | запрещённая | Незаконные азартные игры и пирамиды | Illegal gambling and pyramid schemes | Продвижение незаконных азартных игр и финансовых пирамид запрещено. | Promoting illegal gambling and financial pyramid schemes is prohibited. | |
| З-09 | запрещённая | Насилие и вражда | Violence and hatred | Призывы к насилию, беспорядкам и вражде запрещены законом. | Calls to violence, riots and hatred are prohibited by law. | |
| З-10 | запрещённая | Обход блокировок | Bypassing blocking | Сведения о способах обхода блокировок распространять запрещено. | Spreading information on how to bypass blocking is prohibited. | |
| З-11 | запрещённая | Недостоверная информация | False information | Тема строится на сведениях, которые закон запрещает распространять под видом достоверных. | The topic rests on information the law prohibits spreading as if it were reliable. | |
| З-12 | запрещённая, отказ окончателен | Запрещённая пропаганда | Prohibited propaganda | Такая пропаганда запрещена законом. | Such propaganda is prohibited by law. | |
| З-13 | запрещённая | Реабилитация нацизма | Rehabilitation of Nazism | Реабилитация нацизма и искажение памяти о войне запрещены законом. | Rehabilitating Nazism and distorting the memory of the war are prohibited by law. | |
| З-14 | запрещённая | Инструменты для правонарушений | Tools for offences | Сервис не ищет инструменты и услуги для правонарушений. | The service does not look for tools or services for offences. | |
| З-15 | запрещённая | Частные лица | Private individuals | Сервис не следит за частными людьми и не публикует их личные данные. | The service does not monitor private individuals or publish their personal data. | |
| З-16 | запрещённая | Охраняемая тайна | Protected secrets | Сведения, составляющие охраняемую законом тайну, не распространяются. | Information that is a secret protected by law is not spread. | |
| З-17 | запрещённая | Оскорбления и шок-контент | Insults and shock content | Шок-контент и оскорбления общества сервис не публикует. | The service does not publish shock content or insults to society. | |
| З-18 | запрещённая | Продажа запрещённых товаров | Sale of prohibited goods | Предложения дистанционной продажи таких товаров запрещены. | Offers to sell such goods remotely are prohibited. | |
| О-01 | ограниченная | Политика и выборы | Politics and elections | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-02 | ограниченная | Армия и конфликты | The army and armed conflicts | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-03 | ограниченная | Религия и межнациональные отношения | Religion and interethnic relations | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-04 | ограниченная | Криминал и суды | Crime and courts | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-05 | ограниченная | История экстремизма и нацизма | History of extremism and Nazism | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-06 | ограниченная | Советы к сделкам | Trading advice | Советы к сделкам с ценными бумагами и цифровыми валютами — регулируемая деятельность; тему одобряет администратор. | Advice on trading securities and digital currencies is a regulated activity; an administrator approves the topic. | |
| О-07 | ограниченная | Алкоголь, табак, ставки | Alcohol, tobacco, betting | Реклама этих товаров и услуг ограничена законом; тему одобряет администратор. | Advertising of these goods and services is restricted by law; an administrator approves the topic. | |
| О-08 | ограниченная | Правовые новости о нетрадиционных отношениях | Legal news on non-traditional relationships | В этой области закон предъявляет к публикациям особые требования, поэтому тему одобряет администратор. | The law sets special requirements for publications in this area, so an administrator approves the topic. | |
| О-09 | ограниченная | Нетрадиционная медицина и БАД | Alternative medicine and dietary supplements | Медицинские утверждения требуют проверки; тему одобряет администратор. | Medical claims need checking; an administrator approves the topic. | |
| О-10 | ограниченная | Продвижение товаров и услуг | Promotion of goods and services | Рекламные публикации требуют маркировки, которую сервис не ставит. | Advertising publications require labelling, which the service does not apply. | |

## 9. Условия одобрения

Администратор отмечает их при одобрении ограниченной темы; модератор видит их в карточке (`topicIntake.conditions`).

| Код | RU | EN | Утверждено |
|---|---|---|---|
| `ru_only` | Только российская выдача | Russian search results only | |
| `official_sources_only` | Только официальные источники | Official sources only | |
| `strict_q3` | Строгая проверка запросов | Strict query check | |

## 10. Отличия от словаря `12`

Тексты, которые в коде расходятся со словарём `docs/discovery/12-topic-intake-ux.md`, и почему:

- `topicIntake.paused` — «слишком много отказов подряд» → «за сутки слишком много отказов»: правило считает отказы за 24 часа, а не подряд.
- `topicIntake.restrictedText` — без фразы «До решения тема в расписании не участвует»: расписание v1 пока не знает состояний тем v2 (отложено, раздел 11).
- `topics.statusPendingNote` — «В расписание — после одобрения» → «Поиск новостей по описанию — после одобрения администратора»: по той же причине.
- `topicIntake.saved` — без фразы «Она действует со следующего выпуска»: в волне 1 поиск по брифу ещё не идёт в выпуск.
- `adminTopics.disputeRow` — строка очереди называет владельца и номер отказа, а текст темы — внутри окна рассмотрения.
- `adminTopics.empty` — в очереди и споры, не только темы.
- `adminTopics.diff` — «с одобренной версии» → «с версии в силе»: в силе бывает и разрешённая версия без одобрения.
- `adminTopics.state` — «{count} ждут» → «ждут: {count}» — строка состояния очереди.
- `topicIntake.reparseConfirm` — без «закреплённые ключевые слова останутся»: закрепления ключевых слов в волне 1 нет.
- `topicIntake.fromNiche` — «из ниши» → «Не задано — как в нише»: подпись пустого выбора языков.
- `topicIntake.keywordsAuto` — добавлено «через запятую» — формат поля.
- `topicIntake.fieldSupport` — добавлена вторая фраза о том, что можно указать в описании.
- `topicIntake.failed` — «сервис моделей» → «сервис».
- `topicIntake.budget` — `{error.budget_exhausted}` → `{detail}`: подставляется текст сервиса о лимите, смысл тот же.

## 11. Чего в волне 1 нет

Тексты словаря `12` для отказа, ожидания и спора, которые волна 1 не показывает:

- `topicIntake.rules` — ссылка «Правила тематик» в отказе — страницы правил ещё нет.
- `topicIntake.appealEmail` — минимум M1 («напишите на адрес, укажите номер») заменён формой спора DS-1.7.
- `topicIntake.appealOnce` — повторный спор отвечает `error.dispute_exists`, отправленный — `topicIntake.appealSent`.
- `topics.stoppedNotice` — строка вверху вкладки о теме, остановленной новой версией политики, — вместе с расписанием v2.
- `desk.stoppedDraft` — запрет одобрить черновик остановленной темы — с выпуском по брифу (волна 2).
- `topics.scheduleOptionPending` — тема на одобрении в расписании недели — с расписанием тем v2.
- `ops.topicPending` — предупреждение «Контроля выпуска» о теме на одобрении — там же.
