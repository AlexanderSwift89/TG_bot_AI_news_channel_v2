# Design: discovery-retrieval-v1

Решения:
- две базы, порядок записи, сверка — `docs/discovery/adr/ADR-D03-two-databases.md`;
- задание `discovery`, ходы и приоритеты — `ADR-D01-pipeline-and-discovery-job.md`, п. 3;
- плательщик и потолки — `ADR-D02-owner-billing.md`, пп. 4–5;
- строки леджера поиска — `ADR-D04-search-ledger.md`, п. 5.

План — `docs/discovery/stage2/plan.md`: §2.3 (таблицы), §2.5 (I-D1, I-D2, I-D4, I-D6, I-D7, I-D9,
I-D11), §5 (алгоритм прогона), §3, волна 2.

Вход по темам:
- гейты загрузчика — `docs/discovery/08-threat-model.md` T2;
- ретривал — `docs/discovery/04-retrieval.md`;
- параметры поиска — `docs/discovery/99-conclusion.md` C4;
- цена и квоты — `docs/discovery/11-cost-and-ops.md` O4.

## Машина состояний прогона

- **Ключ.** Прогон — `(account_id, post_date, topic_slug, brief_version, attempt)`, `UNIQUE`;
  `run_id` — UUID4.
- **Claim.** Аренда; месячный бюджет плательщика проверяется при claim; плательщик пишется в строку.
- **Ход дня:**
  1. отправка в `S`;
  2. опрос;
  3. загрузка и отбор кусками в бюджет хода;
  4. срез в `G − 10` → `ready` или `partial`.
- **Поздние операции** → `late`.
- **Порядок записи** — ADR-D03, п. 4.

## Операция отложенного поиска

Состояния — `app/discovery/search_client.py` (шаг DS-2.6); `late` ставит срез прогона (шаг DS-2.9,
`mark_late`), он же читает выдачу готовой операции (`read_results`) и закрывает её (`close`).

```
submitting --(ответ с id)--> submitted --(готова)--> ready --(выдача прочитана, DS-2.9)--> closed
submitting --(нет ответа или в нём нет id; рестарт)--> unknown   (повторно не отправляется)
submitting --(соединение не открылось)--> failed                 (единица дня возвращается)
submitted --(срез, DS-2.9)--> late --(готова)--> closed           (что делать с выдачей — DS-2.9)
submitted --(ошибка операции; 12 ч без готовности)--> failed
submitted | late | ready --(тема стала неразрешённой)--> closed   (выдача не читается: только счёт)
```

## Календарь, состояние поста, сбои

- **Календарь.** Прогоны — только в будни (`day_decision`, `app/calendar_logic.py:16-23`). Ленты
  каталога опрашиваются весь день. В субботу и воскресенье прогонов нет.
- **Машина состояний поста** в этом change не меняется: прогон не пишет черновиков.
- **Сбои:**
  - внешний сервис — `WARNING` и следующий ход; предохранитель Search API;
  - сбой одного владельца не трогает других;
  - срез без готовых операций → `partial`;
  - нет пула → запасной путь (change `discovery-selection-v1`).
