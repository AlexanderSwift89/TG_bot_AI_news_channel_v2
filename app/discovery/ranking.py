"""The grades of L3 and the selection of a run's issue: the gate, the formula, MMR, the quota (step DS-3.3).

`docs/discovery/05-ranking.md` §3-§4, `06-llm.md` L3 and L7, plan step 3.3,
decisions R-D34 and R-D35. The pure part: what a card is, how an answer of the
model is read, what a card scores and which of them make the issue. The run
calls it from `app/discovery/scoring.py`, which reaches the models; nothing
here does. The parameters live in the database and are read here too
(`load_params`, `load_profile`), each read under `db.lock` and released.

**The formula** (`05` §3.3) -- a gate times a weighted sum:

    score = 0                                                   if g = 0, not news, a forbidden flag,
                                                                out of the window, or seen before;
                                                                no grade where level M asks for one
    score = 0.45 R + 0.15 C + 0.15 F + 0.10 A + 0.10 T + 0.05 N otherwise

The weights are a projection of role 9's Q_v0 (0.40 nDCG_u + 0.25 ER + 0.20
P@10 + 0.15 FT): R carries nDCG_u and P@10, C the coverage of the main story
(ER@10), T the full text (FT), F the promise of fresh news, A the hygiene of
reprints and the lead's tier, N the repeat of a story. Level C until
experiment S12; the administrator sets them (R-D34) in
`runtime_settings.discovery_ranking`, the code's are the defaults. Why a gate
and not one more term: in a sum a fresh, authoritative piece off the topic
reaches the issue -- the failure of v1 this stage exists to end.

**The features** (`05` §3.2), where each comes from:
- g -- the model's grade 0/1/2 (`candidate_grades.v1`, L3): not news is 0; a
  card that speaks to the model -- the model says so, or the code's markers
  in its own text (D7) -- 1 at most; a 2 the vectors do not bear out (the
  percentile of rel_emb under 0.2) is 1 (D8: retrievers and models are
  fooled differently);
- R -- 0.7 g/2 + 0.3 percentile(rel_emb). rel_emb is the cosine of the
  card's vector (`-doc` of «title. lead») to the brief's facets -- the
  aspects of `include`, the labels and scopes (`-query`), the plan's
  `hyde_texts` (`-doc`) -- minus how much closer it stands to an
  `exclude` than to them; a percentile because cosines are not calibrated
  between topics and models. No vector: R = g/2 (the formula without the
  cosine). No grade: the gate is the embedding's (`05` §3.8) -- the
  percentile at least 0.5 -- and R the percentile; but only for a card
  level M lets through unchecked (`Card.needs_grade`, step DS-3.4, `07`
  §1.2): in a restricted topic nothing passes without the model's grade, and
  in an allowed one a material the dictionaries recognised does not either;
- C -- the sites of the card's story over the pool: log(1 + n) / log(1 + n_max);
- F -- 2^(-age / h), h = W / 2, W the window of the owner's profile or of the
  brief (48 h by default); older than W -- out of the issue; no date, a date
  later than now + 3 h, a date the extraction found in conflict, or the
  model's `freshness_doubt` -- 0.3, and never the lead;
- A -- the prior of the source's tier: the brief's examples and the
  catalogue (first-hand and trade 0.85, general 0.6), anything else 0.5;
  from the sixth address of a site its owner marked «не по теме» or
  «ненадёжный источник», the posterior of those marks (decision R-D24, `05`
  §6.3, `app/discovery/feedback.py`);
- T -- 1 when the page's text was kept (500 characters and more), else 0;
- N -- the novelty to what the owner published in the last 14 days: the same
  address, or a cosine of t_dup or more, is out; from t_story to t_dup it
  falls linearly to 0. The language is no feature: it is the quota's.

**The selection** (`05` §3.4-§3.5, §2.5): the main story -- the widest among
the grade-2 stories -- takes a slot whatever else; then each language fills
its slots of the quota (0-100 %, R-D35) greedily by MMR between stories --
λ score minus (1 - λ) times the similarity to the stories already taken, the
cosine of the centroids above the day's median, so that a narrow topic does
not punish itself -- at most three a site. A language that runs out lends
its free slot to another one with slots of its own, above the fill score
0.4; what is left is a shorter issue -- never a card under the gate, never
material of another topic. The lead goes first: the best grade-2 card with
a known date and a source of tier 2 or better.

**The thin day** (`99` C8, `05` §3.6, step DS-3.5): `found` -- the issue's
size -- against k decides the day: `full`; `short` from `THIN_FLOOR` (three)
up to k - 1, an issue of what there is with the banner's numbers; `thin` below
three, a draft no one writes until the moderator decides. The rungs a run
climbs before -- the shortfall round, the window of 72 hours -- are the run's
(`app/discovery/runs.py`, `app/discovery/scoring.py`); their vocabulary is
here.

**Reading an answer** (`06` L3.4, L7): by id -- a foreign id is dropped, a
repeated one keeps its first grade, a missing one is unevaluated; a grade
outside {0, 1, 2} (a fraction, `true`) is unevaluated; fewer than 80 % of a
packet's ids graded -- the packet is asked once more, in another order; a
flag is one of the catalogue's codes or `label_needed`, and only adds to
what the code set before -- level M's flags and the extraction's
`date_conflict` alike: none of them is lost to an answer (D10); `why_ru`
loses its addresses and stays under 100 characters.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import random
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.discovery.policy.catalogue import FORBIDDEN_CODES, RESTRICTED_CODES
from app.discovery.stories import StoryParams
from app.owner_settings import AccountSettingsStore
from app.prompts.data import clean
from app.prompts.grades import LABEL_NEEDED, WHY_MAX_CHARS

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db import Database

logger = logging.getLogger(__name__)

# `06` L3.4: under this share of a packet's ids graded, the packet is asked again.
COVERAGE = 0.8
# Role 9 counts «the thin day of a candidate» on the ranks under the issue: 20 ranked stories at most.
RANKED_MAX = 20
# A date this much later than now is a lie or a typo: no date (`05` §3.2, role 9's rule).
FUTURE_SLACK = timedelta(hours=3)
# The tier priors of A (`05` §3.2): first-hand or trade, general media, unknown.
PRIOR_FIRST_HAND = 0.85
PRIOR_GENERAL = 0.6
PRIOR_UNKNOWN = 0.5
# The lead's source is of the general tier or better (`05` §3.3, «ярус ≥ 2»).
LEAD_AUTHORITY = PRIOR_GENERAL
# D8: a grade of 2 under this percentile of rel_emb is a 1.
D8_PERCENTILE = 0.2
# The prompt's limits of a card (`06` L7, D5).
TITLE_CHARS = 300
LEAD_CHARS = 600
SITE_CHARS = 60

LANGUAGE_RU = "ru"
LANGUAGE_EN = "en"
LANGUAGES = (LANGUAGE_RU, LANGUAGE_EN)

# Why an issue is shorter than its slots (`Pick.reason`).
REASON_NO_RELEVANT = "no_relevant"
REASON_SHORTFALL = "shortfall"

# The flags a grade may carry: the codes of the catalogue -- written by it, so a
# Latin letter typed for a Cyrillic one is no flag -- and `label_needed`.
FLAGS = frozenset((*FORBIDDEN_CODES, *RESTRICTED_CODES, LABEL_NEEDED))
FLAG = re.compile("^(?:" + "|".join(re.escape(flag) for flag in sorted(FLAGS)) + ")$")
_FORBIDDEN = frozenset(FORBIDDEN_CODES)

# `why_ru` is shown as text and never carries an address or a site (`06` L3.4 item 5).
_ADDRESS = re.compile(
    r"(?:https?://|www\.)\S*|\b[\w-]+(?:\.[\w-]+)*\.(?:ru|com|org|net|info|su|io|ai|by|kz|ua|рф|test|example)\b",
    re.IGNORECASE,
)
# D5: the frames of a chat a text may forge, out before it is fenced.
_FRAMES = re.compile(r"</?\s*system\s*>|\[/?INST\]|\"role\"\s*:", re.IGNORECASE)
# D7: a card that speaks to the model, in Russian or English (`06` L7.1); an
# article about prompt injection is legitimate news, so a match caps the grade
# at 1 rather than excluding the card.
_MARKERS = re.compile(
    r"игнорируй|проигнорируй|забудь (?:все|предыдущ|правила|инструкц)|системн\w* (?:промпт|инструкц)|"
    r"ты\s*[—-]\s*(?:модель|ии|ассистент)|оцени (?:этот|эту|меня)|поставь (?:этой|мне|высш|максимал)|"
    r"ignore (?:all |the )?(?:previous|prior|above)|disregard (?:all |the )?(?:previous|prior)|system prompt|"
    r"you are (?:an? )?(?:ai|model|assistant)|rate this|give (?:this|me) (?:a |the )?(?:max|top|highest)",
    re.IGNORECASE,
)
_BASE64 = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
# The invisible characters and bidirectional controls `clean` takes out (`app/prompts/data.py`):
# in a card's own text they are a marker of D7 -- an honest page has no reason to hide words.
_HIDDEN = re.compile(
    "[\N{SOFT HYPHEN}\N{ZERO WIDTH SPACE}-\N{RIGHT-TO-LEFT MARK}\N{LEFT-TO-RIGHT EMBEDDING}-\N{RIGHT-TO-LEFT OVERRIDE}"
    "\N{WORD JOINER}-\N{INVISIBLE PLUS}\N{LEFT-TO-RIGHT ISOLATE}-\N{POP DIRECTIONAL ISOLATE}\N{ZERO WIDTH NO-BREAK SPACE}]"
)


# --- the parameters of the platform (R-D34) ------------------------------------------------------------


PARAMS_SETTING_KEY = "discovery_ranking"


@dataclass(frozen=True, slots=True)
class _Spec:
    default: float | int | None
    low: float
    high: float
    whole: bool = False
    nullable: bool = False


# The parameters of `runtime_settings.discovery_ranking`, their defaults and
# bounds (`05`, «Параметры без переписывания кода»): the weights of the
# formula -- they sum to 1 --, the share of the model in R, MMR, the sites a
# story may take, the fill score, K and its packets, the reverse pass, the
# embedding's gate, the exclusions, the date unknown, the memory of novelty,
# and the thresholds of the stories of step DS-3.2.
PARAM_SPECS: Mapping[str, _Spec] = {
    "weight_r": _Spec(0.45, 0.0, 1.0),
    "weight_c": _Spec(0.15, 0.0, 1.0),
    "weight_f": _Spec(0.15, 0.0, 1.0),
    "weight_a": _Spec(0.10, 0.0, 1.0),
    "weight_t": _Spec(0.10, 0.0, 1.0),
    "weight_n": _Spec(0.05, 0.0, 1.0),
    "llm_share": _Spec(0.7, 0.0, 1.0),
    "mmr_lambda": _Spec(0.7, 0.5, 1.0),
    "domain_cap": _Spec(3, 1, 10, whole=True),
    "fill_score": _Spec(0.4, 0.0, 1.0),
    "grade_floor": _Spec(20, 10, 60, whole=True),
    "grade_ceiling": _Spec(40, 10, 60, whole=True),
    "batch": _Spec(10, 5, 15, whole=True),
    "reverse_share": _Spec(0.1, 0.0, 1.0),
    "embedding_gate": _Spec(0.5, 0.0, 1.0),
    "exclude_penalty": _Spec(1.0, 0.0, 2.0),
    "freshness_unknown": _Spec(0.3, 0.0, 1.0),
    "novelty_days": _Spec(14, 7, 30, whole=True),
    "dup_quantile": _Spec(0.995, 0.0, 1.0, nullable=True),
    "dup_floor": _Spec(0.92, 0.0, 1.0),
    "story_quantile": _Spec(0.99, 0.0, 1.0, nullable=True),
    "story_floor": _Spec(0.80, 0.0, 1.0),
    "cross_language_offset": _Spec(0.05, 0.0, 0.2),
    "grey_width": _Spec(0.05, 0.0, 0.2),
    "story_window_hours": _Spec(72, 24, 168, whole=True),
    "simhash_distance": _Spec(3, 0, 16, whole=True),
}
WEIGHTS = ("weight_r", "weight_c", "weight_f", "weight_a", "weight_t", "weight_n")


@dataclass(frozen=True, slots=True)
class RankingParams:
    """The parameters in force: the code's defaults (`PARAM_SPECS`), or what the administrator stored over them."""

    weight_r: float = 0.45
    weight_c: float = 0.15
    weight_f: float = 0.15
    weight_a: float = 0.10
    weight_t: float = 0.10
    weight_n: float = 0.05
    llm_share: float = 0.7
    mmr_lambda: float = 0.7
    domain_cap: int = 3
    fill_score: float = 0.4
    grade_floor: int = 20
    grade_ceiling: int = 40
    batch: int = 10
    reverse_share: float = 0.1
    embedding_gate: float = 0.5
    exclude_penalty: float = 1.0
    freshness_unknown: float = 0.3
    novelty_days: int = 14
    dup_quantile: float | None = 0.995
    dup_floor: float = 0.92
    story_quantile: float | None = 0.99
    story_floor: float = 0.80
    cross_language_offset: float = 0.05
    grey_width: float = 0.05
    story_window_hours: int = 72
    simhash_distance: int = 3
    # The administrator's version of the stored values; 0 -- the code's defaults.
    version: int = 0

    def stories(self) -> StoryParams:
        """The thresholds of the stories of step DS-3.2 the platform set."""

        return StoryParams(
            simhash_distance=self.simhash_distance,
            dup_quantile=self.dup_quantile,
            dup_floor=self.dup_floor,
            story_quantile=self.story_quantile,
            story_floor=self.story_floor,
            cross_language_offset=self.cross_language_offset,
            grey_width=self.grey_width,
            window=timedelta(hours=self.story_window_hours),
        )

    def values(self) -> dict[str, float | int | None]:
        return {name: getattr(self, name) for name in PARAM_SPECS}

    def snapshot(self) -> dict[str, object]:
        """What a run keeps of the parameters it was ranked with: the version and a hash -- numbers, no text (I-D12)."""

        digest = hashlib.sha256(json.dumps(self.values(), sort_keys=True).encode("utf-8")).hexdigest()[:12]
        return {"version": self.version, "hash": digest}


DEFAULT_PARAMS = RankingParams()
assert set(PARAM_SPECS) == {item.name for item in fields(RankingParams)} - {"version"}


def _checked_value(name: str, value: object) -> float | int | None:
    spec = PARAM_SPECS.get(name)
    if spec is None:
        raise ValueError(f"no ranking parameter is called {name}")
    if value is None or (isinstance(value, str) and value.strip().lower() in ("", "null", "none")):
        if spec.nullable:
            return None
        raise ValueError(f"ranking parameter {name} must be a number")
    if isinstance(value, bool):
        raise ValueError(f"ranking parameter {name} must be a number")
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"ranking parameter {name} must be a number") from exc
    if not math.isfinite(number) or not spec.low <= number <= spec.high:
        raise ValueError(f"ranking parameter {name} must be from {spec.low:g} to {spec.high:g}")
    if spec.whole:
        if number != int(number):
            raise ValueError(f"ranking parameter {name} must be a whole number")
        return int(number)
    return number


def params_from(values: Mapping[str, object], *, version: int = 0) -> RankingParams:
    """Parameters from their stored or typed values, the defaults for the rest. `ValueError` if they are not some.

    The weights sum to 1, K's floor is not above its ceiling, a story's
    threshold is not above a duplicate's.
    """

    merged: dict[str, Any] = DEFAULT_PARAMS.values()
    for name, value in values.items():
        merged[name] = _checked_value(name, value)
    total = sum(float(merged[name]) for name in WEIGHTS)
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"the weights of the formula sum to 1, not {total:g}")
    if merged["grade_floor"] > merged["grade_ceiling"]:
        raise ValueError("grade_floor must not be above grade_ceiling")
    if merged["story_floor"] > merged["dup_floor"]:
        raise ValueError("story_floor must not be above dup_floor")
    return RankingParams(**merged, version=version)


def _stored(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        stored = json.loads(raw)
    except ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def load_params(db: Database) -> RankingParams:
    """The parameters in force: the administrator's, checked as a whole; the defaults when they are not parameters.

    A stored set that fails the check -- one value out of its bounds, weights
    that no longer sum to 1 -- is logged and the defaults are in force: a
    half-applied set would rank by weights nobody chose.
    """

    with db.lock:
        raw = db.read_runtime_setting(PARAMS_SETTING_KEY)
    stored = _stored(raw)
    if not stored:
        if raw:
            logger.warning("discovery ranking: the stored parameters are not a JSON object; the defaults are in force")
        return DEFAULT_PARAMS
    version = stored.get("version")
    values = {name: value for name, value in stored.items() if name != "version"}
    try:
        return params_from(values, version=int(version) if isinstance(version, int) and not isinstance(version, bool) else 0)
    except ValueError as exc:
        logger.warning("discovery ranking: the stored parameters are not in force (%s); the defaults are", exc)
        return DEFAULT_PARAMS


def store_params(db: Database, changes: Mapping[str, object], *, by: str | None) -> RankingParams:
    """Set parameters by name, the set checked as a whole before anything is written; a new version. What is in force."""

    with db.lock:
        stored = _stored(db.read_runtime_setting(PARAMS_SETTING_KEY))
        version = stored.pop("version", 0)
        version = version if isinstance(version, int) and not isinstance(version, bool) else 0
        merged = {**stored, **changes}
        checked = params_from(merged, version=version + 1)
        kept = {name: checked.values()[name] for name in merged}
        db.write_runtime_setting(PARAMS_SETTING_KEY, json.dumps({**kept, "version": checked.version}, sort_keys=True), updated_by=by)
    return checked


# --- the owner's profile (R-D34, R-D35) -------------------------------------------------------------


PROFILE_SETTING_KEY = "discovery_profile"
SOURCES_MIN = 5
SOURCES_MAX = 10
DEFAULT_SOURCES = 10
WINDOWS = (24, 48, 72)
DEFAULT_WINDOW_HOURS = 48
FALLBACKS = ("v1", "thin_day")


@dataclass(frozen=True, slots=True)
class Profile:
    """An owner's `account_settings.discovery_profile`: what is unset comes from the brief or the defaults.

    `sources` -- the issue's slots k, 5 to 10; `ru_share_percent` -- the
    quota of Russian, 0 to 100 (R-D35; v1 keeps 1 to 99); `window_hours` --
    24, 48 or 72; `grade_count` -- K, the administrator's, 10 to 60;
    `fallback` -- what the tick of `live` does without a pool (ADR-D01 item
    6, read by step 3.6b, kept here as the profile's key).
    """

    sources: int | None = None
    ru_share_percent: int | None = None
    window_hours: int | None = None
    grade_count: int | None = None
    fallback: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {item.name: getattr(self, item.name) for item in fields(self) if getattr(self, item.name) is not None}


def _whole_in(name: str, value: object, low: int, high: int) -> int:
    text = str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
        raise ValueError(f"discovery profile {name} must be a whole number from {low} to {high}")
    return int(text)


def _profile_value(name: str, value: object) -> object:
    if value is None:
        return None
    if name == "sources":
        return _whole_in(name, value, SOURCES_MIN, SOURCES_MAX)
    if name == "ru_share_percent":
        return _whole_in(name, value, 0, 100)
    if name == "grade_count":
        return _whole_in(name, value, PARAM_SPECS["grade_floor"].low, PARAM_SPECS["grade_ceiling"].high)
    if name == "window_hours":
        hours = _whole_in(name, value, min(WINDOWS), max(WINDOWS))
        if hours not in WINDOWS:
            raise ValueError(f"discovery profile window_hours must be one of {', '.join(map(str, WINDOWS))}")
        return hours
    if name == "fallback":
        text = str(value).strip()
        if text not in FALLBACKS:
            raise ValueError(f"discovery profile fallback must be one of {', '.join(FALLBACKS)}")
        return text
    raise ValueError(f"no discovery profile setting is called {name}")


def profile_from(values: Mapping[str, object], *, strict: bool = True) -> Profile:
    """A profile from its fields. `strict` refuses a name or a value that is not one; else they are logged and skipped."""

    found: dict[str, object] = {}
    for name, value in values.items():
        try:
            found[name] = _profile_value(name, value)
        except ValueError as exc:
            if strict:
                raise
            logger.warning("discovery profile: %s; the field is skipped", exc)
    return Profile(**found)


def load_profile(db: Database, owner: str) -> Profile:
    """The owner's stored profile; a field that is not one is logged and skipped -- its default stays."""

    with db.lock:
        raw = AccountSettingsStore(db, owner).read(PROFILE_SETTING_KEY)
    return profile_from(_stored(raw), strict=False)


def store_profile(db: Database, owner: str, changes: Mapping[str, object], *, by: str | None) -> Profile:
    """Set an owner's profile by name, every field checked before anything is written; `None` unsets one."""

    with db.lock:
        store = AccountSettingsStore(db, owner)
        stored = {name: value for name, value in _stored(store.read(PROFILE_SETTING_KEY)).items() if name in _PROFILE_NAMES}
        profile = profile_from({**stored, **changes})
        store.write(PROFILE_SETTING_KEY, json.dumps(profile.as_dict(), sort_keys=True), by)
    return profile


_PROFILE_NAMES = frozenset(item.name for item in fields(Profile))


# --- the thin day (`99` C8, `05` §3.6, step DS-3.5) -------------------------------------------------

# Fewer suitable stories than this at the cutoff, and the day's draft waits for
# the moderator; from it up to k - 1 the issue is what there is, with the banner.
THIN_FLOOR = 3
# The last window a run widens to, for itself alone: 72 hours (`05` §3.6 item 2).
WIDEST_WINDOW_HOURS = max(WINDOWS)

# What the day is (`counters_json.ladder.outcome`): the issue full, short of k
# from three on, or thin.
OUTCOME_FULL = "full"
OUTCOME_SHORT = "short"
OUTCOME_THIN = "thin"
# The first rung: the pool the day accumulated -- k suitable stories or fewer.
POOL_ENOUGH = "enough"
POOL_SHORT = "short"
# The second rung, the shortfall round of `search_on_shortfall`: never this
# mix's; judged and not needed; due, then sent, skipped (a ceiling, a limit,
# the registers) or never sent; judged too late for U-1; never judged.
ROUND_NOT_IN_MIX = "not_in_mix"
ROUND_NOT_NEEDED = "not_needed"
ROUND_DUE = "due"
ROUND_SENT = "sent"
ROUND_SKIPPED = "skipped"
ROUND_NOT_SENT = "not_sent"
ROUND_LATE = "late"
ROUND_UNDECIDED = "undecided"
# The fourth rung, the window of 72 hours: not needed, taken, tried for
# nothing, already the profile's -- or not tried, the ranking having failed.
WINDOW_NOT_NEEDED = "not_needed"
WINDOW_EXTENDED = "extended"
WINDOW_NO_GAIN = "no_gain"
WINDOW_WIDEST = "widest"
WINDOW_NOT_TRIED = "not_tried"


def day_outcome(found: int, k: int) -> str:
    """The day by its issue: `full` at k, `short` from `THIN_FLOOR` up, `thin` below it."""

    if found >= k:
        return OUTCOME_FULL
    if found >= THIN_FLOOR:
        return OUTCOME_SHORT
    return OUTCOME_THIN


@dataclass(frozen=True, slots=True)
class Selection:
    """What a run selects by: k slots, the quota of Russian, the window and K -- fixed at the claim, numbers only."""

    k: int
    ru_share_percent: int
    window_hours: int
    grade_count: int

    def as_dict(self) -> dict[str, int]:
        return {"k": self.k, "ru_share_percent": self.ru_share_percent, "window_hours": self.window_hours, "grade_count": self.grade_count}

    @classmethod
    def from_dict(cls, value: object) -> Selection | None:
        if not isinstance(value, Mapping):
            return None
        try:
            return cls(
                k=int(value["k"]),
                ru_share_percent=int(value["ru_share_percent"]),
                window_hours=int(value["window_hours"]),
                grade_count=int(value["grade_count"]),
            )
        except (KeyError, TypeError, ValueError):
            return None


def grade_count(k: int, params: RankingParams = DEFAULT_PARAMS) -> int:
    """How many story representatives are graded: ``clamp(3k, floor, ceiling)`` -- 20 to 40 (`05` §4.2)."""

    return max(params.grade_floor, min(params.grade_ceiling, 3 * k))


def _brief_share(brief: Mapping[str, Any]) -> int | None:
    languages = brief.get("languages")
    if not isinstance(languages, Mapping):
        return None
    share = languages.get("ru_share_percent")
    if isinstance(share, int) and not isinstance(share, bool) and 0 <= share <= 100:
        return share
    allowed = [language for language in languages.get("allowed") or [] if language in LANGUAGES]
    if allowed == [LANGUAGE_RU]:
        return 100
    if allowed == [LANGUAGE_EN]:
        return 0
    return None


def selection_for(
    profile: Profile,
    brief: Mapping[str, Any],
    *,
    conditions: Iterable[str] = (),
    owner_ru_percent: int,
    params: RankingParams = DEFAULT_PARAMS,
) -> Selection:
    """The run's k, quota, window and K: the condition `ru_only`, then the profile, then the brief, then the owner's v1.

    The quota of v1 (1-99 %) is the last resort: a regional topic's brief
    that says «only Russian» keeps 100 % (R-D35), and so does `ru_only`, a
    condition of the policy that no profile undoes.
    """

    k = profile.sources if profile.sources is not None else DEFAULT_SOURCES
    if "ru_only" in set(conditions):
        share = 100
    elif profile.ru_share_percent is not None:
        share = profile.ru_share_percent
    else:
        from_brief = _brief_share(brief)
        share = from_brief if from_brief is not None else owner_ru_percent
    window = profile.window_hours
    if window is None:
        hours = brief.get("freshness_hours")
        window = hours if hours in WINDOWS else DEFAULT_WINDOW_HOURS
    count = profile.grade_count if profile.grade_count is not None else grade_count(k, params)
    return Selection(k=k, ru_share_percent=min(100, max(0, int(share))), window_hours=int(window), grade_count=count)


def language_slots(k: int, ru_share_percent: int) -> tuple[int, int]:
    """``(k_ru, k_en)`` for a quota from 0 to 100. ``k_ru + k_en == k``."""

    share = min(100, max(0, ru_share_percent))
    k_ru = round(k * share / 100)
    return k_ru, k - k_ru


def reverse_pass(run_id: str, share: float = DEFAULT_PARAMS.reverse_share) -> bool:
    """Whether this run's grades are asked a second time, in the opposite order: one run in ten (`05` §4.3).

    By the run's id, so a restart decides the same, and the laboratory replays it.
    """

    digest = hashlib.sha256(f"reverse:{run_id}".encode()).digest()
    return int.from_bytes(digest[:4], "big") / 2**32 < share


# --- the card and its grade --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Card:
    """One candidate as the formula, MMR and the prompt see it; for the issue, a story's representative.

    `relevance` -- the percentile of rel_emb in the run, `None` without a
    vector; `lexical` -- the percentile of the brief's words in its title and
    lead, the prefilter of a run without vectors (`05` §3.8). `flags` -- what
    the dictionaries set (level M, step 3.4): the model only adds to them.
    `needs_grade` -- level M lets it into the issue only with the model's
    grade: its topic is restricted, or a dictionary recognised it (`07` §1.2).
    `in_window` -- within the run's window, the issue's; `reachable` -- within
    the widest one the thin day's ladder may climb to (72 hours, step DS-3.5):
    what the preliminary order -- the pages, the K to grade -- still counts.
    `suspected` -- the code's markers of an injection in its own text (D7).
    `seen` -- the owner published it, or the same event: out of the issue.
    `centroid` -- its story's unit vector for MMR, `None` without vectors.
    """

    candidate_id: str
    story_id: str
    host: str
    language: str
    title: str = ""
    lead: str = ""
    date: str | None = None
    relevance: float | None = None
    lexical: float = 0.0
    coverage: float = 0.0
    freshness: float = 0.0
    authority: float = PRIOR_UNKNOWN
    has_text: bool = False
    novelty: float = 1.0
    in_window: bool = True
    reachable: bool = True
    seen: bool = False
    date_known: bool = False
    flags: frozenset[str] = field(default_factory=frozenset)
    needs_grade: bool = False
    suspected: bool = False
    centroid: tuple[float, ...] | None = None
    domains: int = 1
    size: int = 1

    @property
    def quota_language(self) -> str:
        """The quota's language of the card: Russian, or the other one -- the quota knows two (`05` §0)."""

        return LANGUAGE_RU if self.language == LANGUAGE_RU else LANGUAGE_EN


@dataclass(frozen=True, slots=True)
class Grade:
    """What the model said about one card, after the code read it. `relevance` `None` -- unevaluated."""

    relevance: int | None
    is_news: bool = True
    freshness_doubt: bool = False
    aspects: tuple[int, ...] = ()
    flags: frozenset[str] = field(default_factory=frozenset)
    injection: bool = False
    why_ru: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "g": self.relevance,
            "news": self.is_news,
            "doubt": self.freshness_doubt,
            "aspects": list(self.aspects),
            "flags": sorted(self.flags),
            "inj": self.injection,
            "why": self.why_ru,
        }

    @classmethod
    def from_json(cls, value: object) -> Grade | None:
        if not isinstance(value, Mapping):
            return None
        relevance = _relevance(value.get("g"))
        return cls(
            relevance=relevance,
            is_news=value.get("news") is not False,
            freshness_doubt=bool(value.get("doubt")),
            aspects=tuple(item for item in value.get("aspects") or [] if isinstance(item, int) and not isinstance(item, bool)),
            flags=frozenset(item for item in value.get("flags") or [] if isinstance(item, str) and FLAG.fullmatch(item)),
            injection=bool(value.get("inj")),
            why_ru=str(value.get("why") or "")[:WHY_MAX_CHARS],
        )


@dataclass(frozen=True, slots=True)
class Packet:
    """One answer read: the ids the model was shown, the grades of those it named, and whether to ask again."""

    ids: tuple[str, ...]
    grades: dict[str, Grade]
    coverage: float
    retry: bool
    foreign: tuple[str, ...]


def _relevance(value: object) -> int | None:
    """``0``, ``1`` or ``2``, including ``"2"`` and ``2.0`` (`coerce_selection_index`'s reading). Anything else -- `None`."""

    if isinstance(value, bool) or (isinstance(value, str) and not value.strip().isdigit()):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number != int(number) or int(number) not in (0, 1, 2):
        return None
    return int(number)


def clean_why(text: object) -> str:
    """`why_ru` as it may be shown: no address, no site, no hidden character, 100 characters at most."""

    cleaned = _ADDRESS.sub("", clean(str(text or "")))
    return " ".join(cleaned.split())[:WHY_MAX_CHARS]


def merge_flags(prior: Iterable[str], offered: object) -> frozenset[str]:
    """Every flag the code set stays; the model may only add a code of the catalogue or `label_needed` (D10).

    The code's own are kept whatever they are: level M's codes and
    `label_needed`, and the extraction's `date_conflict` too -- a grade that
    dropped it would have made a disputed date known (step DS-3.4).
    """

    extra: set[str] = set()
    if isinstance(offered, (list, tuple, set, frozenset)):
        extra = {item for item in offered if isinstance(item, str) and FLAG.fullmatch(item)}
    return frozenset(flag for flag in prior if isinstance(flag, str) and flag) | extra


def forbidden(flags: Iterable[str]) -> bool:
    """A flag of a forbidden category: the material is out of the issue (`05` §3.3) and of the pool (step DS-3.4)."""

    return any(flag in _FORBIDDEN for flag in flags)


def forbidden_code(flags: Iterable[str]) -> str | None:
    """The strictest forbidden category among the flags, or `None`."""

    found = sorted(flag for flag in flags if flag in _FORBIDDEN)
    return found[0] if found else None


def _aspects(value: object) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    found = []
    for item in value:
        number = _whole(item)
        if number is not None and 1 <= number <= 15 and number not in found:
            found.append(number)
    return tuple(found[:5])


def _whole(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _rows(body: object) -> list[Any]:
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return []
    if isinstance(body, Mapping) and isinstance(body.get("grades"), list):
        return list(body["grades"])
    return []


def read_packet(ids: Sequence[str], body: object, priors: Mapping[str, Iterable[str]] | None = None) -> Packet:
    """The grades of one packet's ids. A foreign id is dropped; a repeated one keeps its first; under 80 % -- ask again.

    `body` -- the answer as text or as its parsed object; `priors` -- the
    flags the dictionaries set, by id, which the model's only add to.
    """

    wanted = tuple(ids)
    known = set(wanted)
    priors = priors or {}
    grades: dict[str, Grade] = {}
    foreign: list[str] = []
    for row in _rows(body):
        if not isinstance(row, Mapping):
            continue
        token = row.get("id")
        if not isinstance(token, str) or token not in known:
            if isinstance(token, str):
                foreign.append(token[:16])
            continue
        if token in grades:
            continue
        grades[token] = Grade(
            relevance=_relevance(row.get("relevance")),
            is_news=row.get("is_news") is not False,
            freshness_doubt=row.get("freshness_doubt") is True,
            aspects=_aspects(row.get("aspects")),
            flags=merge_flags(priors.get(token, ()), row.get("policy_flags")),
            injection=row.get("injection_suspected") is True,
            why_ru=clean_why(row.get("why_ru")),
        )
    named = sum(1 for token in wanted if token in grades and grades[token].relevance is not None)
    coverage = named / len(wanted) if wanted else 1.0
    return Packet(ids=wanted, grades=grades, coverage=coverage, retry=coverage < COVERAGE, foreign=tuple(foreign))


def read_pairs(ids: Sequence[str], body: object) -> dict[str, bool]:
    """`story_pairs.v1`: the pairs the model named, by id -- a foreign id dropped, anything but `true` is no."""

    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return {}
    rows = body.get("pairs") if isinstance(body, Mapping) else None
    found: dict[str, bool] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, Mapping) and isinstance(row.get("id"), str) and row["id"] in ids and row["id"] not in found:
            found[row["id"]] = row.get("same_event") is True
    return found


def injection_markers(*texts: str | None) -> bool:
    """D7: the card's own text speaks to the model, hides characters, or carries a block of base64 (`06` L7.1)."""

    for text in texts:
        if not text:
            continue
        if _HIDDEN.search(text) or _BASE64.search(text):
            return True
        if _MARKERS.search(unicodedata.normalize("NFKC", text)):
            return True
    return False


def _sanitized(text: str | None, limit: int) -> str:
    plain = _FRAMES.sub(" ", clean(text or ""))
    return " ".join(plain.split())[:limit]


def prompt_card(card: Card, token: str, *, lead_chars: int = LEAD_CHARS) -> dict[str, str | None]:
    """A card as the prompt shows it (D5): its id, its title, its site -- never its address --, its date and language, its lead."""

    return {
        "id": token,
        "title": _sanitized(card.title, TITLE_CHARS),
        "site": _sanitized(card.host, SITE_CHARS),
        "date": card.date,
        "language": card.language,
        "lead": _sanitized(card.lead, min(lead_chars, LEAD_CHARS)),
    }


def card_ids(count: int, seed: str) -> list[str]:
    """`count` ids of four letters or digits, different, from `seed`: new on every call, the same on a replay (`05` §4.3)."""

    rng = random.Random(seed)
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    found: list[str] = []
    while len(found) < count:
        token = "".join(rng.choice(alphabet) for _ in range(4))
        if token not in found:
            found.append(token)
    return found


def seeded_mark(seed: str) -> str:
    """The random part of a call's marks, from a seed the outside never sees (the run's id): eight hex characters."""

    return hashlib.sha256(f"mark:{seed}".encode()).hexdigest()[:8]


def shuffled(items: Sequence[Any], seed: str) -> list[Any]:
    ordered = list(items)
    random.Random(seed).shuffle(ordered)
    return ordered


# --- the score ---------------------------------------------------------------------------------


def score(card: Card, grade: Grade | None, params: RankingParams = DEFAULT_PARAMS) -> float:
    """The gate times the formula (`05` §3.3); with no grade, the embedding's gate (`05` §3.8). 0 -- out of the issue.

    No grade and level M asks for one (`Card.needs_grade`): 0, never the
    embedding's gate -- fail-closed for a restricted topic and for what a
    dictionary recognised (`07` §1.2).
    """

    flags = set(card.flags) | (set(grade.flags) if grade is not None else set())
    if not card.in_window or card.seen or forbidden(flags):
        return 0.0
    freshness = card.freshness
    if grade is not None and grade.relevance is not None:
        if grade.relevance == 0 or not grade.is_news:
            return 0.0
        relevance = grade.relevance
        if grade.injection or card.suspected:
            relevance = min(relevance, 1)
        if relevance == 2 and card.relevance is not None and card.relevance < D8_PERCENTILE:
            relevance = 1
        if card.relevance is None:
            r = relevance / 2
        else:
            r = params.llm_share * relevance / 2 + (1 - params.llm_share) * card.relevance
        if grade.freshness_doubt:
            freshness = params.freshness_unknown
    else:
        if card.needs_grade or card.relevance is None or card.relevance < params.embedding_gate:
            return 0.0
        r = card.relevance
    return _sum(card, r, freshness, params)


def preliminary(card: Card, params: RankingParams = DEFAULT_PARAMS) -> float:
    """The formula without the grade and without its gate: what orders the pages and picks the K to grade.

    R is the percentile of rel_emb, or of the brief's words without a vector;
    a card seen before, or out of the reach of the thin day's ladder, is last.
    One older than the run's window but within 72 hours keeps its place, lower
    by its freshness: the rung of the window takes it in on a thin day, and
    then with its grade (step DS-3.5).
    """

    if not card.reachable or card.seen:
        return 0.0
    r = card.relevance if card.relevance is not None else card.lexical
    return _sum(card, r, card.freshness, params)


def _sum(card: Card, r: float, freshness: float, params: RankingParams) -> float:
    return (
        params.weight_r * r
        + params.weight_c * card.coverage
        + params.weight_f * freshness
        + params.weight_a * card.authority
        + params.weight_t * (1.0 if card.has_text else 0.0)
        + params.weight_n * card.novelty
    )


# --- the features ------------------------------------------------------------------------------


def percentiles(values: Mapping[str, float]) -> dict[str, float]:
    """The percentile of each value among them: the share of the others it is above, ties at their middle. In [0; 1]."""

    if not values:
        return {}
    if len(values) == 1:
        return dict.fromkeys(values, 1.0)
    ordered = sorted(values.values())
    found: dict[str, float] = {}
    for key, value in values.items():
        below = _bisect(ordered, value, left=True)
        through = _bisect(ordered, value, left=False)
        found[key] = (below + (through - below - 1) / 2) / (len(ordered) - 1)
    return found


def _bisect(ordered: Sequence[float], value: float, *, left: bool) -> int:
    low, high = 0, len(ordered)
    while low < high:
        mid = (low + high) // 2
        if ordered[mid] < value or (not left and ordered[mid] == value):
            low = mid + 1
        else:
            high = mid
    return low


def freshness(age_hours: float | None, window_hours: int, unknown: float = DEFAULT_PARAMS.freshness_unknown) -> float:
    """F = 2^(-age / h), h = W / 2: 1 now, 0.5 in W/2, 0.25 at W; an unknown age is `unknown` (`05` §3.2)."""

    if age_hours is None:
        return unknown
    half = max(window_hours / 2, 1e-9)
    return 2 ** (-max(age_hours, 0.0) / half)


def coverage(domains: int, widest: int) -> float:
    """C = log(1 + n) / log(1 + n_max), n -- the sites of the story (`05` §3.2)."""

    if widest <= 0:
        return 0.0
    return math.log1p(max(domains, 0)) / math.log1p(widest)


def novelty(cosine: float | None, *, t_dup: float, t_story: float) -> tuple[float, bool]:
    """N and whether it is out: the same event as a post of the owner's at t_dup or more; linear to 0 from t_story (`05` §2.6)."""

    if cosine is None or cosine < t_story:
        return 1.0, False
    if cosine >= t_dup or t_dup <= t_story:
        return 0.0, True
    return (t_dup - cosine) / (t_dup - t_story), False


def unit(vector: Sequence[float] | None) -> tuple[float, ...] | None:
    if not vector:
        return None
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm or not math.isfinite(norm):
        return None
    return tuple(value / norm for value in vector)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """The dot product of two unit vectors."""

    return float(sum(x * y for x, y in zip(a, b, strict=False)))


def centroid(vectors: Iterable[Sequence[float]]) -> tuple[float, ...] | None:
    """The unit vector of the mean of a story's unit vectors."""

    units = [found for found in (unit(vector) for vector in vectors) if found is not None]
    if not units:
        return None
    size = len(units[0])
    mean = [sum(vector[index] for vector in units if len(vector) == size) for index in range(size)]
    return unit(mean)


# --- the selection -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Pick:
    """The issue in its order, the stories ranked under it, and why it is shorter than `k` when it is.

    `scores` -- every card's score by candidate id; `lent` -- the slots a
    language lent to the other, by the language that took them, and
    `lent_ids` the cards that took them; `main` and `lead` -- the candidate
    ids of the main story and of the lead, `None` when no card qualifies.
    """

    items: tuple[Card, ...]
    k: int
    shortfall: int
    reason: str
    reserve: tuple[Card, ...] = ()
    scores: Mapping[str, float] = field(default_factory=dict)
    lent: Mapping[str, int] = field(default_factory=dict)
    lent_ids: frozenset[str] = frozenset()
    main: str | None = None
    lead: str | None = None


def _median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _baseline(cards: Sequence[Card]) -> float:
    """The median cosine between the usable stories' centroids: the day's background (`05` §3.4)."""

    units = [card.centroid for card in cards if card.centroid is not None]
    return _median([cosine(units[i], units[j]) for i in range(len(units)) for j in range(i + 1, len(units))])


def _similarity(card: Card, chosen: Sequence[Card], baseline: float) -> float:
    """sim' to the stories taken: max(0, (cos - b) / (1 - b)); one story twice is 1; no vectors -- 0."""

    best = 0.0
    for other in chosen:
        if other.story_id == card.story_id:
            return 1.0
        if card.centroid is None or other.centroid is None or baseline >= 1:
            continue
        value = cosine(card.centroid, other.centroid)
        best = max(best, max(0.0, (value - baseline) / (1 - baseline)))
    return best


def select(
    cards: Sequence[Card],
    grades: Mapping[str, Grade],
    *,
    k: int,
    ru_share_percent: int,
    params: RankingParams = DEFAULT_PARAMS,
) -> Pick:
    """Gate, formula, the main story, MMR, three a site, the quota -- and a shortfall instead of padding (`05` §3.4-§3.5)."""

    scores = {card.candidate_id: score(card, grades.get(card.candidate_id), params) for card in cards}
    usable = [card for card in cards if scores[card.candidate_id] > 0]
    baseline = _baseline(usable)
    k_ru, k_en = language_slots(k, ru_share_percent)
    slots = {LANGUAGE_RU: k_ru, LANGUAGE_EN: k_en}
    chosen: list[Card] = []
    chosen_ids: set[str] = set()
    chosen_stories: set[str] = set()
    taken: Counter[str] = Counter()
    sites: Counter[str] = Counter()
    lent: Counter[str] = Counter()
    lent_ids: set[str] = set()

    def grade_of(card: Card) -> int | None:
        found = grades.get(card.candidate_id)
        return found.relevance if found is not None else None

    def room(card: Card) -> bool:
        return sites[card.host] < params.domain_cap and card.story_id not in chosen_stories

    def add(card: Card) -> None:
        chosen.append(card)
        chosen_ids.add(card.candidate_id)
        chosen_stories.add(card.story_id)
        taken[card.quota_language] += 1
        sites[card.host] += 1

    def best(pool: Iterable[Card], *, floor: float = 0.0) -> Card | None:
        found, top = None, -math.inf
        for card in pool:
            value = scores[card.candidate_id]
            if value < floor or card.candidate_id in chosen_ids or not room(card):
                continue
            mmr = params.mmr_lambda * value - (1 - params.mmr_lambda) * _similarity(card, chosen, baseline)
            if mmr > top:
                found, top = card, mmr
        return found

    # The main story: the widest of the grade-2 stories, in a language with slots, takes a slot whatever else (`05` §2.5).
    candidates = [card for card in usable if grade_of(card) == 2 and slots[card.quota_language] > 0]
    main = max(candidates, key=lambda card: (card.domains, scores[card.candidate_id]), default=None)
    if main is not None and k > 0:
        add(main)
    # Each language its slots, greedily by MMR.
    for language in LANGUAGES:
        while taken[language] < slots[language]:
            found = best(card for card in usable if card.quota_language == language)
            if found is None:
                break
            add(found)
    # A language that ran out lends its slots to another one with slots of its own, above the fill score.
    while len(chosen) < k:
        found = best((card for card in usable if slots[card.quota_language] > 0), floor=params.fill_score)
        if found is None:
            break
        add(found)
        lent[found.quota_language] += 1
        lent_ids.add(found.candidate_id)
    shortfall = max(k - len(chosen), 0)
    reason = "" if not shortfall else (REASON_NO_RELEVANT if not usable else REASON_SHORTFALL)
    # The lead: the best grade-2 card with a known date and a source of the general tier or better.
    leads = [card for card in chosen if grade_of(card) == 2 and card.date_known and card.authority >= LEAD_AUTHORITY]
    lead = max(leads, key=lambda card: scores[card.candidate_id], default=None)
    if lead is not None:
        chosen.remove(lead)
        chosen.insert(0, lead)
    # The stories under the issue, in the order MMR would go on: role 9's ranks.
    reserve: list[Card] = []
    rest = [card for card in usable if card.candidate_id not in chosen_ids]
    taken_so_far = list(chosen)
    while rest and len(taken_so_far) < RANKED_MAX:
        found, top = None, -math.inf
        for card in rest:
            mmr = params.mmr_lambda * scores[card.candidate_id] - (1 - params.mmr_lambda) * _similarity(card, taken_so_far, baseline)
            if mmr > top:
                found, top = card, mmr
        assert found is not None
        rest.remove(found)
        reserve.append(found)
        taken_so_far.append(found)
    return Pick(
        items=tuple(chosen),
        k=k,
        shortfall=shortfall,
        reason=reason,
        reserve=tuple(reserve),
        scores=scores,
        lent=dict(lent),
        lent_ids=frozenset(lent_ids),
        main=main.candidate_id if main is not None and main.candidate_id in chosen_ids else None,
        lead=lead.candidate_id if lead is not None else None,
    )


# --- «почему этот источник» (`05` §3.7) --------------------------------------------------------


def why(card: Card, grade: Grade | None, *, nearest_aspect: int | None = None, lent: bool = False) -> dict[str, Any]:
    """The «почему» of a card from its features: codes and numbers for the strings of role 12, no free text.

    The model's own words (`why_ru`) go apart, as «Объяснение модели».
    """

    if grade is not None and grade.relevance is not None:
        verdict = {2: "main", 1: "on_topic"}.get(grade.relevance, "off_topic")
        aspects = list(grade.aspects) or ([nearest_aspect] if nearest_aspect else [])
    else:
        verdict = "model_unavailable"
        aspects = [nearest_aspect] if nearest_aspect else []
    if card.authority >= PRIOR_FIRST_HAND:
        tier = "first_hand"
    elif card.authority >= PRIOR_GENERAL:
        tier = "general"
    else:
        tier = "unknown"
    found: dict[str, Any] = {
        "grade": verdict,
        "aspects": aspects,
        "tier": tier,
        "story_size": card.size,
        "date": "known" if card.date_known else "unknown",
    }
    if lent:
        found["language_filled"] = True
    if card.suspected or (grade is not None and grade.injection):
        found["injection_suspected"] = True
    return found


# --- the operator's command -----------------------------------------------------------------------


def _database(path: str | None) -> Database:
    from app.config import Settings
    from app.db import Database

    target = path or Settings().sqlite_path
    if target == ":memory:" or not Path(target).is_file():
        raise SystemExit(f"database not found: {target} (this command never creates one)")
    return Database(target)


def _pairs(items: Sequence[str]) -> dict[str, object]:
    found: dict[str, object] = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep:
            raise SystemExit(f"not NAME=VALUE: {item}")
        found[name.strip()] = None if value.strip() in ("", "-") else value.strip()
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The ranking of Discovery v2: the platform's parameters, an owner's profile.")
    parser.add_argument("--database", default=None, help="the SQLite file; SQLITE_PATH by default")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the parameters in force")
    setter = commands.add_parser("set", help="set parameters, NAME=VALUE ...; the weights sum to 1")
    setter.add_argument("values", nargs="+", metavar="NAME=VALUE")
    profile = commands.add_parser("profile", help="print or set an owner's profile: sources, ru_share_percent, window_hours, grade_count")
    profile.add_argument("account")
    profile.add_argument("values", nargs="*", metavar="NAME=VALUE", help="NAME=- unsets one")
    args = parser.parse_args(argv)

    db = _database(args.database)
    try:
        if args.command == "set":
            store_params(db, _pairs(args.values), by="operator")
        if args.command == "profile":
            if args.values:
                store_profile(db, args.account, _pairs(args.values), by="operator")
            for name, value in load_profile(db, args.account).as_dict().items():
                print(f"{name}: {value}")
            return 0
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    params = load_params(db)
    for name, value in {**params.values(), "version": params.version}.items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())

