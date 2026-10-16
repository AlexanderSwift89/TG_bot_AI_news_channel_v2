"""The window «Каталог источников» of a topic in the console (step DS-2.10; change `discovery-retrieval-v1`).

`docs/discovery/12-topic-intake-ux.md` (Б12, Б13, FB-04, FB-07), `docs/design/material-guide.ru.md`;
the routes are step DS-2.8's (`app/api/discovery.py`, `app/discovery/catalog.py`), and the
catalogues below are what `catalog_view` writes, so the window reads the service's own shape.

- **Opened from the card** of a niche or a topic the owner has described in «Тематики»; the
  niche's catalogue is asked for at `%40niche`.
- **The rows**: the name, the address, why the source is there, its state in words, its feed and
  the last entry; «Не подходит» and «Исключить сайт…» on a source of the catalogue, «Вернуть в
  каталог» on one marked «Не подходит» or not found by a rebuild.
- **Text, never markup**: a name, a «why», an address of the open web stay strings; a link is
  an `http`/`https` address alone, in a new tab, `noopener noreferrer`.
- **The build**: «Каталог собирается…» with the sources already checked, asked again every half
  minute while it lasts, never once the window is closed.
- **The owner's actions** go out with the service's body -- the address, the scope of an
  exclusion, the price the window showed; a refused address is said under its field, a spent
  limit by the line of the window, and red is a failure alone.

The scripts run in node over the small fake DOM of `tests/test_discovery_console_ui.py`;
nothing reaches a network.
"""

from __future__ import annotations

import json
import re

from annotated_types import MaxLen

from app.api import errors as api_errors
from app.api.requests import CatalogExcludeRequest, CatalogSourceRequest
from app.api.serializers import catalog_view
from app.discovery import catalog as cat
from app.discovery import fetcher, planner, search_client
from app.discovery.brief import NICHE_SLUG
from app.discovery.catalog import BuildRecord, CatalogSource, CatalogView, RebuildOffer
from tests import _frontend as fe
from tests.test_console_palette import ERROR_MARKS
from tests.test_discovery_console_ui import XSS, _dom

NODE_TIMEOUT = 30
SLUG = "housing"
STAMP = "2026-10-12T08:00:00"
SECTION_START = "// --- the window of a topic's catalogue of sources (step DS-2.10) ---"

DYNAMIC_KEYS = (
    *(f"sourceCatalog.state.{state}" for state in (*cat.MEMBER_STATES, *cat.PENDING_STATES, "refused", "unreachable", "rejected", "superseded")),
    *(f"sourceCatalog.wait.{key}" for key in (
        "platform_limit", "month_limit", "fx_missing", "search_limit", "build_limit", "not_configured", "registers_stale",
        "topic", "held", "off", "other",
    )),
    *(f"sourceCatalog.chip.{key}" for key in ("ownerExcluded", "publisherRefused")),
    "sourceCatalog.wait.price_unknown",
    *(f"sourceCatalog.rebuildReason.{reason}" for reason in (
        cat.REBUILD_UNCHANGED, cat.REBUILD_IN_PROGRESS, cat.REBUILD_FIRST_PENDING, cat.REBUILD_LIMIT, cat.REBUILD_NO_PRICE,
        cat.REBUILD_TOPIC_NOT_ALLOWED, cat.REBUILD_OFF, "other",
    )),
    *(f"sourceCatalog.scope.{scope}" for scope in ("topic", "niche")),
)


def _j(value) -> str:
    """JSON as the harness's `t()` writes its values: `JSON.stringify`, no spaces."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# --- the catalogue, as the service writes it ---------------------------------------------------


def source(
    source_id: int,
    state: str,
    *,
    host: str,
    url: str | None = None,
    origin: str = cat.ORIGIN_SEARCH,
    title: str | None = None,
    why: dict | None = None,
    tier: int | None = None,
    language: str | None = None,
    feed: tuple[str, str, str | None, str | None] | None = None,
    error: str | None = None,
    next_check_at: str | None = None,
    kind: str = cat.KIND_CATALOG,
    slug: str = SLUG,
) -> CatalogSource:
    feed_url, feed_kind, feed_status, last_entry = feed or (None, None, None, None)
    return CatalogSource(
        id=source_id, account_id="acc-1", topic_slug=slug, url=url or f"https://{host}/", host=host, kind=kind,
        state=state, origin=origin, title=title, why=why if why is not None else {"code": origin}, tier=tier,
        language=language, feed_url=feed_url, feed_kind=feed_kind, feed_status=feed_status,
        feed_last_entry_at=last_entry, brief_version=1, checked_at=STAMP, next_check_at=next_check_at, failures=0,
        error=error, added_at=STAMP, added_by="system:catalog", updated_at=STAMP, updated_by=None,
    )


def excluded(source_id: int, host: str, *, niche: bool = False) -> CatalogSource:
    return source(
        source_id, cat.STATE_EXCLUDED, host=host, url=host, origin=cat.ORIGIN_OWNER, kind=cat.KIND_EXCLUDED,
        slug=NICHE_SLUG if niche else SLUG,
    )


def build(search: str = cat.SEARCH_DONE, **changes) -> BuildRecord:
    values = {
        "build": 1, "reason": cat.BUILD_INITIAL, "brief_version": 1, "requested_at": STAMP,
        "requested_by": "system:catalog", "search": search, "searched_at": STAMP, "found": 3,
        "done_at": "2026-10-12T09:00:00" if search in (cat.SEARCH_DONE, cat.SEARCH_SKIPPED) else None,
    }
    values.update(changes)
    return BuildRecord(**values)


def catalogue(
    *,
    state: str = cat.CATALOG_READY,
    sources=(),
    excluded_sites=(),
    record: BuildRecord | None = None,
    allowed: bool = True,
    official_only: bool = False,
    additions: tuple[int, int] = (1, 10),
    rebuild: RebuildOffer | None = None,
    slug: str = SLUG,
) -> dict:
    view = CatalogView(
        account_id="acc-1", topic_slug=slug, state=state, allowed=allowed, official_only=official_only,
        brief_version=1, build=record if record is not None else (build() if state == cat.CATALOG_READY else None),
        sources=tuple(sources), excluded=tuple(excluded_sites), additions_used=additions[0],
        additions_limit=additions[1], rebuild=rebuild or RebuildOffer(False, cat.REBUILD_UNCHANGED, None, 0, 2),
    )
    return catalog_view(view)


def answer(data: dict, mode: str = "shadow") -> dict:
    return {"catalog": data, "mode": mode}


BUILDER = source(
    1, cat.STATE_ACTIVE, host="builder.example.test", origin=cat.ORIGIN_BRIEF, title=XSS,
    why={"code": cat.ORIGIN_BRIEF, "ru": XSS, "en": XSS}, tier=1, language="ru",
    feed=("https://builder.example.test/rss", cat.FEED_KIND_ALTERNATE, cat.FEED_STATUS_OK, "2026-10-12T07:30:00"),
)
CITY = source(
    2, cat.STATE_NO_FEED, host="city-news.example.test", url="https://city-news.example.test/auto/",
    why={"code": cat.ORIGIN_SEARCH, "queries": 3, "documents": 7},
)
SILENT = source(
    3, cat.STATE_FAILING, host="silent.example.test", origin=cat.ORIGIN_MODEL, title="Тихий сайт",
    feed=("javascript:alert(1)", cat.FEED_KIND_PATH, cat.FEED_STATUS_SILENT, "2026-09-20T10:00:00"),
)
OWN = source(
    4, cat.STATE_PROBING, host="own.example.test", origin=cat.ORIGIN_OWNER,
    feed=("https://own.example.test/rss", cat.FEED_KIND_PATH, None, None),
)
STRANGE = source(5, cat.STATE_CANDIDATE, host="strange.example.test", url="javascript:alert(1)", origin=cat.ORIGIN_MODEL)
CLOSED = source(6, cat.STATE_REFUSED, host="closed.example.test", error=fetcher.REASON_ROBOTS_DISALLOWED)
REJECTED = source(7, cat.STATE_REJECTED, host="rejected.example.test", title="Отвергнутый")
DOWN = source(8, cat.STATE_UNREACHABLE, host="down.example.test", error=fetcher.REASON_TIMEOUT)
OLD = source(9, cat.STATE_SUPERSEDED, host="old.example.test")
SPAM = excluded(20, "spam.example.test")
ADS = excluded(21, "ads.example.test", niche=True)
EVERYTHING = (BUILDER, CITY, SILENT, OWN, STRANGE, CLOSED, REJECTED, DOWN, OLD)


# --- the harness ---------------------------------------------------------------------------------


def _block() -> str:
    return fe.function_body(fe.script(), "// --- Discovery v2: «Тематики»", "function setReviewStatus(")


def _section() -> str:
    return fe.function_body(fe.script(), SECTION_START, "function bindDiscoveryControls(")


def _dialog() -> str:
    return re.search(r'<dialog[^>]*id="catalogDialog".*?</dialog>', fe.index(), re.S).group(0)


def _harness(body: str, *, language: str = "ru") -> str:
    script = fe.script()
    return (
        _dom()
        # The window's own timers, by hand: a test fires them or sees them cleared.
        + "const timers = [];\nconst cleared = [];\n"
        + "window.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };\n"
        + "window.clearTimeout = (id) => { cleared.push(id); };\n"
        + "const t = (key, params) => (params ? `${key} ${JSON.stringify(params)}` : key);\n"
        + f"let currentLanguage = {json.dumps(language)};\n"
        + "let isAdmin = false;\nlet isModeratorAuthorized = true;\n"
        + "let topicPlanMeta = null;\nlet topicPlanDraft = null;\n"
        + "const seen = { requests: [], toasts: [], failures: [], fieldErrors: [], cleared: [], confirms: [] };\n"
        + "const answers = {};\n"
        + "async function apiFetch(url, options) {\n"
        + "  const method = (options && options.method) || 'GET';\n"
        + "  const body = options && options.body ? JSON.parse(options.body) : null;\n"
        + "  seen.requests.push([method, url, body]);\n"
        + "  let answer = answers[`${method} ${url.split('?')[0]}`];\n"
        + "  if (typeof answer === 'function') answer = answer(body);\n"
        + "  if (answer instanceof Error) throw answer;\n"
        + "  return answer === undefined ? {} : JSON.parse(JSON.stringify(answer));\n"
        + "}\n"
        + "function refusal(code, message, status = 409) { return Object.assign(new Error(message), { code, status }); }\n"
        + "function showToast(text, tone) { seen.toasts.push([text, tone || 'info']); }\n"
        + "function reportLoadFailure(error) { seen.failures.push(error.code || String(error)); }\n"
        + "function setFieldError(input, message) { seen.fieldErrors.push([input.id, message]); }\n"
        + "function clearFieldError(input) { seen.cleared.push(input.id); }\n"
        + "function ownerScopeIsAll() { return false; }\n"
        + "function dateLocale() { return currentLanguage === 'en' ? 'en-GB' : 'ru-RU'; }\n"
        + "function formatPlanStamp(value) { return value ? `stamp(${value})` : ''; }\n"
        + "function topicRowLabel(row) { return row ? row.label_ru : ''; }\n"
        + "function topicsEditable() { return true; }\n"
        + "function renderTopicRows() {}\nfunction renderTopicSchedule() {}\n"
        + "function scheduledWeekdays() { return [0, 1, 2, 3, 4]; }\n"
        + "function uniqueTopicSlug(base) { return base || 'topic'; }\n"
        + "function slugifyTopic(name) { return String(name).toLowerCase().replace(/[^a-z0-9]+/g, '_') || 'topic'; }\n"
        + "const tick = () => new Promise((resolve) => setTimeout(resolve, 0));\n"
        + "const texts = (node) => node.children.map((child) => child.textContent);\n"
        + "const buttons = (node) => walk(node).filter((child) => child.tag === 'button');\n"
        + "const press = (node, label) => buttons(node).find((button) => button.textContent === label).click();\n"
        + "const rows = (list) => list.children.filter((node) => node.className.includes('catalog-item'));\n"
        + "const markup = () => created.filter((node) => node.innerHTMLWrites || ['img', 'script'].includes(node.tag)).length;\n"
        + "const PATH = '/api/moderation/discovery/catalog/housing';\n"
        + fe.function_body(script, "const FIELD_LIMITS", "const CONSOLE_LOGIN_PATTERN")
        + _block()
        # The window's controls, bound as `bootstrap` binds them.
        + "\nbindCatalogControls();\n"
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.log(JSON.stringify({ crash: String(error && error.stack || error) })); });\n"
    )


def _run(body: str, *, language: str = "ru", **values) -> dict:
    for name, value in values.items():
        body = body.replace(f"@@{name}@@", json.dumps(value, ensure_ascii=False))
    assert "@@" not in body
    out = json.loads(fe.run_node(_harness(body, language=language), timeout=NODE_TIMEOUT))
    assert "crash" not in out, out.get("crash")
    return out


# Open the window of a topic and wait for its first read.
OPEN = "openCatalogDialog({ slug: 'housing', labels: { label_ru: 'Жильё', label_en: 'Housing' } });\nawait tick();\n"


def _js_list(name: str) -> list[str]:
    found = re.search(rf"const {name} = \[(.*?)\];", _section(), re.S)
    assert found, name
    return re.findall(r'"([a-z_]+)"', found.group(1))


def _js_set(name: str) -> set[str]:
    found = re.search(rf"const {name} = new Set\(\[(.*?)\]\);", _section(), re.S)
    assert found, name
    return set(re.findall(r'"([a-z_]+)"', found.group(1)))


def _bound(model, field: str) -> int:
    return next(item.max_length for item in model.model_fields[field].metadata if isinstance(item, MaxLen))


def cat_text(address: str) -> str:
    """An address as the window writes it: no scheme, and a site's root as its domain alone."""

    bare = address.split("://", 1)[1]
    return bare[:-1] if bare.index("/") == len(bare) - 1 else bare


# --- the markup and the words ---------------------------------------------------------------------


def test_the_window_is_in_the_document_closed_and_its_fields_hold_the_services_bound() -> None:
    dialog = _dialog()
    assert dialog.startswith('<dialog class="auth-dialog auth-dialog-wide catalog-dialog" id="catalogDialog"')

    def tag(element_id: str) -> str:
        start = dialog.rindex("<", 0, dialog.index(f'id="{element_id}"'))
        return dialog[start : dialog.index(">", start)]

    for element_id in ("catalogBody", "catalogProgress", "catalogOutPanel", "catalogRebuildBtn"):
        assert "hidden" in tag(element_id).split('class="')[1].split('"')[0].split(), element_id
    for element_id, model in (("catalogAddInput", CatalogSourceRequest), ("catalogExcludeInput", CatalogExcludeRequest)):
        assert f'maxlength="{_bound(model, "address")}"' in tag(element_id), element_id
        # A refused address is said under its field: the field sits in a `div`, never in a `<label>`.
        before = dialog[: dialog.index(f'id="{element_id}"')]
        assert before.rfind("<label") < before.rfind("</label>"), element_id
        assert before.rfind('<div class="auth-field"') > before.rfind("</div>"), element_id
    # One filled button, «Добавить»; the row of actions only closes the window.
    assert re.findall(r'<button class="btn approve" id="(\w+)"', dialog) == ["catalogAddBtn"]
    actions = dialog[dialog.index('id="catalogActions"') :]
    assert re.findall(r"<button\b[^>]*>", actions[: actions.index("</div>")]) == [
        '<button class="btn" id="catalogDoneBtn" type="button" data-i18n="topicIntake.close">'
    ]
    # The scope of an exclusion: this topic by default.
    assert 'id="catalogExcludeTopic" value="topic" checked' in dialog
    assert 'id="catalogExcludeNiche" value="niche" />' in dialog


def test_every_label_of_the_window_is_in_both_dictionaries() -> None:
    i18n = fe.i18n()
    ru = i18n[i18n.index("  ru: {") : i18n.index("  en: {")]
    en = i18n[i18n.index("  en: {") :]
    keys = set(re.findall(r't\("(sourceCatalog\.[\w.]+)"', _section())) | set(DYNAMIC_KEYS)
    keys |= set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', _dialog()))
    assert {"sourceCatalog.building", "sourceCatalog.reject", "sourceCatalog.rebuildConfirm", "topicIntake.close"} <= keys
    missing = [key for key in sorted(keys) if f'"{key}"' not in ru or f'"{key}"' not in en]
    assert not missing, missing
    # A static label carries no placeholder: the markup is translated without values.
    for key in re.findall(r'data-i18n="([^"]+)"', _dialog()):
        value = re.search(rf'^    "{re.escape(key)}": "(.*)",$', ru, re.M).group(1)
        assert "{" not in value, key
    # The English dictionary says it in English, with the same placeholders as the Russian one.
    ru_values = dict(re.findall(r'^    "(sourceCatalog\.[\w.]+)": "(.*)",$', ru, re.M))
    en_values = dict(re.findall(r'^    "(sourceCatalog\.[\w.]+)": "(.*)",$', en, re.M))
    assert ru_values.keys() == en_values.keys()
    for key, value in en_values.items():
        assert not re.search(r"[А-Яа-яЁё]", value), key
        assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(re.findall(r"\{(\w+)\}", ru_values[key])), key


def test_the_window_reads_the_words_of_the_catalogue() -> None:
    """The states, the reasons of a rebuild, the waits of a build and the codes of a refusal
    the window names are the service's: a new one there fails here until it is worded."""

    assert _js_list("CATALOG_MEMBER_STATES") == list(cat.MEMBER_STATES)
    assert _js_list("CATALOG_PENDING_STATES") == list(cat.PENDING_STATES)
    states = {value for name, value in vars(cat).items() if name.startswith("STATE_")} - {cat.STATE_EXCLUDED}
    assert set(_js_list("CATALOG_MEMBER_STATES") + _js_list("CATALOG_PENDING_STATES") + _js_list("CATALOG_OUT_STATES")) == states
    reasons = {value for name, value in vars(cat).items() if name.startswith("REBUILD_")}
    assert set(_js_list("CATALOG_REBUILD_REASONS")) == reasons
    notes_block = re.search(r"const CATALOG_WAIT_NOTES = \{(.*?)\};", _section(), re.S).group(1)
    notes = dict(re.findall(r'^\s+(\w+): "(\w+)",$', notes_block, re.M))
    # The notes a build writes itself, and the refusals of the search and the planner it keeps.
    for note in (
        # `budget` of the records before the payer's limits were told apart, and the notes that tell them (G-S2).
        "budget", "platform_limit", "month_limit", "fx_missing",
        "search_limit", "build_limit", "discovery_off", search_client.CODE_NOT_CONFIGURED,
        search_client.CODE_REGISTERS_STALE, search_client.CODE_TOPIC_NOT_ALLOWED, planner.REFUSED_STALE_VERSION,
        planner.REFUSED_HELD_FOR_REVIEW,
    ):
        assert note in notes, note
    assert _js_set("CATALOG_POLICY_ERRORS") == fetcher.POLICY_REASONS - {fetcher.REASON_TOPIC, fetcher.REASON_REGISTERS_STALE}
    assert _js_set("CATALOG_ADDRESS_ERRORS") == fetcher.ADDRESS_REASONS | {
        fetcher.REASON_SCHEME, fetcher.REASON_BAD_URL, fetcher.REASON_CREDENTIALS, fetcher.REASON_PORT,
    }
    codes = {code for _rule, _status, code in api_errors._RULES}
    assert _js_set("CATALOG_ADDRESS_CODES") | _js_set("CATALOG_STALE_CODES") <= codes


def test_every_class_the_window_draws_has_a_rule_and_none_is_red_but_a_failure() -> None:
    css = fe.styles()
    defined = set(re.findall(r"\.([A-Za-z][\w-]*)", css))
    used: set[str] = set()
    for value in re.findall(r'discovery(?:Node|Button)\([^,]+, "([^"]+)"', _section()):
        used.update(value.split())
    for value in re.findall(r'discoveryNode\("[^"]*", `([^`$]+)', _section()):
        used.update(value.split())
    for value in re.findall(r'class="([^"]+)"', _dialog()):
        used.update(value.split())
    # A class chosen by a condition is a string of its own.
    used.update(re.findall(r'"(catalog-[a-z][\w-]*)"', _section()))
    used.update(re.findall(r'"notice (catalog-[a-z][\w-]*)"', _section()))
    assert {"catalog-item", "catalog-link", "catalog-new-tab", "catalog-row", "auth-link", "catalog-error",
            "catalog-line", "catalog-note", "catalog-group-title"} <= used
    assert used <= defined, sorted(used - defined)
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    failures = {".catalog-dialog .provider-hint.is-error", ".catalog-error"}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", stripped):
        names = {part.strip() for part in selectors.split(",")}
        if not any(".catalog-" in name for name in names):
            continue
        if names <= failures:
            assert "--md-sys-color-error" in body
            continue
        assert not any(mark in body for mark in ERROR_MARKS), selectors


def test_the_window_writes_text_never_markup() -> None:
    section = _section()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in section, sink


def test_the_snapshots_carry_the_window() -> None:
    ids = set((fe.ROOT / "tests" / "snapshots" / "console_document_ids.txt").read_text(encoding="utf-8").split())
    keys = set((fe.ROOT / "tests" / "snapshots" / "console_document_i18n_keys.txt").read_text(encoding="utf-8").split())
    dialog_ids = set(re.findall(r'\bid="([^"]+)"', _dialog()))
    assert {"catalogDialog", "catalogAddInput", "catalogExcludeInput", "catalogRebuildBtn"} <= dialog_ids
    assert dialog_ids <= ids, sorted(dialog_ids - ids)
    dialog_keys = {key for key in re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', _dialog()) if key.startswith("sourceCatalog.")}
    assert dialog_keys <= keys, sorted(dialog_keys - keys)


# --- the window in the cabinet -------------------------------------------------------------------


def _version(slug: str, level: str, label: str | None) -> dict:
    return {
        "topic_slug": slug, "level": level, "version": 1, "state": "active", "verdict_current": True,
        "verdict": {"status": "allowed", "category": None, "wait": None, "conditions": [], "decision_id": None},
        "brief": {"label_ru": label, "label_en": "Housing" if label else None, "scope_ru": "", "notes": []},
        "admin_comment": None,
    }


def _cabinet() -> dict:
    return {
        "available": True, "mode": "shadow", "registers_fresh": True, "disputes": [], "dispute_usage": {},
        "niche": {"topic_slug": NICHE_SLUG, "level": "niche", "in_force": 1, "goes_out": True, "versions": 1,
                  "newest": _version(NICHE_SLUG, "niche", None)},
        "topics": [{"topic_slug": SLUG, "level": "topic", "in_force": 1, "goes_out": True, "versions": 1,
                    "newest": _version(SLUG, "topic", XSS)}],
    }


def test_the_window_opens_from_the_card_of_a_described_niche_or_topic() -> None:
    out = _run(
        """
discoveryState = @@STATE@@;
topicPlanMeta = { topics: [{ slug: "housing", label_ru: "Жильё" }, { slug: "cars", label_ru: "Машины" }] };
answers["GET " + PATH] = @@CATALOG@@;
answers["GET /api/moderation/discovery/catalog/%40niche"] = @@NICHE@@;
renderDiscovery();
const actionsOf = (card) => card.children[card.children.length - 1];
const niche = actionsOf(discoveryNiche.children[0]);
const [housing, cars] = discoveryTopics.children.map(actionsOf);
const opener = housing.children[1];
document.activeElement = opener;
opener.click();
await tick();
const topic = { open: catalogDialog.open === true, title: catalogDialogTitle.textContent, focused: catalogDialogTitle.focused,
  body: !catalogBody.classList.contains("hidden"), markup: markup(), pwned: globalThis.pwned || 0 };
closeCatalogDialog();
const closed = { open: catalogDialog.open === true, back: opener.focused };
press(niche, "sourceCatalog.open");
await tick();
console.log(JSON.stringify({
  niche: texts(niche), housing: texts(housing), cars: texts(cars), aria: opener.getAttribute("aria-label"), topic, closed,
  nicheTitle: catalogDialogTitle.textContent, scopeHidden: catalogExcludeScope.classList.contains("hidden"),
  asked: seen.requests.map(([method, url]) => `${method} ${url}`),
}));
""",
        STATE=_cabinet(),
        CATALOG=answer(catalogue(sources=(BUILDER,))),
        NICHE=answer(catalogue(slug=NICHE_SLUG)),
    )
    # A described niche and topic have their catalogue; a rubric without a description has none.
    assert out["niche"] == ["topicIntake.change", "sourceCatalog.open"]
    assert out["housing"] == ["topicIntake.change", "sourceCatalog.open"]
    assert out["cars"] == ["topics.describe"]
    assert out["aria"] == "discovery.actionFor " + _j({"action": "sourceCatalog.open", "title": XSS})
    topic = out["topic"]
    assert topic["open"] is True and topic["body"] is True and topic["focused"] >= 1
    assert topic["title"] == "sourceCatalog.titleTopic " + _j({"label": XSS})
    assert topic["markup"] == 0 and topic["pwned"] == 0
    # Closed, the window gives the focus back to the button that opened it.
    assert out["closed"] == {"open": False, "back": 1}
    assert out["nicheTitle"] == "sourceCatalog.titleNiche"
    # The niche's own window excludes for the whole niche: there is no scope to choose.
    assert out["scopeHidden"] is True
    assert out["asked"] == ["GET /api/moderation/discovery/catalog/housing", "GET /api/moderation/discovery/catalog/%40niche"]


def test_the_window_closes_with_the_cabinet_and_follows_the_language() -> None:
    script = fe.script()
    reload = fe.function_body(script, "async function reloadOwnedViews(", "bootstrap();")
    assert reload.index("closeBriefReview();") < reload.index("closeCatalogDialog();") < reload.index("await loadSurfaceAccounts();")
    rerender = fe.function_body(script, "function rerenderForLanguage(", "function bindCoverFallback(")
    assert "renderCatalogDialog();" in rerender
    assert "bindCatalogControls();" in fe.function_body(script, "function bindDiscoveryControls(", "function setReviewStatus(")
    out = _run(
        "answers['GET ' + PATH] = @@ANSWER@@;\n"
        + "discoveryState = @@STATE@@;\nrenderDiscovery();\n"
        + OPEN
        + """
const before = catalogDialog.open === true;
discoveryState = null;
renderDiscovery();
console.log(JSON.stringify({ before, after: catalogDialog.open === true, context: catalogContext }));
""",
        ANSWER=answer(catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_SENT))),
        STATE=_cabinet(),
    )
    assert out == {"before": True, "after": False, "context": None}


# --- the rows -------------------------------------------------------------------------------------


def test_rows_say_why_their_state_and_feed_and_the_open_web_stays_text() -> None:
    out = _run(
        "answers['GET ' + PATH] = @@ANSWER@@;\n"
        + OPEN
        + """
const links = [catalogSources, catalogOut].flatMap((list) => walk(list).filter((node) => node.tag === "a"))
  .map((node) => [node.attrs.href, node.attrs.rel, node.attrs.target, node.textContent]);
console.log(JSON.stringify({
  groups: catalogSources.children.filter((node) => node.className === "catalog-group-title").map((node) => node.textContent),
  members: rows(catalogSources).map(texts),
  memberActions: rows(catalogSources).map((node) => buttons(node).map((button) => button.textContent)),
  out: rows(catalogOut).map(texts),
  outActions: rows(catalogOut).map((node) => buttons(node).map((button) => [button.textContent, button.disabled])),
  outShown: !catalogOutPanel.classList.contains("hidden"), outState: catalogOutState.textContent,
  excluded: rows(catalogExcluded).map(texts), excludedState: catalogExcludedState.textContent,
  sourcesState: catalogSourcesState.textContent, links, markup: markup(), pwned: globalThis.pwned || 0,
  chips: walk(catalogSources).filter((node) => node.className.startsWith("md-chip")).map((node) => [node.textContent, node.className]),
  ariaReject: buttons(rows(catalogSources)[0])[0].getAttribute("aria-label"),
}));
""",
        ANSWER=answer(catalogue(sources=EVERYTHING, excluded_sites=(SPAM, ADS))),
    )
    assert out["groups"] == ['sourceCatalog.groupMembers {"count":3}', 'sourceCatalog.groupPending {"count":2}']
    assert out["sourcesState"] == 'sourceCatalog.sourcesState {"members":3,"pending":2}'
    builder, city, silent, own, strange = out["members"]
    # A name of the open web is text; the brief's words of «why» too, after the origin and the tier.
    assert builder[0] == XSS + "sourceCatalog.state.active"
    assert builder[1] == "builder.example.test sourceCatalog.newTab · RU"
    assert builder[2] == "sourceCatalog.why " + _j({"text": f"sourceCatalog.whyBrief · sourceCatalog.tier1 · {XSS}"})
    assert builder[3] == 'sourceCatalog.feedOk {"date":"stamp(2026-10-12T07:30:00)"}'
    assert builder[4] == "builder.example.test/rss sourceCatalog.newTab"
    # A site found by the search: its numbers, never a score; a section is its address.
    assert city[0] == "city-news.example.test/auto/sourceCatalog.state.no_feed"
    assert city[2] == "sourceCatalog.why " + _j({"text": "sourceCatalog.whySearch " + _j({"queries": 3, "documents": 7})})
    assert city[3] == "sourceCatalog.feedNone"
    assert silent[3] == 'sourceCatalog.feedSilent {"date":"stamp(2026-09-20T10:00:00)"}'
    # The silent feed's address is no http(s) one: a line of text, not a link.
    assert silent[4] == "javascript:alert(1)"
    assert own[2] == 'sourceCatalog.why {"text":"sourceCatalog.whyOwner"}' and own[3] == "sourceCatalog.feedProbing"
    assert strange[1] == "javascript:alert(1)" and strange[3] == "sourceCatalog.feedCandidate"
    assert out["memberActions"] == [["sourceCatalog.reject", "sourceCatalog.excludeSite"]] * 5
    assert out["ariaReject"] == "discovery.actionFor " + _j({"action": "sourceCatalog.reject", "title": XSS})
    # The chips say states, never red.
    assert [chip for chip, _tone in out["chips"]] == [
        "sourceCatalog.state.active", "sourceCatalog.state.no_feed", "sourceCatalog.state.failing",
        "sourceCatalog.state.probing", "sourceCatalog.state.candidate",
    ]
    assert all("is-error" not in tone for _chip, tone in out["chips"])
    # A link is an http(s) address in a new tab; `javascript:` is a line of text.
    addresses = [
        "https://builder.example.test/", "https://builder.example.test/rss", "https://city-news.example.test/auto/",
        "https://silent.example.test/", "https://own.example.test/", "https://closed.example.test/",
        "https://rejected.example.test/", "https://down.example.test/", "https://old.example.test/",
    ]
    assert out["links"] == [
        [address, "noopener noreferrer", "_blank", f"{cat_text(address)} sourceCatalog.newTab"] for address in addresses
    ]
    assert out["markup"] == 0 and out["pwned"] == 0
    # Out of the catalogue: why, and «Вернуть в каталог» where the owner's word brings it back.
    assert out["outShown"] is True and out["outState"] == "4"
    assert [row[3] for row in out["out"]] == [
        "sourceCatalog.outRobots", "sourceCatalog.outRejected", "sourceCatalog.outUnreachable", "sourceCatalog.outSuperseded",
    ]
    # A source of the search without its numbers says where it came from, never «0 queries».
    assert out["out"][0][2] == 'sourceCatalog.why {"text":"sourceCatalog.whySearchPlain"}'
    assert out["outActions"] == [[], [["sourceCatalog.returnSource", False]], [], [["sourceCatalog.returnSource", False]]]
    # The excluded sites: the topic's and the whole niche's, each with «Вернуть».
    assert out["excludedState"] == "2"
    assert out["excluded"][0][:2] == ["spam.example.testsourceCatalog.scope.topic", f'sourceCatalog.excludedAt {{"date":"stamp({STAMP})"}}']
    assert out["excluded"][1][0] == "ads.example.testsourceCatalog.scope.niche"
    assert out["excluded"][1][2] == "sourceCatalog.restoreSite"


def test_the_summary_says_how_the_catalogue_stands() -> None:
    cases = {
        "not_allowed": catalogue(state=cat.CATALOG_NONE, allowed=False),
        "off": catalogue(state=cat.CATALOG_NONE, allowed=True),
        "starting": catalogue(state=cat.CATALOG_BUILDING),
        "waiting": catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE, note="budget", searched_at=None)),
        "build_limit": catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE, note="build_limit")),
        "strange_note": catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE, note="breaker_open")),
        "due": catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE), sources=(OWN,)),
        "ready": catalogue(sources=(BUILDER, CITY, SILENT), official_only=True, allowed=False),
    }
    out = _run(
        """
const cases = @@CASES@@;
discoveryState = { niche: { topic_slug: "@niche" } };
const lines = {};
for (const [name, catalog] of Object.entries(cases)) {
  lines[name] = catalogSummaryLines({ catalog, niche: false });
}
lines.nicheWindow = catalogSummaryLines({ catalog: cases.ready, niche: true });
console.log(JSON.stringify(lines));
""",
        CASES=cases,
    )
    nicheless = [line for line in out["off"] if line[0] != "sourceCatalog.nicheShared"]
    assert out["not_allowed"][0] == ["sourceCatalog.noneNotAllowed", True]
    assert nicheless == [["sourceCatalog.noneOff", True]]
    assert out["starting"][0] == ["sourceCatalog.stageStarting", False]
    # A wait is a notice, in the reader's words, never red; an unknown code reads as the general wait.
    # A `budget` of an older record reads by the desk's mode: the platform's day in test mode.
    assert out["waiting"][0] == ['sourceCatalog.wait.platform_limit {"limit":2}', True]
    assert out["build_limit"][0] == ['sourceCatalog.wait.build_limit {"limit":2}', True]
    assert out["strange_note"][0] == ['sourceCatalog.wait.other {"limit":2}', True]
    assert out["due"][:2] == [
        ["sourceCatalog.stageSearchDue", False],
        ['sourceCatalog.stageChecking {"pending":1,"total":1}', False],
    ]
    ready = out["ready"]
    assert ready[0] == ["sourceCatalog.notAllowed", True]
    assert ready[1] == ['sourceCatalog.ready {"date":"stamp(2026-10-12T09:00:00)"}', False]
    assert ready[2] == ['sourceCatalog.counts {"members":3,"feeds":1,"noFeed":1,"failing":1}', False]
    assert ready[3] == ['sourceCatalog.found {"found":3}', False]
    assert ready[4] == ['sourceCatalog.capacity {"counted":3,"limit":40}', False]
    assert ready[5] == ["sourceCatalog.officialOnly", True]
    assert ready[6] == ["sourceCatalog.nicheShared", False]
    # The niche's own window does not send its reader to the niche's window.
    assert ["sourceCatalog.nicheShared", False] not in out["nicheWindow"]


# --- the build ---------------------------------------------------------------------------------------


def test_a_catalogue_being_built_says_so_shows_the_checked_sources_and_asks_again() -> None:
    building = catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_SENT), sources=(BUILDER, OWN, STRANGE))
    ready = catalogue(sources=(BUILDER, CITY))
    out = _run(
        """
let reads = 0;
answers["GET " + PATH] = () => { reads += 1; return reads === 1 ? @@BUILDING@@ : @@READY@@; };
"""
        + OPEN
        + """
const first = {
  progress: !catalogProgress.classList.contains("hidden"), label: catalogProgressLabel.textContent,
  summary: texts(catalogSummary), members: rows(catalogSources).length, timers: timers.map((timer) => timer.ms),
  busy: catalogForm.getAttribute("aria-busy"),
};
// A redraw puts the focus back on the action it was on.
const reject = buttons(rows(catalogSources)[0])[0];
document.activeElement = reject;
timers[0].fn();
await tick();
const again = buttons(rows(catalogSources)[0])[0];
const second = {
  progress: !catalogProgress.classList.contains("hidden"), members: rows(catalogSources).length, timers: timers.length,
  reads, refocused: again !== reject && again.focused === 1, heading: catalogSourcesTitle.focused,
};
// Opened again while it is built, the window is asked once more -- and not after it is closed.
answers["GET " + PATH] = @@BUILDING@@;
openCatalogDialog({ slug: "housing", labels: {} });
await tick();
const pending = timers.length;
closeCatalogDialog();
timers[timers.length - 1].fn();
await tick();
console.log(JSON.stringify({ first, second, pending, cleared, reads: seen.requests.length }));
""",
        BUILDING=answer(building),
        READY=answer(ready),
    )
    first = out["first"]
    assert first["progress"] is True and first["label"] == "sourceCatalog.building"
    # In test mode the window says first what the catalogue does and what it does not (G-S2 P-5).
    assert first["summary"][:3] == [
        "sourceCatalog.testMode",
        'sourceCatalog.stageSearchSent {"date":"stamp(2026-10-12T08:00:00)"}',
        'sourceCatalog.stageChecking {"pending":2,"total":3}',
    ]
    # The sources already checked are shown while the build goes on.
    assert first["members"] == 3
    assert first["timers"] == [30000] and first["busy"] == "false"
    second = out["second"]
    # Built: the bar goes, and nothing more is asked.
    assert second["progress"] is False and second["members"] == 2 and second["timers"] == 1 and second["reads"] == 2
    # The new rows are new nodes; the focus goes back to the same «Не подходит», not to the heading.
    assert second["refocused"] is True and second["heading"] == 0
    assert out["pending"] == 2 and out["cleared"] == [2]
    assert out["reads"] == 3


def test_a_failed_read_of_a_built_catalogue_is_tried_again_in_half_a_minute() -> None:
    """«Попробуем снова через полминуты» holds after any failed read, not only during a build (G-S2 P-10)."""

    ready = answer(catalogue(sources=(BUILDER,)))
    out = _run(
        """
answers["GET " + PATH] = @@READY@@;
answers["POST " + PATH + "/rebuild"] = refusal("catalog_price_changed", "price changed");
"""
        + OPEN
        + """
const idle = timers.length;
answers["GET " + PATH] = refusal("bad_request", "down", 500);
await loadCatalog(catalogContext, { quiet: true });
const failed = { status: catalogStatus.textContent, timers: timers.map((timer) => timer.ms).slice(idle) };
answers["GET " + PATH] = @@READY@@;
timers[timers.length - 1].fn();
await tick();
console.log(JSON.stringify({ idle, failed, status: catalogStatus.textContent, after: timers.length }));
""",
        READY=ready,
    )
    assert out["idle"] == 0
    assert out["failed"]["status"] == 'sourceCatalog.refreshFailed {"detail":"down"}'
    assert out["failed"]["timers"] == [30000]
    # Read again, it is the catalogue as it stands; nothing more is asked of a built one.
    assert out["status"] == "" and out["after"] == 1


def test_a_failed_read_offers_another_try_and_a_failed_refresh_keeps_the_catalogue() -> None:
    out = _run(
        """
answers["GET " + PATH] = refusal("bad_request", "boom", 500);
"""
        + OPEN
        + """
const failed = { summary: texts(catalogSummary), body: catalogBody.classList.contains("hidden"),
  error: catalogSummary.children[0].className };
answers["GET " + PATH] = @@BUILDING@@;
press(catalogSummary, "sourceCatalog.retry");
await tick();
const recovered = { summary: texts(catalogSummary).length, body: catalogBody.classList.contains("hidden") };
answers["GET " + PATH] = refusal("bad_request", "down", 500);
timers[timers.length - 1].fn();
await tick();
const refresh = { status: catalogStatus.textContent, error: catalogStatus.classList.contains("is-error"),
  members: rows(catalogSources).length, timers: timers.length };
answers["GET " + PATH] = @@BUILDING@@;
timers[timers.length - 1].fn();
await tick();
console.log(JSON.stringify({ failed, recovered, refresh, cleared: catalogStatus.textContent }));
""",
        BUILDING=answer(catalogue(state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_SENT), sources=(BUILDER,))),
    )
    assert out["failed"]["summary"] == ['sourceCatalog.loadFailed {"detail":"boom"}', "sourceCatalog.retry"]
    assert out["failed"]["body"] is True and out["failed"]["error"] == "catalog-error"
    assert out["recovered"]["body"] is False and out["recovered"]["summary"] >= 1
    refresh = out["refresh"]
    # A refresh that failed is a failure said in red; the catalogue stays, and the window asks again.
    assert refresh["status"] == 'sourceCatalog.refreshFailed {"detail":"down"}' and refresh["error"] is True
    assert refresh["members"] == 1 and refresh["timers"] == 2
    assert out["cleared"] == ""


# --- the owner's actions -------------------------------------------------------------------------


def test_not_a_fit_takes_a_source_out_and_back_to_the_catalogue_brings_it_back() -> None:
    after = catalogue(sources=(source(1, cat.STATE_REJECTED, host="builder.example.test", title="Застройщик"), CITY))
    back = catalogue(sources=(source(1, cat.STATE_CANDIDATE, host="builder.example.test", origin=cat.ORIGIN_OWNER), CITY))
    out = _run(
        """
answers["GET " + PATH] = @@BEFORE@@;
answers["POST " + PATH + "/sources/1/reject"] = @@AFTER@@;
answers["POST " + PATH + "/sources"] = @@BACK@@;
"""
        + OPEN
        + """
document.activeElement = buttons(rows(catalogSources)[0])[0];
press(rows(catalogSources)[0], "sourceCatalog.reject");
const during = { status: catalogStatus.textContent, busy: catalogForm.getAttribute("aria-busy") };
await tick();
const rejected = { status: catalogStatus.textContent, members: rows(catalogSources).length, out: rows(catalogOut).map(texts),
  error: catalogStatus.classList.contains("is-error"), heading: catalogSourcesTitle.focused };
document.activeElement = null;
press(rows(catalogOut)[0], "sourceCatalog.returnSource");
await tick();
console.log(JSON.stringify({ during, rejected, returned: catalogStatus.textContent, members: rows(catalogSources).length,
  sent: seen.requests.filter(([method]) => method !== "GET") }));
""",
        BEFORE=answer(catalogue(sources=(source(1, cat.STATE_ACTIVE, host="builder.example.test", title="Застройщик"), CITY))),
        AFTER={"source": {}, "catalog": after},
        BACK={"source": {"host": "builder.example.test"}, "added": True, "catalog": back},
    )
    assert out["during"] == {"status": "sourceCatalog.saving", "busy": "true"}
    rejected = out["rejected"]
    assert rejected["status"] == 'sourceCatalog.rejectedNotice {"name":"Застройщик"}' and rejected["error"] is False
    assert rejected["members"] == 1 and rejected["out"][0][3] == "sourceCatalog.outRejected"
    # The focused row left the list: the focus goes to the heading of the sources, not to the page.
    assert rejected["heading"] == 1
    assert out["returned"] == 'sourceCatalog.returned {"name":"Застройщик","host":"builder.example.test"}'
    assert out["members"] == 2
    assert out["sent"] == [
        ["POST", "/api/moderation/discovery/catalog/housing/sources/1/reject", {}],
        ["POST", "/api/moderation/discovery/catalog/housing/sources", {"address": "https://builder.example.test/"}],
    ]


def test_add_your_own_sends_the_address_and_a_refused_one_is_said_under_its_field() -> None:
    added = catalogue(sources=(BUILDER, source(30, cat.STATE_CANDIDATE, host="example.ru", url="https://example.ru/auto/", origin=cat.ORIGIN_OWNER)), additions=(2, 10))
    out = _run(
        """
answers["GET " + PATH] = @@BEFORE@@;
"""
        + OPEN
        + """
catalogAddInput.value = "   ";
await addCatalogSource();
const empty = { errors: seen.fieldErrors.slice(), asked: seen.requests.length };
answers["POST " + PATH + "/sources"] = @@ADDED@@;
catalogAddInput.value = "  example.ru/auto/  ";
catalogAddBtn.click();
await tick();
const ok = { status: catalogStatus.textContent, field: catalogAddInput.value, support: catalogAddSupport.textContent };
answers["POST " + PATH + "/sources"] = refusal("catalog_address_invalid", "Это не адрес сайта", 422);
catalogAddInput.value = "ftp://x";
catalogAddBtn.click();
await tick();
const invalid = { errors: seen.fieldErrors.slice(1), status: catalogStatus.textContent, field: catalogAddInput.value };
answers["POST " + PATH + "/sources"] = refusal("search_limit_reached", "Лимит исчерпан");
answers["GET " + PATH] = @@SPENT@@;
catalogAddInput.value = "example.org";
catalogAddBtn.click();
await tick();
await tick();
const spent = { status: catalogStatus.textContent, error: catalogStatus.classList.contains("is-error"),
  disabled: catalogAddBtn.disabled, support: catalogAddSupport.textContent };
answers["POST " + PATH + "/sources"] = refusal("bad_request", "boom", 500);
await addCatalogSource();
console.log(JSON.stringify({ empty, ok, invalid, spent, broken: [catalogStatus.textContent, catalogStatus.classList.contains("is-error")],
  sent: seen.requests.map(([method, url, body]) => [method, url.replace(PATH, ""), body]) }));
""",
        BEFORE=answer(catalogue(sources=(BUILDER,))),
        ADDED={"source": {"host": "example.ru"}, "added": True, "catalog": added},
        SPENT=answer(catalogue(sources=(BUILDER,), additions=(10, 10))),
    )
    assert out["empty"] == {"errors": [["catalogAddInput", "sourceCatalog.addressEmpty"]], "asked": 1}
    ok = out["ok"]
    assert ok["status"] == 'sourceCatalog.added {"host":"example.ru"}' and ok["field"] == ""
    assert ok["support"] == 'sourceCatalog.addSupport {"left":8,"limit":10}'
    # A refused address is said under the field, and the line of the window says nothing more.
    assert out["invalid"] == {"errors": [["catalogAddInput", "Это не адрес сайта"]], "status": "", "field": "ftp://x"}
    # A spent limit is a state, not a failure: said plainly, the catalogue read again, the button off.
    spent = out["spent"]
    assert spent["status"] == "Лимит исчерпан" and spent["error"] is False
    assert spent["disabled"] is True and spent["support"] == 'sourceCatalog.addSpent {"limit":10}'
    assert out["broken"] == ["boom", True]
    posts = [entry for entry in out["sent"] if entry[0] == "POST"]
    assert posts[0] == ["POST", "/sources", {"address": "example.ru/auto/"}]
    assert [body for _method, _url, body in posts] == [
        {"address": "example.ru/auto/"}, {"address": "ftp://x"}, {"address": "example.org"}, {"address": "example.org"},
    ]
    # After the spent limit the catalogue was read again.
    assert ["GET", "", None] in out["sent"][out["sent"].index(posts[2]) :]


def test_a_full_catalogue_or_a_spent_day_closes_the_door_with_its_reason() -> None:
    forty = tuple(source(100 + index, cat.STATE_ACTIVE, host=f"site{index}.example.test") for index in range(40))
    out = _run(
        """
const full = @@FULL@@;
const spent = @@SPENT@@;
const open = @@OPEN@@;
const states = {};
for (const [name, catalog] of Object.entries({ full, spent, open })) {
  catalogContext = { catalog, slug: "housing", niche: false, busy: false, focusNodes: new Map() };
  renderCatalogAdd(catalogContext);
  states[name] = [catalogAddBtn.disabled, catalogAddSupport.textContent];
}
console.log(JSON.stringify(states));
""",
        FULL=catalogue(sources=forty),
        SPENT=catalogue(sources=(BUILDER,), additions=(10, 10)),
        OPEN=catalogue(sources=(BUILDER,), additions=(3, 10)),
    )
    assert out["full"] == [True, 'sourceCatalog.addFull {"limit":40}']
    assert out["spent"] == [True, 'sourceCatalog.addSpent {"limit":10}']
    assert out["open"] == [False, 'sourceCatalog.addSupport {"left":7,"limit":10}']


def test_an_exclusion_goes_out_with_its_scope_and_is_cancelled_by_its_row() -> None:
    after = catalogue(sources=(source(2, cat.STATE_REFUSED, host="city-news.example.test", error=cat.ERROR_SITE_EXCLUDED),), excluded_sites=(SPAM, ADS, excluded(22, "city-news.example.test", niche=True)))
    restored = catalogue(sources=(CITY,), excluded_sites=(ADS,))
    out = _run(
        """
answers["GET " + PATH] = @@BEFORE@@;
answers["POST " + PATH + "/excluded"] = @@AFTER@@;
answers["DELETE " + PATH + "/excluded/20"] = @@RESTORED@@;
answers["GET /api/moderation/discovery/catalog/%40niche"] = @@NICHE@@;
answers["POST /api/moderation/discovery/catalog/%40niche/excluded"] = @@AFTER@@;
"""
        + OPEN
        + """
press(rows(catalogSources)[0], "sourceCatalog.excludeSite");
const prefilled = { value: catalogExcludeInput.value, open: catalogExcludedPanel.open === true, focused: catalogExcludeInput.focused };
catalogExcludeNiche.checked = true;
catalogExcludeTopic.checked = false;
catalogExcludeBtn.click();
await tick();
const excludedState = { status: catalogStatus.textContent, field: catalogExcludeInput.value,
  out: rows(catalogOut).map((row) => row.children[3].textContent),
  scope: [catalogExcludeTopic.checked, catalogExcludeNiche.checked] };
press(rows(catalogExcluded)[0], "sourceCatalog.restoreSite");
await tick();
const restoredState = catalogStatus.textContent;
catalogExcludeInput.value = "";
await excludeCatalogSite();
const empty = seen.fieldErrors.slice();
closeCatalogDialog();
openCatalogDialog({ slug: "@niche", labels: {} });
await tick();
catalogExcludeTopic.checked = true;
catalogExcludeNiche.checked = false;
catalogExcludeInput.value = "ads.example.test";
await excludeCatalogSite();
console.log(JSON.stringify({ prefilled, excludedState, restoredState, empty,
  sent: seen.requests.filter(([method]) => method !== "GET") }));
""",
        BEFORE=answer(catalogue(sources=(CITY,), excluded_sites=(SPAM, ADS))),
        AFTER={"excluded": {"host": "city-news.example.test"}, "sources_left": 1, "catalog": after},
        RESTORED={"restored": {}, "sources_back": 0, "catalog": restored},
        NICHE=answer(catalogue(slug=NICHE_SLUG)),
    )
    assert out["prefilled"] == {"value": "city-news.example.test", "open": True, "focused": 1}
    state = out["excludedState"]
    assert state["status"] == 'sourceCatalog.excludedNiche {"host":"city-news.example.test","count":1}'
    assert state["field"] == "" and state["out"] == ["sourceCatalog.outSiteExcluded"]
    # After an exclusion the choice is back on «Только в этой теме» (G-S2 P-10).
    assert state["scope"] == [True, False]
    assert out["restoredState"] == 'sourceCatalog.restoredSite {"host":"spam.example.test","count":0}'
    assert out["empty"] == [["catalogExcludeInput", "sourceCatalog.addressEmpty"]]
    assert out["sent"] == [
        ["POST", "/api/moderation/discovery/catalog/housing/excluded", {"address": "city-news.example.test", "scope": "niche"}],
        ["DELETE", "/api/moderation/discovery/catalog/housing/excluded/20", None],
        # The niche's window excludes for the niche whatever the hidden choice says.
        ["POST", "/api/moderation/discovery/catalog/%40niche/excluded", {"address": "ads.example.test", "scope": "niche"}],
    ]


def test_a_rebuild_goes_at_the_price_the_window_showed_and_only_after_a_yes() -> None:
    offer = RebuildOffer(True, None, 4_560_000, 0, 2)
    out = _run(
        """
answers["GET " + PATH] = @@OFFERED@@;
"""
        + OPEN
        + """
const shown = { text: catalogRebuildText.textContent, button: catalogRebuildBtn.textContent,
  hidden: catalogRebuildBtn.classList.contains("hidden"), tone: catalogRebuildBtn.className };
window.confirm = (text) => { seen.confirms.push(text); return false; };
catalogRebuildBtn.click();
await tick();
const declined = seen.requests.filter(([method]) => method === "POST").length;
window.confirm = (text) => { seen.confirms.push(text); return true; };
answers["POST " + PATH + "/rebuild"] = refusal("catalog_price_changed", "Цена изменилась");
answers["GET " + PATH] = @@DEARER@@;
catalogRebuildBtn.click();
await tick();
await tick();
const changed = { status: catalogStatus.textContent, error: catalogStatus.classList.contains("is-error"),
  button: catalogRebuildBtn.textContent };
answers["POST " + PATH + "/rebuild"] = { catalog: @@STARTED@@ };
catalogRebuildBtn.click();
await tick();
const started = { status: catalogStatus.textContent, hidden: catalogRebuildBtn.classList.contains("hidden"),
  text: catalogRebuildText.textContent, progress: !catalogProgress.classList.contains("hidden") };
console.log(JSON.stringify({ shown, declined, changed, started, confirms: seen.confirms,
  sent: seen.requests.filter(([method]) => method === "POST").map(([, , body]) => body) }));
""",
        OFFERED=answer(catalogue(sources=(BUILDER,), rebuild=offer)),
        DEARER=answer(catalogue(sources=(BUILDER,), rebuild=RebuildOffer(True, None, 5_120_000, 0, 2))),
        STARTED=catalogue(
            state=cat.CATALOG_BUILDING, record=build(cat.SEARCH_DUE, build=2, reason=cat.BUILD_REBUILD),
            sources=(BUILDER,), rebuild=RebuildOffer(False, cat.REBUILD_IN_PROGRESS, None, 1, 2),
        ),
    )
    shown = out["shown"]
    # The price is an upper bound, said with its payer and its parts (R-D48).
    assert shown["text"] == (
        'sourceCatalog.rebuildAvailable {"price":"4,56","used":0,"limit":2} sourceCatalog.rebuildPayerPlatform '
        "sourceCatalog.priceParts"
    )
    assert shown["button"] == 'sourceCatalog.rebuildButton {"price":"4,56"}'
    assert shown["hidden"] is False
    # «Нет» sends nothing; the price in the question is the one on the button.
    assert out["declined"] == 0
    assert out["confirms"][0] == 'sourceCatalog.rebuildConfirm {"price":"4,56"}'
    # The rates moved: the window says so, not in red, and shows the new price.
    assert out["changed"] == {"status": "Цена изменилась", "error": False, "button": 'sourceCatalog.rebuildButton {"price":"5,12"}'}
    assert out["confirms"][2] == 'sourceCatalog.rebuildConfirm {"price":"5,12"}'
    assert out["sent"] == [{"price_rub": "4.56"}, {"price_rub": "5.12"}]
    started = out["started"]
    assert started["status"] == "sourceCatalog.rebuildStarted" and started["hidden"] is True
    assert started["text"] == 'sourceCatalog.rebuildReason.build_in_progress {"limit":2}' and started["progress"] is True


def test_a_rebuild_says_who_pays_and_why_it_is_not_offered() -> None:
    out = _run(
        """
const cases = @@CASES@@;
const shown = {};
for (const [name, [catalog, mode]] of Object.entries(cases)) {
  catalogContext = { catalog, mode, busy: false, focusNodes: new Map() };
  renderCatalogRebuild(catalogContext);
  shown[name] = [catalogRebuildText.textContent, catalogRebuildBtn.textContent, catalogRebuildBtn.classList.contains("hidden")];
}
console.log(JSON.stringify(shown));
""",
        CASES={
            "live": [catalogue(rebuild=RebuildOffer(True, None, 760_000, 1, 2)), "live"],
            "free": [catalogue(rebuild=RebuildOffer(True, None, 0, 0, 2)), "shadow"],
            "unchanged": [catalogue(), "shadow"],
            "limit": [catalogue(rebuild=RebuildOffer(False, cat.REBUILD_LIMIT, 760_000, 2, 2)), "shadow"],
            "unknown": [catalogue(rebuild=RebuildOffer(False, "something_new", None, 0, 2)), "shadow"],
        },
    )
    assert out["live"][0].endswith("sourceCatalog.rebuildPayerOwner sourceCatalog.priceParts") and out["live"][2] is False
    # Without a search a rebuild costs nothing, and nobody is said to pay.
    assert out["free"] == ['sourceCatalog.rebuildAvailableFree {"price":"0,00","used":0,"limit":2}', "sourceCatalog.rebuildButtonFree", False]
    assert out["unchanged"][0] == 'sourceCatalog.rebuildReason.brief_unchanged {"limit":2}' and out["unchanged"][2] is True
    assert out["limit"][0] == 'sourceCatalog.rebuildReason.limit_reached {"limit":2}' and out["limit"][2] is True
    assert out["unknown"][0] == 'sourceCatalog.rebuildReason.other {"limit":2}'
