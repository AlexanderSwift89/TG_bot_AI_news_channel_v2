# Tasks: presale-header-and-max-examples-v1

Замечания владельца OR-10 и OR-11 (`docs/platform/00-registry.md`, «Замечания владельца
2026-09-30»); решение 17 `openspec/specs/product-decisions.md`. Только статика: сервер, схема, API и
счётчики выкладки не меняются, откат — деплоем статики предыдущего коммита.

## Витрина

- [x] T1. Шапка: группа `#topbarActions` — «Регистрация» (`md-btn--outlined`, `#topbarRegisterBtn`)
      и «Оставить заявку» (`md-btn--filled`, `#topbarLeadLink` → `/business/#lead`,
      `data-localized-href`, скрыта до ответа сервиса); ключи `nav.register`, `nav.lead`;
      `refreshTopbarActions` (регистрация — без учётной записи, группа без кнопок скрыта),
      `applyLandingState` (заявка следует переключателю страницы); `[hidden]` и кабинет — в
      `styles.css`; раскладка до 1100 и до 680 px (design D8, гайд §7.13).
      Проверка: `tests/test_topbar_actions_ui.py`, `tests/test_landing_switch_ui.py`, снимки
      `tests/snapshots/console_document_*`.
- [x] T2. Диалог на шаге регистрации: `openRegisterDialog`, общий `switchRegisterMode` с
      переключателем внутри диалога; `openAuthDialog` возвращает вход; адрес `#register`
      зарезервирован и открывается при загрузке и при смене фрагмента (design D4, D5).
      Проверка: `tests/test_topbar_actions_ui.py` (node).
- [x] T3. Цели Метрики `lead_nav_click` и `register_nav_click` с `placement=header` (design D13).
      Проверка: `tests/test_topbar_actions_ui.py` (node).

## Страница «Для бизнеса»

- [x] T4. Шапка: «Регистрация» (`#topbarRegisterLink` → `/#register`) и тональная «Оставить
      заявку» (`data-lead-open="other"`); ключи `landing.nav.register`, `landing.nav.lead`;
      `lead_cta_click` с `placement` (`placementOf`), `register_nav_click`; тень липкой шапки;
      `#lead` — форма поверх первого экрана (design D2, D7, D13, D14).
      Проверка: `tests/test_topbar_actions_ui.py`, `tests/test_landing_build.py`.
- [x] T5. Примеры публикаций в MAX: подраздел блока «Уже работает — посмотрите», две
      карточки-ссылки (новая вкладка, `noopener noreferrer`, скрытая строка для диктора), стили
      карточек в `landing.css`; ключи `landing.proof.channelsTitle`, `landing.proof.channelsLead`,
      `landing.proof.channelNewTab`; `Organization.sameAs` (`MAX_CHANNEL_URL`); `llms.txt`
      (design D11, D12). Проверка: `tests/test_landing_build.py`.

## Документы

- [x] T6. Гайд `docs/design/material-guide.ru.md` §2.1, §7.13, §10, §11; `CHANGELOG.md`;
      `README.md`; `docs/sales/presale-playbook.ru.md` §1b, §2;
      `docs/deployment/06-access-manual-setup.ru.md` (саморегистрация);
      `docs/manual-scenarios-checklist.md` M-L10, M-L11; `docs/platform/00-registry.md` OR-10,
      OR-11; решение 17; `openspec validate --all`.

## Выкладка и приёмка (владелец)

- [ ] T7. Цели `lead_nav_click` и `register_nav_click` в Метрике (счётчик 112013823,
      «JavaScript-событие», идентификаторы — имена целей) — до деплоя статики.
      Проверка: переход с витрины виден в отчёте «Конверсии».
- [ ] T8. Деплой статики (REG.RU) и приёмка M-L10 и M-L11 на проде: телефон 375 px и десктоп.
