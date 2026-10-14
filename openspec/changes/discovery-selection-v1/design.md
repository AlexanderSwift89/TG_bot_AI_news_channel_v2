# Design: discovery-selection-v1

Решения:
- шов тика, `grace`, запасной путь — `docs/discovery/adr/ADR-D01-pipeline-and-discovery-job.md`,
  пп. 5–8;
- пакеты эмбеддингов в леджере — `ADR-D04-search-ledger.md`, п. 6;
- копия контекста оплаты в пулах потоков — `ADR-D02-owner-billing.md`, п. 3;
- сверка пула с владельцем — `ADR-D03-two-databases.md`, п. 5.

План — `docs/discovery/stage2/plan.md`: §2.5 (I-D1, I-D5, I-D7), §5 (тик), §3, волна 3; Р-Д29, Р-Д35.
Ранжирование — `docs/discovery/05-ranking.md`; лиды автору — `docs/discovery/06-llm.md` §L9.2.

## Шов тика

```
_tick_for_owner(owner, now):            # под generation_lock, как сегодня
  ... no_topics, allow_generation ...   # проверки остаются до шва
  if effective_mode(owner) != live: v1 как сегодня (хранимый live при выключенном v2 — fallback)
  elif pool(owner, day) in {ready, partial}: черновик из пула (persist_raw_items=False, мимо отбора v1)
  elif прогон идёт and now < G + grace: action = daily_waiting_discovery
  else: fallback владельца (v1 | thin_day)
```

Шов стоит между `app/service.py:1374` и `:1375`. Отбор v1 в `ingest_and_prepare` — `normalize_items`
(`:977`), `select_items_for_topic` (`:1020`), `expand_topic_pool` (`:1025`), `select_items_with_ratio`
(`:1037`); для пула он обходится новым входом с уже отобранными элементами.

## Календарь, состояние поста, сбои

- **Календарь.**
  - В будни черновик `live` пишется в `G` из пула.
  - В субботу прогона нет: ручной пост субботы у владельца `live` — «Собрать черновик дня» без пула,
    синхронный добор (Р-Д13).
  - Воскресный дайджест строится из опубликованных постов, как сегодня.
- **Машина состояний поста** прежняя: `draft_created → awaiting_moderation → approved | rejected |
  expired_sla → published | skipped`. Черновик из пула входит в неё так же, как черновик v1.
- **Сбои:**
  - пула нет и `grace` истёк → `fallback`;
  - пул `partial` → черновик из того, что есть, с причиной;
  - меньше трёх подходящих → день ждёт решения модератора (тонкий день).
