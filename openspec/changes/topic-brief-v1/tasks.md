# Tasks: topic-brief-v1

Шаги — `docs/discovery/stage2/plan.md` §3, волна 1. Шаг — один коммит со строкой
`Registry: DS-<шаг>`.

## Волна 1

- [ ] DS-1.6. Бриф L1:
      - схема `topic_brief_draft.v1`: Б1–Б24, `verbatim`, `expected_breadth`, `edition_hint`;
      - `json_object` с проверкой кодом; один повтор, затем ручная форма;
      - виды — в `STRUCTURED_CHAT_KINDS`;
      - Q1 — по вердикту именно этой версии; T — на сыром вводе и на всех полях, которые уходят в
        запросы и каталог;
      - бриф хранится вне плана тем.

      Роли 7, 5; M; после DS-1.5. Проверка: `verbatim` — подстрока ввода; IN-02; пределы полей;
      вопросы — только при омониме или двух темах.
- [ ] DS-1.7. Маршруты:
      - владелец — `MODERATOR_SCOPE`/`SIGNED_SCOPE`;
      - администратор — `ADMIN_SCOPE`/`admin_auth`;
      - события — в журнал безопасности;
      - роутер — до `surfaces` и `drafts`;
      - новые коды ошибок RU и EN;
      - маршрут режима и `effective_mode` (`app/discovery/modes.py`).

      Роли 5, 3, 10; M; после DS-1.6. Проверка: `tests/test_owner_isolation.py`,
      `tests/test_auth_matrix.py`, `tests/test_api_error_codes.py`; маршрут режима отказывает в `live`
      всем, включая администратора (`live_not_available`), — обычный тест до DS-4.4b; в `off` разбор
      отклонён без вызовов; модератор не получает сработавшие слова, голоса и `rationale_admin`.
- [ ] DS-1.8. Кабинет «Тематики» (`12` U2–U3): карточки, окна ниши и темы, отказ с «Оспорить»,
      ожидание, очередь администратора; в `off` новый кабинет скрыт. Роль 8; L; после DS-1.7.
      Проверка: `tests/test_bilingual_ui.py`, `tests/test_frontend_gates.py`, снимки; строки с открытого
      веба — `<img onerror>` не исполняется, `href` — только http(s).
- [ ] DS-1.10. Тексты отказа, ожидания и паузы — на утверждение владельцу. Роли 2, 12; S; после DS-1.5.
- [x] DS-1.11. Политика конфиденциальности (`app/static/privacy/`, RU и EN): что уходит в DeepSeek и
      Яндекс (Ю-8) — раздел 8: получатели сейчас и с запуска поиска, сроки хранения; редакция
      2026-10-11 вместе с версией согласия формы. Текст ждёт ответа юриста на Ю-8. Роли 2, 12; S.
      Проверка: `tests/test_landing_build.py`
      (`test_the_policy_says_what_the_models_and_the_search_receive`,
      `test_a_new_edition_of_the_policy_is_dated_everywhere_it_shows`).

## Выкладка

- [ ] После правки статики — сборка `python scripts/build_frontend.py --api-base-url
      https://api.example.test`; выкладка фронтенда на REG.RU — шагом `deploy.yml` после зелёного CI.
