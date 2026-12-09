# Tasks: ai-content-disclosure-v1

Замечание владельца OR-13 (`docs/platform/00-registry.md`, «Замечания владельца 2026-10-05»);
решение 19 `openspec/specs/product-decisions.md`. Схема, данные и маршруты не меняются; откат —
образом и статикой предыдущего коммита.

## Сервис

- [x] T1. Спека: proposal, design (условия провайдеров, D1–D7), дельта; решение 19; OR-13;
      `openspec validate --all`.
- [x] T2. Тесты-ожидания вперёд, `xfail(strict)`: правило и формулировки, сообщение MAX и Telegram из
      `build_payload`, элемент ленты Дзена, страницы `/news/{slug}` и `/digest/{key}`, поле
      `ai_disclosure` публичного API, карточки сайта и витрины канала. Проверка:
      `tests/test_ai_disclosure.py`, `tests/test_channel_showcase_page.py`; рендер мессенджера с
      раскрытием и предел подписи Telegram — `tests/test_messenger_render.py`.
- [x] T3. `app/ai_disclosure.py` (правило D1, формулировки D2); `build_payload` кладёт строку
      раскрытия в `credit` (D4); подвал страниц `/news/{slug}` и `/digest/{key}`. Проверка:
      `tests/test_ai_disclosure.py`, `tests/test_messenger_render.py`, `tests/test_dzen_feed.py`,
      `tests/test_public_material_page.py`.
- [x] T4. API: `ai_disclosure` в публичном посте, дайджесте и карточке витрины (D5); формы ответов.
      Проверка: `tests/test_ai_disclosure.py`, `tests/test_api_shapes.py`,
      `tests/test_showcase_public_api.py`.

## Страницы

- [x] T5. Сайт и витрина канала: мета-строка без подписи сетей, последняя строка карточки —
      раскрытие на языке читателя, стиль `.ai-disclosure`; сборка фронтенда. Проверка:
      `tests/test_ai_disclosure.py`, `tests/test_channel_showcase_page.py`,
      `tests/test_provider_selection.py`; стенд — 320, 375 и 1280 px, RU и EN, витрина канала
      (2026-10-05, локальный стенд без ключей: строки и мета-строки верны, прокрутки вбок нет).

## Документы

- [x] T6. `CHANGELOG.md`; глоссарий (`generated_by`, `ai_disclosure`); контракт API (§ полей поста и
      дайджеста); канон `service-spec-v1.md` §4.3 (вместе с T5); описания этапа 1 (`01-app`, описание
      сайта и README макета); README; `runbook-local.md` и `.ru.md`; `05-acceptance-ui.ru.md`;
      `07-surfaces.ru.md`; `deployment-guide.ru.md` §12 (откат); чек-лист (M-D01…M-D03); гайд §11.1;
      реестр OR-13; `CLAUDE.md` (карта кода).

## Выкладка и приёмка (владелец)

- [ ] T7. Деплой `main` в будний день после времени публикации поста в MAX. Следующий пост по
      расписанию — первый со строкой: в приложении MAX последняя строка курсивом под ссылкой, имён
      моделей нет. Сайт — строка под источниками на RU и EN; витрина канала — по-русски.
- [ ] T8. Решение владельца об отправленных до выкладки сообщениях MAX: оставить или дописать строку
      вручную в приложении. Сервис их не правит.
