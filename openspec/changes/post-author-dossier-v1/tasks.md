# Tasks: post-author-dossier-v1

Коммиты со строкой `Registry: none`, по одному на шаг, в ветке `author-dossier` от `main`.

## Подготовка (рефакторинг без изменения поведения)

- [x] 1. Проверки привязки к источникам — в `app/grounding.py` (`docs/review/refactoring-log-stage1.1.md`).
- [x] 2. Одна строка источника `source_line()` для листа, автора и строк доказательств.

## Лист в исследовательской форме

- [x] 3. `post_knowledge_research` v1: пять вопросов к тезису по ключам, `practice_question_for`
      по изданию; `parse_knowledge(..., slots=True)` проверяет вопросы как тезис и хранит их ключи;
      `KNOWLEDGE_RESEARCH_KEYS`; каталог, пример, манифест. Строка `post_knowledge v2` в манифесте не
      двигается.

## Досье

- [x] 4. `app/dossier.py`: подмножество источников, `parse_dossier` с вето, причины, запись для
      метаданных и консоли; `DOSSIER_KEYS`. Тесты вето — `tests/test_author_dossier.py`.
- [x] 5. `app/prompts/dossier.py`: `post_dossier` v1, схема, блок автора; `render_knowledge_block` без
      тезиса и вопросов при досье; `post_summary` v8. Каталог, примеры, манифест.
- [x] 6. `EDITORIAL_DOSSIER_ENABLED` и вызов `post_dossier` в `generate_post`; виды вызова
      (`STRUCTURED_CHAT_KINDS`, `JSON_CHAT_KINDS`, `LENGTH_SENSITIVE_KINDS`, стадия «Пишем текст»);
      `dossier_json` в метаданных; трасса `post_day_dossier` (ИИ и ипотека); `.env`-образцы и
      `docs/deployment/04-content-providers.ru.md`.
- [x] 7. Проверка цепочки: порядок вызовов; промпты редактора, фактчека и правки побайтно равны при
      удачном и неудачном досье; каждая причина сбоя; выключенный флаг ничего не пишет;
      `thin_sources` без вызова.

## Консоль

- [x] 8. Поле `dossier` в ответе черновика; раздел «Досье автора» в панели проверки, словари RU и EN;
      `tests/test_author_dossier_ui.py`; сборка фронтенда.

## Стенд

- [x] 9. Варианты `gigachat-dossier` и `deepseek-dossier`; метрики досье, неподтверждённые и
      опровергнутые утверждения (опубликованный раунд и раунд 1), готовность с первого раунда, рубли по
      виду вызова и прибавка к базе; `docs/quality_lab.md`.

## Проверка

- [x] 10. `pytest -q`, `ruff check app tests scripts`, `openspec validate --all`,
      `scripts/build_frontend.py`; CHANGELOG.

## Выкладка

- [ ] Слияние PR — деплой без изменения поведения (флаг выключен).
- [ ] Ключи лаборатории в `.env.lab`; пробный прогон DeepSeek (`deepseek` против `deepseek-dossier`):
      ответы читаются, вето не съедает досье, нет остановок по длине.
- [ ] GigaChat на трёх кейсах: фактическая цена `post_dossier`; при > 4 ₽ — четыре источника, одна
      цитата на вопрос, объяснение ≤ 100 знаков.
- [ ] Замер `gigachat` против `gigachat-dossier` в пределах 500 ₽, судья и разметка владельца. Ворота:
      судья за досье ≥ 60 % пар с интервалом без 50 %; неподтверждённых и опровергнутых не больше базы;
      средняя прибавка цены ≤ +5 ₽; доля длины в диапазоне не хуже базы.
- [ ] `EDITORIAL_DOSSIER_ENABLED=true` в `.env` на ВМ (`deployment-guide.ru.md` §13); отчёт
      `scripts/quality_lab/report.py` до включения и через 3–5 дней после.
- [ ] Фаза 2 — отдельным change после блока выдержек Discovery v2 в `main` и ответов на Ю-5, Ю-6.
