"""The contract every publication surface implements, and what it is given.

The service knows four verbs -- check, render, publish, retract -- and nothing
about Telegram or Dzen beyond them. That boundary is what lets a surface be
faked in tests exactly the way `content_provider="local"` fakes a language
model, and what keeps the scheduler from growing a branch per destination.

The per-kind facts a caller needs *before* it has an adapter -- which fields the
credential form shows, how long a body may be, whether the surface is pushed to
or pulled from -- live in `SURFACE_KINDS` as data. The console renders its form
from it, the service validates against it, and the adapter reads its own limits
from it, so the three cannot disagree about what a Telegram, Dzen or MAX account is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol

from app.time_utils import utc_now_naive

# The website is a surface in the console and in the API, but not in this
# package: its publication is `published_posts.visibility`, written by the
# existing path. Giving it an adapter here would be a second implementation of
# something that already works.
SITE_SURFACE_ID = "site"


class SurfaceError(RuntimeError):
    """The surface refused the work and repeating it unchanged will not help."""


class TransientSurfaceError(SurfaceError):
    """The surface failed in a way that may resolve on its own; retry is allowed."""


@dataclass(frozen=True, slots=True)
class SurfaceField:
    """One input of the credential form, described once for both sides."""

    name: str
    label_ru: str
    label_en: str
    secret: bool = False
    required: bool = True
    placeholder: str = ""


@dataclass(frozen=True, slots=True)
class SurfaceKindSpec:
    kind: str
    title_ru: str
    title_en: str
    # How many *visible* characters the rendered body may occupy on this surface.
    body_limit: int
    # What the adaptation prompt is asked to hit. Below `body_limit` because the
    # reading link, the footnotes on organisations from the registers and the AI
    # disclosure line are added after the model is done.
    adapt_budget: int
    title_limit: int
    secret_fields: tuple[SurfaceField, ...]
    config_fields: tuple[SurfaceField, ...]
    # "push" reaches the surface with an outbound call at the scheduled moment.
    # "pull" only becomes eligible then; the surface collects it on its own
    # schedule. The distinction is not cosmetic -- it is the difference between
    # "published at 09:00" and "published at 09:00, give or take five minutes" --
    # so the console reads it from here rather than hard-coding a caveat.
    delivery: Literal["push", "pull"]
    supports_retract: bool
    retract_window_hours: int = 0
    # The kind whose version this one publishes verbatim. MAX names Telegram:
    # the two are messengers with one reader habit, and the editorial rule is
    # that a post reads the same in both. When an enabled surface of that kind
    # exists, this kind has no version of its own -- the service resolves the
    # shared one, and the console offers no "adapt" or "edit" for it.
    shares_version_with: str | None = None


# One text for every messenger: a headline, a handful of emoji-led theses and a
# link to the site, all inside 700 visible characters. Sources stay on the site.
MESSENGER_BODY_LIMIT = 700

TELEGRAM_SPEC = SurfaceKindSpec(
    kind="telegram",
    title_ru="Telegram",
    title_en="Telegram",
    # Bot API caps a photo caption at 1024 characters of parsed text. Markup does
    # not count toward it, which is why every measurement in this package is
    # taken on the visible text and never on the HTML. The editorial budget is
    # tighter than the platform one: see MESSENGER_BODY_LIMIT.
    body_limit=1024,
    adapt_budget=MESSENGER_BODY_LIMIT,
    title_limit=120,
    secret_fields=(
        SurfaceField(
            name="bot_token",
            label_ru="Токен бота",
            label_en="Bot token",
            secret=True,
            placeholder="123456789:AA...",
        ),
    ),
    config_fields=(
        SurfaceField(
            name="chat_id",
            label_ru="Канал (@имя или -100...)",
            label_en="Channel (@name or -100...)",
            placeholder="@ai_news_desk",
        ),
    ),
    delivery="push",
    supports_retract=True,
    # Bot API refuses `deleteMessage` for anything older than 48 hours.
    retract_window_hours=48,
)

DZEN_SPEC = SurfaceKindSpec(
    kind="dzen",
    title_ru="Дзен",
    title_en="Dzen",
    # Dzen carries the whole article in `content:encoded`; the practical ceiling
    # is the 10 MB feed, not the item. The value is a sanity bound, not a rule.
    body_limit=40000,
    adapt_budget=3000,
    # Dzen truncates a headline past 200 characters and recommends 80.
    title_limit=200,
    secret_fields=(
        SurfaceField(
            name="feed_token",
            label_ru="Секретный сегмент адреса ленты",
            label_en="Secret feed path segment",
            secret=True,
            required=False,
            placeholder="можно оставить пустым",
        ),
    ),
    config_fields=(
        SurfaceField(
            name="channel_url",
            label_ru="Адрес канала в Дзене",
            label_en="Dzen channel URL",
            required=False,
            placeholder="https://dzen.ru/ai_news_desk",
        ),
        SurfaceField(
            name="author_name",
            label_ru="Имя автора в ленте",
            label_en="Feed author name",
            required=False,
            placeholder="AI News Desk",
        ),
    ),
    delivery="pull",
    # An item leaves the feed, and Dzen honours the removal only inside its
    # seven-day edit window. Past that the publication on Dzen is final and the
    # adapter says so instead of reporting a success it cannot deliver.
    supports_retract=True,
    retract_window_hours=24 * 7,
)

MAX_SPEC = SurfaceKindSpec(
    kind="max",
    title_ru="MAX",
    title_en="MAX",
    # Bot API caps the whole message at 4000 characters of parsed text, not a
    # 1024-character photo caption. The budget is nevertheless the messenger
    # one: a MAX post is the Telegram post, not a longer cousin of it.
    body_limit=4000,
    adapt_budget=MESSENGER_BODY_LIMIT,
    title_limit=120,
    secret_fields=(
        SurfaceField(
            name="bot_token",
            label_ru="Токен бота",
            label_en="Bot token",
            secret=True,
            placeholder="токен из MAX для бизнеса",
        ),
    ),
    config_fields=(
        SurfaceField(
            name="chat_id",
            label_ru="ID канала (число)",
            label_en="Channel ID (number)",
            placeholder="-12345678901234",
        ),
    ),
    delivery="push",
    supports_retract=True,
    # Official DELETE does not name a window; community SDKs say 24 hours.
    # A narrower local window refuses honestly; a wider one promises a
    # retraction the API will not honour.
    retract_window_hours=24,
    shares_version_with="telegram",
)

SURFACE_KINDS: dict[str, SurfaceKindSpec] = {
    TELEGRAM_SPEC.kind: TELEGRAM_SPEC,
    DZEN_SPEC.kind: DZEN_SPEC,
    MAX_SPEC.kind: MAX_SPEC,
}


def spec_for(kind: str) -> SurfaceKindSpec:
    try:
        return SURFACE_KINDS[kind]
    except KeyError:
        raise SurfaceError(f"unknown surface kind: {kind}") from None


@dataclass(slots=True)
class SurfacePayload:
    """Everything a renderer may use, with overrides already resolved.

    The service resolves inheritance before calling a surface: a `None` override
    has already become the canonical value by the time it arrives here. An
    adapter therefore never has to know that per-surface versions exist, which
    is what keeps that rule in one place.
    """

    entity_kind: str
    entity_key: str
    title: str
    body: str
    image_url: str | None
    image_absolute_url: str | None
    source_links: list[dict[str, str]]
    # Messengers, the administrator's material: SPA archive
    # `/?week={week_key}#post-{id}` (digest — `#digest`). Anybody else's: the
    # showcase of this channel at the material (`/c/…`, channel-showcase-v1),
    # or its `/news/{slug}` page when the channel shows no showcase.
    # Dzen: the resolvable `/news/{slug}` page the feed item points at, never a
    # showcase token.
    public_url: str
    topic: str
    topic_label: str
    # The material's last line: that a model prepared it, never which model
    # (`app/ai_disclosure.py`, ai-content-disclosure-v1). The service words it
    # from the material's provenance; renderers print it last. Empty when no
    # model made anything in this copy.
    credit: str
    published_at: str
    # The bare host of the public site ("ainewsdesk.ru"), for the "read on ..."
    # link text. Empty when the site has no public address configured.
    site_host: str = ""
    # The reading link's text when it is not "read on <site>": a moderator's
    # post never reaches the site, so its messenger post points at its
    # channel's showcase or its technical article page, and says so. Empty
    # means the site wording. The service decides the label by the material's
    # owner; renderers only print.
    link_label: str = ""
    # The footnotes on organisations from the registers this copy names
    # (`app/policy_marks.py`, decision R-D46), worded already. The service
    # decides them by what the copy shows; renderers print them right after
    # the text, as the service's lines: outside the editor's budget, like the
    # link and the AI disclosure. Empty when the copy names nobody.
    policy_marks: tuple[str, ...] = ()


@dataclass(slots=True)
class RenderedPost:
    """What will actually be sent, plus what it measured out to.

    `visible_length` is carried rather than recomputed because only the renderer
    knows which of its own characters are markup, and the caller has to be able
    to report "1120 of 1024" without parsing HTML a second time.

    `followups` are messages sent right after `text`, as replies to it.
    Current messenger posts send none; the field remains so retract can still
    delete leftover replies from older publications.
    """

    text: str
    visible_length: int
    limit: int
    image_url: str | None = None
    extra: dict[str, str] = field(default_factory=dict)
    followups: tuple[str, ...] = ()

    @property
    def over_budget(self) -> bool:
        return self.visible_length > self.limit


@dataclass(slots=True)
class PublicationReceipt:
    """Proof that the surface accepted the material.

    `external_url` is optional because a pull surface does not have one: Dzen
    assigns the address when it collects the item, and the service never learns
    it. Reporting an invented URL would be worse than reporting none.
    """

    external_id: str
    external_url: str | None = None
    detail: str = ""
    # When the material reached the surface, as naive UTC. Carried because both
    # surfaces have a window past which a retraction stops being possible -- 48
    # hours for a Telegram message, seven days for a Dzen item -- and the
    # adapter is the only place that knows its own window.
    published_at: str = ""
    # Identifiers of the follow-up messages (the source list), so a retraction
    # removes the whole publication and not just its first message.
    followup_ids: tuple[str, ...] = ()
    # Set when the main message reached the surface but a follow-up did not.
    # The publication is still a publication -- the post is in the channel --
    # so this is reported next to it rather than turned into a retry, which
    # would post the main message a second time.
    warning: str = ""


def ensure_retract_window(published_at: str, *, hours: int, surface: str) -> None:
    """Refuse a retraction the surface would refuse anyway, but say why.

    Reaching the API and letting it answer would work, but the answer is an
    English error code about a message identifier. A moderator who clicks
    "Снять" three days after publication is better served by being told that
    the window closed than by being shown MESSAGE_DELETE_FORBIDDEN.
    """

    if not hours or not published_at:
        return
    try:
        moment = datetime.fromisoformat(published_at)
    except ValueError:
        return
    if utc_now_naive() - moment > timedelta(hours=hours):
        raise SurfaceError(
            f"{surface}: срок отзыва истёк — снять публикацию можно "
            f"в течение {hours} ч после выхода"
        )


@dataclass(slots=True)
class CredentialCheck:
    ok: bool
    detail: str
    account_label: str = ""


class SurfacePublisher(Protocol):
    """A destination for a post.

    Implementations do their network work inside these methods and nowhere else:
    the caller holds no database lock while they run, and takes it again to
    record whatever they return.
    """

    kind: str

    def check(self) -> CredentialCheck:
        """Ask the surface whether the stored credentials work right now."""

    def render(self, payload: SurfacePayload) -> RenderedPost:
        """Turn resolved content into this surface's wire format."""

    def publish(self, rendered: RenderedPost, *, idempotency_key: str) -> PublicationReceipt:
        """Deliver the material. Must raise rather than report a false success."""

    def retract(self, receipt: PublicationReceipt) -> None:
        """Remove a published material, or raise saying why it cannot be removed."""
