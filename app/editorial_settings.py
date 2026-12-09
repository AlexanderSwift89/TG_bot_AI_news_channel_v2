"""The moderator's settings: what the console changes and the generation reads.

Publication time, language quota, article length range, generation providers,
tuning presets and the weekly topic plan -- six things kept in a `SettingsStore`
(`app/owner_settings.py`; today `runtime_settings`), each with its `.env` seed
as the fallback, each restored at startup and after every save. Moved out of
`AINewsService` as written: the most isolated of its domains, one table, no
network, no material.

This object holds the values; the generator is told them. `load()` reads
every setting into a field and `apply_to()` pushes the five the generator
needs -- providers, profile, topic catalogue, edition, AI top-up, length range -- so the cards the
console shows are computed from what is stored here and never from the
generator's state. That distinction is invisible with one owner and decisive
with several: the generator carries whichever owner's selection was applied
last (`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).

`load()` runs once at startup. Each `update_*` writes its row under `db.lock`
and re-reads it, so the value in force is always the stored one.

Two more values are the administrator's to set for an owner rather than the
owner's: the feeds their day reads (`app/source_feeds.py`, step DS-0b.1 of the
Discovery v2 stage 2 plan) and whether a short day of theirs is topped up with
other AI material (step DS-0b.2). They are kept the same way, and only an
administrator's route writes them (`app/api/settings.py`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.body_length import (
    BODY_LENGTH_SETTING_KEY,
    MAX_BODY_CHARS_CEILING,
    MIN_BODY_CHARS_FLOOR,
    MIN_BODY_LENGTH_GAP,
    BodyLength,
    env_body_length,
    normalize_body_length,
    parse_stored,
)
from app.calendar_logic import draft_generation_time, normalize_publish_time
from app.config import Settings
from app.content_generation import (
    CONTENT_PROVIDER_CHOICES,
    IMAGE_PROVIDER_CHOICES,
    LLM_TEXT_PROVIDERS,
    content_provider_configured,
    image_provider_configured,
    resolve_content_provider_for,
    resolve_image_provider_for,
    topic_label,
)
from app.db import Database, synchronized
from app.dedup import MAX_RU_PERCENT, MIN_RU_PERCENT, normalize_ru_percent, ru_percent_from_ratio
from app.edition import AI_EDITION, Edition
from app.generation_profile import (
    DEFAULT_PRESET_ID,
    MAX_NAME_CHARS,
    MAX_PRESETS,
    THINKING_SAFE_MAX_TOKENS,
    GenerationPreset,
    GenerationProfile,
    builtin_models,
    default_preset,
    effective_image_preset,
    effective_text_preset,
    hydrate_preset_for_editor,
    image_parameter_specs,
    read_stored_profile,
    serialize_profile,
    text_parameter_specs,
    validate_profile_payload,
)
from app.owner_settings import RuntimeSettingsStore, SettingsStore
from app.source_feeds import (
    MAX_FEED_URL_CHARS,
    MAX_SOURCE_FEEDS,
    SOURCE_FEEDS_SETTING_KEY,
    read_stored_source_feeds,
    serialize_source_feeds,
    validate_source_feeds,
)
from app.topic_plan import (
    EMPTY_PLAN_DETAIL,
    TopicPlan,
    default_plan,
    read_stored_plan,
    serialize_plan,
    validate_plan_payload,
    weekday_options,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.content_generation import ContentGenerator

logger = logging.getLogger(__name__)

# What a topic plan passes before it is written: the plan, the plan in force,
# who saves. It raises to refuse the save (the topic policy, step DS-1.5).
PlanCheck = Callable[[TopicPlan, TopicPlan, "str | None"], None]

# `runtime_settings` keys holding the moderator's provider selection.
CONTENT_PROVIDER_SETTING_KEY = "content_provider"
IMAGE_PROVIDER_SETTING_KEY = "image_provider"

# `runtime_settings` key holding the moderator's tuning presets and which one is
# switched on. Deliberately separate from the two provider keys above rather than
# absorbing them: those answer "which network", this answers "which model of it,
# and with what parameters". A preset may *set* the network -- activating one
# writes the provider keys -- but it never becomes a second place to read it
# from, so the two can never disagree.
GENERATION_PROFILE_SETTING_KEY = "generation_profile"

# Settings key holding an owner's topic catalogue and weekday schedule. While the
# row is absent the administrator's plan is derived from `DAILY_TOPICS`, so a
# service that has never been edited behaves exactly as it did before the key
# existed; a moderator's plan is empty (`moderator-empty-topic-plan-v1`).
TOPIC_PLAN_SETTING_KEY = "topic_plan"

# `runtime_settings` key recording that the moderators who had no plan of their
# own were given the configured one, once (`moderator-empty-topic-plan-v1`): a
# moderator's missing plan now means an empty plan, and the ones already working
# must not wake up on the new image without topics. The value is how many plans
# were written; the key alone stops the step from running again, so a moderator
# registered afterwards starts empty. `deploy/db_counters.py` repeats this key.
TOPIC_PLAN_SEED_MARKER = "topic_plan_moderators_seeded"

# The author of a plan the service wrote from the configuration rather than a
# person: what the console shows as «План сохранил …» for a seeded plan.
TOPIC_PLAN_SEED_ACTOR = "system:configuration"

# `runtime_settings` key holding the moderator's publication time. While the row is
# absent the service publishes at `PUBLISH_TIME` from `.env`, so an installation that
# has never been edited behaves exactly as it did before the key existed.
PUBLISH_TIME_SETTING_KEY = "publish_time"

# `account_settings` key holding whether the scheduler prepares and releases this
# owner's day by itself. Absent means the owner's own default: on for the
# administrator, whose day this service has always published by itself, off for a
# moderator, who asks for it once their desk is set up.
DAILY_SCHEDULE_SETTING_KEY = "daily_schedule_enabled"

# `runtime_settings` key holding the moderator's language quota, stored as the Russian
# share in whole percent. While the row is absent the quota comes from `RU_RATIO`/`EN_RATIO`
# in `.env`, so an installation that has never been edited behaves exactly as before.
LANGUAGE_QUOTA_SETTING_KEY = "language_quota"

# `account_settings` key holding whether a short day of this owner is topped up
# with other AI material (`ContentGenerator.expand_topic_pool`, step DS-0b.2 of
# the Discovery v2 stage 2 plan). Absent means the owner's own default: on for
# the administrator, whose niche the AI top-up was written for, off for
# everybody else -- for a niche that is not AI it brought somebody else's news.
# Only the administrator switches it.
AI_TOP_UP_SETTING_KEY = "ai_top_up"


class EditorialSettings:
    """The moderator's settings, each restored from the store or its `.env` seed."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        generator: "ContentGenerator",
        store: SettingsStore | None = None,
        default_daily_schedule: bool = True,
        seed_topics_from_config: bool = True,
        edition: Edition | None = AI_EDITION,
        plan_check: PlanCheck | None = None,
        default_ai_top_up: bool = True,
    ) -> None:
        self.settings = settings
        self.db = db
        self.generator = generator
        self.store: SettingsStore = store if store is not None else RuntimeSettingsStore(db)
        # What automatic publication means for this owner while they have saved
        # nothing: the administrator keeps the behaviour this service has always
        # had, a moderator starts with a desk the scheduler does not touch.
        self._default_daily_schedule = default_daily_schedule
        # The same question for the topic plan: the administrator's missing plan
        # is the configuration, a moderator's is empty -- for them the
        # configuration is a template (`moderator-empty-topic-plan-v1`).
        self._seed_topics_from_config = seed_topics_from_config
        # The niche the owner's prompts speak for (`app/edition.py`). The
        # administrator's is AI; a moderator has none until a brief brings one,
        # and `None` makes every prompt name the rubric of its material instead
        # (step DS-0.7b, clarification У-5). Not stored: the owner decides it,
        # not a setting a moderator edits.
        self._edition = edition
        # The topic policy's check of a plan before it is written: the rubrics
        # a save adds or changes pass the dictionaries, and a forbidden one
        # refuses the save (step DS-1.5, clarification U-4). The owner's
        # service gives it; a set built bare checks nothing.
        self._plan_check = plan_check
        # Whether a short day borrows other AI material while the
        # administrator has switched nothing for this owner (`AI_TOP_UP_SETTING_KEY`).
        self._default_ai_top_up = default_ai_top_up
        self._ai_top_up = default_ai_top_up
        self._topic_plan: TopicPlan
        self._topic_plan_error: str | None = None
        # The provider selection as stored: `None` is "auto", i.e. `.env` decides.
        self._content_provider: str | None = None
        self._image_provider: str | None = None
        # The owner's own feeds; empty -- their day reads `RSS_URLS`.
        self._source_feeds: tuple[str, ...] = ()
        self._source_feeds_error: str | None = None
        # The owner's article length range; `None` is "not saved", the `.env` pair.
        self._body_length: BodyLength | None = None

    def load(self) -> None:
        """Restore every setting after a restart, in the order they depend on each other.

        Providers before the profile: the network the active preset pins is
        already in the provider keys, and `_apply_stored_provider_settings()`
        stays the single path that decides which network runs.
        """
        self._apply_stored_provider_settings()
        self._apply_stored_generation_profile()
        self._apply_stored_topic_plan()
        self._apply_stored_publish_time()
        self._apply_stored_body_length()
        self._apply_stored_daily_schedule()
        self._apply_stored_language_quota()
        self._apply_stored_source_feeds()
        self._apply_stored_ai_top_up()

    def apply_to(self, generator: "ContentGenerator | None" = None) -> None:
        """Tell the generator the five things it reads from here.

        The one place this object reaches the generator. It runs at the start of
        every generation for this owner: the generator serves one owner at a
        time under the generation lock, and this is how it is told which.
        Defaults to the generator this set was built with -- there is one per
        process, and every set points at it.
        """
        generator = generator or self.generator
        generator.set_provider_overrides(
            content_provider=self._content_provider,
            image_provider=self._image_provider,
        )
        generator.set_generation_profile(self._generation_profile)
        generator.set_topic_catalogue(self._topic_plan)
        generator.set_body_length(self._body_length)
        generator.set_edition(self._edition)
        generator.set_ai_top_up(self._ai_top_up)

    @property
    def edition(self) -> Edition | None:
        """The owner's edition; `None` -- their prompts name the rubric of the day."""
        return self._edition

    @property
    def plan(self) -> TopicPlan:
        """The topic plan in force."""
        return self._topic_plan

    def active_preset(self) -> GenerationPreset:
        """The preset in force for this owner, standard when none is saved."""
        return self._generation_profile.active(self.settings)

    def active_model(self, provider: str) -> str:
        """Model id the next call to `provider` will name for this owner.

        The rule of `ContentGenerator.active_model` -- a locked engine still
        sends the standard model -- read from this owner's profile instead of
        from whatever the shared generator was last told.
        """
        if provider in LLM_TEXT_PROVIDERS:
            preset = effective_text_preset(self._generation_profile, self.settings)
        elif provider == "yandexart":
            preset = effective_image_preset(self._generation_profile, self.settings)
        else:
            preset = self.active_preset()
        return preset.model_for(provider, self.settings)

    def topic_label(self, topic: str, language: str = "ru") -> str:
        """Display name of `topic`: this owner's, then the built-in, then the slug.

        A draft keeps the slug it was generated under, so a rubric the owner has
        since deleted still has to render -- it falls through to the module-level
        table, which is also what serves `weekly_digest`.
        """
        label = self._topic_plan.label(topic, language)
        return label or topic_label(topic, language)

    def topic_keywords(self, topic: str) -> list[str]:
        """Vocabulary of `topic` for this owner, falling back to `.env`.

        The rule of `ContentGenerator.topic_keywords`: a topic the owner defined
        without keywords is a deliberate empty vocabulary, not a reason to reach
        back into `.env` for another topic's words.
        """
        keywords = self._topic_plan.keywords(topic)
        if keywords:
            return keywords
        if self._topic_plan.definition(topic) is not None:
            return []
        return list(self.settings.topic_keywords.get(topic, []))

    # --- Publication time chosen by the moderator -------------------------

    def _apply_stored_publish_time(self) -> None:
        """Restore the moderator's publication time after a restart.

        A stored time governs every following day until it is changed again, so this
        runs once at startup and after every save. An unreadable stored value falls
        back to `.env` rather than stopping the service: the scheduler has to keep
        running even if the row was edited by hand into nonsense.
        """
        stored = self.store.read(PUBLISH_TIME_SETTING_KEY)
        if stored is None:
            self._publish_time = self.settings.publish_time
            return
        try:
            self._publish_time = normalize_publish_time(stored)
        except ValueError:
            self._publish_time = self.settings.publish_time

    @property
    def publish_time(self) -> str:
        """The time the service publishes at: the moderator's, else `.env`.

        Every scheduler and deadline calculation reads this rather than
        `settings.publish_time`, which is now only the seed.
        """
        return self._publish_time

    def _apply_stored_daily_schedule(self) -> None:
        """Restore whether the scheduler works this desk by itself.

        Anything other than the two words it writes reads as the owner's
        default, for the same reason an unreadable publication time does: the
        scheduler has to keep running whatever a hand-edited row says.
        """
        stored = self.store.read(DAILY_SCHEDULE_SETTING_KEY)
        if stored not in ("true", "false"):
            self._daily_schedule_enabled = self._default_daily_schedule
            return
        self._daily_schedule_enabled = stored == "true"

    @property
    def daily_schedule_enabled(self) -> bool:
        """Whether the scheduler prepares and releases this owner's day."""
        return self._daily_schedule_enabled

    @synchronized
    def update_daily_schedule(self, enabled: bool, actor: str | None = None) -> dict[str, object]:
        """Turn automatic publication of this owner's day on or off.

        Switching on over a plan with no topics is refused: the scheduler could
        release nothing, and a switch that promises a release it cannot make
        is worse than a refusal naming the reason. Switching off is always
        allowed (`moderator-empty-topic-plan-v1`).
        """
        if enabled and not self._topic_plan.topics:
            raise ValueError(EMPTY_PLAN_DETAIL)
        self.store.write(DAILY_SCHEDULE_SETTING_KEY, "true" if enabled else "false", actor)
        self._apply_stored_daily_schedule()
        return self.publication_schedule()

    def publication_schedule(self) -> dict[str, object]:
        """Current publication time, where it came from, and what it implies."""
        row = self.store.row(PUBLISH_TIME_SETTING_KEY)
        return {
            "publish_time": self._publish_time,
            "daily_schedule_enabled": self._daily_schedule_enabled,
            "env_publish_time": self.settings.publish_time,
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": str(row["updated_by"] or "") if row is not None else None,
            "timezone": self.settings.timezone,
            # The draft window follows the publication time, so the console can say
            # when the day's material will start being prepared.
            "draft_window_opens_at": draft_generation_time(
                self._publish_time, self.settings.draft_lead_time_hours
            ).strftime("%H:%M"),
            "draft_lead_time_hours": self.settings.draft_lead_time_hours,
        }

    @synchronized
    def update_publish_time(self, value: str, actor: str | None = None) -> dict[str, object]:
        """Persist the publication time for every following day."""
        normalized = normalize_publish_time(value)
        self.store.write(PUBLISH_TIME_SETTING_KEY, normalized, actor)
        self._apply_stored_publish_time()
        return self.publication_schedule()

    @synchronized
    def reset_publish_time(self, actor: str | None = None) -> dict[str, object]:
        """Drop the moderator's time and fall back to `PUBLISH_TIME` from `.env`."""
        _ = actor
        self.store.delete(PUBLISH_TIME_SETTING_KEY)
        self._apply_stored_publish_time()
        return self.publication_schedule()

    # --- Language quota chosen by the moderator ---------------------------

    def _apply_stored_language_quota(self) -> None:
        """Restore the moderator's language quota after a restart.

        Only the Russian share is stored; the English one is its complement, so the
        two can never be persisted into a state where they disagree. An unreadable
        stored value falls back to `.env` rather than stopping the service.
        """
        stored = self.store.read(LANGUAGE_QUOTA_SETTING_KEY)
        if stored is None:
            self._ru_percent = ru_percent_from_ratio(self.settings.ru_ratio)
            return
        try:
            self._ru_percent = normalize_ru_percent(stored)
        except ValueError:
            self._ru_percent = ru_percent_from_ratio(self.settings.ru_ratio)

    @property
    def ru_percent(self) -> int:
        """Russian share as a whole percent, the form the console and labels use."""
        return self._ru_percent

    @property
    def ru_ratio(self) -> float:
        """Share of Russian material in a post: the moderator's, else `.env`."""
        return self._ru_percent / 100

    @property
    def en_ratio(self) -> float:
        """Complement of `ru_ratio`; the pair always sums to exactly 1."""
        return 1 - self._ru_percent / 100

    def language_quota(self) -> dict[str, object]:
        """Current quota, where it came from, and what it means for a post."""
        row = self.store.row(LANGUAGE_QUOTA_SETTING_KEY)
        items = self.settings.items_per_post
        # The same arithmetic `select_items_with_ratio()` performs, so the console
        # promises exactly the split the selector will produce.
        target_ru = round(items * self.ru_ratio)
        return {
            "ru_percent": self._ru_percent,
            "en_percent": 100 - self._ru_percent,
            "ru_ratio": self.ru_ratio,
            "en_ratio": self.en_ratio,
            "env_ru_percent": ru_percent_from_ratio(self.settings.ru_ratio),
            "env_en_percent": 100 - ru_percent_from_ratio(self.settings.ru_ratio),
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": str(row["updated_by"] or "") if row is not None else None,
            "items_per_post": items,
            "target_ru_items": target_ru,
            "target_en_items": items - target_ru,
            "min_ru_percent": MIN_RU_PERCENT,
            "max_ru_percent": MAX_RU_PERCENT,
        }

    @synchronized
    def update_language_quota(self, ru_percent: object, actor: str | None = None) -> dict[str, object]:
        """Persist the language quota for every following generation."""
        normalized = normalize_ru_percent(ru_percent)
        self.store.write(LANGUAGE_QUOTA_SETTING_KEY, str(normalized), actor)
        self._apply_stored_language_quota()
        return self.language_quota()

    @synchronized
    def reset_language_quota(self, actor: str | None = None) -> dict[str, object]:
        """Drop the moderator's quota and fall back to `RU_RATIO`/`EN_RATIO` from `.env`."""
        _ = actor
        self.store.delete(LANGUAGE_QUOTA_SETTING_KEY)
        self._apply_stored_language_quota()
        return self.language_quota()

    # --- Article length range chosen by the owner --------------------------

    def _apply_stored_body_length(self) -> None:
        """Restore the owner's length range after a restart.

        An unreadable or out-of-bounds stored value falls back to `.env` with a
        warning rather than stopping the service: the range is a preference,
        and the operator's pair is always a valid one.
        """
        stored = self.store.read(BODY_LENGTH_SETTING_KEY)
        self._body_length = parse_stored(stored)
        if stored is not None and self._body_length is None:
            logger.warning("stored body length %r is unreadable; the .env range applies", stored)

    @property
    def body_length(self) -> BodyLength:
        """The range this owner's generations write to: their own, else `.env`."""
        return self._body_length or env_body_length(self.settings)

    def body_length_card(self) -> dict[str, object]:
        """Current range, where it came from, and the bounds the console enforces."""
        row = self.store.row(BODY_LENGTH_SETTING_KEY)
        current = self.body_length
        env = env_body_length(self.settings)
        return {
            "min_chars": current.min_chars,
            "max_chars": current.max_chars,
            "env_min_chars": env.min_chars,
            "env_max_chars": env.max_chars,
            "is_custom": self._body_length is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": str(row["updated_by"] or "") if row is not None else None,
            "floor": MIN_BODY_CHARS_FLOOR,
            "ceiling": MAX_BODY_CHARS_CEILING,
            "min_gap": MIN_BODY_LENGTH_GAP,
        }

    @synchronized
    def update_body_length(self, min_chars: object, max_chars: object, actor: str | None = None) -> dict[str, object]:
        """Persist the length range for every following generation of this owner."""
        normalized = normalize_body_length(min_chars, max_chars)
        self.store.write(BODY_LENGTH_SETTING_KEY, normalized.serialize(), actor)
        self._apply_stored_body_length()
        return self.body_length_card()

    @synchronized
    def reset_body_length(self, actor: str | None = None) -> dict[str, object]:
        """Drop the owner's range and fall back to `POST_BODY_MIN_CHARS`/`POST_BODY_MAX_CHARS`."""
        _ = actor
        self.store.delete(BODY_LENGTH_SETTING_KEY)
        self._apply_stored_body_length()
        return self.body_length_card()

    # --- Generation providers selected by the moderator -------------------

    @staticmethod
    def _selection(value: str | None, choices: tuple[str, ...]) -> str | None:
        """A stored provider choice as the generator understands it: `auto`, an
        unknown value and an absent row all mean "let `.env` decide"."""
        return value if value in choices and value != "auto" else None

    def _apply_stored_provider_settings(self) -> None:
        """Read the owner's provider selection into the fields.

        Reading does not reach the generator: that is `apply_to`, called at the
        start of a generation for the owner it is for. A card asking for this
        owner's selection must not change what the generator is about to send
        for another (`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).
        """
        self._content_provider = self._selection(
            self.store.read(CONTENT_PROVIDER_SETTING_KEY), CONTENT_PROVIDER_CHOICES
        )
        self._image_provider = self._selection(
            self.store.read(IMAGE_PROVIDER_SETTING_KEY), IMAGE_PROVIDER_CHOICES
        )

    def provider_settings(self) -> dict[str, object]:
        """Current selection, the provider it resolves to, and the available options.

        Computed from this object's fields, not from the generator: the card
        must show this owner's choice even right after another owner's
        generation left a different selection on the shared generator. The
        model ids travel with the card for the same reason.
        """
        content_provider = resolve_content_provider_for(self._content_provider, self.settings)
        image_provider = resolve_image_provider_for(self._image_provider, self.settings)
        active = self.active_preset()
        return {
            "content_provider": self._content_provider or "auto",
            "image_provider": self._image_provider or "auto",
            "effective_content_provider": content_provider,
            "effective_image_provider": image_provider,
            "env_content_provider": self.settings.content_provider,
            "env_image_provider": self.settings.image_provider,
            "content_options": [
                {
                    "value": value,
                    "available": content_provider_configured(self.settings, value),
                    "model": self._option_model(value, content_provider),
                }
                for value in CONTENT_PROVIDER_CHOICES
            ],
            "image_options": [
                {
                    "value": value,
                    "available": image_provider_configured(self.settings, value),
                    "model": self._option_model(value, image_provider),
                }
                for value in IMAGE_PROVIDER_CHOICES
            ],
            "active_preset": {"id": active.id, "name": active.name},
            "active_content_model": self.active_model(content_provider),
            "active_image_model": self.active_model(image_provider),
        }

    def _option_model(self, value: str, effective: str) -> str:
        """Model id the row of the selector names.

        `auto` resolves to the network the configuration picks, so its row names
        that network's model; `local` sends nothing and has none.
        """
        target = effective if value == "auto" else value
        return self.active_model(target) if target != "local" else ""

    @synchronized
    def update_provider_settings(
        self,
        *,
        content_provider: str | None = None,
        image_provider: str | None = None,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Persist a provider selection; unusable providers are rejected, not silently ignored."""
        if content_provider is not None:
            if content_provider not in CONTENT_PROVIDER_CHOICES:
                raise ValueError(
                    f"unsupported content provider '{content_provider}'; "
                    f"allowed: {', '.join(CONTENT_PROVIDER_CHOICES)}"
                )
            if not content_provider_configured(self.settings, content_provider):
                raise ValueError(
                    f"content provider '{content_provider}' has no API key configured"
                )
        if image_provider is not None:
            if image_provider not in IMAGE_PROVIDER_CHOICES:
                raise ValueError(
                    f"unsupported image provider '{image_provider}'; "
                    f"allowed: {', '.join(IMAGE_PROVIDER_CHOICES)}"
                )
            if not image_provider_configured(self.settings, image_provider):
                raise ValueError(
                    f"image provider '{image_provider}' has no API key configured"
                )
        if content_provider is not None:
            self.store.write(CONTENT_PROVIDER_SETTING_KEY, content_provider, actor)
        if image_provider is not None:
            self.store.write(IMAGE_PROVIDER_SETTING_KEY, image_provider, actor)
        self._apply_stored_provider_settings()
        return self.provider_settings()

    # --- Model and parameter presets chosen by the moderator --------------

    def _apply_stored_generation_profile(self) -> None:
        """Restore the moderator's tuning presets after a restart.

        Only the profile is applied here. The network the active preset pins is
        already in the provider keys, because activating a preset writes them --
        which keeps `_apply_stored_provider_settings()` the single path that
        decides which network runs, restart or not.
        """
        stored = read_stored_profile(
            self.store.read(GENERATION_PROFILE_SETTING_KEY),
            self.settings,
        )
        self._generation_profile = stored.profile
        # Kept for the console and logged here: a preset a stricter validator
        # no longer accepts used to disappear without a word, and the next save
        # wrote the loss back over the row.
        self._generation_profile_error = stored.error
        if stored.error:
            logger.warning(
                "stored generation profile not applied as saved (%s dropped): %s",
                ", ".join(stored.dropped) or "nothing",
                stored.error,
            )

    def generation_profile(self) -> dict[str, object]:
        """Presets, the standard one, the specs to render them, and provenance."""
        row = self.store.row(GENERATION_PROFILE_SETTING_KEY)
        active = self._generation_profile.active(self.settings)
        return {
            **self._generation_profile.as_dict(),
            "active_preset": active.as_dict(),
            "default_preset": default_preset(self.settings).as_dict(),
            # The console renders its inputs from these and hardcodes no bound,
            # so the range it enforces and the range the server enforces are the
            # same table read twice rather than two tables kept in step by hand.
            "parameter_specs": {
                "text": [spec.as_dict(self.settings) for spec in text_parameter_specs()],
                "image": [spec.as_dict(self.settings) for spec in image_parameter_specs()],
            },
            "editor_preset": hydrate_preset_for_editor(
                default_preset(self.settings), self.settings
            ).as_dict(),
            "model_options": {
                provider: [dict(model) for model in builtin_models(provider)]
                for provider in ("deepseek", "gigachat", "yandexart")
            },
            "effective_models": {
                "deepseek": effective_text_preset(
                    self._generation_profile, self.settings
                ).model_for("deepseek", self.settings),
                "gigachat": effective_text_preset(
                    self._generation_profile, self.settings
                ).model_for("gigachat", self.settings),
                "yandexart": effective_image_preset(
                    self._generation_profile, self.settings
                ).model_for("yandexart", self.settings),
            },
            "limits": {
                "max_presets": MAX_PRESETS,
                "max_name_chars": MAX_NAME_CHARS,
                "thinking_safe_max_tokens": THINKING_SAFE_MAX_TOKENS,
            },
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": (
                str(row["updated_by"]) if row is not None and row["updated_by"] else None
            ),
            # Why the stored document is not what the console shows, or `None`.
            "profile_error": self._generation_profile_error,
        }

    @synchronized
    def update_generation_profile(
        self,
        payload: dict[str, object],
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Validate and persist the whole preset document; invalid is rejected.

        The document is replaced rather than patched, for the reason the topic
        plan is: `active_preset_id` and the preset list have to stay consistent,
        and a partial write could leave the active preset pointing at something
        the same request deleted.
        """
        profile = validate_profile_payload(payload, self.settings, hydrate=True)
        self.store.write(GENERATION_PROFILE_SETTING_KEY, serialize_profile(profile), actor)
        self._apply_stored_generation_profile()
        # Saving may have edited the preset that is currently switched on, and
        # that preset carries the network, so the selection has to follow.
        self._apply_preset_providers(actor=actor)
        return self.generation_profile()

    def _apply_preset_providers(self, *, actor: str | None = None) -> None:
        """Push the active preset's networks into the provider keys.

        The standard preset pins nothing, so returning to it leaves the network
        selection exactly where the moderator last put it -- resetting the
        tuning is not a reason to also undo an unrelated choice. A locked engine
        (`apply_text` / `apply_image` false) is the same: that side stays on
        the desk selection and the standard model/parameters.
        """
        active = self._generation_profile.active(self.settings)
        if active.is_default:
            return
        wrote = False
        if active.apply_text:
            self.store.write(CONTENT_PROVIDER_SETTING_KEY, active.content_provider, actor)
            wrote = True
        if active.apply_image:
            self.store.write(IMAGE_PROVIDER_SETTING_KEY, active.image_provider, actor)
            wrote = True
        if wrote:
            self._apply_stored_provider_settings()

    @synchronized
    def activate_generation_preset(
        self,
        preset_id: str,
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Switch presets without resending the document.

        A separate operation because switching is the frequent one: making the
        console round-trip the whole list to change one field would let a stale
        tab silently revert somebody else's edit.
        """
        wanted = str(preset_id or "").strip().lower() or DEFAULT_PRESET_ID
        if wanted != DEFAULT_PRESET_ID and self._generation_profile.preset(wanted) is None:
            raise ValueError(f"пресет «{wanted}» отсутствует в списке")
        candidate = (
            default_preset(self.settings)
            if wanted == DEFAULT_PRESET_ID
            else self._generation_profile.preset(wanted)
        )
        assert candidate is not None  # guarded above
        # Credentials are checked here rather than at save time: a preset may be
        # written before its key is configured, but switching to one that cannot
        # run would break the next generation with no warning.
        if not candidate.is_default:
            if candidate.apply_text and not content_provider_configured(
                self.settings, candidate.content_provider
            ):
                raise ValueError(
                    f"content provider '{candidate.content_provider}' has no API key configured"
                )
            if candidate.apply_image and not image_provider_configured(
                self.settings, candidate.image_provider
            ):
                raise ValueError(
                    f"image provider '{candidate.image_provider}' has no API key configured"
                )
        updated = GenerationProfile(
            active_preset_id=wanted,
            presets=list(self._generation_profile.presets),
        )
        self.store.write(GENERATION_PROFILE_SETTING_KEY, serialize_profile(updated), actor)
        self._apply_stored_generation_profile()
        self._apply_preset_providers(actor=actor)
        return self.generation_profile()

    @synchronized
    def reset_generation_profile(self, actor: str | None = None) -> dict[str, object]:
        """Drop every saved preset and go back to the standard one.

        The row is removed rather than overwritten, so `is_custom` goes back to
        reporting that the configuration is what is in effect.
        """
        _ = actor
        self.store.delete(GENERATION_PROFILE_SETTING_KEY)
        self._apply_stored_generation_profile()
        return self.generation_profile()

    # --- Weekly topics defined by the moderator ---------------------------

    def _apply_stored_topic_plan(self) -> None:
        """Restore the owner's topic plan after a restart.

        A saved plan governs every future week until it is edited again -- there is
        no weekly re-approval -- so this runs once at startup and after every save.
        No row is this owner's default (`default_source`); a row that cannot be
        read is the configuration, logged and reported rather than swallowed.
        """
        stored = read_stored_plan(
            self.store.read(TOPIC_PLAN_SETTING_KEY),
            self.settings,
            empty_default=not self._seed_topics_from_config,
        )
        self._topic_plan = stored.plan
        self._topic_plan_error = stored.error
        if stored.error:
            logger.warning(
                "stored topic plan not applied, the configuration is in force: %s", stored.error
            )

    @property
    def default_source(self) -> str:
        """What is in force while this owner has saved no plan: `configuration` or `empty`."""
        return "configuration" if self._seed_topics_from_config else "empty"

    def topic_plan(self) -> dict[str, object]:
        """Current plan, the weekday rows to render it against, and its provenance."""
        row = self.store.row(TOPIC_PLAN_SETTING_KEY)
        return {
            **self._topic_plan.as_dict(),
            "is_custom": row is not None,
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": (str(row["updated_by"]) if row is not None and row["updated_by"] else None),
            "weekdays": weekday_options(),
            "weekdays_en": weekday_options("en"),
            # Without a saved plan: the configuration (the administrator), or no
            # topics at all (a moderator), who takes `template` into the form.
            "default_source": self.default_source,
            "template": default_plan(self.settings).as_dict(),
            # Why the stored plan is not the one in force, or `None`.
            "plan_error": self._topic_plan_error,
        }

    @synchronized
    def update_topic_plan(
        self,
        payload: dict[str, object],
        *,
        actor: str | None = None,
    ) -> dict[str, object]:
        """Validate and persist a topic plan; an invalid plan is rejected, not trimmed.

        The new plan applies to the next generation run. Material already generated
        keeps the topic and the labels frozen into its `metadata_json`, so a rename
        never rewrites what has already been published.
        """
        plan = validate_plan_payload(payload)
        if self._plan_check is not None:
            # Before the write: a refusal leaves the plan in force as it was.
            self._plan_check(plan, self._topic_plan, actor)
        self.store.write(TOPIC_PLAN_SETTING_KEY, serialize_plan(plan), actor)
        self._apply_stored_topic_plan()
        return self.topic_plan()

    @synchronized
    def reset_topic_plan(self) -> dict[str, object]:
        """Drop the owner's plan and fall back to their default.

        The stored revision is removed rather than overwritten, so `is_custom`
        goes back to reporting that the default is in effect: the `.env` topics
        for the administrator, an empty plan for a moderator.
        """
        self.store.delete(TOPIC_PLAN_SETTING_KEY)
        self._apply_stored_topic_plan()
        return self.topic_plan()

    # --- The feeds of the owner's day, listed by the administrator ---------

    def _apply_stored_source_feeds(self) -> None:
        """Restore the owner's own feeds after a restart.

        A row that cannot be read is no list, logged and shown on the card: the
        day still has to be prepared, and it reads `RSS_URLS` meanwhile.
        """
        stored = read_stored_source_feeds(self.store.read(SOURCE_FEEDS_SETTING_KEY))
        self._source_feeds = stored.feeds
        self._source_feeds_error = stored.error
        if stored.error:
            logger.warning("stored source feeds not applied, RSS_URLS is in force: %s", stored.error)

    @property
    def source_feeds(self) -> tuple[str, ...]:
        """The owner's own feeds, as the administrator listed them; empty when none."""
        return self._source_feeds

    @property
    def day_feeds(self) -> list[str]:
        """The feeds this owner's day reads: their own list, else `RSS_URLS`.

        Read by `AINewsService.ingest_from_sources` for the owner of the
        material -- the scheduler's day, «Собрать черновик дня» and
        `/ops/ingest` alike -- so an owner with a list of their own never asks
        the shared feeds (step DS-0b.1, decision R-D41).
        """
        return list(self._source_feeds or self.settings.rss_urls)

    def source_feeds_card(self) -> dict[str, object]:
        """What the owner's day is made of: their feeds, who listed them, and the top-up.

        `RSS_URLS` is the operator's configuration: the card says how many
        feeds it holds, never the addresses.
        """
        row = self.store.row(SOURCE_FEEDS_SETTING_KEY)
        return {
            "feeds": list(self._source_feeds),
            "is_custom": bool(self._source_feeds),
            "shared_feeds_count": len(self.settings.rss_urls),
            "updated_at": str(row["updated_at"]) if row is not None else None,
            "updated_by": (str(row["updated_by"]) if row is not None and row["updated_by"] else None),
            "max_feeds": MAX_SOURCE_FEEDS,
            "max_url_chars": MAX_FEED_URL_CHARS,
            # Why the stored list is not the one in force, or `None`.
            "feeds_error": self._source_feeds_error,
            # Whether a short day borrows other AI material (step DS-0b.2), and
            # whether that is the administrator's choice or the owner's default.
            "ai_top_up": self._ai_top_up,
            "ai_top_up_is_custom": self.store.row(AI_TOP_UP_SETTING_KEY) is not None,
        }

    @synchronized
    def update_source_feeds(self, feeds: object, *, actor: str | None = None) -> dict[str, object]:
        """Replace the owner's feeds; an empty list takes them back to `RSS_URLS`.

        Checked as text and stored, nothing fetched (`validate_source_feeds`).
        An empty list removes the row rather than storing `[]`: no feeds at all
        would read the offline demo corpus outside production, and a list of
        none is not what anybody means by emptying the field.
        """
        cleaned = validate_source_feeds(feeds)
        if cleaned:
            self.store.write(SOURCE_FEEDS_SETTING_KEY, serialize_source_feeds(cleaned), actor)
        else:
            self.store.delete(SOURCE_FEEDS_SETTING_KEY)
        self._apply_stored_source_feeds()
        return self.source_feeds_card()

    # --- The top-up of a short day with AI material, switched by the administrator

    def _apply_stored_ai_top_up(self) -> None:
        """Restore whether a short day of this owner borrows other AI material.

        Anything but the two words it writes reads as the owner's default, for
        the reason an unreadable automation switch does: the day still has to
        be prepared.
        """
        stored = self.store.read(AI_TOP_UP_SETTING_KEY)
        if stored not in ("true", "false"):
            self._ai_top_up = self._default_ai_top_up
            return
        self._ai_top_up = stored == "true"

    @property
    def ai_top_up(self) -> bool:
        """Whether a short day of this owner is topped up with other AI material."""
        return self._ai_top_up

    @synchronized
    def update_ai_top_up(self, enabled: bool, *, actor: str | None = None) -> dict[str, object]:
        """Switch the top-up of this owner's short days on or off (step DS-0b.2).

        Takes effect at the owner's next generation -- the day, «Собрать
        черновик дня», a regeneration -- when `apply_to` tells the generator.
        """
        self.store.write(AI_TOP_UP_SETTING_KEY, "true" if enabled else "false", actor)
        self._apply_stored_ai_top_up()
        return self.source_feeds_card()
