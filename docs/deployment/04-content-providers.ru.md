# Провайдеры контента: получение ключей через веб-кабинеты

AI News Desk обращается к четырем внешним сервисам: источники новостей (RSS и
GNews), текстовая модель (DeepSeek или GigaChat) и генератор обложек (YandexART).
Здесь — что нажимать в кабинете каждого провайдера, куда класть полученный ключ и
как проверить, что ключ работает.

Итог главы: заполненный блок провайдеров в `/opt/signal-desk/.env` на ВМ.

> Ключи хранятся только на ВМ в `/opt/signal-desk/.env` с правами `600`.
> В репозиторий, в GitHub secrets и в задачи трекера их класть не нужно: код
> деплоится отдельно от секретов. Тарифы и лимиты провайдеров меняются —
> сверяйтесь с их актуальными страницами тарифов.

---

## Сводная таблица

| Переменная в `.env` | Провайдер | Где получить |
|---|---|---|
| `RSS_URLS` | публичные RSS-ленты | ключ не нужен, раздел 1 |
| `GNEWS_API_KEY` | GNews | раздел 2 |
| `DEEPSEEK_API_KEY` | DeepSeek Platform | раздел 3 |
| `GIGACHAT_API_KEY` | Sber GigaChat | раздел 4 |
| `YANDEX_ART_API_KEY`, `YANDEX_ART_FOLDER_ID` | Yandex Cloud | [01-yandex-cloud.ru.md](01-yandex-cloud.ru.md), шаги 1 и 8 |

Выбор провайдеров задается тремя переменными:

```dotenv
SOURCE_PROVIDER=real     # real — живые источники; local — встроенный демо-корпус
CONTENT_PROVIDER=auto    # auto: deepseek, если задан его ключ, иначе gigachat, иначе local
IMAGE_PROVIDER=auto      # auto: yandexart, если задан ключ, иначе локальная SVG-заглушка
```

В production достаточно одной текстовой модели. Вторую можно оставить пустой:
`auto` выберет ту, для которой есть ключ. Значение `local` пригодно только для
демонстраций — оно собирает текст по шаблону, без модели.

## 1. RSS-источники (ключ не требуется)

RSS не требует регистрации: в `.env` перечисляются адреса лент JSON-массивом.

1. Соберите ленты по теме канала. Проверьте каждую ленту в браузере: она должна
   отдавать XML, а не HTML-страницу и не 403.
2. Запишите их в одну строку:

   ```dotenv
   RSS_URLS=["https://techcrunch.com/category/artificial-intelligence/feed/","https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru"]
   ```

3. Соблюдайте языковой баланс: сервис отбирает карточки в квоте
   `RU_RATIO=0.7` / `EN_RATIO=0.3`, поэтому русскоязычных лент должно быть
   достаточно, иначе в метаданных черновика появится причина отклонения квоты.

**Проверка.** Локально, из корня репозитория:

```bash
python scripts/check_sources.py
```

Скрипт покажет, сколько элементов вернула каждая лента и какие из них недоступны.

## 2. GNews

Дает англоязычные новости по ключевым словам темы дня.

1. Откройте <https://gnews.io> и нажмите **Get API key** / **Sign up**.
2. Зарегистрируйтесь и подтвердите почту.
3. Войдите в **Dashboard**: API-ключ показан прямо на главной странице кабинета,
   рядом со счетчиком израсходованных за сутки запросов.
4. Скопируйте ключ в `.env` на ВМ:

   ```dotenv
   GNEWS_API_KEY=<ключ из dashboard>
   GNEWS_LANGUAGE=en
   GNEWS_QUERY=artificial intelligence
   GNEWS_MAX_ITEMS=20
   ```

5. На бесплатном тарифе действует суточный лимит запросов и усеченный текст
   новости. Для одной публикации в день этого достаточно: сервис делает один
   запрос к GNews на генерацию черновика. Актуальные лимиты смотрите на странице
   тарифов провайдера.

**Проверка.** В dashboard растет счетчик запросов после генерации черновика.
Если ключ неверен, сервис не падает: он логирует предупреждение источника в
`metadata_json` черновика и продолжает работу на одних RSS.

## 3. DeepSeek (текстовая модель, вариант по умолчанию)

1. Откройте <https://platform.deepseek.com> и войдите (регистрация по почте или
   через провайдера входа).
2. Раздел **Top up / Billing**: пополните баланс. Без положительного баланса
   ключ выпускается, но запросы возвращают ошибку недостатка средств.
3. Раздел **API keys → Create new API key**.
4. Задайте имя, например `signal-desk-prod`, и нажмите создание.
5. Значение вида `sk-...` показывается **один раз**. Скопируйте его в менеджер
   паролей, затем в `.env` на ВМ:

   ```dotenv
   DEEPSEEK_API_KEY=sk-...
   DEEPSEEK_BASE_URL=https://api.deepseek.com/v1/chat/completions
   DEEPSEEK_MODEL=deepseek-chat
   CONTENT_PROVIDER=auto
   ```

6. В кабинете DeepSeek следите за разделом использования: пост генерируется
   двумя запросами — текст статьи и промпт для обложки.

**Проверка.** После генерации черновика в кабинете модератора откройте блок
**Generation prompts**: там видны отправленные system/user промпты и провайдер,
который их обработал.

## 4. GigaChat (альтернативная текстовая модель)

Используйте, если нужен российский провайдер или как резерв к DeepSeek.

1. Откройте портал для разработчиков Сбера <https://developers.sber.ru/portal/products/gigachat-api>.
2. Войдите по Сбер ID и примите условия использования API.
3. Создайте проект/подключение к GigaChat API для физического лица
   (scope `GIGACHAT_API_PERS`) или для юридического лица (`GIGACHAT_API_CORP`).
4. В кабинете проекта получите **Client ID** и **Client Secret**, а затем
   **авторизационные данные** — строку Base64 вида `MGY1YTljMGUt...`. Именно эта
   строка кладется в `.env`:

   ```dotenv
   GIGACHAT_API_KEY=<авторизационные данные Base64>
   GIGACHAT_SCOPE=GIGACHAT_API_PERS
   GIGACHAT_MODEL=GigaChat-2-Max
   ```

5. Сервис сам обменивает эту строку на access token через
   `GIGACHAT_OAUTH_URL` и обновляет его по истечении срока.
6. Если в вашей сети не установлены сертификаты НУЦ Минцифры, обращение к
   GigaChat может завершиться ошибкой TLS. Диагностика — в
   [../runbook-local.ru.md](../runbook-local.ru.md), раздел про ошибки провайдеров.

**Проверка.** Задайте `CONTENT_PROVIDER=gigachat`, пересоздайте контейнер API и
сгенерируйте черновик: в блоке **Generation prompts** провайдером будет указан
`gigachat`.

## 5. YandexART (обложки)

Ключ выпускается в консоли Yandex Cloud — процедура описана в
[01-yandex-cloud.ru.md](01-yandex-cloud.ru.md), шаг 8. В `.env` попадают два
значения:

```dotenv
YANDEX_ART_API_KEY=<секрет API-ключа сервисного аккаунта>
YANDEX_ART_FOLDER_ID=<ID каталога>
IMAGE_PROVIDER=auto
IMAGE_REQUIRED=true
```

При `IMAGE_REQUIRED=true` генерация «все или ничего»: если обложка не получена,
черновик не сохраняется целиком, вместе с уже сгенерированным текстом. Причина
провайдера возвращается в `GET /api/pipeline/status/latest` в поле `last_error` и
в стадии `scheduler`. Это осознанное поведение: пост без обложки в канал не идет.

## 6. Примените ключи на ВМ

Секреты меняются только на ВМ, CI их не трогает.

1. Подключитесь по SSH и отредактируйте файл:

   ```bash
   ssh -i ~/.ssh/signal-desk yc-user@<публичный-IP>
   sudo nano /opt/signal-desk/.env
   ```

2. Проверьте права и пересоздайте контейнер API:

   ```bash
   chmod 600 /opt/signal-desk/.env
   cd /opt/signal-desk
   docker compose --env-file .release.env -f compose.production.yml up -d --force-recreate api
   ```

3. Убедитесь, что сервис поднялся:

   ```bash
   curl -fsS https://api.ainewsdesk.ru/healthz
   ```

Если контейнер не стартует, смотрите логи: production-валидатор отклоняет
демо-логин, дефолтные секреты, пустой хеш пароля, wildcard CORS и небезопасные
cookie.

## Чеклист главы

- [ ] Настроен хотя бы один live-источник (`RSS_URLS` и/или `GNEWS_API_KEY`) и
  проверен `check_sources.py`.
- [ ] `GNEWS_API_KEY` получен, лимит тарифа известен.
- [ ] Выпущен ключ хотя бы одной текстовой модели (DeepSeek или GigaChat).
- [ ] Для DeepSeek пополнен баланс.
- [ ] `YANDEX_ART_API_KEY` и `YANDEX_ART_FOLDER_ID` заполнены.
- [ ] `.env` на ВМ имеет права `600`, контейнер пересоздан.
- [ ] Тестовый черновик собран с реальными провайдерами и содержит обложку.

## Официальные материалы

- GNews API: <https://gnews.io/docs/v4>
- DeepSeek Platform: <https://platform.deepseek.com>
- GigaChat API: <https://developers.sber.ru/docs/ru/gigachat/api/overview>
- YandexART: <https://yandex.cloud/ru/docs/foundation-models/concepts/yandexart/>
