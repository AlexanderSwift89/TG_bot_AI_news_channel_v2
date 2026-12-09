"""Moderator-editable generation profile: which model runs, and how it is tuned.

The profile is a single persistent revision, not a per-run choice. One saved
revision governs every following generation until a moderator edits it, so
nothing has to be re-picked before a draft is built. It lives under one
`runtime_settings` key and is read back through `parse_profile()`; while that key
is absent the profile is derived from `.env`, which keeps a fresh install
behaving exactly as it did before presets existed.

The standard preset is never stored. It is computed from `Settings` by
`default_preset()`, and that is what makes it impossible to edit or delete:
there is no row to edit. A moderator's presets sit beside it, never on top of it.

The invariant the whole feature rests on: while the standard preset is active,
the request body is byte-for-byte the one the service sent before this module
existed. It holds because a parameter with no value is not sent at all --
`temperature` carries the 0.2 that used to be hardcoded, and nothing else
carries a default.

This module deliberately knows nothing about the database, the API or HTTP: it
parses, validates and answers questions about a profile, and the service layer
owns storage.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from app.config import Settings


PROFILE_VERSION = 1

# The standard preset's identifier. It is reserved: a moderator preset may not
# claim it, because `active_preset_id == DEFAULT_PRESET_ID` is what "no custom
# tuning is in effect" means, and a stored preset answering to that id would make
# the reset button unable to reach the built-in behaviour.
DEFAULT_PRESET_ID = "default"
RESERVED_PRESET_IDS: frozenset[str] = frozenset({DEFAULT_PRESET_ID})

# Twenty-five moderator presets, as specified. The ceiling is not a storage
# limit -- the whole document is a few kilobytes -- it is a usability one: a
# dropdown nobody can find anything in is worse than no dropdown.
MAX_PRESETS = 25
MAX_NAME_CHARS = 40

PRESET_ID_PATTERN = re.compile(r"^[a-z0-9_]{2,40}$")

# Model identifiers are opaque strings chosen by the provider, so this validates
# shape only: it keeps a pasted URL, a whole JSON blob or a newline out of the
# request body without pretending to know which ids exist. An id the provider
# does not recognise comes back as its own 400, which is a far more honest error
# than a local "unknown model" invented from a list that went stale.
MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")

# Image sizes are width-by-height; an empty value means "send no size at all",
# which `build_images_payload()` already treats as "let the model choose".
IMAGE_SIZE_PATTERN = re.compile(r"^(\d{3,4}x\d{3,4})?$")


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """One tunable knob: what it is called, what it may hold, where it is sent.

    The same table drives three things that used to be three chances to
    disagree: server-side validation, the bounds the console puts on its input,
    and the field name that ends up in the provider's request body.

    `default` is the value used when the preset does not set the parameter, and
    `None` there means *the field is not sent at all* rather than "send zero".
    `settings_attr` names the `Settings` field to fall back to instead, for the
    knobs that already had a place in `.env` before this module existed.
    """

    name: str
    api_field: str
    providers: tuple[str, ...]
    kind: str  # "float" | "int" | "text" | "enum"
    label_ru: str
    label_en: str
    hint_ru: str = ""
    hint_en: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    default: float | int | str | None = None
    # Shown in the console and written into a saved custom preset. Distinct from
    # `default`, which `resolve_text_params()` puts on the wire: filling that
    # for every knob would make the standard preset send fields it used to omit.
    editor_default: float | int | str | None = None
    # Per-provider floor for a knob whose usable range differs between them.
    minimum_by_provider: dict[str, float] = field(default_factory=dict)
    # Suggestions, not a closed set: rendered as a datalist so a value the
    # provider added after this release can still be typed in.
    choices: tuple[str, ...] = ()
    pattern: str = ""
    max_chars: int | None = None
    settings_attr: str = ""
    # Object this field nests inside in the request body. DeepSeek's thinking
    # toggle is `thinking.type`, so `api_parent="thinking"` puts that field
    # there. `reasoning_effort` is a sibling of `thinking` on Chat Completions,
    # not a child — nesting it is how the console's high/max dial used to be
    # ignored.
    api_parent: str = ""

    def minimum_for(self, provider: str) -> float | None:
        """Floor for `provider`, which may be stricter than the shared one."""
        return self.minimum_by_provider.get(provider, self.minimum)

    def applies_to(self, provider: str) -> bool:
        return provider in self.providers

    def as_dict(self, settings: "Settings | None" = None) -> dict[str, Any]:
        """The row the API hands the console, so the client hardcodes no bounds."""
        editor_default = self.editor_default
        if settings is not None and self.settings_attr:
            live = getattr(settings, self.settings_attr, editor_default)
            if live not in (None, ""):
                editor_default = live
        return {
            "name": self.name,
            "api_field": self.api_field,
            "providers": list(self.providers),
            "kind": self.kind,
            "label_ru": self.label_ru,
            "label_en": self.label_en,
            "hint_ru": self.hint_ru,
            "hint_en": self.hint_en,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "step": self.step,
            "default": self.default,
            "editor_default": editor_default,
            "minimum_by_provider": dict(self.minimum_by_provider),
            "choices": list(self.choices),
            "pattern": self.pattern,
            "max_chars": self.max_chars,
            "api_parent": self.api_parent,
        }


# Sampling knobs for the text LLMs. Deliberately the subset both providers accept
# reliably: a field one of them rejects turns every generation into a 400, and a
# knob nobody can explain is worse than a knob nobody has.
#
# DeepSeek V4 thinking tokens share `max_tokens` with the visible answer. A
# value that looks ample for a 1400-character post (4096) is often spent entirely
# on reasoning, which comes back as HTTP 200 with empty `content` and skips
# editorial review. Authoring calls therefore lift a set cap to this floor;
# omitting the field still means "provider default", which is the large one.
THINKING_SAFE_MAX_TOKENS = 16384
MAX_TOKENS_LIMIT = 32768

# `temperature` is the only one with a default, and that default is the 0.2 that
# was hardcoded in `_complete_text()`. Every other entry defaults to "not sent",
# which is what keeps the standard preset byte-identical to the old behaviour.
TEXT_PARAMETER_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec(
        name="temperature",
        api_field="temperature",
        providers=("deepseek", "gigachat"),
        kind="float",
        label_ru="Температура",
        label_en="Temperature",
        hint_ru="Разброс формулировок: ниже — суше и предсказуемее, выше — свободнее. В режиме рассуждения DeepSeek параметр не влияет на генерацию.",
        hint_en="Spread of wording: lower is drier and more predictable, higher is freer. In DeepSeek thinking mode this parameter has no effect.",
        minimum=0.0,
        maximum=2.0,
        step=0.05,
        default=0.2,
        editor_default=0.2,
        # GigaChat rejects an exact zero; DeepSeek accepts it. The floor is per
        # provider rather than a shared 0.01, so DeepSeek keeps the deterministic
        # setting it has always allowed.
        minimum_by_provider={"gigachat": 0.01},
    ),
    ParameterSpec(
        name="top_p",
        api_field="top_p",
        providers=("deepseek", "gigachat"),
        kind="float",
        label_ru="Top-p (ядерная выборка)",
        label_en="Top-p (nucleus sampling)",
        hint_ru="Доля наиболее вероятных продолжений, из которых выбирается слово. Для DeepSeek действует только при включённом рассуждении и не ниже 0,95; без рассуждения игнорируется.",
        hint_en="Share of the likeliest continuations a word is drawn from. For DeepSeek it applies only with thinking on and not below 0.95; with thinking off it is ignored.",
        minimum=0.01,
        maximum=1.0,
        step=0.01,
        editor_default=1.0,
        # DeepSeek V4 raises anything under 0.95 to 0.95 without saying so; a
        # value the provider will not honour must not be accepted from the form.
        minimum_by_provider={"deepseek": 0.95},
    ),
    ParameterSpec(
        name="max_tokens",
        api_field="max_tokens",
        providers=("deepseek", "gigachat"),
        kind="int",
        label_ru="Максимум токенов в ответе",
        label_en="Maximum response tokens",
        hint_ru="Потолок длины ответа, включая токены рассуждения DeepSeek. Слишком низкий при включённом reasoning вернёт пустой текст и не запустит редактуру. В форме по умолчанию безопасный пол 16384; стандартный пресет на проводе поле не шлёт.",
        hint_en="Ceiling on the answer length, including DeepSeek reasoning tokens. Too low with thinking on returns empty text and skips editorial review. The form defaults to the safe floor of 16384; the standard preset still omits the field on the wire.",
        minimum=64,
        maximum=MAX_TOKENS_LIMIT,
        step=1,
        editor_default=THINKING_SAFE_MAX_TOKENS,
    ),
    # `presence_penalty` and `frequency_penalty` are deliberately absent. DeepSeek
    # documents both as no longer supported -- passed to the V4 API they are
    # accepted and ignored, which is the worst possible knob: it moves in the
    # console and changes nothing in the output.
    ParameterSpec(
        name="thinking",
        api_field="type",
        api_parent="thinking",
        providers=("deepseek",),
        kind="enum",
        label_ru="Режим рассуждения",
        label_en="Reasoning mode",
        hint_ru="По умолчанию включено — так у DeepSeek V4. Выберите disabled, чтобы ускорить и удешевить вызов. Включённый режим удлиняет авторский таймаут до бюджета обложки; редактура и переводы его не получают.",
        hint_en="On by default — that is how DeepSeek V4 behaves. Choose disabled to make the call cheaper and faster. When on, the authoring timeout matches the cover budget; editorial review and translations do not inherit it.",
        choices=("enabled", "disabled"),
        editor_default="enabled",
    ),
    ParameterSpec(
        name="reasoning_effort",
        api_field="reasoning_effort",
        providers=("deepseek",),
        kind="enum",
        label_ru="Глубина рассуждения",
        label_en="Reasoning effort",
        hint_ru="Действует только при включённом режиме рассуждения. В запросе это отдельное поле, не внутри thinking.",
        hint_en="Only has an effect while the reasoning mode is on. The request sends this as a top-level field, not inside thinking.",
        choices=("low", "high", "max"),
        editor_default="high",
    ),
    ParameterSpec(
        name="repetition_penalty",
        api_field="repetition_penalty",
        providers=("gigachat",),
        kind="float",
        label_ru="Штраф за повторы (GigaChat)",
        label_en="Repetition penalty (GigaChat)",
        hint_ru="1 — без штрафа. Выше — заметно меньше повторов, но суше язык.",
        hint_en="1 means no penalty. Higher cuts repetition but dries the language out.",
        minimum=1.0,
        maximum=2.0,
        step=0.05,
        editor_default=1.0,
    ),
)


# Knobs for the cover. Two of the three are not fields of the HTTP request at
# all: the style is a prefix glued onto the prompt and the character ceiling is
# where that prompt is cut. They live in this table anyway, because from the
# editorial desk they are all "how the picture is generated" -- and because a
# moderator who can change the model but not the style would have half a dial.
IMAGE_PARAMETER_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec(
        name="image_size",
        api_field="size",
        providers=("yandexart",),
        kind="text",
        label_ru="Размер изображения",
        label_en="Image size",
        hint_ru="Формат «ширинаxвысота». В форме по умолчанию значение из конфигурации.",
        hint_en="Width-by-height format. The form defaults to the configured size.",
        choices=("1024x1024",),
        pattern=IMAGE_SIZE_PATTERN.pattern,
        max_chars=9,
        settings_attr="yandex_art_image_size",
        editor_default="1024x1024",
    ),
    ParameterSpec(
        name="image_style",
        api_field="",  # Prompt prefix, not a request field.
        providers=("yandexart",),
        kind="text",
        label_ru="Стиль обложки",
        label_en="Cover style",
        hint_ru="Приписывается к промпту перед описанием сюжета.",
        hint_en="Prepended to the prompt, ahead of the scene description.",
        max_chars=200,
        settings_attr="yandex_art_style",
        editor_default="digital illustration",
    ),
    ParameterSpec(
        name="image_prompt_max_chars",
        api_field="",  # Where the prompt is cut, not a request field.
        providers=("yandexart",),
        kind="int",
        label_ru="Длина промпта, символов",
        label_en="Prompt length, characters",
        hint_ru="Промпт длиннее этого значения обрезается перед отправкой.",
        hint_en="A prompt longer than this is trimmed before it is sent.",
        minimum=100,
        maximum=500,
        step=1,
        settings_attr="yandex_art_prompt_max_chars",
        editor_default=500,
    ),
)


ALL_PARAMETER_SPECS: tuple[ParameterSpec, ...] = TEXT_PARAMETER_SPECS + IMAGE_PARAMETER_SPECS


def text_parameter_specs() -> tuple[ParameterSpec, ...]:
    return TEXT_PARAMETER_SPECS


def image_parameter_specs() -> tuple[ParameterSpec, ...]:
    return IMAGE_PARAMETER_SPECS


def parameter_spec(name: str) -> ParameterSpec | None:
    for spec in ALL_PARAMETER_SPECS:
        if spec.name == name:
            return spec
    return None


# Model identifiers this release knows about. It is a seed for the dropdown, not
# a permission list: `MODEL_ID_PATTERN` is what a saved value is checked against,
# and the console can pull the live catalogue from the provider's `/models`
# endpoint. That is deliberate -- a hardcoded allow-list would turn every model
# a provider ships into a release of this service.
BUILTIN_MODELS: dict[str, tuple[dict[str, str], ...]] = {
    # `deepseek-chat` and `deepseek-reasoner` are absent on purpose: they were
    # compatibility aliases for the V4 family and stopped resolving on
    # 2026-07-24. They are still *accepted* as custom ids, because an install
    # pointing DEEPSEEK_BASE_URL at a proxy may resolve them locally.
    #
    # `deepseek-flash` is the id DeepSeek gave V4.1-Flash on 2026-09-10; the
    # same announcement routes `deepseek-v4-flash` and the vision id to it
    # "temporarily" (docs/discovery/06-llm.md L9.4) -- the way `deepseek-chat`
    # went. `deepseek-v4-flash` stays offered while `.env` pins it; the move is
    # decision R-D36 of docs/discovery/stage2/plan.md.
    "deepseek": (
        {"id": "deepseek-v4-flash", "label": "DeepSeek V4 Flash"},
        {"id": "deepseek-flash", "label": "DeepSeek V4.1 Flash"},
        {"id": "deepseek-v4-pro", "label": "DeepSeek V4 Pro"},
        {
            "id": "deepseek-v4-flash-vision-exp",
            "label": "DeepSeek V4 Flash Vision (exp; vision, not text posts)",
        },
    ),
    "gigachat": (
        {"id": "GigaChat-2", "label": "GigaChat 2 Lite"},
        {"id": "GigaChat-2-Pro", "label": "GigaChat 2 Pro"},
        {"id": "GigaChat-2-Max", "label": "GigaChat 2 Max"},
        {"id": "GigaChat", "label": "GigaChat Lite"},
        {"id": "GigaChat-Pro", "label": "GigaChat Pro"},
        {"id": "GigaChat-Max", "label": "GigaChat Max"},
    ),
    "yandexart": (
        {"id": "aliceai-image-art-3.0", "label": "Alice AI ART 3.0"},
    ),
}


def builtin_models(provider: str) -> tuple[dict[str, str], ...]:
    """Seed catalogue for `provider`, empty for one that has no model choice."""
    return BUILTIN_MODELS.get(provider, ())


# `Settings` field holding the model id of each provider, so `default_preset()`
# and the generator agree on where "as configured in .env" is read from.
PROVIDER_MODEL_SETTING: dict[str, str] = {
    "deepseek": "deepseek_model",
    "gigachat": "gigachat_model",
    "yandexart": "yandex_art_model",
}


def env_model(settings: "Settings", provider: str) -> str:
    """The model id `.env` configures for `provider`, or an empty string."""
    attr = PROVIDER_MODEL_SETTING.get(provider)
    return str(getattr(settings, attr, "") or "") if attr else ""


@dataclass(slots=True)
class GenerationPreset:
    """One saved way of running the pipeline, end to end.

    `apply_text` / `apply_image` let a preset tune one engine and leave the
    other on the standard behaviour. Structured calls (the editor, translations,
    topic selection) still take standard sampling even when text is applied --
    that isolation lives in the request builder, not as a third flag.
    """

    id: str
    name: str
    content_provider: str
    content_model: str
    image_provider: str
    image_model: str
    text_params: dict[str, float | int]
    image_params: dict[str, str | int]
    apply_text: bool = True
    apply_image: bool = True
    # Absent on the standard preset, which is computed rather than saved.
    created_at: str = ""
    updated_at: str = ""

    @property
    def is_default(self) -> bool:
        return self.id == DEFAULT_PRESET_ID

    def model_for(self, provider: str, settings: "Settings") -> str:
        """Model id this preset runs `provider` on, falling back to `.env`.

        An empty model field means "whatever is configured", not "none": a
        preset that only tunes temperature must keep working when the deployed
        model id changes underneath it.
        """
        if provider == self.content_provider and self.content_model:
            return self.content_model
        if provider == self.image_provider and self.image_model:
            return self.image_model
        return env_model(settings, provider)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "content_provider": self.content_provider,
            "content_model": self.content_model,
            "image_provider": self.image_provider,
            "image_model": self.image_model,
            "text_params": dict(self.text_params),
            "image_params": dict(self.image_params),
            "apply_text": self.apply_text,
            "apply_image": self.apply_image,
        }
        if self.created_at:
            payload["created_at"] = self.created_at
        if self.updated_at:
            payload["updated_at"] = self.updated_at
        return payload


@dataclass(slots=True)
class GenerationProfile:
    """The moderator's presets plus which one is switched on."""

    active_preset_id: str
    presets: list[GenerationPreset]

    def preset(self, preset_id: str) -> GenerationPreset | None:
        for preset in self.presets:
            if preset.id == preset_id:
                return preset
        return None

    def active(self, settings: "Settings") -> GenerationPreset:
        """The preset in force, falling back to the standard one.

        A preset can be deleted while it is active -- the console forbids it,
        but a hand-edited row cannot be stopped from doing it -- and the answer
        to that is the built-in behaviour, never a crash on the next generation.
        """
        if self.active_preset_id != DEFAULT_PRESET_ID:
            found = self.preset(self.active_preset_id)
            if found is not None:
                return found
        return default_preset(settings)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": PROFILE_VERSION,
            "active_preset_id": self.active_preset_id,
            "presets": [preset.as_dict() for preset in self.presets],
        }


DEFAULT_PRESET_NAME_RU = "Стандартный"
DEFAULT_PRESET_NAME_EN = "Standard"


def default_preset(settings: "Settings") -> GenerationPreset:
    """The preset implied by `.env`: exactly what the service did before presets.

    Its parameters are empty on purpose. The values that actually get sent come
    from the spec defaults and from `Settings`, so this preset cannot drift away
    from the built-in behaviour by holding a stale copy of it.
    """
    return GenerationPreset(
        id=DEFAULT_PRESET_ID,
        name=DEFAULT_PRESET_NAME_RU,
        content_provider=settings.content_provider,
        content_model="",
        image_provider=settings.image_provider,
        image_model="",
        text_params={},
        image_params={},
        apply_text=True,
        apply_image=True,
    )


def default_profile(settings: "Settings") -> GenerationProfile:
    """The profile of an installation nobody has tuned yet."""
    _ = settings
    return GenerationProfile(active_preset_id=DEFAULT_PRESET_ID, presets=[])


def editor_knob_providers(
    named: str, settings: "Settings", *, kind: str
) -> tuple[str, ...]:
    """Networks whose knobs the editor fills for the preset's named provider.

    `auto` follows `.env`. If that is still `auto`, the union of the real
    networks is used so the form is not empty. `local` has no request knobs.
    """
    resolved = named
    if named == "auto":
        resolved = (
            settings.content_provider if kind == "text" else settings.image_provider
        )
    if resolved in ("", "auto"):
        return ("deepseek", "gigachat") if kind == "text" else ("yandexart",)
    if resolved == "local":
        return ()
    return (resolved,)


def editor_value_for(
    spec: ParameterSpec, settings: "Settings", provider: str
) -> float | int | str | None:
    """The value the console shows when the preset has not set `spec`."""
    raw: Any = spec.editor_default
    if spec.settings_attr:
        live = getattr(settings, spec.settings_attr, spec.editor_default)
        if live not in (None, ""):
            raw = live
    if raw is None or raw == "":
        return None
    if spec.kind == "int":
        number = int(raw)
        low = spec.minimum_for(provider)
        if low is not None and number < low:
            number = int(low)
        return number
    if spec.kind == "float":
        number = float(raw)
        low = spec.minimum_for(provider)
        if low is not None and number < low:
            number = float(low)
        return number
    return str(raw)


def _fill_editor_params(
    stored: dict[str, Any],
    specs: tuple[ParameterSpec, ...],
    settings: "Settings",
    providers: tuple[str, ...],
) -> dict[str, Any]:
    filled = dict(stored)
    for spec in specs:
        provider = next((item for item in providers if spec.applies_to(item)), None)
        if provider is None:
            continue
        current = filled.get(spec.name)
        missing = current is None or current == ""
        if missing:
            value = editor_value_for(spec, settings, provider)
            if value is not None:
                filled[spec.name] = value
            continue
        if spec.kind in ("float", "int"):
            low = spec.minimum_for(provider)
            if low is not None and float(current) < low:
                filled[spec.name] = int(low) if spec.kind == "int" else float(low)
    return filled


def hydrate_preset_for_editor(
    preset: GenerationPreset, settings: "Settings"
) -> GenerationPreset:
    """Fill empty models and applicable knobs for the console and for a save.

    Does not touch id, name or apply flags. The computed standard preset used
    for generation is a different object: this copy is what the form shows.
    """
    text_providers = editor_knob_providers(
        preset.content_provider, settings, kind="text"
    )
    image_providers = editor_knob_providers(
        preset.image_provider, settings, kind="image"
    )
    content_model = preset.content_model.strip()
    if not content_model:
        for provider in text_providers:
            content_model = env_model(settings, provider)
            if content_model:
                break
    image_model = preset.image_model.strip()
    if not image_model:
        for provider in image_providers:
            image_model = env_model(settings, provider)
            if image_model:
                break
    return GenerationPreset(
        id=preset.id,
        name=preset.name,
        content_provider=preset.content_provider,
        content_model=content_model,
        image_provider=preset.image_provider,
        image_model=image_model,
        text_params=_fill_editor_params(
            preset.text_params, TEXT_PARAMETER_SPECS, settings, text_providers
        ),
        image_params=_fill_editor_params(
            preset.image_params, IMAGE_PARAMETER_SPECS, settings, image_providers
        ),
        apply_text=preset.apply_text,
        apply_image=preset.apply_image,
        created_at=preset.created_at,
        updated_at=preset.updated_at,
    )


def serialize_profile(profile: GenerationProfile) -> str:
    return json.dumps(profile.as_dict(), ensure_ascii=False)


@dataclass(frozen=True)
class StoredProfile:
    """What a stored document yielded, and what it did not.

    `error` is `None` when the document was taken as is. Otherwise it says, in
    the console's language, why not: the reader salvages every preset that still
    validates and names the ones it had to drop, because the validator has been
    tightened more than once and a preset saved under the old rules must not
    vanish from the console without a trace -- the moderator's next save would
    then write the loss back over the row.
    """

    profile: GenerationProfile
    error: str | None = None
    dropped: tuple[str, ...] = ()


def read_stored_profile(raw: str | None, settings: "Settings") -> StoredProfile:
    """Read a stored profile, keeping as much of it as still validates.

    A corrupt row must not take the service down on startup, and it must not
    silently change which network runs either: an unreadable value is treated as
    "nothing saved yet", the safe, previously-working state -- but it is reported,
    not swallowed.
    """
    if not raw:
        return StoredProfile(default_profile(settings))
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        return StoredProfile(default_profile(settings), error=f"сохранённый профиль не читается как JSON: {exc}")
    try:
        return StoredProfile(validate_profile_payload(payload, settings))
    except ValueError as exc:
        whole_error = str(exc)
    if not isinstance(payload, dict) or not isinstance(payload.get("presets"), list):
        return StoredProfile(default_profile(settings), error=whole_error)

    # Preset by preset: each candidate is validated together with the ones
    # already accepted, so the cross-preset rules (duplicate ids and names,
    # the cap) still hold for what is kept.
    accepted: list[dict[str, Any]] = []
    dropped: list[str] = []
    reasons: list[str] = []
    for entry in payload["presets"]:
        try:
            validate_profile_payload({"presets": [*accepted, entry]}, settings)
        except ValueError as exc:
            label = entry.get("name") if isinstance(entry, dict) else None
            dropped.append(str(label or (entry.get("id") if isinstance(entry, dict) else None) or "?"))
            reasons.append(str(exc))
            continue
        accepted.append(entry)

    raw_active = payload.get("active_preset_id")
    active = raw_active.strip().lower() if isinstance(raw_active, str) and raw_active.strip() else DEFAULT_PRESET_ID
    kept_ids = {str(entry.get("id", "")).strip().lower() for entry in accepted}
    if active != DEFAULT_PRESET_ID and active not in kept_ids:
        reasons.append(f"активный пресет «{active}» не сохранён — действует стандартный")
        active = DEFAULT_PRESET_ID
    try:
        profile = validate_profile_payload({"presets": accepted, "active_preset_id": active}, settings)
    except ValueError as exc:  # pragma: no cover - every entry was validated on the way in
        return StoredProfile(default_profile(settings), error=str(exc), dropped=tuple(dropped))
    return StoredProfile(profile, error="; ".join(reasons) or whole_error, dropped=tuple(dropped))


def parse_profile(raw: str | None, settings: "Settings") -> GenerationProfile:
    """The profile a stored document yields; `read_stored_profile()` also says what was lost."""
    return read_stored_profile(raw, settings).profile


def _provider_choices() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Allowed provider ids, imported late to keep the module import-cycle free."""
    from app.content_generation import CONTENT_PROVIDER_CHOICES, IMAGE_PROVIDER_CHOICES

    return CONTENT_PROVIDER_CHOICES, IMAGE_PROVIDER_CHOICES


def _pretty(number: float) -> str:
    """`2` rather than `2.0`, so a bound reads the way it was written."""
    return str(int(number)) if float(number).is_integer() else str(number)


def _clean_model(value: Any, *, name: str, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"пресет «{name}»: {field_name} должен быть строкой")
    model = value.strip()
    if not model:
        return ""
    if not MODEL_ID_PATTERN.match(model):
        raise ValueError(
            f"пресет «{name}»: идентификатор модели «{model}» недопустим — "
            "разрешены латиница, цифры, точка, дефис, подчёркивание и двоеточие, "
            "до 64 символов"
        )
    return model


def _clean_number(value: Any, spec: ParameterSpec, *, name: str, provider: str) -> float | int:
    """One numeric knob, checked against the floor the named provider actually enforces.

    `provider` is the preset's own `content_provider`/`image_provider` -- known at
    save time, because the preset already commits to one. Validating against the
    loosest floor across every provider a parameter could ever apply to would let
    a value through that the *chosen* provider rejects outright: GigaChat refuses
    an exact 0 temperature that DeepSeek accepts, and a preset already says which
    of the two it targets.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"пресет «{name}»: параметр «{spec.label_ru}» должен быть числом")
    # Raw JSON carries NaN, Infinity and integers of any length. NaN passes every
    # bound below (each comparison is false) and cannot be sent back as JSON;
    # an integer too long for a float raises OverflowError, which is a 500.
    try:
        as_float = float(value)
    except OverflowError:
        as_float = math.inf
    if not math.isfinite(as_float):
        raise ValueError(
            f"пресет «{name}»: параметр «{spec.label_ru}» должен быть конечным числом"
        )
    if spec.kind == "int" and not as_float.is_integer():
        raise ValueError(f"пресет «{name}»: параметр «{spec.label_ru}» должен быть целым числом")
    number: float | int = int(value) if spec.kind == "int" else float(value)
    low = spec.minimum_for(provider)
    if low is not None and number < low:
        raise ValueError(
            f"пресет «{name}»: параметр «{spec.label_ru}» не может быть меньше {_pretty(low)}"
        )
    if spec.maximum is not None and number > spec.maximum:
        raise ValueError(
            f"пресет «{name}»: параметр «{spec.label_ru}» "
            f"не может быть больше {_pretty(spec.maximum)}"
        )
    return number


def _clean_text(value: Any, spec: ParameterSpec, *, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"пресет «{name}»: параметр «{spec.label_ru}» должен быть строкой")
    text = value.strip()
    if spec.max_chars is not None and len(text) > spec.max_chars:
        raise ValueError(
            f"пресет «{name}»: параметр «{spec.label_ru}» длиннее {spec.max_chars} символов"
        )
    if spec.pattern and not re.match(spec.pattern, text):
        raise ValueError(
            f"пресет «{name}»: значение «{text}» не подходит для параметра «{spec.label_ru}»"
        )
    return text


def _as_bool(value: Any, *, default: bool, name: str, field_name: str) -> bool:
    """A missing flag is the previous behaviour: the engine is applied."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise ValueError(f"пресет «{name}»: {field_name} должен быть логическим значением")


def _clean_enum(value: Any, spec: ParameterSpec, *, name: str) -> str:
    """A closed set, unlike the open ones: an unlisted mode is a typo, not a new model."""
    if not isinstance(value, str):
        raise ValueError(f"пресет «{name}»: параметр «{spec.label_ru}» должен быть строкой")
    text = value.strip()
    if text not in spec.choices:
        raise ValueError(
            f"пресет «{name}»: значение «{text}» недопустимо для параметра "
            f"«{spec.label_ru}»; допустимы: {', '.join(spec.choices)}"
        )
    return text


def _clean_params(
    value: Any,
    specs: tuple[ParameterSpec, ...],
    *,
    name: str,
    field_name: str,
    provider: str,
) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"пресет «{name}»: {field_name} должны быть объектом")
    allowed = {spec.name: spec for spec in specs}
    cleaned: dict[str, Any] = {}
    for key, raw in value.items():
        spec = allowed.get(str(key))
        if spec is None:
            raise ValueError(
                f"пресет «{name}»: неизвестный параметр «{key}»; "
                f"допустимы: {', '.join(sorted(allowed))}"
            )
        if raw is None:
            # An explicit null means "do not send this field", which is exactly
            # what an absent key means. Dropping it keeps one representation.
            continue
        if spec.kind == "enum":
            cleaned[spec.name] = _clean_enum(raw, spec, name=name)
        elif spec.kind == "text":
            cleaned[spec.name] = _clean_text(raw, spec, name=name)
        else:
            cleaned[spec.name] = _clean_number(raw, spec, name=name, provider=provider)
    return cleaned


def validate_profile_payload(
    payload: Any, settings: "Settings", *, hydrate: bool = False
) -> GenerationProfile:
    """Turn a moderator-submitted document into a profile, or say what is wrong.

    Every message is written for the console, because `ValueError` from here is
    surfaced to the moderator verbatim as the HTTP `detail`.

    `hydrate` is only for a write: a sparse document saved through the API must
    not stay hollow. `parse_profile()` leaves stored documents as they are, so
    generation of an old preset does not change until the moderator saves it.
    """
    if not isinstance(payload, dict):
        raise ValueError("профиль генерации должен быть объектом")

    content_choices, image_choices = _provider_choices()

    raw_presets = payload.get("presets")
    if raw_presets is None:
        raw_presets = []
    if not isinstance(raw_presets, list):
        raise ValueError("список пресетов должен быть массивом")
    if len(raw_presets) > MAX_PRESETS:
        raise ValueError(f"пользовательских пресетов не больше {MAX_PRESETS}")

    presets: list[GenerationPreset] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    reserved_names = {DEFAULT_PRESET_NAME_RU.lower(), DEFAULT_PRESET_NAME_EN.lower()}

    for entry in raw_presets:
        if not isinstance(entry, dict):
            raise ValueError("каждый пресет должен быть объектом")

        raw_name = entry.get("name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            raise ValueError("у пресета должно быть название")
        if len(name) > MAX_NAME_CHARS:
            raise ValueError(f"название пресета длиннее {MAX_NAME_CHARS} символов: «{name}»")
        lowered_name = name.lower()
        if lowered_name in reserved_names:
            raise ValueError(f"название «{name}» занято стандартным пресетом")
        if lowered_name in seen_names:
            raise ValueError(f"название пресета «{name}» повторяется")
        seen_names.add(lowered_name)

        raw_id = entry.get("id")
        preset_id = raw_id.strip().lower() if isinstance(raw_id, str) else ""
        if not PRESET_ID_PATTERN.match(preset_id):
            raise ValueError(
                f"пресет «{name}»: идентификатор «{raw_id}» недопустим — "
                "разрешены латиница в нижнем регистре, цифры и подчёркивание, "
                "от 2 до 40 символов"
            )
        if preset_id in RESERVED_PRESET_IDS:
            raise ValueError(
                f"идентификатор «{preset_id}» зарезервирован за стандартным пресетом"
            )
        if preset_id in seen_ids:
            raise ValueError(f"идентификатор пресета «{preset_id}» повторяется")
        seen_ids.add(preset_id)

        content_provider = str(entry.get("content_provider") or settings.content_provider)
        if content_provider not in content_choices:
            raise ValueError(
                f"пресет «{name}»: неизвестная сеть текста «{content_provider}»; "
                f"допустимы: {', '.join(content_choices)}"
            )
        image_provider = str(entry.get("image_provider") or settings.image_provider)
        if image_provider not in image_choices:
            raise ValueError(
                f"пресет «{name}»: неизвестная сеть изображения «{image_provider}»; "
                f"допустимы: {', '.join(image_choices)}"
            )

        preset = GenerationPreset(
            id=preset_id,
            name=name,
            content_provider=content_provider,
            content_model=_clean_model(
                entry.get("content_model"), name=name, field_name="подтип модели текста"
            ),
            image_provider=image_provider,
            image_model=_clean_model(
                entry.get("image_model"), name=name, field_name="подтип модели изображения"
            ),
            text_params=_clean_params(
                entry.get("text_params"),
                TEXT_PARAMETER_SPECS,
                name=name,
                field_name="параметры текста",
                provider=content_provider,
            ),
            image_params=_clean_params(
                entry.get("image_params"),
                IMAGE_PARAMETER_SPECS,
                name=name,
                field_name="параметры изображения",
                provider=image_provider,
            ),
            apply_text=_as_bool(
                entry.get("apply_text"),
                default=True,
                name=name,
                field_name="apply_text",
            ),
            apply_image=_as_bool(
                entry.get("apply_image"),
                default=True,
                name=name,
                field_name="apply_image",
            ),
            created_at=str(entry.get("created_at") or ""),
            updated_at=str(entry.get("updated_at") or ""),
        )
        if hydrate:
            preset = hydrate_preset_for_editor(preset, settings)
        presets.append(preset)

    raw_active = payload.get("active_preset_id")
    active = raw_active.strip().lower() if isinstance(raw_active, str) else DEFAULT_PRESET_ID
    if not active:
        active = DEFAULT_PRESET_ID
    if active != DEFAULT_PRESET_ID and active not in seen_ids:
        raise ValueError(f"активный пресет «{active}» отсутствует в списке")

    return GenerationProfile(active_preset_id=active, presets=presets)


def effective_text_preset(
    profile: "GenerationProfile | None", settings: "Settings"
) -> GenerationPreset:
    """Preset whose model and sampling govern the next text call.

    A locked text engine (`apply_text=False`) is the standard preset: the desk
    still chooses the network, but the model id and parameters come from `.env`.
    """
    active = profile.active(settings) if profile is not None else default_preset(settings)
    if active.is_default or not active.apply_text:
        return default_preset(settings)
    return active


def effective_image_preset(
    profile: "GenerationProfile | None", settings: "Settings"
) -> GenerationPreset:
    """Preset whose model and cover knobs govern the next image call."""
    active = profile.active(settings) if profile is not None else default_preset(settings)
    if active.is_default or not active.apply_image:
        return default_preset(settings)
    return active


def resolve_text_params(preset: GenerationPreset, provider: str) -> dict[str, float | int]:
    """Sampling fields to put in `provider`'s request body, by their API names.

    Two rules do all the work here. A parameter with no value is omitted rather
    than sent as zero, which is what keeps the standard preset producing the
    exact body the service sent before this feature. And a parameter the active
    provider does not accept is dropped, so a preset carrying both DeepSeek and
    GigaChat knobs never sends one of them the other's field.
    """
    payload: dict[str, Any] = {}
    for spec in TEXT_PARAMETER_SPECS:
        if not spec.applies_to(provider):
            continue
        value = preset.text_params.get(spec.name, spec.default)
        if value is None:
            continue
        if spec.kind == "int":
            value = int(value)
        elif spec.kind == "float":
            value = float(value)
        if spec.api_parent:
            # A nested control only exists once its parent object does, and the
            # parent is created lazily so an untouched knob adds no empty object.
            parent = payload.setdefault(spec.api_parent, {})
            if isinstance(parent, dict):
                parent[spec.api_field] = value
            continue
        payload[spec.api_field] = value
    return payload


def thinking_on_for_call(preset: GenerationPreset, provider: str) -> bool:
    """Whether DeepSeek will actually think on this call.

    V4 treats an omitted `thinking` field as enabled. A preset that never
    touched the knob — including the standard one — therefore thinks, and a
    40-second authoring timeout aborts it with TimeoutError. That skipped
    editorial review after the moderator cleared the explicit `enabled` value
    expecting "unset" to mean "off". GigaChat has no thinking mode.
    """
    if provider != "deepseek":
        return False
    return str(preset.text_params.get("thinking") or "") != "disabled"


def apply_thinking_token_floor(
    payload: dict[str, Any],
    *,
    thinking_on: bool | None = None,
) -> dict[str, Any]:
    """Lift a too-small `max_tokens` when DeepSeek thinking is on.

    A preset that stores 4096 is valid to save — it is a legal cap — but sending
    it unchanged with thinking on is how authoring came back empty and skipped
    editorial review. The stored value is left alone; only the request body is
    raised. An omitted `max_tokens` stays omitted: that is the provider's large
    default, which is what the standard preset already sends.

    `thinking_on` covers V4's default: the field may be absent from the body
    and the model still thinks.
    """
    if thinking_on is None:
        thinking = payload.get("thinking")
        thinking_on = isinstance(thinking, dict) and thinking.get("type") == "enabled"
    if not thinking_on:
        return payload
    current = payload.get("max_tokens")
    if current is None:
        return payload
    try:
        current_int = int(current)
    except (TypeError, ValueError):
        return payload
    if current_int < THINKING_SAFE_MAX_TOKENS:
        payload["max_tokens"] = THINKING_SAFE_MAX_TOKENS
    return payload


def resolve_image_value(preset: GenerationPreset, settings: "Settings", name: str) -> Any:
    """One cover knob: the preset's value, else the one `.env` already carried."""
    spec = parameter_spec(name)
    if spec is None:
        return None
    if name in preset.image_params:
        return preset.image_params[name]
    if spec.settings_attr:
        return getattr(settings, spec.settings_attr, spec.default)
    return spec.default
