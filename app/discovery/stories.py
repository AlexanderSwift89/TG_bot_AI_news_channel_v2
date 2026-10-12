"""The stories of a run (step DS-3.2): the candidates about one event, one position for them all.

`docs/discovery/05-ranking.md` §2 and `99-conclusion.md` C6, plan step 3.2. A
story is one event in several articles, sites and languages; a slot of the
issue is a story's, never a link's, and the other members of a story are its
confirmations (`05` §2.5). Four layers, the cheapest first:

0. **The address.** Two candidates at one address are one material. The key
   is the address without what does not tell one page from another -- the
   scheme, `www.`, `m.` and `amp.` mirrors, an `amp` segment, the trackers
   `utm_*`, `yclid`, `gclid`, `fbclid`, `ysclid`, `from`, `_openstat`, the
   fragment, the order of the query -- and a page's `rel=canonical` is a second
   key of it. The canonical address glues, and never becomes the link: a story
   keeps the addresses that were fetched (`Story.links`). The key is the
   stories' own: `canonicalize_url` of `app/ingestion.py` is not touched -- it
   is the key of the laboratory's protocol, where a stronger canonical form is
   a new version (`docs/discovery/10-lab.md`, «Контракт данных»).
1. **SimHash-64** over the words of the title and the lead, over the text when
   both have 500 characters of it: a Hamming distance of 3 bits at most is a
   reprint with small edits (Charikar 2002; Manku et al. 2007 -- 64 bits,
   k = 3). Fewer than eight different words make no fingerprint: on short
   strings the signal does not hold (`05` §2.2). Measured on invented texts:
   an article of some 270 words with one word edited is 2 bits away, a
   sentence added 1; a title and lead of some 70 different words with two
   words edited is 6 -- there k = 3 holds near-identical leads alone, and the
   cosine below catches the rest; k for the lead is calibrated anew (`05`
   §2.3, experiment S11).
2. **The cosine of the vectors** (step DS-3.1), of one series -- provider,
   model, length, version; a vector of another series is not compared. A pair
   at `t_dup` or above, within the window, is a technical duplicate; then
   average linkage over what layers 0-2 glued: two groups join while the mean
   of `cos - t` over their pairs is not below zero, where `t` is `t_story`, or
   `t_story - 0.05` for a pair of two languages. No pair further apart in time
   than 72 hours may join (`05` §2.3). Average linkage makes no chains: a story
   is not a path of single close pairs.
3. **The grey zone** -- a mean within `GREY_ZONE_WIDTH` below the threshold --
   is not decided here. Its pairs of stories go out as `GreyPair`s; the
   grading of step DS-3.3 decides them (shared names and numbers, then the
   model, within its top-K -- `05` §2.2-§2.3).

**The thresholds** are points of calibration, not constants (`05` §2.3): until
there are marks, a quantile of the run's own cosines -- a narrow topic raises
the whole background, every article on the key rate resembles every other --
with a floor typical of the models: `t_dup` = max(quantile 0.995, 0.92),
`t_story` = max(quantile 0.99, 0.80). The floors are for the typical model;
for Yandex v2 the experiment S10 sets them, and the platform's
`discovery_ranking` will carry them (`05`, «Параметры без переписывания кода»). The values a run used
go out with its stories (`Thresholds`): the snapshot of the run.

**Without vectors** -- the provider failing, the budget spent -- the stories are
layers 0 and 1 alone (`05` §3.8); the candidates the cosine did not see are
named (`StoryResult.without_vector`).

Pure arithmetic over what the run hands in: no network, no lock, no database
but the last step -- the stories of the run into `stories` of the search file
(`save_stories`), fourteen days (plan §2.3). Plain Python: all the pairs of 400
candidates of 256 values are a second or so (`05` §5.2).
"""

from __future__ import annotations

import hashlib
import heapq
import math
import operator
import re
from array import array
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit

from app.discovery.store import StoryRow

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.discovery.store import DiscoveryStore

# --- the thresholds (`05` §2.2-§2.3, `99` C6) -------------------------------------------------

# Layer 1: a reprint is within 3 bits of 64 (Manku et al. 2007).
SIMHASH_DISTANCE = 3
# Fewer different words than this make no fingerprint: too short to hold.
SIMHASH_MIN_WORDS = 8
# The text is fingerprinted when both candidates have this much of it (the
# extractor's «no text» line, `app/discovery/extract.py`), and only its start
# is read: a reprint differs from the first lines on, and the CPU of the VM is
# the extractor's too.
SIMHASH_TEXT_MIN_CHARS = 500
SIMHASH_TEXT_CHARS = 5000
# Layer 2: a technical duplicate and one story, a quantile of the run's
# cosines with a floor; a pair of two languages a step lower; 72 hours apart
# at most.
DUP_QUANTILE = 0.995
DUP_FLOOR = 0.92
STORY_QUANTILE = 0.99
STORY_FLOOR = 0.80
CROSS_LANGUAGE_OFFSET = 0.05
STORY_WINDOW = timedelta(hours=72)
# Layer 3: the grey zone, `[t - 0.05; t)`, handed out undecided.
GREY_ZONE_WIDTH = 0.05

# How one material is told by its address: the mirrors and the trackers.
_MIRRORS = ("www.", "m.", "amp.")
_TRACKERS = frozenset({"yclid", "gclid", "fbclid", "ysclid", "from", "_openstat", "mc_cid", "mc_eid", "amp"})

@dataclass(frozen=True, slots=True)
class StoryParams:
    """The thresholds of one run: the defaults of `05` §2.3, or what the platform sets (`discovery_ranking`).

    A quantile of `None` leaves the floor alone in force.
    """

    simhash_distance: int = SIMHASH_DISTANCE
    dup_quantile: float | None = DUP_QUANTILE
    dup_floor: float = DUP_FLOOR
    story_quantile: float | None = STORY_QUANTILE
    story_floor: float = STORY_FLOOR
    cross_language_offset: float = CROSS_LANGUAGE_OFFSET
    grey_width: float = GREY_ZONE_WIDTH
    window: timedelta = STORY_WINDOW


DEFAULT_PARAMS = StoryParams()


@dataclass(frozen=True, slots=True)
class StoryCandidate:
    """A candidate as the stories see it.

    `url` -- the address that was fetched, the one a post links to; `canonical`
    -- the page's `rel=canonical`, for gluing alone; `text` -- the full text
    while it is kept, for its fingerprint; `vector` and its `series` -- the
    vector of `document_text(title, lead)` and what it may be compared with
    (`app.discovery.embeddings.Vector`).
    """

    candidate_id: str
    url: str
    canonical: str | None = None
    title: str | None = None
    lead: str | None = None
    text: str | None = None
    language: str | None = None
    published_at: datetime | None = None
    vector: Sequence[float] | None = None
    series: tuple[str, str, int, str] | None = None


@dataclass(frozen=True, slots=True)
class Story:
    """One event: its candidates in the order given, grouped by material, and the links of its members.

    `head` is the first member given -- a place holder: the representative is
    the grading's choice (step DS-3.3, `05` §2.5). `materials` -- one tuple
    per material, the same article at several addresses or reprinted. `links`
    -- the addresses of the members as fetched, never a canonical one.
    """

    story_id: str
    head: str
    members: tuple[str, ...]
    materials: tuple[tuple[str, ...], ...]
    links: tuple[str, ...]

    @property
    def size(self) -> int:
        return len(self.members)


@dataclass(frozen=True, slots=True)
class GreyPair:
    """Two stories in the grey zone: not joined, not decided -- the grading's question (step DS-3.3).

    `similarity` is the mean cosine of their pairs and `threshold` the mean
    threshold the pairs had: a join needed `similarity >= threshold`.
    `candidate_a` and `candidate_b` -- their closest pair.
    """

    story_a: str
    story_b: str
    similarity: float
    threshold: float
    candidate_a: str
    candidate_b: str
    cosine: float


@dataclass(frozen=True, slots=True)
class Thresholds:
    """What a run's stories were cut with: its snapshot. `None` -- no vectors, no cosine layer."""

    series: tuple[str, str, int, str] | None
    pairs: int
    duplicate: float | None
    story: float | None
    story_cross_language: float | None
    grey_width: float
    window_hours: float
    simhash_distance: int


@dataclass(frozen=True, slots=True)
class StoryResult:
    """A run's stories in the order of their first members, the grey zone, the thresholds."""

    stories: tuple[Story, ...]
    grey: tuple[GreyPair, ...]
    thresholds: Thresholds
    without_vector: tuple[str, ...]

    @property
    def assignment(self) -> dict[str, str]:
        """Each candidate's story."""

        return {member: story.story_id for story in self.stories for member in story.members}

    def story_of(self, candidate_id: str) -> Story:
        for story in self.stories:
            if candidate_id in story.members:
                return story
        raise KeyError(candidate_id)


# --- layer 0: the address -----------------------------------------------------------------------


def url_key(url: str | None) -> str | None:
    """The key of a material by its address -- for gluing alone, never a link; `None` for no web address.

    Not `canonicalize_url` (`app/ingestion.py`), which stays the laboratory's key.
    """

    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    stripped = True
    while stripped:
        stripped = False
        for prefix in _MIRRORS:
            if host.startswith(prefix) and host.count(".") >= 2:
                host, stripped = host[len(prefix) :], True
    if port is not None and port not in (80, 443):
        host = f"{host}:{port}"
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments and segments[-1].lower() == "amp":
        segments.pop()
    if segments and segments[0].lower() == "amp":
        segments.pop(0)
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKERS
    )
    return f"{host}/{'/'.join(segments)}" + (f"?{urlencode(query)}" if query else "")


# --- layer 1: SimHash-64 ------------------------------------------------------------------------

_WORD = re.compile(r"\w+")
# Each of the 64 bits gets a lane of 24 bits in one big integer, so a word's
# hash is added to all 64 counters at once: eight table lookups a word, not 64
# branches. 24 bits count up to 16 million words.
_LANE = 24
_LANE_MASK = (1 << _LANE) - 1
_SPREAD = tuple(sum(((byte >> bit) & 1) << (bit * _LANE) for bit in range(8)) for byte in range(256))


def _words(text: str) -> list[str]:
    folded = text.casefold().replace("ё", "е")
    return [word for word in _WORD.findall(folded) if len(word) > 1 or word.isdigit()]


def simhash64(text: str | None, *, min_words: int = SIMHASH_MIN_WORDS) -> int | None:
    """Charikar's fingerprint of a text's words, weighted by their counts; `None` for fewer than `min_words` different words."""

    counts = Counter(_words(text or ""))
    if len(counts) < min_words:
        return None
    lanes = 0
    total = 0
    for word, weight in counts.items():
        digest = int.from_bytes(hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest(), "big")
        spread = 0
        for index in range(8):
            spread |= _SPREAD[(digest >> (8 * index)) & 0xFF] << (8 * index * _LANE)
        lanes += spread * weight
        total += weight
    fingerprint = 0
    for bit in range(64):
        if 2 * ((lanes >> (bit * _LANE)) & _LANE_MASK) > total:
            fingerprint |= 1 << bit
    return fingerprint


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


# --- layer 2: the cosine ------------------------------------------------------------------------

_dot: Callable[[Sequence[float], Sequence[float]], float] = getattr(
    math, "sumprod", lambda a, b: sum(map(operator.mul, a, b))
)


def _unit(vector: Sequence[float]) -> tuple[float, ...] | None:
    norm = math.sqrt(_dot(vector, vector))
    if not norm or not math.isfinite(norm):
        return None
    return tuple(value / norm for value in vector)


def _quantile(ordered: Sequence[float], q: float) -> float:
    """The quantile `q` of sorted values, interpolated linearly between the two nearest."""

    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


class _Union:
    """Union-find; a group's root is its first member, so the order of the input decides every tie."""

    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def join(self, a: int, b: int) -> None:
        first, second = sorted((self.find(a), self.find(b)))
        if first != second:
            self.parent[second] = first


def _language_pair(a: str | None, b: str | None) -> bool:
    """Two different languages, both known: the pair takes the lower threshold (`05` §2.4)."""

    return bool(a) and bool(b) and a != b


def build_stories(candidates: Sequence[StoryCandidate], params: StoryParams = DEFAULT_PARAMS) -> StoryResult:
    """The stories of a run's candidates: layers 0-2 decided, the grey zone handed out. Deterministic in the order given."""

    ids = [candidate.candidate_id for candidate in candidates]
    if len(set(ids)) != len(ids):
        raise ValueError("every candidate of a run has an id of its own")
    count = len(candidates)
    union = _Union(count)

    # Layer 0: the address, and the canonical one beside it.
    owners: dict[str, int] = {}
    for index, candidate in enumerate(candidates):
        for key in (url_key(candidate.url), url_key(candidate.canonical)):
            if key is None:
                continue
            if key in owners:
                union.join(owners[key], index)
            else:
                owners[key] = index

    # Layer 1: SimHash, of the texts when both have one, else of the titles and leads.
    short = [simhash64(f"{candidate.title or ''} {candidate.lead or ''}") for candidate in candidates]
    long = [
        simhash64(candidate.text[:SIMHASH_TEXT_CHARS])
        if candidate.text and len(candidate.text) >= SIMHASH_TEXT_MIN_CHARS
        else None
        for candidate in candidates
    ]
    for a in range(count):
        for b in range(a + 1, count):
            first, second = (long[a], long[b]) if long[a] is not None and long[b] is not None else (short[a], short[b])
            if first is not None and second is not None and hamming(first, second) <= params.simhash_distance:
                union.join(a, b)

    # Layer 2: the vectors of the run's series -- the most common one.
    series_count = Counter(candidate.series for candidate in candidates if candidate.vector is not None)
    series = min(series_count, key=lambda key: (-series_count[key], repr(key))) if series_count else None
    units: dict[int, tuple[float, ...]] = {}
    for index, candidate in enumerate(candidates):
        if candidate.vector is not None and candidate.series == series:
            unit = _unit(candidate.vector)
            if unit is not None and (not units or len(unit) == len(next(iter(units.values())))):
                units[index] = unit
    vectored = sorted(units)
    place = {index: position for position, index in enumerate(vectored)}
    width = len(vectored)
    # All the pairs, once: a flat matrix of doubles, 1.3 MiB for 400 candidates.
    matrix = array("d", bytes(8 * width * width))
    for p in range(width):
        unit_a = units[vectored[p]]
        for q in range(p + 1, width):
            matrix[p * width + q] = matrix[q * width + p] = _dot(unit_a, units[vectored[q]])
    ordered = sorted(matrix[p * width + q] for p in range(width) for q in range(p + 1, width))

    def cosine(a: int, b: int) -> float | None:
        p, q = place.get(a), place.get(b)
        return None if p is None or q is None else matrix[p * width + q]

    def threshold(quantile: float | None, floor: float) -> float:
        if quantile is None or not ordered:
            return floor
        return max(_quantile(ordered, quantile), floor)

    t_dup = threshold(params.dup_quantile, params.dup_floor) if vectored else None
    t_story = threshold(params.story_quantile, params.story_floor) if vectored else None

    def far(a: int, b: int) -> bool:
        first, second = candidates[a].published_at, candidates[b].published_at
        return first is not None and second is not None and abs(first - second) > params.window

    def pair_threshold(a: int, b: int) -> float:
        assert t_story is not None
        if _language_pair(candidates[a].language, candidates[b].language):
            return t_story - params.cross_language_offset
        return t_story

    if t_dup is not None:
        for p in range(width):
            for q in range(p + 1, width):
                a, b = vectored[p], vectored[q]
                if matrix[p * width + q] >= t_dup and not far(a, b):
                    union.join(a, b)

    # The materials: what layers 0-2 glued. Then average linkage over them.
    roots = sorted({union.find(index) for index in range(count)})
    group_of = {root: position for position, root in enumerate(roots)}
    group = [group_of[union.find(index)] for index in range(count)]
    size = len(roots)
    sums = array("d", bytes(8 * size * size))
    pairs = array("q", bytes(8 * size * size))
    apart = bytearray(size * size)
    for a in range(count):
        for b in range(a + 1, count):
            g, h = group[a], group[b]
            if g == h:
                continue
            if far(a, b):
                apart[g * size + h] = apart[h * size + g] = 1
            value = cosine(a, b)
            if value is not None:
                margin = value - pair_threshold(a, b)
                for cell in (g * size + h, h * size + g):
                    sums[cell] += margin
                    pairs[cell] += 1

    queue: list[tuple[float, int, int]] = []

    def offer(g: int, h: int) -> None:
        cell = g * size + h
        if pairs[cell] and not apart[cell]:
            mean = sums[cell] / pairs[cell]
            if mean >= 0:
                heapq.heappush(queue, (-mean, g, h))

    for g in range(size):
        for h in range(g + 1, size):
            offer(g, h)
    active = [True] * size
    joined: dict[int, list[int]] = {g: [g] for g in range(size)}
    while queue:
        negative, g, h = heapq.heappop(queue)
        cell = g * size + h
        if not (active[g] and active[h]) or apart[cell] or not pairs[cell]:
            continue
        mean = sums[cell] / pairs[cell]
        if mean < 0 or abs(mean + negative) > 1e-12:
            continue  # an offer made before a later join changed the pair
        active[h] = False
        joined[g].extend(joined.pop(h))
        for k in range(size):
            if k in (g, h) or not active[k]:
                continue
            into, out = g * size + k, h * size + k
            sums[into] += sums[out]
            pairs[into] += pairs[out]
            apart[into] |= apart[out]
            sums[k * size + g], pairs[k * size + g], apart[k * size + g] = sums[into], pairs[into], apart[into]
            offer(min(g, k), max(g, k))

    # The stories, in the order of their first members.
    members_of_group: dict[int, list[int]] = {}
    for index in range(count):
        members_of_group.setdefault(group[index], []).append(index)
    clusters = sorted((sorted(member for g in groups for member in members_of_group[g]), sorted(groups)) for groups in joined.values())
    stories: list[Story] = []
    for number, (members, groups) in enumerate(clusters, start=1):
        story_id = f"s{number:03d}"
        materials = tuple(tuple(ids[member] for member in members_of_group[g]) for g in sorted(groups, key=lambda g: members_of_group[g][0]))
        stories.append(
            Story(
                story_id=story_id,
                head=ids[members[0]],
                members=tuple(ids[member] for member in members),
                materials=materials,
                links=tuple(candidates[member].url for member in members),
            )
        )

    # The grey zone, between two stories: undecided, handed out.
    grey: list[GreyPair] = []
    if t_story is not None:
        story_groups = [sorted(groups) for _, groups in clusters]
        for first in range(len(story_groups)):
            for second in range(first + 1, len(story_groups)):
                g, h = story_groups[first][0], story_groups[second][0]
                cell = g * size + h
                if not pairs[cell] or apart[cell]:
                    continue
                mean = sums[cell] / pairs[cell]
                if not -params.grey_width <= mean < 0:
                    continue
                grey.append(_grey_pair(clusters[first][0], clusters[second][0], stories[first], stories[second], cosine, pair_threshold, ids))
    return StoryResult(
        stories=tuple(stories),
        grey=tuple(grey),
        thresholds=Thresholds(
            series=series if vectored else None,
            pairs=len(ordered),
            duplicate=t_dup,
            story=t_story,
            story_cross_language=None if t_story is None else t_story - params.cross_language_offset,
            grey_width=params.grey_width,
            window_hours=params.window.total_seconds() / 3600,
            simhash_distance=params.simhash_distance,
        ),
        without_vector=tuple(ids[index] for index in range(count) if index not in units),
    )


def _grey_pair(
    first: Sequence[int],
    second: Sequence[int],
    story_a: Story,
    story_b: Story,
    cosine: Callable[[int, int], float | None],
    pair_threshold: Callable[[int, int], float],
    ids: Sequence[str],
) -> GreyPair:
    values: list[float] = []
    limits: list[float] = []
    closest: tuple[float, int, int, float] | None = None
    for a in first:
        for b in second:
            key = (a, b) if a < b else (b, a)
            value = cosine(*key)
            if value is None:
                continue
            limit = pair_threshold(*key)
            values.append(value)
            limits.append(limit)
            if closest is None or value - limit > closest[0]:
                closest = (value - limit, key[0], key[1], value)
    assert closest is not None
    return GreyPair(
        story_a=story_a.story_id,
        story_b=story_b.story_id,
        similarity=sum(values) / len(values),
        threshold=sum(limits) / len(limits),
        candidate_a=ids[closest[1]],
        candidate_b=ids[closest[2]],
        cosine=closest[3],
    )


def save_stories(store: DiscoveryStore | None, run_id: str, result: StoryResult, *, now: datetime | None = None) -> int:
    """A run's stories into `stories` of the search file, fourteen days, the run's earlier ones replaced. How many."""

    if store is None:
        return 0
    rows = [StoryRow(story.story_id, story.head, story.size) for story in result.stories]
    return store.put_stories(run_id, rows, result.assignment, now=now)
