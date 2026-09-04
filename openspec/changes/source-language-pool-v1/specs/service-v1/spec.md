# Spec Delta: source-language-pool-v1 (service-v1)

Change расширяет вход языкового пула. Арифметика `select_items_with_ratio()` и
контракт `gigachat-source-quota-v1` / `moderator-language-quota-v1` остаются.

## ADDED Requirements

### Requirement: Язык карточки не определяется только латиницей заголовка

Система SHALL помечать карточку как `ru`, если в title+summary есть кириллица
или хост принадлежит русской ленте.

#### Scenario: Habr с латинским заголовком

- **WHEN** permalink указывает на `habr.com` и заголовок написан латиницей
- **THEN** `language` карточки равен `ru`

#### Scenario: Кириллица на любом хосте

- **WHEN** title или summary содержат кириллицу
- **THEN** `language` равен `ru` независимо от домена

### Requirement: Двуязычные keywords рубрик

Дефолтный словарь ключевых слов SHALL содержать русские стемы по всем пяти
рубрикам плана.

#### Scenario: Русская robotics-карточка в четверг

- **WHEN** заголовок содержит «робот» и тема дня — `robotics_and_hardware`
- **THEN** карточка проходит тематический фильтр
- **AND** при двуязычном пуле и квоте 70/30 попадает в selected в русской доле

### Requirement: Счётчики языка по этапам

Система SHALL записывать в `metadata_json` число RU/EN карточек на этапах
ленты, тематического пула и итоговой выборки и SHALL показывать их модератору
рядом с квотой.

#### Scenario: Daily brief называет этапы

- **WHEN** черновик сохранён после отбора
- **THEN** metadata содержит `feed_ru`, `feed_en`, `pool_ru`, `pool_en`,
  `selected_ru`, `selected_en`
- **AND** сводка дня показывает `selected` / `pool` / `feed` рядом с квотой
- **AND** сумма `selected_*` совпадает с числом `source_links`

## MODIFIED Requirements

### Requirement: Языковая квота источников

`(fallback)` по-прежнему означает нехватку языка в тематическом материале дня.
Счётчики этапов позволяют отличить это от пустой сырой ленты и от EN-заголовков
в английской locale UI.
