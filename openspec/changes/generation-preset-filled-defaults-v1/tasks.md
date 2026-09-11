## 1. Модель и гидратация

- [x] 1.1 Добавить `editor_default` в `ParameterSpec` и таблицу значений; отдавать его в `as_dict()`.
- [x] 1.2 `hydrate_preset_for_editor()`: заполнить пустые модели и применимые knobs из editor defaults и `Settings`; клампить температуру к полу сети; не трогать id/name/флаги.
- [x] 1.3 `validate_profile_payload()` гидратирует каждый пользовательский пресет при записи.

## 2. API кабинета

- [x] 2.1 `generation_profile()` отдаёт `editor_preset` — гидратированный стандартный пресет — и не меняет `default_preset` с пустыми params.

## 3. Кабинет

- [x] 3.1 Клонировать в драфт `editor_preset` для стандарта; гидратировать пользовательский пресет при открытии; убрать blank-опции модели и enum.
- [x] 3.2 Показывать только knobs выбранной сети; Local — подсказка без пустых инпутов; `auto` берёт effective-сеть карточки.
- [x] 3.3 Очистка поля возвращает editor default; смена сети дописывает новые knobs и клампит температуру; i18n подсказки про материализацию при сохранении.

## 4. Тесты и документация

- [x] 4.1 Тесты: стандартный провод без top_p/max_tokens/thinking; гидратация при записи; editor_preset; UI без blank-опций и с фильтром по сети.
- [x] 4.2 README, `docs/deployment/04-content-providers.ru.md`, `docs/runbook-local.ru.md`, сценарий приёмки в `05-acceptance-ui.ru.md`.
- [x] 4.3 `python -m pytest tests/test_generation_profile.py tests/test_generation_profile_ui.py tests/test_editorial_review.py tests/test_editorial_review_ui.py -q` проходит. Edge cases SLA, анти-дублей источников и квоты этим change не затрагиваются и покрываются существующим CI. Отдельного деплоя Yandex Cloud и нового CI-workflow нет: GitHub Actions уже гоняет pytest.
