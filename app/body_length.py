"""The article's length range «от и до», in characters: one source of truth.

`openspec/changes/post-body-length-range-v1`. Until this change the range was
`POST_BODY_MIN_CHARS`/`POST_BODY_MAX_CHARS` from `.env` for the whole
instance, and two system prompts quoted it as a literal. Now an owner saves
their own range (`account_settings`, key `body_length`), the console can ask
for a one-off range on «Сгенерировать сейчас», and every material freezes the
range it was written to in its metadata, so a later review, regeneration or
translation keeps working to the same target.

The bounds below hold a saved or one-off range only. The `.env` pair stays
validated by `app/config.py` alone: it is the operator's, and the test
pipelines run it shorter than any owner may choose.

Why these bounds: below 600 characters the post skeleton -- headline, lead,
two blocks with subheadings, the conclusion -- has no room left for content;
above 5000 the source excerpts the author reads (a title and up to 400
characters per item) no longer carry the material, and the text starts filling
itself. The gap keeps room for the author to land inside the range at all.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from app.config import Settings

BODY_LENGTH_SETTING_KEY = "body_length"
BODY_LENGTH_METADATA_KEY = "body_length_json"

MIN_BODY_CHARS_FLOOR = 600
MAX_BODY_CHARS_CEILING = 5000
MIN_BODY_LENGTH_GAP = 300

# The English edition is a translation of the Russian body: English runs about
# a fifth shorter, so its floor is lowered and its ceiling kept.
EN_MIN_RATIO = 0.8

ORIGIN_ENV = "env"
ORIGIN_OWNER = "owner"
ORIGIN_OVERRIDE = "override"
ORIGIN_FROZEN = "frozen"


@dataclass(frozen=True, slots=True)
class BodyLength:
    """A length range and where it came from."""

    min_chars: int
    max_chars: int
    origin: str = ORIGIN_ENV

    def as_dict(self) -> dict[str, object]:
        return {"min_chars": self.min_chars, "max_chars": self.max_chars, "origin": self.origin}

    def serialize(self) -> str:
        return json.dumps({"min_chars": self.min_chars, "max_chars": self.max_chars})

    def with_origin(self, origin: str) -> BodyLength:
        return BodyLength(self.min_chars, self.max_chars, origin)


def _whole(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"body length must be whole numbers of characters: {name}")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"body length must be whole numbers of characters: {name}") from None
    return number


def normalize_body_length(min_chars: object, max_chars: object, *, origin: str = ORIGIN_OWNER) -> BodyLength:
    """An owner's or a one-off range, checked against the bounds; `ValueError` otherwise."""

    low = _whole(min_chars, "min_chars")
    high = _whole(max_chars, "max_chars")
    if low < MIN_BODY_CHARS_FLOOR or high > MAX_BODY_CHARS_CEILING:
        raise ValueError(
            f"body length must stay within {MIN_BODY_CHARS_FLOOR}-{MAX_BODY_CHARS_CEILING} characters"
        )
    if high - low < MIN_BODY_LENGTH_GAP:
        raise ValueError(
            f"body length must leave at least {MIN_BODY_LENGTH_GAP} characters between min and max"
        )
    return BodyLength(low, high, origin)


def env_body_length(settings: Settings) -> BodyLength:
    """The operator's range from `.env`: what a material gets while its owner saved none."""

    return BodyLength(int(settings.post_body_min_chars), int(settings.post_body_max_chars), ORIGIN_ENV)


def parse_stored(value: str | None, *, origin: str = ORIGIN_OWNER) -> BodyLength | None:
    """A stored range, or `None` for an absent or unreadable one."""

    if not value:
        return None
    try:
        payload = json.loads(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        return normalize_body_length(payload.get("min_chars"), payload.get("max_chars"), origin=origin)
    except ValueError:
        return None


def from_metadata(metadata: Mapping[str, object] | None) -> BodyLength | None:
    """The range a material was written to, frozen in its metadata; `None` for older material."""

    if not metadata:
        return None
    raw = metadata.get(BODY_LENGTH_METADATA_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        low = int(payload["min_chars"])
        high = int(payload["max_chars"])
    except (KeyError, TypeError, ValueError):
        return None
    # A frozen range is a record of what was used, `.env` pairs included: it is
    # read back as written, not re-validated against the owner's bounds, and it
    # keeps where it first came from -- a regenerated draft frozen again still
    # says `override` or `owner`, not that it was copied.
    if low <= 0 or high < low:
        return None
    origin = payload.get("origin")
    return BodyLength(low, high, origin if isinstance(origin, str) and origin else ORIGIN_FROZEN)


def metadata_value(length: BodyLength) -> str:
    """The frozen form: the range and where it came from at generation time."""

    return json.dumps(length.as_dict())


def en_body_length(length: BodyLength) -> BodyLength:
    """The English edition's range for a Russian range."""

    return BodyLength(max(1, round(length.min_chars * EN_MIN_RATIO)), length.max_chars, length.origin)


@dataclass(frozen=True, slots=True)
class BlockBudget:
    """Characters per part of the skeleton: the lead, each meaning block, the conclusion."""

    lead: int
    block: int
    blocks: int
    conclusion: int


# What the skeleton spends outside its paragraphs: the headline, the
# subheadings, the closing heading and the blank lines between them.
SKELETON_CHARS = 200
BUDGET_BLOCKS = 3
# The lead and the conclusion each get this share of the paragraphs.
BUDGET_EDGE_SHARE = 0.15


def block_budget(length: BodyLength) -> BlockBudget:
    """Where the characters of a range go, aimed at its middle (`post-length-fit-v1`).

    A range alone told the author how long the whole was, not how long each
    part: a weaker model spent it on the first blocks, ran over, and the
    trim after the loop cut the conclusion that stood last. With a part each,
    the author lands nearer the middle and keeps room for the conclusion.
    """

    middle = (length.min_chars + length.max_chars) // 2
    paragraphs = max(middle - SKELETON_CHARS, 300)
    edge = round(paragraphs * BUDGET_EDGE_SHARE, -1)
    block = round((paragraphs - 2 * edge) / BUDGET_BLOCKS, -1)
    return BlockBudget(lead=int(edge), block=int(block), blocks=BUDGET_BLOCKS, conclusion=int(edge))


def block_paragraphs(length: BodyLength) -> int:
    """Paragraphs per meaning block the skeleton shows for this range.

    The skeleton -- two to four blocks, a paragraph of at most 700 characters
    -- holds about 2.7 thousand characters with one realistic paragraph per
    block; a longer range needs more paragraphs, not more blocks, so the
    structure contract (`post-structure-contract-v1`) stays as it is.
    """

    middle = (length.min_chars + length.max_chars) / 2
    if middle <= 2600:
        return 1
    if middle <= 4200:
        return 2
    return 3
