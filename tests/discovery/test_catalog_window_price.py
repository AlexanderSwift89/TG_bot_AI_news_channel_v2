"""The price of a build in the window «Каталог источников» (R-D48; G-S2, decision 3 of the texts of wave 2).

The owner's decision R-D48: the price is transparent -- a moderator sees what a
step costs even while the platform pays. The window said the rebuild's price
alone: the first build started by itself and showed none, «Поиск сайтов стоит
не больше N ₽» named one part of three, and «Пересборок сегодня» counted the
first build too. By the contract of the bookkeeping of the builds (w2-fix-money,
G-S2 F-2) -- `build.awaiting_confirmation`, `build.price_rub`, `rebuild.kind`,
a first build confirmed through the same `POST …/rebuild` with `price_rub`:

- in `live` the first build waits for its owner to confirm its price: the
  catalogue is `awaiting`, the window says so and offers «Собрать каталог — до
  N ₽»; a price that rose after a confirmation is confirmed again;
- in the test mode the first build's price is shown though the platform starts
  it by itself and pays;
- a price is an upper bound, said with its parts -- the search, Wordstat, the
  plan's model -- and its payer; a build under way says the price it may spend;
- the counter is «Сборок сегодня».
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.serializers import catalog_view
from app.discovery import catalog as cat
from app.discovery import modes
from app.discovery.catalog import RebuildOffer
from tests._topic_policy import add_moderator, discovery_service
from tests.discovery.test_catalog import NOW, SLUG, world  # noqa: F401
from tests.discovery.test_catalog_exclusions_v1 import _dictionary
from tests.discovery.test_planner import in_force
from tests.test_catalog_console_ui import OPEN, build, catalogue
from tests.test_catalog_console_ui import _run as run_window
from tests.test_catalog_console_ui import answer as window_answer


def _offer(available: bool, reason: str | None, price: int | None, *, kind: str) -> SimpleNamespace:
    """A rebuild's offer as the bookkeeping of the builds makes it, its `kind` included (G-S2 F-2)."""

    offer = RebuildOffer(available, reason, price, 0, 2)
    return SimpleNamespace(
        available=offer.available, reason=offer.reason, price_micros=offer.price_micros, price_rub=offer.price_rub,
        used=offer.used, limit=offer.limit, kind=kind,
    )


# --- the service ----------------------------------------------------------------------------------


def test_a_build_waiting_for_its_owners_price_is_awaiting_and_says_its_price(world) -> None:  # noqa: F811
    record = cat.BuildRecord(
        build=1, reason=cat.BUILD_INITIAL, brief_version=1, requested_at=NOW.isoformat(), requested_by="system:catalog",
        search=cat.SEARCH_AWAITING, price_micros=1_410_000,
    )
    assert world.desk._store_record(world.owner, SLUG, record, actor="test", expected=None)

    view = world.desk.view(world.owner, SLUG)
    assert view.state == cat.CATALOG_AWAITING
    data = catalog_view(view)
    assert (data["build"]["awaiting_confirmation"], data["build"]["price_rub"]) == (True, "1.41")


@pytest.mark.parametrize(("mode", "state"), [(modes.MODE_LIVE, cat.CATALOG_AWAITING), (modes.MODE_SHADOW, cat.CATALOG_BUILDING)])
def test_the_first_build_awaits_its_price_in_live_and_starts_by_itself_in_the_test_mode(settings, mode: str, state: str) -> None:
    service = discovery_service(settings, discovery_live_enabled=True)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, mode, by="test")
    in_force(service, owner, slug=SLUG)
    assert service.source_catalog.build_record(owner, SLUG) is None

    assert service.source_catalog.state(owner, SLUG) == state


def test_the_offers_kind_reaches_the_window() -> None:
    view = cat.CatalogView(
        account_id="acc-1", topic_slug=SLUG, state=cat.CATALOG_AWAITING, allowed=True, official_only=False, brief_version=1,
        build=None, sources=(), excluded=(), additions_used=0, additions_limit=10,
        rebuild=_offer(True, None, 1_410_000, kind="initial"),
    )

    assert catalog_view(view)["rebuild"] == {"available": True, "reason": None, "price_rub": "1.41", "kind": "initial"}


# --- the window -----------------------------------------------------------------------------------


def _shown(data: dict, mode: str) -> dict:
    return run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\n' + OPEN
        + """
console.log(JSON.stringify({
  summary: texts(catalogSummary), text: catalogRebuildText.textContent, button: catalogRebuildBtn.textContent,
  hidden: catalogRebuildBtn.classList.contains("hidden"), progress: !catalogProgress.classList.contains("hidden"),
  timers: timers.length,
}));
""",
        ANSWER=window_answer(data, mode=mode),
    )


def test_the_first_build_in_live_waits_for_its_price_and_goes_once_confirmed() -> None:
    data = catalogue(state=cat.CATALOG_AWAITING, record=None)
    data["rebuild"] = {"available": True, "reason": None, "price_rub": "1.41", "kind": "initial"}
    started = catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE, price_micros=1_410_000, found=None))
    out = run_window(
        'answers["GET " + PATH] = @@ANSWER@@;\nanswers["POST " + PATH + "/rebuild"] = { catalog: @@STARTED@@ };\n' + OPEN
        + """
const shown = { summary: texts(catalogSummary), text: catalogRebuildText.textContent, button: catalogRebuildBtn.textContent,
  progress: !catalogProgress.classList.contains("hidden"), timers: timers.length };
window.confirm = (text) => { seen.confirms.push(text); return true; };
catalogRebuildBtn.click();
await tick();
console.log(JSON.stringify({ shown, confirms: seen.confirms, status: catalogStatus.textContent,
  sent: seen.requests.filter(([method]) => method === "POST").map(([, url, body]) => [url, body]),
  after: texts(catalogSummary) }));
""",
        ANSWER=window_answer(data, mode="live"),
        STARTED=started,
    )
    shown = out["shown"]
    assert shown["summary"][0] == "sourceCatalog.awaiting"
    assert shown["progress"] is False and shown["timers"] == 0
    assert shown["text"] == (
        'sourceCatalog.firstBuildAvailable {"price":"1,41"} sourceCatalog.rebuildPayerOwner sourceCatalog.priceParts'
    )
    assert shown["button"] == 'sourceCatalog.firstBuildButton {"price":"1,41"}'
    assert out["confirms"] == ['sourceCatalog.firstBuildConfirm {"price":"1,41"}']
    assert out["sent"] == [["/api/moderation/discovery/catalog/housing/rebuild", {"price_rub": "1.41"}]]
    assert out["status"] == "sourceCatalog.firstBuildStarted"
    # Under way, the build says the most it may spend.
    assert 'sourceCatalog.buildPrice {"price":"1,41"}' in out["after"]


def test_the_first_build_of_the_test_mode_shows_its_price_though_the_platform_starts_and_pays_it() -> None:
    data = catalogue(state=cat.CATALOG_BUILDING, record=None)
    data["rebuild"] = {"available": False, "reason": cat.REBUILD_FIRST_PENDING, "price_rub": "1.41", "kind": "initial"}

    out = _shown(data, "shadow")

    assert out["text"] == (
        'sourceCatalog.firstBuildPendingPrice {"price":"1,41"} sourceCatalog.rebuildPayerPlatform sourceCatalog.priceParts'
    )
    assert out["hidden"] is True
    assert "sourceCatalog.stageStarting" in out["summary"]


def test_a_price_that_rose_after_the_confirmation_is_confirmed_again() -> None:
    data = catalogue(
        state=cat.CATALOG_AWAITING,
        record=build(cat.SEARCH_AWAITING, build=2, reason=cat.BUILD_REBUILD, note="price_changed", price_micros=1_410_000, found=None),
    )
    data["rebuild"] = {"available": True, "reason": None, "price_rub": "1.62", "kind": "rebuild"}

    out = _shown(data, "live")

    assert out["text"].startswith('sourceCatalog.priceChanged {"price":"1,62"}')
    assert out["button"] == 'sourceCatalog.rebuildButton {"price":"1,62"}'


def test_a_build_under_way_says_its_price_and_a_search_going_out_says_so() -> None:
    sending = catalogue(state=cat.CATALOG_BUILDING, record=build("sending", price_micros=980_000, found=None))

    out = _shown(sending, "shadow")

    assert "sourceCatalog.stageSearchSending" in out["summary"]
    assert 'sourceCatalog.buildPrice {"price":"0,98"}' in out["summary"]
    assert out["progress"] is True


def test_a_build_whose_price_cannot_be_worked_out_waits_with_its_reason() -> None:
    data = catalogue(state=cat.CATALOG_WAITING, record=build(cat.SEARCH_DUE, note="price_unknown", found=None))

    out = _shown(data, "shadow")

    assert out["summary"][1] == 'sourceCatalog.wait.price_unknown {"limit":2}'


@pytest.mark.parametrize(("language", "word"), [("ru", "Сборок сегодня"), ("en", "Builds today")])
def test_the_counter_counts_the_builds_the_first_one_too(language: str, word: str) -> None:
    texts = _dictionary(language)
    for key in ("sourceCatalog.rebuildAvailable", "sourceCatalog.rebuildAvailableFree"):
        assert word in texts[key], key
    # The price's parts: the search, Wordstat and the plan's model.
    parts = texts["sourceCatalog.priceParts"]
    assert "Wordstat" in parts and "16" in parts and ("модели" in parts or "model" in parts)
