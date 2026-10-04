"""The channel showcase: the public page of what went out in one moderator channel.

Decision 15 (`openspec/specs/product-decisions.md`), change
`channel-showcase-v1`. "Showcase" on its own already means the
administrator's site in this code (`SHOWCASE_OWNER`, `_adopt_ownerless_material`),
so everything here says *channel* showcase, and the table is
`surface_showcases`.

Three rules shape this module, each from the design:

**The token is the key, the slug is decoration.** A showcase is found by its
token alone -- 128 bits from `secrets.token_urlsafe(16)`, the capability to
read what the channel has already made public. The slug in the address is
derived from the channel's title and may be anything; a wrong slug with the
right token opens the same showcase, and the page corrects the address.

**A showcase shows what its channel carried.** The rows of this one channel
in `surface_publications` that are `claimed` or `published`, for a post or a
digest that is itself approved or published -- the rule
`SurfaceService.publication_by_slug` applies to the whole service, narrowed to
one `surface_id`. The digest needs its own state as well because taking a sent
digest back (reject, reopen, regenerate) leaves its publication row
`published`: only a scheduled row is disarmed. The owner of the material must
be the owner of the channel (invariant I-3), so a crossed row inserted by hand
is not shown.

**Everything that is not there is one answer.** An unknown, malformed or
rotated token, a showcase switched off, a deleted or ineligible channel, an
owner whose account is not active: `public_page` returns `None` for each, and
the route turns every `None` into the same 404. A paused channel is *not*
among them: a pause stops sending, and what was sent is still in the channel.

**A page is a week, as on the site** (`channel-showcase-weeks-v1`). The week
of a material is the site's: a post belongs to the Monday-Sunday week of its
publication date, a digest to the week it sums up, so a digest stands with
the posts it is made of even when it went out on the Monday after. The
channel's weeks are those that hold something: the arrows step between them
and never land on an empty one, which only its own key can open.

No network anywhere in this module; the methods that touch the database take
`db.lock` themselves, and the serialisation of a public page runs inside it
(`resolve_source_links_json` reads `news_normalized`).
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.auth_accounts import STATUS_ACTIVE
from app.calendar_logic import digest_window_dates, week_key_for_date
from app.config import Settings
from app.db import Database, synchronized
from app.material import ENTITY_DIGEST, ENTITY_POST
from app.security_audit import (
    EVENT_SHOWCASE_ROTATED,
    EVENT_SHOWCASE_UPDATED,
    OUTCOME_SUCCESS,
    record_event,
)
from app.surface_service import PUBLISHABLE_STATES, STATE_CLAIMED, STATE_PUBLISHED, publication_slug
from app.surfaces.base import MAX_SPEC, TELEGRAM_SPEC
from app.time_utils import utc_now_naive

# Only a moderator's messenger channels have a showcase. Dzen keeps its
# `/news/{slug}` page and never carries a token; the administrator's channels
# point at the site, which is their showcase already.
SHOWCASE_KINDS = frozenset({TELEGRAM_SPEC.kind, MAX_SPEC.kind})

SLUG_MIN_CHARS = 3
SLUG_MAX_CHARS = 40
# Mirrored by the console dialog; the server stays the authority.
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
SLUG_REFUSAL = (
    f"showcase slug must be {SLUG_MIN_CHARS}-{SLUG_MAX_CHARS} latin letters, digits or "
    "hyphens, starting and ending with a letter or a digit"
)

TOKEN_BYTES = 16
# `token_urlsafe(16)`: 16 bytes are 22 characters of the URL-safe alphabet.
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{22}$")

# The two forms of the address (design D2). The page reads both, always.
ADDRESSING_FRAGMENT = "fragment"
ADDRESSING_PATH = "path"

# The Sunday that names a week, as `/api/public/weeks/{week_key}` takes it.
WEEK_REGEX = r"^\d{4}-\d{2}-\d{2}$"
# A post's anchor (`<date>-<8 hex of the draft id>`, the `/news` slug) or a
# digest's (`digest-<week_key>`).
FOCUS_REGEX = r"^((\d{4}-\d{2}-\d{2}-)?[0-9a-f]{6,32}|digest-\d{4}-\d{2}-\d{2})$"
_DIGEST_FOCUS = re.compile(r"^digest-(\d{4}-\d{2}-\d{2})$")
_POST_FOCUS = re.compile(r"^(?:\d{4}-\d{2}-\d{2}-)?([0-9a-f]{6,32})$")
_WEEK = re.compile(WEEK_REGEX)

DIGEST_ANCHOR_PREFIX = "digest-"

# Who created a showcase that its owner never opened: the first message the
# channel sent (`link_for(create=True)`), not a person.
DISPATCH_ACTOR = "system:dispatch"

# What the owner routes answer for a channel that has no showcase: the
# administrator's own, or Dzen. `app/api/errors.py` files it with the other
# "not found" refusals.
NOT_AVAILABLE = "showcase not available"

# A port of `SLUG_TRANSLIT` from `app/static/app.js`, the table the console
# derives topic identifiers with: one transliteration for the whole product.
SLUG_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def transliterate_slug(title: str, kind: str) -> str:
    """The default slug of a channel: its title in latin letters, digits and hyphens.

    Cyrillic by the table above, latin letters and digits as they are,
    anything else a hyphen; runs collapsed, cut to 40. A title that leaves
    fewer than three characters -- an emoji, punctuation -- gives
    `<kind>-kanal`, which is always valid.
    """

    out: list[str] = []
    for char in str(title or "").lower():
        if char in SLUG_TRANSLIT:
            out.append(SLUG_TRANSLIT[char])
        elif char.isascii() and char.isalnum():
            out.append(char)
        else:
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")[:SLUG_MAX_CHARS].strip("-")
    return slug if len(slug) >= SLUG_MIN_CHARS else f"{kind}-kanal"


def validate_slug(value: str) -> str:
    """The slug as it will be stored, or `ValueError` with the refusal the API codes."""

    slug = str(value or "").strip()
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError(SLUG_REFUSAL)
    return slug


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def post_anchor(post_date: str | None, draft_id: str) -> str:
    """A post's place on the showcase: the segment its `/news/{slug}` page has."""

    return publication_slug(str(post_date or ""), draft_id)


def digest_anchor(week_key: str) -> str:
    return f"{DIGEST_ANCHOR_PREFIX}{week_key}"


def showcase_url(
    origin: str, slug: str, token: str, anchor: str = "", *, addressing: str = ADDRESSING_FRAGMENT
) -> str:
    """The address of a showcase on the site, in the form `CHANNEL_SHOWCASE_ADDRESSING` names.

    `fragment` -- `/c/#<slug>/<token>[/<anchor>]` -- needs nothing of the
    static host; `path` -- `/c/<slug>/<token>[#<anchor>]` -- needs it to run
    `c/.htaccess`. Empty when there is no origin to put it on.
    """

    base = (origin or "").rstrip("/")
    if not base:
        return ""
    if addressing == ADDRESSING_PATH:
        url = f"{base}/c/{slug}/{token}"
        return f"{url}#{anchor}" if anchor else url
    url = f"{base}/c/#{slug}/{token}"
    return f"{url}/{anchor}" if anchor else url


def parse_week(value: str | None) -> str | None:
    """The Sunday a reader asks a week by, or `ValueError` with the site's refusal.

    The same two refusals `/api/public/weeks/{week_key}` gives (`week_key_invalid`
    in `app/api/errors.py`). The route calls this before it looks the token up,
    so a 422 says nothing about which tokens exist.
    """

    if value is None or value == "":
        return None
    if not _WEEK.fullmatch(value):
        raise ValueError("week_key must use YYYY-MM-DD")
    try:
        sunday = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("week_key must use YYYY-MM-DD") from exc
    if sunday.weekday() != 6:
        raise ValueError("week_key must be a Sunday")
    return sunday.isoformat()


def _iso_day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


_LIVE = f"('{STATE_CLAIMED}', '{STATE_PUBLISHED}')"
_PUBLISHABLE = "(" + ", ".join(f"'{state}'" for state in sorted(PUBLISHABLE_STATES)) + ")"

# The two halves of "what this channel carried", with the same columns. The
# moment is when the channel got it; a claimed row counts, like everywhere
# else a live publication is asked about -- the reader may already have the link.
_CARRIED_POSTS = f"""
    SELECT sp.id AS publication_id, '{ENTITY_POST}' AS entity_kind, d.draft_id AS entity_key,
           COALESCE(sp.published_at, sp.claimed_at, sp.updated_at) AS shown_at,
           d.scheduled_post_date AS post_date, NULL AS week_key,
           d.body_ru AS body_ru, d.image_url AS image_url,
           d.source_links_json AS source_links_json, d.metadata_json AS metadata_json
    FROM surface_publications sp
    JOIN post_drafts d ON d.draft_id = sp.entity_key
    WHERE sp.surface_id = :surface_id AND sp.entity_kind = '{ENTITY_POST}'
      AND sp.state IN {_LIVE}
      AND d.state IN {_PUBLISHABLE}
      AND d.owner_account_id = :owner
"""
_CARRIED_DIGESTS = f"""
    SELECT sp.id AS publication_id, '{ENTITY_DIGEST}' AS entity_kind, w.digest_id AS entity_key,
           COALESCE(sp.published_at, sp.claimed_at, sp.updated_at) AS shown_at,
           NULL AS post_date, w.week_key AS week_key,
           w.body_ru AS body_ru, w.image_url AS image_url,
           w.source_links_json AS source_links_json, w.metadata_json AS metadata_json
    FROM surface_publications sp
    JOIN weekly_summaries w ON w.digest_id = sp.entity_key
    WHERE sp.surface_id = :surface_id AND sp.entity_kind = '{ENTITY_DIGEST}'
      AND sp.state IN {_LIVE}
      AND w.state IN {_PUBLISHABLE}
      AND w.owner_account_id = :owner
"""


class ChannelShowcaseDesk:
    """The showcases of moderator channels: who has one, its address, its page.

    Constructed by `AINewsService` as `service.channel_showcases`. Holds no
    state: the database is the truth, the administrator and the site's origin
    are asked per call because neither is known at construction.
    """

    def __init__(
        self,
        settings: Settings,
        db: Database,
        *,
        default_owner: Callable[[], str | None],
        origin: Callable[[], str],
        today: Callable[[], date] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        # The administrator: their channels point at the site instead.
        self.default_owner = default_owner
        # Where the page lives -- `FRONTEND_BASE_URL`, the reader's site
        # (`SurfaceService.reader_origin`).
        self.origin = origin
        # The service's local day, which names the current week -- the site's
        # rule (`/api/public/weeks/current`). A callable so a test can pin it.
        self.today = today or (lambda: datetime.now(tz=ZoneInfo(settings.timezone)).date())

    # -- who has a showcase --------------------------------------------------

    def eligible(self, kind: str, owner_account_id: str | None) -> bool:
        """A moderator's MAX or Telegram channel. A row with no owner is the administrator's."""

        return (
            str(kind) in SHOWCASE_KINDS
            and bool(owner_account_id)
            and owner_account_id != self.default_owner()
        )

    def _channel(self, surface_id: str) -> Any:
        return self.db.conn.execute(
            "SELECT surface_id, kind, title, enabled, owner_account_id "
            "FROM surface_accounts WHERE surface_id = ?",
            (surface_id,),
        ).fetchone()

    def _eligible_channel(self, surface_id: str) -> Any:
        channel = self._channel(surface_id)
        if channel is None or not self.eligible(channel["kind"], channel["owner_account_id"]):
            raise ValueError(NOT_AVAILABLE)
        return channel

    def _live(self, head: Any) -> bool:
        """Whether a showcase row, joined with its channel and owner, is shown to anyone."""

        return (
            bool(head["enabled"])
            and self.eligible(head["kind"], head["owner_account_id"])
            and str(head["owner_status"] or "") == STATUS_ACTIVE
        )

    # -- the address ---------------------------------------------------------

    def url_of(self, row: Any, anchor: str = "") -> str:
        return showcase_url(
            self.origin(), str(row["slug"]), str(row["token"]), anchor,
            addressing=self.settings.channel_showcase_addressing,
        )

    def _ensure(self, channel: Any, actor: str) -> Any:
        """The channel's showcase row, created enabled on first use (design D5)."""

        surface_id = str(channel["surface_id"])
        row = self.db.showcase_for_surface(surface_id)
        if row is not None:
            return row
        slug = transliterate_slug(str(channel["title"]), str(channel["kind"]))
        now = utc_now_naive().isoformat()
        # A collision of two 128-bit tokens is not going to happen; the loop is
        # there so that it would be a retry rather than a 500 if it did.
        for _attempt in range(3):
            try:
                return self.db.insert_showcase_if_absent(surface_id, slug, new_token(), now, actor)
            except sqlite3.IntegrityError:
                continue
        raise RuntimeError("could not mint a unique showcase token")

    def _describe(self, row: Any) -> dict[str, Any]:
        return {
            "surface_id": str(row["surface_id"]),
            "slug": str(row["slug"]),
            "enabled": bool(row["enabled"]),
            "url": self.url_of(row),
            "addressing": self.settings.channel_showcase_addressing,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "token_rotated_at": str(row["token_rotated_at"] or ""),
        }

    @synchronized
    def describe(self, surface_id: str, actor: str) -> dict[str, Any]:
        """The showcase of an eligible channel, as its owner sees it; created on first read."""

        return self._describe(self._ensure(self._eligible_channel(surface_id), actor))

    def _refuse_while_sending(self, surface_id: str) -> None:
        """No new token and no switching off while a message to this channel is in flight.

        A message is assembled before the network call (`_prepare_dispatch`);
        a new token or a switched-off showcase in that window would send a
        link that no longer opens, into a message nobody can edit. Checked
        under `db.lock`, where the dispatcher claims its row.
        """

        claimed = self.db.conn.execute(
            "SELECT 1 FROM surface_publications WHERE surface_id = ? AND state = ? LIMIT 1",
            (surface_id, STATE_CLAIMED),
        ).fetchone()
        if claimed is not None:
            raise ValueError(
                "surface publication is claimed: a message is being sent to this channel"
            )

    @synchronized
    def update(
        self, surface_id: str, *, slug: str | None = None, enabled: bool | None = None, actor: str
    ) -> dict[str, Any]:
        """Change the slug or the switch of a channel's showcase; `None` keeps the value.

        A new slug keeps the token, so links already sent -- with the old slug
        -- still open. Switching off makes the public page a 404; new posts
        then fall back to the material's own page.
        """

        row = self._ensure(self._eligible_channel(surface_id), actor)
        new_slug = str(row["slug"]) if slug is None else validate_slug(slug)
        new_enabled = bool(row["enabled"]) if enabled is None else bool(enabled)
        if (new_slug, new_enabled) == (str(row["slug"]), bool(row["enabled"])):
            return self._describe(row)
        if bool(row["enabled"]) and not new_enabled:
            self._refuse_while_sending(surface_id)
        self.db.update_showcase(
            surface_id, slug=new_slug, enabled=new_enabled,
            at=utc_now_naive().isoformat(), by=actor,
        )
        record_event(
            self.db, EVENT_SHOWCASE_UPDATED, OUTCOME_SUCCESS, account_id=actor,
            payload={"surface_id": surface_id, "enabled": new_enabled},
        )
        return self._describe(self.db.showcase_for_surface(surface_id))

    @synchronized
    def rotate(self, surface_id: str, actor: str) -> dict[str, Any]:
        """A new token at once, with no grace period: every link sent so far stops opening."""

        self._ensure(self._eligible_channel(surface_id), actor)
        self._refuse_while_sending(surface_id)
        now = utc_now_naive().isoformat()
        for _attempt in range(3):
            try:
                self.db.rotate_showcase_token(surface_id, new_token(), now, actor)
                break
            except sqlite3.IntegrityError:
                continue
        else:
            raise RuntimeError("could not mint a unique showcase token")
        record_event(
            self.db, EVENT_SHOWCASE_ROTATED, OUTCOME_SUCCESS, account_id=actor,
            payload={"surface_id": surface_id},
        )
        return self._describe(self.db.showcase_for_surface(surface_id))

    @synchronized
    def link_for(self, surface: Any, anchor: str = "", *, create: bool = False) -> str:
        """The showcase address a post in this channel links to, or `""` when it has none.

        `SurfaceService(showcase_link=...)` asks this for every message it
        assembles. Only a message that is being sent passes
        `create`: an eligible channel with no showcase yet gets one then,
        enabled, and no earlier -- adapting, reviewing and the Dzen feed build
        a payload too, and none of them should mint a token nobody will carry
        (design D5). An existing row is never touched, so a showcase its owner
        switched off stays off. `""` for a channel with no row, a showcase
        switched off, an owner who is not active, and a service that has no
        site origin.
        """

        surface_id = surface if isinstance(surface, str) else str(surface["surface_id"])
        row = self.db.showcase_for_surface(surface_id)
        if row is None:
            channel = self._channel(surface_id) if create else None
            if channel is None or not self.eligible(channel["kind"], channel["owner_account_id"]):
                return ""
            row = self._ensure(channel, DISPATCH_ACTOR)
        head = self.db.showcase_by_token(str(row["token"]))
        if head is None or not self._live(head):
            return ""
        return self.url_of(head, anchor)

    # -- the public page -----------------------------------------------------

    def _carried(
        self,
        surface_id: str,
        owner: str,
        *,
        publication_ids: list[int] | None = None,
        prefix: str | None = None,
        week_key: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """What this channel carries, last out first, as dicts with their anchor."""

        if publication_ids is not None and not publication_ids:
            return []
        ids = ""
        params: dict[str, Any] = {
            "surface_id": surface_id,
            "owner": owner,
            "prefix": f"{prefix}%" if prefix else None,
            "week_key": week_key,
            "limit": -1 if limit is None else int(limit),
        }
        if publication_ids is not None:
            names = [f":id{index}" for index in range(len(publication_ids))]
            params.update({name[1:]: int(value) for name, value in zip(names, publication_ids, strict=True)})
            ids = " AND sp.id IN (" + ", ".join(names) + ")"
        parts = []
        if week_key is None:
            parts.append(_CARRIED_POSTS + ids + (" AND d.draft_id LIKE :prefix" if prefix else ""))
        if prefix is None:
            parts.append(_CARRIED_DIGESTS + ids + (" AND w.week_key = :week_key" if week_key else ""))
        rows = self.db.conn.execute(
            "SELECT * FROM (" + " UNION ALL ".join(parts) + ") "
            "ORDER BY shown_at DESC, publication_id DESC LIMIT :limit",
            params,
        ).fetchall()
        carried = []
        for row in rows:
            item = dict(row)
            if item["entity_kind"] == ENTITY_DIGEST:
                item["anchor"] = digest_anchor(str(item["week_key"]))
            else:
                item["anchor"] = post_anchor(item["post_date"], str(item["entity_key"]))
            carried.append(item)
        return carried

    def _focused(self, surface_id: str, owner: str, focus: str | None) -> dict[str, Any] | None:
        if not focus:
            return None
        digest = _DIGEST_FOCUS.fullmatch(focus)
        if digest is not None:
            found = self._carried(surface_id, owner, limit=1, week_key=digest.group(1))
        else:
            post = _POST_FOCUS.fullmatch(focus)
            if post is None:
                raise ValueError("showcase focus is malformed")
            # By the id prefix alone, like `publication_by_slug`: a post moved
            # to another day keeps the anchor its message was sent with.
            found = self._carried(surface_id, owner, limit=1, prefix=post.group(1))
        return found[0] if found else None

    # -- weeks -----------------------------------------------------------------

    def _day_of(self, row: Any) -> date | None:
        """The day a material stands under on the week page -- the site's ordering key.

        A digest: its Sunday. A post: its publication date, or, for a row that
        has none (written before the column existed), the local day the
        channel got it.
        """

        if row["entity_kind"] == ENTITY_DIGEST:
            return _iso_day(row["week_key"])
        day = _iso_day(row["post_date"])
        if day is not None:
            return day
        try:
            moment = datetime.fromisoformat(str(row["shown_at"]))
        except (TypeError, ValueError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(ZoneInfo(self.settings.timezone)).date()

    def _week_of(self, row: Any) -> str | None:
        day = self._day_of(row)
        return week_key_for_date(day).isoformat() if day is not None else None

    def _weeks(self, surface_id: str, owner: str) -> dict[str, list[int]]:
        """Every week this channel carried something in, and what, by publication id.

        Only the keys of the rows are read: the bodies of the one week shown
        are fetched afterwards, so a channel's whole history is never loaded
        to draw seven cards.
        """

        rows = self.db.conn.execute(
            "SELECT publication_id, entity_kind, post_date, week_key, shown_at FROM ("
            + _CARRIED_POSTS + " UNION ALL " + _CARRIED_DIGESTS + ")",
            {"surface_id": surface_id, "owner": owner},
        ).fetchall()
        weeks: dict[str, list[int]] = {}
        for row in rows:
            week = self._week_of(row)
            # A row with no day to stand under is on no week, and so on no page.
            if week is not None:
                weeks.setdefault(week, []).append(int(row["publication_id"]))
        return weeks

    def _default_week(self, weeks: list[str], current: str) -> str:
        """The week a showcase opens on: `/api/public/weeks/current`'s rule.

        The current week if the channel carried something in it; else the
        latest week before it that has something; else the earliest there is;
        else the current one, empty.
        """

        if current in weeks:
            return current
        earlier = [week for week in weeks if week < current]
        if earlier:
            return earlier[-1]
        return weeks[0] if weeks else current

    @synchronized
    def public_page(
        self,
        token: str,
        *,
        serialize: Callable[[dict[str, Any]], dict[str, Any]],
        week: str | None = None,
        focus: str | None = None,
    ) -> dict[str, Any] | None:
        """One week of a showcase, or `None` for everything that is not one.

        `serialize` turns a carried row into the public item; it runs here,
        under the lock, because it reads the source links' headlines from the
        database. `week` is a Sunday; without it the page is the week of
        `focus` -- the anchor of the link the reader followed -- when that is
        still on the showcase, and the default week otherwise. The focused
        item also comes back on its own, whatever week is shown. The
        neighbours are the nearest weeks that hold something, as on the site.
        """

        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            return None
        head = self.db.showcase_by_token(token)
        if head is None or not self._live(head):
            return None
        requested = parse_week(week)
        surface_id = str(head["surface_id"])
        owner = str(head["owner_account_id"])
        focused = self._focused(surface_id, owner, focus)
        weeks = self._weeks(surface_id, owner)
        keys = sorted(weeks)
        current = week_key_for_date(self.today()).isoformat()
        chosen = requested or (self._week_of(focused) if focused is not None else None)
        if chosen is None:
            chosen = self._default_week(keys, current)
        rows = self._carried(surface_id, owner, publication_ids=weeks.get(chosen, []))
        # The site's order inside a week: the later day first -- the Sunday
        # digest above the posts it sums up -- then the later message.
        rows.sort(
            key=lambda row: (str(self._day_of(row) or ""), str(row["shown_at"]), int(row["publication_id"])),
            reverse=True,
        )
        earlier = [key for key in keys if key < chosen]
        later = [key for key in keys if key > chosen]
        return {
            "channel": {"title": str(head["title"]), "kind": str(head["kind"]), "slug": str(head["slug"])},
            "week_key": chosen,
            "window_start": digest_window_dates(date.fromisoformat(chosen))[0].isoformat(),
            "window_end": chosen,
            "is_current": chosen == current,
            "previous_week_key": earlier[-1] if earlier else None,
            "next_week_key": later[0] if later else None,
            "items": [serialize(row) for row in rows],
            "focus": serialize(focused) if focused is not None else None,
        }
