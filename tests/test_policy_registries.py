"""The client of the policy registers: where they are, how each format is read, what is never kept.

Step DS-1.3b of `docs/discovery/stage2/plan.md` (I-D11; `docs/discovery/07-topic-policy.md`
§7.1-7.2, appendix В). No real register file is here: every page, export and
answer below is built in the test from the formats `07` describes, with invented
organisations, people and `.invalid`/`.example` domains. The transport is
injected (`fetch_register(get=..., post=...)`), so nothing leaves the machine.
"""

from __future__ import annotations

import io
import json
import ssl
import zipfile
from collections.abc import Callable
from urllib.error import HTTPError, URLError

import pytest

from app.discovery import registries as reg
from app.discovery.policy import CATALOGUE
from app.discovery.policy.index import DOMAIN, ENTITY_PERSON, ENTITY_TITLE, URL_PREFIX, address_key
from app.http_client import ResponseTooLarge

# --- synthetic files --------------------------------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _zip(parts: dict[str, str | bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, content in parts.items():
            archive.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buffer.getvalue()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def docx(rows: list[list[str]], *, paragraphs: tuple[str, ...] = ()) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{_escape(text)}</w:t></w:r></w:p>" for text in paragraphs)
    cells = "".join(
        "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{_escape(cell)}</w:t></w:r></w:p></w:tc>" for cell in row) + "</w:tr>"
        for row in rows
    )
    document = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}"><w:body>{body}<w:tbl>{cells}</w:tbl></w:body></w:document>'
    return _zip({"[Content_Types].xml": "<Types/>", "word/document.xml": document})


def xlsx(rows: list[list[str]], *, shared: bool = True, shared_strings: str | None = None) -> bytes:
    strings: list[str] = []
    xml_rows = []
    for number, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row):
            reference = f"{chr(65 + column)}{number}"
            if value == "":
                continue
            if shared:
                strings.append(value)
                cells.append(f'<c r="{reference}" t="s"><v>{len(strings) - 1}</v></c>')
            else:
                cells.append(f'<c r="{reference}" t="inlineStr"><is><t>{_escape(value)}</t></is></c>')
        xml_rows.append(f'<row r="{number}">{"".join(cells)}</row>')
    parts = {
        "xl/workbook.xml": f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets><sheet name="Лист1" sheetId="1" r:id="rId7"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{REL}"><Relationship Id="rId7" Type="worksheet" Target="worksheets/list.xml"/></Relationships>',
        "xl/worksheets/list.xml": f'<worksheet xmlns="{S}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>',
    }
    if shared_strings is not None:
        parts["xl/sharedStrings.xml"] = shared_strings
    elif shared:
        parts["xl/sharedStrings.xml"] = f'<sst xmlns="{S}">' + "".join(f"<si><t>{_escape(s)}</t></si>" for s in strings) + "</sst>"
    return _zip(parts)


# A billion laughs, cut down: the shape is the attack, the size does not matter --
# a DTD and nested entities are refused before anything is expanded.
LAUGHS = (
    '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;">'
    '<!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;">]>'
    f'<sst xmlns="{S}"><si><t>&lol2;</t></si></sst>'
)


def _server(responses: dict[str, bytes | Exception | Callable[[bytes], bytes]]):
    """`get` and `post` that answer by URL from `responses` and record every call."""

    calls: list[tuple[str, str, dict]] = []

    def answer(url: str, data: bytes | None) -> bytes:
        found = responses[url]
        if isinstance(found, Exception):
            raise found
        if callable(found):
            return found(data or b"")
        return found

    def get(url: str, **kwargs) -> bytes:
        calls.append(("GET", url, kwargs))
        return answer(url, None)

    def post(url: str, data: bytes, **kwargs) -> bytes:
        calls.append(("POST", url, kwargs))
        return answer(url, data)

    return get, post, calls


# --- where the registers are ------------------------------------------------------------------


def test_every_mandatory_register_has_an_enabled_source_and_the_fsb_list_is_off() -> None:
    """I-D11 needs every mandatory register synchronised; the FSB's list waits
    for role 12 at gate G-S3 and is off in code."""

    enabled = {source.register for source in reg.SOURCES if source.enabled}
    assert enabled == set(CATALOGUE.mandatory_registers)
    assert reg.source_of("terrorist_orgs").enabled is False
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(reg.source_of("terrorist_orgs"), get=lambda *a, **k: b"", post=lambda *a, **k: b"")
    assert refused.value.code == reg.CODE_DISABLED


def test_every_source_is_an_https_address_of_a_register_of_the_catalogue() -> None:
    known = {register.code for register in CATALOGUE.registers}
    for source in reg.SOURCES:
        assert source.register in known, source.register
        assert source.url.startswith("https://"), source.url
        assert source.page_max_bytes > 0 and source.file_max_bytes > 0 and source.timeout > 0


# --- addresses --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.Example-Org.example/", (DOMAIN, "example-org.example")),
        ("example-org.example", (DOMAIN, "example-org.example")),
        ("t.me/somechannel_example", (URL_PREFIX, "t.me/somechannel_example")),
        ("https://www.youtube.com/@Some_Channel?si=1#x", (URL_PREFIX, "youtube.com/@some_channel")),
        ("habr.com/ru/users/someone_example/", (URL_PREFIX, "habr.com/ru/users/someone_example")),
        ("пример-организации.рф", (DOMAIN, "пример-организации.рф".encode("idna").decode("ascii"))),
        ("vk.com", None),
        ("https://www.facebook.com/", None),
        ("http://127.0.0.1/x", None),
        ("javascript:alert(1)", None),
    ],
)
def test_an_address_is_a_domain_a_prefix_on_a_platform_or_nothing(raw: str, expected: tuple[str, str] | None) -> None:
    """07 §7.2: a page on a platform is a URL prefix, never the platform's
    whole domain, and a bare platform host is not excluded at all."""

    found = reg.to_address(raw)
    assert (None if found is None else (found.kind, found.address)) == expected


def test_addresses_are_found_in_a_text_and_nothing_else_is() -> None:
    text = (
        "сайты: https://www.Example-Org.example/, t.me/somechannel_example и vk.com; "
        "почта контакт@example-org.example, г.Москва, ст.1, т.е. в т.ч."
    )
    found, skipped = reg.addresses_in(text)
    assert [(address.kind, address.address) for address in found] == [
        (DOMAIN, "example-org.example"),
        (URL_PREFIX, "t.me/somechannel_example"),
    ]
    assert skipped == 1


def test_an_escaped_path_and_a_written_one_are_the_same_prefix() -> None:
    assert address_key("https://example.example/%D0%BF%D1%83%D1%82%D1%8C/") == address_key("example.example/путь")


# --- what is never kept -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "Вымышленный Пётр Петрович, 01.01.1980 г.р.",
        "Вымышленный Пётр Петрович, дата рождения: 01.01.1980",
        "Вымышленный Пётр Петрович 1980 года рождения",
        "Вымышленный Пётр Петрович, ИНН 123456789012",
        "Вымышленный Пётр Петрович; СНИЛС 123-456-789 01",
        "Вымышленный Пётр Петрович, р/с 40817810099910004312",
        "Вымышленный Пётр Петрович (паспорт 4510 123456)",
        "Вымышленный Пётр Петрович 772 345 678 901",
    ],
)
def test_a_name_loses_identifiers_dates_of_birth_and_accounts(raw: str) -> None:
    """07 §7.2 and 152-FZ: a footnote needs a name, not an identity."""

    assert reg.clean_name(raw) == "Вымышленный Пётр Петрович"


def test_a_year_or_a_range_of_years_in_a_name_stays() -> None:
    assert reg.clean_name("Объединение «Пример-1937» 2000 - 2010") == "Объединение «Пример-1937» 2000 - 2010"


# --- the list of extremist organisations: a numbered page -------------------------------------

ORGANISATIONS_PAGE = """<html><head><script>var list = "1. Не позиция";</script></head><body>
<nav><ol><li>Главная</li><li>Документы</li><li>Контакты</li></ol></nav>
<div class="content"><p>Перечень некоммерческих организаций, в отношении которых судом принято
решение о ликвидации или запрете деятельности</p>
<p>1. Межрегиональное общественное объединение «Вымышленный союз» (решение Верховного суда
Российской Федерации от 01.02.2010);</p>
<p>2. Местная религиозная организация «Пример-2» (решение областного суда от 03.04.2011 о ликвидации);</p>
<p>3. Исключена. – Решение суда от 05.06.2012</p>
<p>4. Организация «Третий пример» - решение суда от 07.08.2013 о запрете деятельности</p>
<p>5. Движение «Пятый пример» (другое название «Пятёрка») (решение суда от 01.01.2014);</p>
</div></body></html>"""


def test_the_list_of_organisations_is_read_from_its_numbered_paragraphs() -> None:
    entries = {entry.entry_ref: entry for entry in reg._numbered_entries(reg.read_page(ORGANISATIONS_PAGE.encode()), reg.source_of("extremist_orgs"))}

    assert sorted(entries, key=int) == ["1", "2", "3", "4", "5"]
    assert entries["1"].names == ("Межрегиональное общественное объединение «Вымышленный союз»", "Вымышленный союз")
    assert entries["1"].mark_kind == "extremist"
    # What a court liquidated is footnoted as liquidated (07 §6).
    assert entries["2"].mark_kind == "liquidated"
    assert entries["3"].in_force is False
    assert entries["4"].names == ("Организация «Третий пример»", "Третий пример")
    assert entries["4"].mark_kind == "extremist"
    assert entries["5"].names == ("Движение «Пятый пример»", "Пятый пример", "Пятёрка")
    for entry in entries.values():
        assert all("суд" not in name and "2010" not in name for name in entry.names), entry


def test_an_ordered_list_without_numbers_is_read_by_place() -> None:
    page = (
        "<ol><li>Меню</li></ol><ol start='1'>"
        "<li>Объединение «Первое вымышленное»</li><li>Объединение «Второе вымышленное»</li>"
        "<li>Объединение «Третье вымышленное»</li><li>Объединение «Четвёртое вымышленное»</li></ol>"
    )
    items = reg.numbered_items(reg.read_page(page.encode()))
    assert [number for number, _ in items] == ["1", "2", "3", "4"]
    assert items[1][1] == "Объединение «Второе вымышленное»"


def test_a_table_with_a_column_of_numbers_is_read() -> None:
    rows = "".join(f"<tr><td>{n}.</td><td>Объединение «Вымышленное {n}»</td></tr>" for n in range(1, 5))
    items = reg.numbered_items(reg.read_page(f"<table>{rows}</table>".encode("cp1251")))
    assert items == [(str(n), f"Объединение «Вымышленное {n}»") for n in range(1, 5)]


def test_the_organisations_page_is_fetched_through_the_injected_transport() -> None:
    source = reg.source_of("extremist_orgs")
    get, post, calls = _server({source.url: ORGANISATIONS_PAGE.encode()})

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert snapshot.register == "extremist_orgs"
    assert snapshot.entries_read == 5 and len(snapshot.in_force) == 4
    assert len(snapshot.content_sha256) == 64
    [(method, url, kwargs)] = calls
    assert (method, url) == ("GET", source.url)
    assert kwargs["max_bytes"] == source.page_max_bytes and kwargs["timeout"] == source.timeout


# --- the federal list of extremist materials: an export the page links to ----------------------

MATERIALS_ROWS = [
    ["№", "Наименование материала", "Дата включения"],
    ["1", "Информационный материал – книга «Вымышленная книга о примерах» автора Н., размещённая на https://bad.example.invalid/book", "01.02.2020"],
    ["2", "Исключён решением суда от 03.04.2021", ""],
    ["3", "Листовка «Обращение»", "05.06.2022"],
    ["4", "Видеоролик «Вымышленный ролик про пример» на https://vk.com/club_example и https://vk.com", "07.08.2023"],
    ["5", "Интернет-ресурс https://www.whole-site.invalid/", "09.10.2024"],
]


def _materials_page(*links: str) -> bytes:
    anchors = "".join(f'<a href="{link}">выгрузка</a>' for link in links)
    return f"<html><body><h1>Федеральный список</h1>{anchors}</body></html>".encode()


def test_the_federal_list_keeps_titles_and_addresses_only() -> None:
    """A title is a ban for gate Q3(b) and never a query; a one-word title
    would ban the word, so it is not kept; an address excludes what it names."""

    entries, notes = reg.material_entries(MATERIALS_ROWS)
    by_ref = {entry.entry_ref: entry for entry in entries}

    assert sorted(by_ref, key=int) == ["1", "2", "3", "4", "5"]
    assert all(entry.entity_kind == ENTITY_TITLE for entry in entries)
    assert by_ref["1"].names == ("Вымышленная книга о примерах",)
    assert [(a.kind, a.address) for a in by_ref["1"].addresses] == [(URL_PREFIX, "bad.example.invalid/book")]
    assert by_ref["2"].in_force is False
    assert by_ref["3"].names == () and by_ref["3"].in_force is True
    assert [(a.kind, a.address) for a in by_ref["4"].addresses] == [(URL_PREFIX, "vk.com/club_example")]
    assert [(a.kind, a.address) for a in by_ref["5"].addresses] == [(DOMAIN, "whole-site.invalid")]
    assert notes == {"short_titles": 1, "platform_hosts": 1}


def test_the_csv_export_is_followed_on_the_same_host_and_read_in_cp1251() -> None:
    source = reg.source_of("extremist_materials")
    exported = "\r\n".join(";".join(f'"{cell}"' for cell in row) for row in MATERIALS_ROWS).encode("cp1251")
    link = "https://minjust.gov.ru/uploads/extremist-materials.csv"
    get, post, calls = _server(
        {
            source.url: _materials_page("https://elsewhere.example/list.csv", "http://minjust.gov.ru/list.csv", "/uploads/extremist-materials.csv"),
            link: exported,
        }
    )

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert snapshot.source_url == link
    assert [url for _, url, _ in calls] == [source.url, link]
    assert calls[1][2]["max_bytes"] == source.file_max_bytes
    assert len(snapshot.entries) == 5 and len(snapshot.in_force) == 4
    assert dict(snapshot.notes) == {"short_titles": 1, "platform_hosts": 1}


def test_the_docx_export_is_read_from_its_table() -> None:
    source = reg.source_of("extremist_materials")
    link = "https://minjust.gov.ru/uploads/list.docx"
    get, post, _ = _server({source.url: _materials_page(link), link: docx(MATERIALS_ROWS, paragraphs=("Федеральный список",))})

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert [entry.entry_ref for entry in snapshot.entries] == ["1", "2", "3", "4", "5"]
    assert snapshot.entries[0].names == ("Вымышленная книга о примерах",)


def test_a_page_without_an_export_on_its_own_host_is_refused() -> None:
    source = reg.source_of("extremist_materials")
    get, post, calls = _server({source.url: _materials_page("https://mirror.example/list.csv", "http://minjust.gov.ru/list.csv")})

    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)

    assert refused.value.code == reg.CODE_NO_LINK
    assert [url for _, url, _ in calls] == [source.url]


# --- the registry API: foreign agents and undesirable organisations ---------------------------

AGENTS_INFO = {
    "id": "39b95df9-9a68-6b6d-e1e3-e6388507067e",
    "name": "Реестр иностранных агентов",
    "lastUpdate": "2026-10-02T17:00:00",
    "fields": [
        {"name": "field_1_s", "title": "№ п/п"},
        {"name": "field_2_s", "title": "Полное наименование / ФИО"},
        {"name": "field_3_s", "title": "ИНН"},
        {"name": "field_4_s", "title": "СНИЛС"},
        {"name": "field_5_s", "title": "Дата рождения"},
        {"name": "field_6_s", "title": "Доменное имя информационного ресурса"},
        {"name": "field_7_s", "title": "Дата принятия решения о включении"},
        {"name": "field_8_s", "title": "Дата принятия решения об исключении"},
        {"name": "field_9_s", "title": "Вид иностранного агента"},
        {"name": "field_10_s", "title": "Банковские реквизиты"},
        {"name": "field_11_s", "title": "Адрес"},
    ],
}

# Synthetic personal data the client must never keep.
SECRET_TIN = "998877665544"
SECRET_SNILS = "112-233-445 95"
SECRET_BIRTH = "13.12.1977"
SECRET_ACCOUNT = "40817810570000123456"
SECRET_ADDRESS = "ул. Вымышленная, д. 1"

AGENT_ROWS = [
    {
        "id": 101,
        "field_1_s": "1",
        "field_2_s": "Вымышленный Пётр Петрович",
        "field_3_s": SECRET_TIN,
        "field_4_s": SECRET_SNILS,
        "field_5_s": SECRET_BIRTH,
        "field_6_s": "https://www.youtube.com/@petrov_example, petrov-example.invalid",
        "field_7_s": "01.02.2024",
        "field_9_s": "Физическое лицо",
        "field_10_s": SECRET_ACCOUNT,
        "field_11_s": SECRET_ADDRESS,
    },
    {
        "id": 102,
        "field_1_s": "2",
        "field_2_s": "АНО «Вымышленный центр»",
        "field_3_s": "7700000000",
        "field_6_s": "",
        "field_7_s": "2023-04-03T00:00:00",
        "field_8_s": "05.06.2025",
        "field_9_s": "Юридическое лицо",
    },
    {
        "id": 103,
        "field_1_s": "3",
        "field_2_s": "Вымышленное СМИ «Пример»",
        "field_6_s": "primer-media.invalid; t.me/primer_media_example",
        "field_7_s": "07.08.2025",
        "field_9_s": "Информационный ресурс (СМИ)",
    },
]


def _api(rows: list[dict], info: dict, *, page_size: int = 2, total: int | None = None, ignore_offset: bool = False):
    source = reg.source_of("foreign_agents")

    def values(body: bytes) -> bytes:
        query = json.loads(body)
        offset = 0 if ignore_offset else query["offset"]
        page = rows[offset : offset + page_size]
        return json.dumps({"content": page, "totalElements": len(rows) if total is None else total}, ensure_ascii=False).encode()

    return source, _server({f"{source.url}/info": json.dumps(info, ensure_ascii=False).encode(), f"{source.url}/values": values})


def test_the_api_is_read_page_by_page_and_only_its_named_columns() -> None:
    """07 §7.2: the name, the dates of inclusion and exclusion, the kind and
    the domains -- and no TIN, SNILS, date of birth, bank details or address,
    which the register carries in columns of their own."""

    source, (get, post, calls) = _api(AGENT_ROWS, AGENTS_INFO)

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert [(method, url) for method, url, _ in calls] == [
        ("GET", f"{source.url}/info"),
        ("POST", f"{source.url}/values"),
        ("POST", f"{source.url}/values"),
    ]
    assert snapshot.entries_read == 3 and len(snapshot.in_force) == 2
    assert snapshot.source_updated_at == "2026-10-02"
    person, organisation, media = snapshot.entries
    assert person.entity_kind == ENTITY_PERSON
    assert person.names == ("Вымышленный Пётр Петрович", "Пётр Вымышленный")
    assert person.included_on == "2024-02-01" and person.excluded_on is None
    assert [(a.kind, a.address) for a in person.addresses] == [
        (URL_PREFIX, "youtube.com/@petrov_example"),
        (DOMAIN, "petrov-example.invalid"),
    ]
    assert organisation.in_force is False and organisation.excluded_on == "2025-06-05"
    assert organisation.included_on == "2023-04-03"
    assert media.entity_kind == "resource"
    assert all(entry.mark_kind == "foreign_agent" for entry in snapshot.entries)
    shown = repr(snapshot)
    for secret in (SECRET_TIN, SECRET_SNILS, SECRET_BIRTH, SECRET_ACCOUNT, SECRET_ADDRESS, "7700000000"):
        assert secret not in shown, secret


def test_a_page_short_of_the_announced_total_is_refused() -> None:
    source, (get, post, _) = _api(AGENT_ROWS, AGENTS_INFO, total=10)
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)
    assert refused.value.code == reg.CODE_PARSE


def test_a_registry_that_ignores_the_offset_is_refused() -> None:
    source, (get, post, _) = _api(AGENT_ROWS, AGENTS_INFO, page_size=1, total=None, ignore_offset=True)
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)
    assert refused.value.code == reg.CODE_PARSE


def test_columns_are_found_by_their_titles_when_the_ids_moved() -> None:
    """Appendix В names `field_2_s` and `field_6_s`; a registry that renumbers
    its columns is read by the titles of its description."""

    moved = [{"id": row["id"], "field_20_s": row["field_2_s"], "field_60_s": row.get("field_6_s", "")} for row in AGENT_ROWS]
    info = {"fields": {"field_20_s": "ФИО / наименование", "field_60_s": "Сайт (доменное имя)"}}
    source, (get, post, _) = _api(moved, info)

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert [entry.names[0] for entry in snapshot.entries] == [row["field_2_s"] for row in AGENT_ROWS]
    assert snapshot.entries[0].addresses


def test_a_registry_without_a_column_of_names_is_not_this_register() -> None:
    rows = [{"id": 1, "field_3_s": SECRET_TIN}]
    source, (get, post, _) = _api(rows, {"fields": [{"name": "field_3_s", "title": "ИНН"}]})
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)
    assert refused.value.code == reg.CODE_FORMAT


# --- the Bank of Russia's warning list --------------------------------------------------------

WARNING_ROWS = [
    ["Список компаний с выявленными признаками нелегальной деятельности", "", ""],
    ["№", "Наименование", "Адрес сайта"],
    ["17", "ООО «Вымышленная пирамида»", "pyramid.example.invalid, https://second.example.invalid/promo"],
    ["18", "ИП Вымышленный", ""],
    ["19", "Проект «Пример»", "https://vk.com/pyramid_example"],
]


def test_the_warning_list_is_read_from_its_workbook() -> None:
    source = reg.source_of("cbr_warning")
    link = "https://www.cbr.ru/Queries/UniDbQuery/DownloadExcel/123"
    get, post, calls = _server({source.url: f'<a href="{link}">Excel</a>'.encode(), link: xlsx(WARNING_ROWS)})

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert [url for _, url, _ in calls] == [source.url, link]
    assert [entry.entry_ref for entry in snapshot.entries] == ["17", "18", "19"]
    assert [(a.kind, a.address) for a in snapshot.entries[0].addresses] == [
        (DOMAIN, "pyramid.example.invalid"),
        (URL_PREFIX, "second.example.invalid/promo"),
    ]
    assert snapshot.entries[2].addresses[0].address == "vk.com/pyramid_example"
    assert dict(snapshot.notes) == {"rows_without_site": 1}


def test_inline_strings_read_the_same() -> None:
    assert reg.xlsx_rows(xlsx(WARNING_ROWS, shared=False)) == reg.xlsx_rows(xlsx(WARNING_ROWS))


def test_without_a_workbook_the_warning_list_is_read_from_the_page_table() -> None:
    source = reg.source_of("cbr_warning")
    table = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in WARNING_ROWS[1:])
    get, post, _ = _server({source.url: f"<table>{table}</table>".encode()})

    snapshot = reg.fetch_register(source, get=get, post=post)

    assert [entry.entry_ref for entry in snapshot.entries] == ["17", "18", "19"]
    assert snapshot.source_url == source.url


def test_a_table_without_a_column_of_sites_is_not_the_warning_list() -> None:
    with pytest.raises(reg.RegistryError) as refused:
        reg.warning_entries([["№", "Наименование"], ["1", "ООО «Пример»"]])
    assert refused.value.code == reg.CODE_FORMAT


# --- archives and XML: bombs are refusals -----------------------------------------------------


def _warning_source(payload: bytes):
    source = reg.source_of("cbr_warning")
    link = "https://www.cbr.ru/list.xlsx"
    get, post, _ = _server({source.url: f'<a href="{link}">x</a>'.encode(), link: payload})
    return source, get, post


def _refusal(payload: bytes) -> str:
    source, get, post = _warning_source(payload)
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)
    return refused.value.code


def test_a_billion_laughs_in_the_shared_strings_is_refused() -> None:
    """T2-XML of `08`: entity expansion and a DTD are refused, never parsed."""

    assert _refusal(xlsx(WARNING_ROWS, shared_strings=LAUGHS)) == reg.CODE_XML


def test_an_external_entity_in_a_document_is_refused() -> None:
    document = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY ext SYSTEM "file:///etc/passwd">]>'
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>&ext;</w:t></w:r></w:p></w:body></w:document>'
    )
    with pytest.raises(Exception) as refused:
        reg.docx_rows(_zip({"word/document.xml": document}))
    assert type(refused.value).__module__.startswith("defusedxml")


def test_an_archive_of_too_many_parts_is_refused() -> None:
    parts = {f"xl/padding/{n}.xml": "<x/>" for n in range(reg.ZIP_MAX_MEMBERS + 1)}
    assert _refusal(_zip(parts)) == reg.CODE_ARCHIVE


def test_a_part_that_inflates_past_the_ratio_is_refused() -> None:
    """A part that declares a hundred times its packed size is a bomb, refused
    before a byte of it is inflated."""

    payload = xlsx(WARNING_ROWS)
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as original, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bomb:
        for info in original.infolist():
            content = original.read(info.filename)
            if info.filename == "xl/worksheets/list.xml":
                content = content.replace(b"<sheetData>", b"<sheetData>" + b" " * (4 * 2**20))
            bomb.writestr(info.filename, content)
    assert _refusal(buffer.getvalue()) == reg.CODE_ARCHIVE


def test_a_part_past_its_ceiling_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reg, "ZIP_MAX_PART_BYTES", 64)
    assert _refusal(xlsx(WARNING_ROWS, shared=False)) == reg.CODE_ARCHIVE


def test_what_is_not_an_archive_is_refused() -> None:
    assert _refusal(b"PK\x03\x04 not really a zip") == reg.CODE_ARCHIVE


# --- what goes wrong outside ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (HTTPError("https://minjust.gov.ru/", 503, "Service Unavailable", {}, None), reg.CODE_HTTP),
        (URLError(ssl.SSLCertVerificationError("certificate verify failed")), reg.CODE_TLS),
        (URLError(ConnectionRefusedError("refused")), reg.CODE_FETCH),
        (TimeoutError("timed out"), reg.CODE_FETCH),
        (ResponseTooLarge("past the limit"), reg.CODE_TOO_LARGE),
    ],
)
def test_a_failure_of_the_outside_is_a_code(failure: Exception, code: str) -> None:
    source = reg.source_of("extremist_orgs")
    get, post, _ = _server({source.url: failure})
    with pytest.raises(reg.RegistryError) as refused:
        reg.fetch_register(source, get=get, post=post)
    assert refused.value.code == code


def test_a_defect_of_the_client_is_not_disguised_as_the_sources() -> None:
    """Only the outside is a `RegistryError`; a bug of this module propagates
    as itself, and the job counts it as a defect (`app/discovery/job.py`)."""

    source = reg.source_of("extremist_orgs")
    get, post, _ = _server({source.url: KeyError("a bug")})
    with pytest.raises(KeyError):
        reg.fetch_register(source, get=get, post=post)
