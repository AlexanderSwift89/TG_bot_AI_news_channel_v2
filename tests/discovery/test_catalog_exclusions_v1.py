"""«Исключить сайт» in the test mode, the moderator's posts, and what the window says of them (G-S2 P-5, decision 6).

Finding P-5 of the red team of gate G-S2 (role 2). The window «Каталог
источников» told the moderator «С исключённого сайта и его поддоменов для темы
ничего не загружается, и его новости не попадают в выпуски» and «Сайты, откуда
сервис берёт новости темы». Until `live` (wave 4, R-D27) the only mode a
moderator has the window in is the shadow, where the posts are made by v1 --
`RSS_URLS` or the owner's «Источники дня», and GNews -- which never reads the
catalogue nor its exclusions.

The decision taken (texts of wave 2, item 2 (a)): v1 stays as it is -- the
catalogue and its exclusions act on the selection the service will show for
comparison -- and the window says so: a line of the test mode, a lede and a
lede of the excluded sites that promise nothing of the issues. A site the
owner excluded and one whose publisher refused get their own chips
(«Исключён вами», «Издатель отказался») instead of «Не прошёл проверку … через
неделю».
"""

from __future__ import annotations

import re

import pytest

from app.api.serializers import catalog_view
from app.config import Settings
from app.discovery import catalog as cat
from app.discovery import modes, publishers
from app.models import RawNewsItem
from app.service import AINewsService
from app.time_utils import utc_now_naive
from tests import _frontend as fe
from tests._topic_policy import discovery_service
from tests.discovery.test_catalog import BUILDER, SLUG, _quiet, world  # noqa: F401
from tests.discovery.test_planner import housing_fields, in_force
from tests.test_catalog_console_ui import OPEN, catalogue, source
from tests.test_catalog_console_ui import _run as run_window
from tests.test_catalog_console_ui import answer as window_answer
from tests.test_owner_source_feeds import _moderator

SPAM = "spam.example.test"
FEED = f"https://{SPAM}/rss"
RUBRIC = "mortgage_housing"


class _Sources:
    def __init__(self) -> None:
        self.fetch_warnings: list[str] = []

    def fetch_rss(self, urls):
        self.fetch_warnings = []
        now = utc_now_naive()
        return [
            RawNewsItem(source_name=SPAM, title=f"Ипотека: реклама застройщика {index}", url=f"https://{SPAM}/ad/{index}",
                        language="ru", published_at=now)
            for index in range(1, 6)
        ]

    def fetch_gnews(self, api_key, query=None):
        self.fetch_warnings = []
        return []


@pytest.fixture()
def service(settings: Settings) -> AINewsService:
    built = discovery_service(settings)
    built.sources = _Sources()
    return built


def _dictionary(language: str) -> dict[str, str]:
    i18n = fe.i18n()
    ru, en = i18n[i18n.index("  ru: {") : i18n.index("  en: {")], i18n[i18n.index("  en: {") :]
    block = ru if language == "ru" else en
    return dict(re.findall(r'^    "(sourceCatalog\.[\w.]+)": "(.*)",$', block, re.M))


# --- v1 in the test mode: as it was ---------------------------------------------------------------


def test_a_site_excluded_in_the_window_leaves_the_moderators_v1_posts_as_they_were(service: AINewsService) -> None:
    """The decision: in the test mode the issues are made as before -- the exclusion acts on the comparison."""

    owner = _moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    service.editorial_for(owner).update_source_feeds([FEED], actor="admin:test")
    in_force(service, owner, housing_fields(), slug=RUBRIC)

    excluded, _left = service.source_catalog.exclude_site(owner, RUBRIC, SPAM, niche=True, actor="moderator:editor.mortgage")
    assert excluded.host == SPAM
    assert SPAM in service.source_catalog.excluded_hosts(owner, RUBRIC)

    draft = service.ingest_from_sources(owner_account_id=owner)

    links = [str(link.get("url") or "") for link in (draft.source_links or [])]
    assert any(SPAM in link for link in links), links


# --- the window says so --------------------------------------------------------------------------


def test_the_window_of_the_test_mode_says_the_issues_are_made_as_before() -> None:
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN + "console.log(JSON.stringify({ summary: texts(catalogSummary) }));\n",
        ANSWER=window_answer(catalogue(), mode="shadow"),
    )
    assert out["summary"][0] == "sourceCatalog.testMode"

    live = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN + "console.log(JSON.stringify({ summary: texts(catalogSummary) }));\n",
        ANSWER=window_answer(catalogue(), mode="live"),
    )
    assert "sourceCatalog.testMode" not in live["summary"]


@pytest.mark.parametrize(("language", "issue"), [("ru", "выпуск"), ("en", "issue")])
def test_the_ledes_promise_nothing_of_the_issues_and_the_test_mode_says_what_they_are(language: str, issue: str) -> None:
    texts = _dictionary(language)
    for key in ("sourceCatalog.lede", "sourceCatalog.excludedLede"):
        assert issue not in texts[key].lower(), (key, texts[key])
    assert issue in texts["sourceCatalog.testMode"].lower()


# --- the chips of an exclusion and a refusal -----------------------------------------------------------


def test_the_catalogue_tells_the_owners_exclusion_and_the_publishers_refusal_apart(world) -> None:  # noqa: F811
    _quiet(world)
    world.add(BUILDER)
    world.add("city-news.example.test")
    world.desk.exclude_site(world.owner, SLUG, "city-news.example.test", niche=False, actor="moderator:test")
    publishers.refuse_publisher(world.service, BUILDER, actor="admin:test", note="письмо издателя")

    data = {row["host"]: row for row in catalog_view(world.desk.view(world.owner, SLUG))["sources"]}

    assert (data[BUILDER]["state"], data[BUILDER]["refusal"]) == (cat.STATE_REFUSED, "publisher")
    assert (data["city-news.example.test"]["error"], data["city-news.example.test"]["refusal"]) == (cat.ERROR_SITE_EXCLUDED, "owner")


def test_a_site_of_another_manual_entry_is_no_publishers_refusal(world) -> None:  # noqa: F811
    _quiet(world)
    world.add(BUILDER)
    moment = utc_now_naive().isoformat()
    with world.service.db.lock:
        world.service.db.conn.execute(
            "INSERT INTO policy_denylist(address, kind, register, entry_name, status, added_at, added_by) "
            "VALUES(?, 'domain', 'manual', 'administrator', 'active', ?, 'admin:test')",
            (BUILDER, moment),
        )
        world.service.db.conn.execute(
            "UPDATE owner_sources SET state = 'refused', error = 'excluded_address' WHERE host = ?", (BUILDER,)
        )
        world.service.db.conn.commit()

    view = world.desk.view(world.owner, SLUG)

    assert view.publisher_refused == frozenset()


def test_the_window_gives_an_exclusion_and_a_refusal_their_own_chips_and_lines() -> None:
    mine = source(30, cat.STATE_REFUSED, host="mine.example.test", error=cat.ERROR_SITE_EXCLUDED)
    theirs = source(31, cat.STATE_REFUSED, host="theirs.example.test", error="excluded_address", next_check_at="2026-10-19T08:00:00")
    data = catalogue(sources=(mine, theirs))
    data["sources"][0]["refusal"] = "owner"
    data["sources"][1]["refusal"] = "publisher"
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN
        + """
console.log(JSON.stringify({
  chips: walk(catalogOut).filter((node) => node.className.startsWith("md-chip")).map((node) => node.textContent),
  lines: rows(catalogOut).map((row) => texts(row)[3]),
}));
""",
        ANSWER=window_answer(data),
    )
    assert out["chips"] == ["sourceCatalog.chip.ownerExcluded", "sourceCatalog.chip.publisherRefused"]
    assert out["lines"] == ["sourceCatalog.outSiteExcluded", "sourceCatalog.outPublisher"]
