# Tasks: channel-showcase-v1

Замечание OR-7 (`docs/platform/00-registry.md`), решение 15, Р-П11. Один релиз витрины канала
(решение владельца 2026-09-28, design D11): витрина и ссылка в постах выходят вместе, ветка
`channel-showcase` от `main`; в ветке `owner-remarks` серии OR они были разложены на R2 (T1–T9) и
R3 (T10–T12). Номера — шаги потока SHOWCASE плана серии. Правило: правки `app/surface_service.py`
и `app/surfaces/*` — только после тестов-ожиданий.

## Витрина

- [x] T1. Спека: proposal, design (модель угроз, адресация, годность, единый `404`), дельта,
      глоссарий (два значения «витрины»). Проверка: `openspec validate --all`.
- [x] T2. `news/.htaccess` и `digest/.htaccess` статики: `302` на API-домен, собираются из
      `--api-base-url`, выкладываются `deploy.yml`, проба smoke-теста не валит деплой.
      Проверка: `tests/test_deployment_artifacts.py`, `tests/test_frontend_gates.py`.
- [x] T3. Схема отдельным коммитом: `surface_showcases` в `init_schema`, методы базы берут замок
      сами; `schema_v6.sql`; счётчик в `CHANGING`; таблица в `openspec/config.yaml`; §11.2
      руководства. Проверка: `tests/test_showcase_store.py`, `tests/test_schema_snapshot.py`,
      `tests/test_db_counters.py`.
- [x] T4. Стол `app/channel_showcase.py`: годность, `transliterate_slug`, токен, ленивое создание,
      выборка канала с курсором и `focus`, `CHANNEL_SHOWCASE_ADDRESSING`; проводка в
      `AINewsService`; §13 руководства. Проверка: `tests/test_channel_showcase.py`,
      `tests/test_env_examples_parity.py`.
- [x] T5. `GET /api/public/showcases/{token}`: единый `404`, `private, no-cache` + `ETag`, без
      журнала на промахи; счётчики маршрутов (без гейта 51, PUBLIC 51).
      Проверка: `tests/test_showcase_public_api.py`, `tests/test_auth_matrix.py`,
      `tests/test_owner_isolation.py`.
- [x] T6. `GET|PATCH /api/surfaces/{id}/showcase`, `POST …/rotate`; `showcase_eligible`; события
      вне `EVENT_TYPES`; `409` при отправке в полёте; счётчики (`{account_auth,
      moderator_account_auth}` 29, OWNED 76). Проверка: `tests/test_showcase_owner_api.py`,
      `tests/test_api_shapes.py`, `tests/test_api_error_codes.py`.
- [x] T7. Кабинет: диалог «Витрина канала» у строки канала; подтверждения называют канал и
      последствия (смена ссылки, выключение витрины, удаление канала; пауза канала витрину не
      гасит — D4, поэтому её подтверждение прежнее); диалог закрывается при смене владельца.
      Проверка: `tests/test_channel_showcase_console_ui.py`.
- [x] T8. Страница `/c/`: `c/index.html`, `channel-showcase.js`, `c/.htaccess` (заголовки и правило
      пути внутри `<IfModule>`; включает форму пути только `CHANNEL_SHOWCASE_ADDRESSING` после
      P-2), локальная отдача в `app/api/web.py`, пробы smoke-теста; счётчики маршрутов (без гейта 55,
      PUBLIC 55, всего 171). Проверка: `tests/test_channel_showcase_page.py`.
- [x] T9. Документы: `03-reg-ru.ru.md` §6–7, руководство (§7, §10, §12.4, §13 — P-2),
      `material-guide.ru.md` §11.1, CHANGELOG, `CLAUDE.md` (карта кода, «Что необратимо»), журнал
      реестра.

## Ссылка в постах

- [x] T10. Тесты-ожидания (`xfail(strict=True)`) в `tests/test_owner_surfaces.py` до правки; где на
      пути отправки создаётся строка витрины — design D5, сценарии дельты.
- [x] T11. `build_payload`: ссылка витрины через внедрённый `showcase_link`, строку создаёт только
      отправка (`sending=True` из `_prepare_dispatch`); Дзен и администратор без изменений;
      `surface_showcases` в этом релизе — среди меняющихся счётчиков, в сохраняемые — следующим
      (§11.2 руководства). Проверка:
      `tests/test_owner_surfaces.py`, `tests/test_db_counters.py`.
- [x] T12. Документы: `07-surfaces.ru.md` §11, `01-acceptance.md` шаг 8, чек-лист (M-S01…M-S05),
      CHANGELOG, реестр.

## Выкладка (владелец или SRE)

- [ ] T13. До выкладки: P-4(c) (живые публикации модераторов в мессенджерах, только чтение);
      предупредить пилота (ссылка в постах, диалог «Витрина», имя в адресе); выкладка — в будний
      день после времени публикации пилота. Сразу после выкладки, до следующей публикации пилота:
      P-2 (ниже) и, если хостинг исполняет правило пути, `CHANNEL_SHOWCASE_ADDRESSING=path` до
      первого поста. После выкладки: акт счётчиков
      (`surface_showcases: None -> N` среди изменившихся); P-2 по готовому релизу, только чтением
      (строка smoke-теста и проверки §13 руководства по деплою; пробный каталог не нужен —
      «Отклонения» реестра) — решает `CHANNEL_SHOWCASE_ADDRESSING`, итог — в журнал реестра;
      витрина канала пилота через `?owner=`; P-8 (токена нет в запросах `mc.yandex.ru`);
      `/news/<slug>` сайта — `302` на API; следующий пост пилота ведёт на `/c/…` — открыть из
      приложения MAX; дату первой ссылки витрины в канале пилота — в журнал реестра, без токена.
