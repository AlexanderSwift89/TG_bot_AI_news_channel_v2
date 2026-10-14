"""Model subtype, sampling parameters, and the presets that hold them.

The load-bearing test in this file is the first one. Everything else is a rule
about what a moderator may save; that one is the promise that switching the
feature on changes nothing until they save something.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.content_generation import (
    ContentGenerator,
    build_chat_payload,
    build_images_payload,
    chat_completion_timeout_seconds,
    extract_chat_completion,
    uses_standard_sampling,
)
from app.db import Database
from app.generation_profile import (
    DEFAULT_PRESET_ID,
    MAX_PRESETS,
    MAX_TOKENS_LIMIT,
    THINKING_SAFE_MAX_TOKENS,
    GenerationPreset,
    apply_thinking_token_floor,
    builtin_models,
    default_preset,
    effective_text_preset,
    hydrate_preset_for_editor,
    parse_profile,
    read_stored_profile,
    resolve_text_params,
    thinking_on_for_call,
    validate_profile_payload,
)
from app.moderation_api import build_app
from app.service import GENERATION_PROFILE_SETTING_KEY, AINewsService

AUTH_HEADERS = {"X-Moderator-Token": "test-token"}
PROFILE_URL = "/api/moderation/generation/profile"


def tuning_settings(sqlite_path: str = ":memory:", **overrides) -> Settings:
    base = dict(
        sqlite_path=sqlite_path,
        moderator_token="test-token",
        content_provider="local",
        image_provider="local",
        source_provider="local",
        deepseek_api_key="",
        gigachat_api_key="",
        yandex_art_api_key="",
        yandex_art_folder_id="",
        gnews_api_key="",
        rss_urls=[],
    )
    base.update(overrides)
    return Settings(**base)


def build_service(settings: Settings) -> AINewsService:
    return AINewsService(
        settings=settings,
        db=Database(settings.sqlite_path),
        generator=ContentGenerator(settings=settings),
    )


def client_for(service: AINewsService) -> TestClient:
    return TestClient(build_app(settings=service.settings, service=service))


def signed_client_for(service: AINewsService, signed_client) -> TestClient:
    """A client signed in as the administrator: saving or activating a profile
    is a named person's act (registry N-12, tier 2), the token no longer does it."""

    return signed_client(build_app(settings=service.settings, service=service), service)


def preset_payload(**overrides) -> dict[str, object]:
    """A minimal valid preset, so each test states only what it is about."""
    base: dict[str, object] = {
        "id": "warm",
        "name": "Тёплый черновик",
        "content_provider": "local",
        "content_model": "",
        "image_provider": "local",
        "image_model": "",
        "text_params": {},
        "image_params": {},
    }
    base.update(overrides)
    return base


# --- The promise that turning this on changes nothing ---------------------


def test_the_standard_preset_sends_the_body_this_service_always_sent() -> None:
    """The whole feature rests on this: no saved preset means no changed request.

    The literal below is the payload `_complete_text()` built before presets
    existed -- the two messages, the 0.2 temperature that was hardcoded there,
    and the model id. Key order is asserted too, because the body is serialised
    with `json.dumps` and a reordered dict is a different set of bytes on the
    wire.
    """
    settings = tuning_settings(deepseek_model="deepseek-v4-flash")

    payload = build_chat_payload(settings, "deepseek", "system text", "user text")

    assert payload == {
        "messages": [
            {"role": "system", "content": "system text"},
            {"role": "user", "content": "user text"},
        ],
        "temperature": 0.2,
        "model": "deepseek-v4-flash",
    }
    assert list(payload) == ["messages", "temperature", "model"]


def test_a_parameter_the_moderator_never_touched_is_not_sent_at_all() -> None:
    """Absent means absent. Sending a zero would be a silent behaviour change."""
    settings = tuning_settings()

    resolved = resolve_text_params(default_preset(settings), "deepseek")

    assert resolved == {"temperature": 0.2}
    assert "top_p" not in resolved
    assert "max_tokens" not in resolved


def test_build_images_payload_still_takes_two_positional_arguments() -> None:
    """`scripts/check_sources.py` calls it this way, and that sharing is the point."""
    settings = tuning_settings(
        yandex_art_folder_id="folder", yandex_art_model="aliceai-image-art-3.0"
    )

    assert build_images_payload(settings, "a blue circle") == {
        "model": "art://folder/aliceai-image-art-3.0",
        "prompt": "a blue circle",
        "n": 1,
        "response_format": "b64_json",
        "size": "1024x1024",
    }


# --- What a preset may carry ----------------------------------------------


def test_a_preset_sends_each_network_only_its_own_parameters() -> None:
    """One preset can tune both networks; neither ever sees the other's fields."""
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    text_params={
                        "temperature": 0.7,
                        "repetition_penalty": 1.1,
                        "thinking": "disabled",
                    }
                )
            ],
        },
        settings,
    )
    preset = profile.active(settings)

    assert resolve_text_params(preset, "gigachat") == {
        "temperature": 0.7,
        "repetition_penalty": 1.1,
    }
    deepseek = resolve_text_params(preset, "deepseek")
    assert deepseek["thinking"] == {"type": "disabled"}
    assert "repetition_penalty" not in deepseek


def test_the_preset_model_id_reaches_the_request_and_an_empty_one_falls_back() -> None:
    settings = tuning_settings(deepseek_model="deepseek-v4-flash")
    pinned = GenerationPreset(
        id="p", name="P", content_provider="deepseek", content_model="deepseek-v4-pro",
        image_provider="local", image_model="", text_params={}, image_params={},
    )
    inherited = GenerationPreset(
        id="q", name="Q", content_provider="deepseek", content_model="",
        image_provider="local", image_model="", text_params={}, image_params={},
    )

    assert pinned.model_for("deepseek", settings) == "deepseek-v4-pro"
    assert inherited.model_for("deepseek", settings) == "deepseek-v4-flash"


def test_a_custom_model_id_is_accepted_and_a_malformed_one_is_not() -> None:
    """Validation is by shape, never against a list -- that is what let a retired
    id be replaced without a release, and what lets a new one be used before one."""
    settings = tuning_settings()

    accepted = validate_profile_payload(
        {"presets": [preset_payload(content_model="some-model-nobody-shipped-yet.2")]},
        settings,
    )
    assert accepted.presets[0].content_model == "some-model-nobody-shipped-yet.2"

    with pytest.raises(ValueError, match="идентификатор модели"):
        validate_profile_payload(
            {"presets": [preset_payload(content_model="https://evil/\nmodel")]}, settings
        )


def test_the_seeded_catalogue_offers_v4_1_flash_beside_the_v4_ids_and_not_the_retired_aliases() -> None:
    """`deepseek-chat` stopped resolving on 2026-07-24 and must not be offered.

    `deepseek-flash` is the id DeepSeek gave V4.1-Flash on 2026-09-10 (step
    DS-0.8, `docs/discovery/06-llm.md` L9.4). `deepseek-v4-flash` stays: `.env`
    pins it, and it moves only after the check of decision R-D36.
    """
    offered = {model["id"] for model in builtin_models("deepseek")}

    assert offered == {
        "deepseek-flash",
        "deepseek-v4-flash",
        "deepseek-v4-pro",
        "deepseek-v4-flash-vision-exp",
    }


def test_the_two_flash_entries_do_not_read_alike() -> None:
    """The dropdown shows labels, not ids: V4.1-Flash says its version."""
    labels = {model["id"]: model["label"] for model in builtin_models("deepseek")}

    assert "V4.1" in labels["deepseek-flash"]
    assert len(set(labels.values())) == len(labels)


# --- The model of the Discovery tasks (DS-0.8, decision R-D36) -------------


def test_the_discovery_tasks_have_a_model_of_their_own_pinned_to_v4_flash(monkeypatch) -> None:
    """`DISCOVERY_LLM_MODEL` names the DeepSeek model of the Discovery v2 tasks.

    The default is the id production pins today. The move to `deepseek-flash`
    waits until `raw_usage.model` on a backup copy shows what serves the old id
    (R-D36). Setting it moves those tasks alone: the posts keep `DEEPSEEK_MODEL`.
    """
    monkeypatch.delenv("DISCOVERY_LLM_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    assert Settings().discovery_llm_model == "deepseek-v4-flash"

    monkeypatch.setenv("DISCOVERY_LLM_MODEL", " deepseek-flash ")
    moved = Settings()
    assert moved.discovery_llm_model == "deepseek-flash"
    assert moved.deepseek_model == "deepseek-v4-flash"


@pytest.mark.parametrize("value", ["", "   ", "https://evil/\nmodel", "deepseek flash", "m" * 65])
def test_a_discovery_model_that_is_not_a_model_id_stops_the_start(value: str) -> None:
    """Checked by shape, as a preset's model id is: a list would go stale, and
    whether the id can be paid for is the ledger's answer (`require_billing`).
    An empty value has nothing to fall back to -- not setting the variable is
    what gives the default -- so it is refused rather than sent."""
    with pytest.raises(ValidationError, match="must be a model id"):
        Settings(discovery_llm_model=value)


# --- Validation the moderator sees ----------------------------------------


def test_a_value_outside_its_range_is_refused_and_the_bounds_are_accepted() -> None:
    settings = tuning_settings()

    for edge in (0.0, 2.0):
        validate_profile_payload(
            {"presets": [preset_payload(text_params={"temperature": edge})]}, settings
        )

    with pytest.raises(ValueError, match="не может быть больше 2"):
        validate_profile_payload(
            {"presets": [preset_payload(text_params={"temperature": 2.5})]}, settings
        )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("temperature", float("nan")),
        ("temperature", float("inf")),
        ("temperature", float("-inf")),
        ("temperature", 10**400),
        ("max_tokens", 10**400),
    ],
)
def test_a_number_that_is_not_finite_is_refused_with_the_reason(name: str, value: object) -> None:
    """Raw JSON can carry `NaN` and `Infinity`, and an integer of any length.

    NaN used to pass every bound (each comparison is false) and be stored; an
    integer too large for a float raised `OverflowError`, which is a 500.
    """

    with pytest.raises(ValueError, match="конечным числом"):
        validate_profile_payload(
            {"presets": [preset_payload(text_params={name: value})]}, tuning_settings()
        )


def test_the_floor_actually_checked_is_the_one_the_chosen_network_enforces() -> None:
    """GigaChat rejects an exact 0 temperature that DeepSeek accepts.

    Validating against the loosest floor across every provider a parameter can
    ever apply to -- rather than the floor the preset's own `content_provider`
    enforces -- would let a value through the console that the network it is
    actually bound for refuses outright, with no earlier warning than the
    generation call that later fails and falls back to the offline template.
    """
    settings = tuning_settings()

    with pytest.raises(ValueError, match="не может быть меньше 0.01"):
        validate_profile_payload(
            {"presets": [preset_payload(
                content_provider="gigachat", text_params={"temperature": 0}
            )]},
            settings,
        )
    # The floor that is actually enforced, not a stricter one invented here.
    validate_profile_payload(
        {"presets": [preset_payload(
            content_provider="gigachat", text_params={"temperature": 0.01}
        )]},
        settings,
    )
    # DeepSeek's floor is the plain 0.0 -- unaffected by GigaChat's.
    validate_profile_payload(
        {"presets": [preset_payload(
            content_provider="deepseek", text_params={"temperature": 0}
        )]},
        settings,
    )


def test_an_unknown_parameter_is_refused_and_named_in_the_message() -> None:
    settings = tuning_settings()

    with pytest.raises(ValueError, match="неизвестный параметр «top_k»"):
        validate_profile_payload(
            {"presets": [preset_payload(text_params={"top_k": 5})]}, settings
        )


def test_a_retired_penalty_is_refused_rather_than_quietly_ignored() -> None:
    """DeepSeek accepts `frequency_penalty` and does nothing with it. A knob that
    moves in the console and changes nothing downstream is worse than no knob."""
    settings = tuning_settings()

    with pytest.raises(ValueError, match="неизвестный параметр"):
        validate_profile_payload(
            {"presets": [preset_payload(text_params={"frequency_penalty": 1.0})]},
            settings,
        )


def test_top_p_below_deepseeks_floor_is_refused_rather_than_raised_quietly() -> None:
    """DeepSeek V4 lifts any `top_p` under 0.95 to 0.95 without saying so, and
    ignores the field entirely with thinking off. The console must not offer a
    value the provider will not honour."""
    settings = tuning_settings()

    with pytest.raises(ValueError, match="0.95"):
        validate_profile_payload(
            {"presets": [preset_payload(content_provider="deepseek", text_params={"top_p": 0.3})]},
            settings,
        )
    accepted = validate_profile_payload(
        {"presets": [preset_payload(content_provider="gigachat", text_params={"top_p": 0.3})]},
        settings,
    )
    assert accepted.presets[0].text_params["top_p"] == 0.3


def test_the_twenty_sixth_preset_is_refused() -> None:
    settings = tuning_settings()
    presets = [
        preset_payload(id=f"p{index:02d}", name=f"Пресет {index}")
        for index in range(MAX_PRESETS + 1)
    ]

    with pytest.raises(ValueError, match=f"не больше {MAX_PRESETS}"):
        validate_profile_payload({"presets": presets}, settings)


def test_a_duplicate_name_and_a_duplicate_id_are_both_refused() -> None:
    settings = tuning_settings()

    with pytest.raises(ValueError, match="название пресета .* повторяется"):
        validate_profile_payload(
            {"presets": [preset_payload(id="aa"), preset_payload(id="bb")]}, settings
        )
    with pytest.raises(ValueError, match="идентификатор пресета .* повторяется"):
        validate_profile_payload(
            {"presets": [preset_payload(name="A"), preset_payload(name="B")]}, settings
        )


def test_the_standard_preset_cannot_be_shadowed_by_a_saved_one() -> None:
    """There is no row to edit, so "the built-in cannot be changed" is a property
    of the shape rather than a rule somebody has to remember to enforce."""
    settings = tuning_settings()

    with pytest.raises(ValueError, match="зарезервирован"):
        validate_profile_payload(
            {"presets": [preset_payload(id=DEFAULT_PRESET_ID)]}, settings
        )
    with pytest.raises(ValueError, match="занято стандартным"):
        validate_profile_payload(
            {"presets": [preset_payload(name="Стандартный")]}, settings
        )


def test_an_active_preset_that_is_not_in_the_list_is_refused() -> None:
    settings = tuning_settings()

    with pytest.raises(ValueError, match="отсутствует в списке"):
        validate_profile_payload(
            {"active_preset_id": "ghost", "presets": [preset_payload()]}, settings
        )


def test_a_corrupt_stored_profile_falls_back_instead_of_failing_startup() -> None:
    settings = tuning_settings()

    assert parse_profile("{not json", settings).active_preset_id == DEFAULT_PRESET_ID
    assert parse_profile('{"presets": 7}', settings).presets == []
    assert parse_profile(None, settings).active_preset_id == DEFAULT_PRESET_ID


def test_a_corrupt_stored_profile_says_why_it_was_not_taken() -> None:
    """The fallback used to be silent: a stored document that a stricter
    validator no longer accepted vanished from the console with no trace, and
    the moderator's next save wrote the empty profile over it."""
    settings = tuning_settings()

    stored = read_stored_profile("{not json", settings)
    assert stored.profile.presets == []
    assert stored.error is not None and "JSON" in stored.error
    assert stored.dropped == ()

    untouched = read_stored_profile(None, settings)
    assert untouched.error is None and untouched.dropped == ()


def test_one_invalid_preset_does_not_take_the_valid_ones_with_it() -> None:
    """A stored document with three presets, one of which fails today's
    validator, keeps the two good ones; the bad one is named, not lost quietly."""
    settings = tuning_settings()
    document = json.dumps(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(id="warm", name="Тёплый"),
                preset_payload(id="broken", name="Сломанный", text_params={"frequency_penalty": 1.0}),
                preset_payload(id="cold", name="Холодный"),
            ],
        }
    )

    stored = read_stored_profile(document, settings)

    assert [preset.id for preset in stored.profile.presets] == ["warm", "cold"]
    assert stored.profile.active_preset_id == "warm"
    assert stored.dropped == ("Сломанный",)
    assert stored.error is not None and "Сломанный" in stored.error
    # The compatibility reader hands out the same salvaged profile.
    assert [preset.id for preset in parse_profile(document, settings).presets] == ["warm", "cold"]


def test_dropping_the_active_preset_falls_back_to_the_standard_one() -> None:
    settings = tuning_settings()
    document = json.dumps(
        {
            "active_preset_id": "broken",
            "presets": [preset_payload(id="broken", name="Сломанный", content_provider="nowhere")],
        }
    )

    stored = read_stored_profile(document, settings)

    assert stored.profile.presets == []
    assert stored.profile.active_preset_id == DEFAULT_PRESET_ID
    assert stored.dropped == ("Сломанный",)


def test_the_console_is_told_when_the_stored_profile_was_not_taken_as_is(caplog) -> None:
    """`profile_error` in the profile payload, and a warning in the log, so the
    loss is visible in both places a person looks."""
    settings = tuning_settings()
    service = build_service(settings)
    service.editorial.store.write(
        GENERATION_PROFILE_SETTING_KEY,
        json.dumps({"presets": [preset_payload(text_params={"frequency_penalty": 1.0})]}),
        "tester",
    )

    with caplog.at_level("WARNING", logger="app.editorial_settings"):
        service.editorial._apply_stored_generation_profile()
    payload = service.generation_profile()

    assert payload["presets"] == []
    assert payload["profile_error"] and "Тёплый черновик" in payload["profile_error"]
    assert any("generation profile" in record.message for record in caplog.records)

    # A clean save clears it.
    service.update_generation_profile({"presets": [preset_payload()]}, actor="tester")
    assert service.generation_profile()["profile_error"] is None


# --- Storage and the endpoints --------------------------------------------


def test_a_saved_profile_survives_a_restart(tmp_path) -> None:
    db_path = str(tmp_path / "tuning.sqlite3")
    first = build_service(tuning_settings(db_path))
    first.update_generation_profile(
        {
            "active_preset_id": "warm",
            "presets": [preset_payload(text_params={"temperature": 0.9})],
        },
        actor="moderator",
    )

    restarted = build_service(tuning_settings(db_path))

    assert restarted.generator.active_preset().id == "warm"
    assert restarted.generator.active_preset().text_params["temperature"] == 0.9


def test_resetting_removes_the_row_and_returns_to_the_standard_preset(tmp_path) -> None:
    service = build_service(tuning_settings(str(tmp_path / "reset.sqlite3")))
    service.update_generation_profile(
        {"active_preset_id": "warm", "presets": [preset_payload()]}, actor="moderator"
    )
    assert service.generation_profile()["is_custom"] is True

    result = service.reset_generation_profile(actor="moderator")

    assert result["is_custom"] is False
    assert result["active_preset_id"] == DEFAULT_PRESET_ID
    assert service.db.read_runtime_setting(GENERATION_PROFILE_SETTING_KEY) is None


def test_activating_a_preset_does_not_rewrite_the_preset_list() -> None:
    """Switching is the frequent action, so it must not require resending the
    list -- a stale tab doing that would silently revert somebody else's edit."""
    service = build_service(tuning_settings())
    service.update_generation_profile(
        {
            "presets": [
                preset_payload(id="aa", name="A"),
                preset_payload(id="bb", name="B"),
            ]
        },
        actor="moderator",
    )

    result = service.activate_generation_preset("bb", actor="moderator")

    assert result["active_preset_id"] == "bb"
    assert [preset["id"] for preset in result["presets"]] == ["aa", "bb"]


def test_activating_a_preset_moves_the_network_selection_with_it() -> None:
    """A preset carries the network, so switching to one has to change it -- and
    it changes it in the provider keys, which stay the only place it is read."""
    service = build_service(tuning_settings(content_provider="local"))
    service.update_generation_profile(
        {"presets": [preset_payload(content_provider="local", image_provider="local")]},
        actor="moderator",
    )

    service.activate_generation_preset("warm", actor="moderator")

    assert service.provider_settings()["content_provider"] == "local"


def test_activating_a_preset_without_credentials_is_refused() -> None:
    service = build_service(tuning_settings(deepseek_api_key=""))
    service.update_generation_profile(
        {"presets": [preset_payload(content_provider="deepseek")]}, actor="moderator"
    )

    with pytest.raises(ValueError, match="has no API key configured"):
        service.activate_generation_preset("warm", actor="moderator")


def test_a_preset_may_be_written_before_its_key_exists() -> None:
    """Authoring is not switching on: a preset prepared for a network whose key
    is not configured yet is a reasonable thing to save."""
    service = build_service(tuning_settings(deepseek_api_key=""))

    result = service.update_generation_profile(
        {"presets": [preset_payload(content_provider="deepseek")]}, actor="moderator"
    )

    assert result["presets"][0]["content_provider"] == "deepseek"


def test_the_endpoints_require_a_moderator() -> None:
    service = build_service(tuning_settings())
    client = client_for(service)

    assert client.get(PROFILE_URL).status_code == 401
    assert client.post(PROFILE_URL, json={"presets": []}).status_code == 401
    assert client.post(f"{PROFILE_URL}/activate", json={"preset_id": "x"}).status_code == 401
    assert client.post(f"{PROFILE_URL}/reset").status_code == 401
    assert client.post("/api/moderation/generation/models/refresh").status_code == 401


def test_the_response_carries_the_bounds_the_console_renders_from() -> None:
    """The client hardcodes no min or max; it reads them from here, so the range
    it enforces and the range the server enforces are one table read twice."""
    service = build_service(tuning_settings())
    client = client_for(service)

    payload = client.get(PROFILE_URL, headers=AUTH_HEADERS).json()

    specs = {spec["name"]: spec for spec in payload["parameter_specs"]["text"]}
    assert specs["temperature"]["minimum"] == 0.0
    assert specs["temperature"]["maximum"] == 2.0
    assert specs["temperature"]["default"] == 0.2
    assert specs["temperature"]["editor_default"] == 0.2
    assert specs["top_p"]["editor_default"] == 1.0
    assert specs["max_tokens"]["editor_default"] == THINKING_SAFE_MAX_TOKENS
    assert specs["thinking"]["editor_default"] == "enabled"
    assert specs["reasoning_effort"]["editor_default"] == "high"
    assert specs["repetition_penalty"]["editor_default"] == 1.0
    image_specs = {spec["name"]: spec for spec in payload["parameter_specs"]["image"]}
    assert image_specs["image_size"]["editor_default"] == "1024x1024"
    assert image_specs["image_style"]["editor_default"] == "digital illustration"
    assert image_specs["image_prompt_max_chars"]["editor_default"] == 500
    assert specs["temperature"]["minimum_by_provider"]["gigachat"] == 0.01
    assert specs["max_tokens"]["maximum"] == MAX_TOKENS_LIMIT
    assert payload["limits"]["max_presets"] == MAX_PRESETS
    assert payload["limits"]["thinking_safe_max_tokens"] == THINKING_SAFE_MAX_TOKENS
    assert "deepseek-v4-flash" in {
        model["id"] for model in payload["model_options"]["deepseek"]
    }


def test_editor_preset_is_hydrated_and_default_preset_stays_empty() -> None:
    """The console needs filled fields; the generator must not start sending them."""
    service = build_service(
        tuning_settings(content_provider="deepseek", deepseek_model="deepseek-v4-flash")
    )

    payload = service.generation_profile()
    default = payload["default_preset"]
    editor = payload["editor_preset"]

    assert default["text_params"] == {}
    assert default["content_model"] == ""
    assert editor["content_model"] == "deepseek-v4-flash"
    assert editor["text_params"]["temperature"] == 0.2
    assert editor["text_params"]["top_p"] == 1.0
    assert editor["text_params"]["max_tokens"] == THINKING_SAFE_MAX_TOKENS
    assert editor["text_params"]["thinking"] == "enabled"
    assert editor["text_params"]["reasoning_effort"] == "high"
    assert "repetition_penalty" not in editor["text_params"]


def test_saving_a_sparse_preset_materializes_editor_defaults() -> None:
    service = build_service(
        tuning_settings(content_provider="deepseek", deepseek_model="deepseek-v4-pro")
    )

    result = service.update_generation_profile(
        {"presets": [preset_payload(content_provider="deepseek")]},
        actor="moderator",
    )
    saved = result["presets"][0]

    assert saved["content_model"] == "deepseek-v4-pro"
    assert saved["text_params"]["thinking"] == "enabled"
    assert saved["text_params"]["max_tokens"] == THINKING_SAFE_MAX_TOKENS
    assert saved["id"] == "warm"


def test_gigachat_editor_preset_fills_its_own_knobs() -> None:
    service = build_service(tuning_settings(content_provider="gigachat"))
    editor = service.generation_profile()["editor_preset"]

    assert editor["text_params"]["repetition_penalty"] == 1.0
    assert editor["text_params"]["temperature"] == 0.2
    assert "thinking" not in editor["text_params"]


def test_saving_an_image_preset_fills_cover_knobs() -> None:
    service = build_service(tuning_settings(image_provider="yandexart"))

    saved = service.update_generation_profile(
        {"presets": [preset_payload(image_provider="yandexart")]},
        actor="moderator",
    )["presets"][0]

    assert saved["image_model"] == "aliceai-image-art-3.0"
    assert saved["image_params"]["image_size"] == "1024x1024"
    assert saved["image_params"]["image_style"] == "digital illustration"
    assert saved["image_params"]["image_prompt_max_chars"] == 500


def test_parsing_a_sparse_preset_does_not_hydrate_generation() -> None:
    """Old documents stay sparse on the wire until the moderator saves them."""
    settings = tuning_settings(
        content_provider="deepseek", deepseek_model="deepseek-v4-flash"
    )
    stored = json.dumps(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={"temperature": 0.7},
                )
            ],
        },
        ensure_ascii=False,
    )

    preset = parse_profile(stored, settings).presets[0]
    resolved = resolve_text_params(preset, "deepseek")

    assert preset.text_params == {"temperature": 0.7}
    assert resolved == {"temperature": 0.7}
    assert "top_p" not in resolved
    assert "max_tokens" not in resolved


def test_hydrate_clamps_gigachat_temperature_off_the_floor() -> None:
    settings = tuning_settings()
    preset = GenerationPreset(
        id="p",
        name="P",
        content_provider="gigachat",
        content_model="",
        image_provider="local",
        image_model="",
        text_params={"temperature": 0.0},
        image_params={},
    )

    filled = hydrate_preset_for_editor(preset, settings)

    assert filled.text_params["temperature"] == 0.01
    assert filled.name == "P"
    assert filled.id == "p"


def test_an_invalid_profile_is_refused_with_422_and_the_russian_reason(signed_client) -> None:
    service = build_service(tuning_settings())
    client = signed_client_for(service, signed_client)

    response = client.post(
        PROFILE_URL,
        json={"presets": [preset_payload(text_params={"temperature": 9})]},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert "не может быть больше 2" in response.json()["detail"]


def _no_constants(token: str) -> object:
    raise AssertionError(f"the profile answer carries {token}, which is not JSON")


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "1" + "0" * 400])
def test_a_raw_json_number_that_is_not_finite_is_refused_and_the_profile_still_reads(
    signed_client, raw: str
) -> None:
    service = build_service(tuning_settings())
    client = signed_client_for(service, signed_client)
    body = json.dumps({"presets": [preset_payload(text_params={"temperature": 0.25})]})

    response = client.post(
        PROFILE_URL,
        content=body.replace("0.25", raw),
        headers={**AUTH_HEADERS, "Content-Type": "application/json"},
    )

    assert response.status_code == 422, response.text
    assert "конечным числом" in response.json()["detail"]
    profile = client.get(PROFILE_URL, headers=AUTH_HEADERS)
    assert profile.status_code == 200
    json.loads(profile.text, parse_constant=_no_constants)


def test_activating_an_unknown_preset_is_refused_with_422(signed_client) -> None:
    service = build_service(tuning_settings())
    client = signed_client_for(service, signed_client)

    response = client.post(
        f"{PROFILE_URL}/activate", json={"preset_id": "ghost"}, headers=AUTH_HEADERS
    )

    assert response.status_code == 422
    assert "отсутствует в списке" in response.json()["detail"]


def test_the_provider_endpoint_still_answers_with_a_profile_saved(signed_client) -> None:
    """The old contract is untouched; the preset name is only added beside it."""
    service = build_service(tuning_settings())
    client = signed_client_for(service, signed_client)
    client.post(
        PROFILE_URL,
        json={"active_preset_id": "warm", "presets": [preset_payload()]},
        headers=AUTH_HEADERS,
    )

    payload = client.get("/api/moderation/providers", headers=AUTH_HEADERS).json()

    assert payload["generated_by"] == "Local/Local"
    assert payload["active_preset"]["name"] == "Тёплый черновик"


# --- The silence that hid a retired model id ------------------------------


def test_a_draft_records_the_model_and_the_preset_that_produced_it() -> None:
    service = build_service(tuning_settings())
    service.update_generation_profile(
        {"active_preset_id": "warm", "presets": [preset_payload()]}, actor="moderator"
    )
    metadata = service._generation_provenance()

    assert metadata["generation_preset"] == "Тёплый черновик"
    assert metadata["generation_preset_id"] == "warm"


def test_a_network_that_answers_nothing_leaves_its_reason_behind() -> None:
    """The body still gets written by the offline template, so nothing downstream
    fails -- which is exactly how a retired model id went unnoticed for weeks."""
    settings = tuning_settings(content_provider="deepseek", deepseek_api_key="")
    generator = ContentGenerator(settings=settings)

    assert generator._complete_text("deepseek", "system", "user") is None
    assert generator._last_completion_error == "no DeepSeek API key configured"


def test_a_document_without_apply_flags_applies_both_engines() -> None:
    """Flags added later must not change already saved presets."""
    settings = tuning_settings()
    stored = json.dumps(
        {
            "active_preset_id": "warm",
            "presets": [preset_payload(text_params={"temperature": 0.9})],
        },
        ensure_ascii=False,
    )

    profile = parse_profile(stored, settings)

    assert profile.presets[0].apply_text is True
    assert profile.presets[0].apply_image is True
    assert effective_text_preset(profile, settings).text_params["temperature"] == 0.9


def test_both_engines_may_be_locked_without_refusing_the_save() -> None:
    settings = tuning_settings()

    profile = validate_profile_payload(
        {"presets": [preset_payload(apply_text=False, apply_image=False)]},
        settings,
    )

    assert profile.presets[0].apply_text is False
    assert profile.presets[0].apply_image is False


def test_activating_a_cover_only_preset_does_not_move_the_text_network() -> None:
    service = build_service(
        tuning_settings(gigachat_api_key="g", deepseek_api_key="d")
    )
    service.update_provider_settings(
        content_provider="gigachat", image_provider="local", actor="moderator"
    )
    service.update_generation_profile(
        {
            "active_preset_id": "default",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    image_provider="local",
                    apply_text=False,
                    apply_image=True,
                    text_params={"temperature": 0.9},
                )
            ],
        },
        actor="moderator",
    )

    service.activate_generation_preset("warm", actor="moderator")

    assert service.provider_settings()["content_provider"] == "gigachat"
    assert service.provider_settings()["image_provider"] == "local"
    payload = build_chat_payload(
        service.settings,
        "gigachat",
        "system text",
        "user text",
        service.generator.generation_profile,
        "post_summary",
    )
    assert payload["temperature"] == 0.2


def test_activating_a_text_only_preset_does_not_move_the_cover_network() -> None:
    service = build_service(tuning_settings())
    service.update_provider_settings(
        content_provider="local", image_provider="local", actor="moderator"
    )
    service.update_generation_profile(
        {
            "active_preset_id": "default",
            "presets": [
                preset_payload(
                    content_provider="local",
                    image_provider="yandexart",
                    apply_text=True,
                    apply_image=False,
                )
            ],
        },
        actor="moderator",
    )

    service.activate_generation_preset("warm", actor="moderator")

    assert service.provider_settings()["content_provider"] == "local"
    assert service.provider_settings()["image_provider"] == "local"


def test_a_locked_engine_does_not_require_its_api_key() -> None:
    service = build_service(
        tuning_settings(deepseek_api_key="", yandex_art_api_key="", yandex_art_folder_id="")
    )
    service.update_generation_profile(
        {
            "active_preset_id": "default",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    image_provider="yandexart",
                    apply_text=False,
                    apply_image=False,
                )
            ],
        },
        actor="moderator",
    )

    result = service.activate_generation_preset("warm", actor="moderator")

    assert result["active_preset_id"] == "warm"


def test_a_locked_image_engine_keeps_the_configured_cover_style() -> None:
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    apply_image=False,
                    image_provider="yandexart",
                    image_params={"image_style": "oil painting, heavy impasto"},
                )
            ],
        },
        settings,
    )
    generator = ContentGenerator(settings=settings)
    generator.set_generation_profile(profile)

    assert generator.image_style() == settings.yandex_art_style


def test_structured_kinds_keep_standard_sampling_under_a_warm_preset() -> None:
    settings = tuning_settings(deepseek_model="deepseek-v4-flash")
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    content_model="deepseek-v4-pro",
                    text_params={
                        "temperature": 0.9,
                        "thinking": "enabled",
                        "max_tokens": 64,
                    },
                )
            ],
        },
        settings,
    )

    author = build_chat_payload(
        settings, "deepseek", "system text", "user text", profile, "post_summary"
    )
    review = build_chat_payload(
        settings, "deepseek", "system text", "user text", profile, "editorial_review"
    )

    assert author["temperature"] == 0.9
    assert author["max_tokens"] == THINKING_SAFE_MAX_TOKENS
    assert author["thinking"] == {"type": "enabled"}
    assert author["model"] == "deepseek-v4-pro"
    assert review["temperature"] == 0.2
    assert "max_tokens" not in review
    assert review["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in review
    assert review["model"] == "deepseek-v4-pro"
    assert uses_standard_sampling("editorial_review")
    assert uses_standard_sampling("messenger_editorial_review")
    assert uses_standard_sampling("messenger_editorial_fact_check")
    assert uses_standard_sampling("post_translation")
    assert uses_standard_sampling("digest_translation")
    assert not uses_standard_sampling("post_summary")
    assert not uses_standard_sampling("editorial_revision")
    assert not uses_standard_sampling("messenger_editorial_revision")


def test_thinking_lengthens_the_author_timeout_but_not_the_editor() -> None:
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={"thinking": "enabled", "max_tokens": 64},
                )
            ],
        },
        settings,
    )
    preset = profile.active(settings)

    assert chat_completion_timeout_seconds(
        settings, preset, "post_summary"
    ) == settings.llm_thinking_timeout_seconds
    assert chat_completion_timeout_seconds(settings, preset, "editorial_review") == 40


def test_omitted_deepseek_thinking_still_lengthens_the_author_timeout() -> None:
    """V4 thinks when the knob is blank; 40s is the TimeoutError that skipped review."""
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [preset_payload(content_provider="deepseek", text_params={})],
        },
        settings,
    )
    preset = profile.active(settings)

    assert thinking_on_for_call(preset, "deepseek") is True
    assert chat_completion_timeout_seconds(
        settings, preset, "post_summary", "deepseek"
    ) == settings.llm_thinking_timeout_seconds
    assert chat_completion_timeout_seconds(
        settings, preset, "editorial_review", "deepseek"
    ) == 40


def test_disabled_thinking_keeps_the_short_author_timeout() -> None:
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={"thinking": "disabled"},
                )
            ],
        },
        settings,
    )
    preset = profile.active(settings)

    assert thinking_on_for_call(preset, "deepseek") is False
    assert chat_completion_timeout_seconds(
        settings, preset, "post_summary", "deepseek"
    ) == 40


def test_gigachat_does_not_inherit_a_deepseek_thinking_timeout() -> None:
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="gigachat",
                    text_params={"thinking": "enabled"},
                )
            ],
        },
        settings,
    )
    preset = profile.active(settings)

    assert thinking_on_for_call(preset, "gigachat") is False
    assert chat_completion_timeout_seconds(
        settings, preset, "post_summary", "gigachat"
    ) == 40


def test_a_locked_text_engine_uses_the_configured_model_not_the_stored_one() -> None:
    """A cover-only preset must not be credited with a text model it never sent."""
    service = build_service(
        tuning_settings(
            content_provider="deepseek",
            deepseek_api_key="k",
            deepseek_model="deepseek-v4-flash",
        )
    )
    service.update_provider_settings(
        content_provider="deepseek", image_provider="local", actor="moderator"
    )
    service.update_generation_profile(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    content_model="deepseek-v4-pro",
                    apply_text=False,
                    apply_image=False,
                    text_params={"temperature": 0.9},
                )
            ],
        },
        actor="moderator",
    )

    payload = build_chat_payload(
        service.settings,
        "deepseek",
        "system text",
        "user text",
        service.generator.generation_profile,
        "post_summary",
    )

    assert payload["model"] == "deepseek-v4-flash"
    assert payload["temperature"] == 0.2
    assert service.generator.active_model("deepseek") == "deepseek-v4-flash"
    assert service.generation_profile()["effective_models"]["deepseek"] == "deepseek-v4-flash"


def test_activating_without_the_applied_engine_key_is_a_conflict(signed_client) -> None:
    service = build_service(tuning_settings(deepseek_api_key=""))
    service.update_generation_profile(
        {
            "active_preset_id": "default",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    apply_text=True,
                    apply_image=False,
                )
            ],
        },
        actor="moderator",
    )
    client = signed_client_for(service, signed_client)

    response = client.post(
        f"{PROFILE_URL}/activate", json={"preset_id": "warm"}, headers=AUTH_HEADERS
    )

    assert response.status_code == 409
    assert "has no API key configured" in response.json()["detail"]


def test_activating_a_locked_text_engine_without_its_key_is_accepted(signed_client) -> None:
    service = build_service(tuning_settings(deepseek_api_key=""))
    service.update_generation_profile(
        {
            "active_preset_id": "default",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    apply_text=False,
                    apply_image=False,
                )
            ],
        },
        actor="moderator",
    )
    client = signed_client_for(service, signed_client)

    response = client.post(
        f"{PROFILE_URL}/activate", json={"preset_id": "warm"}, headers=AUTH_HEADERS
    )

    assert response.status_code == 200
    assert response.json()["active_preset_id"] == "warm"


def test_the_smoke_test_and_the_service_build_the_same_text_body() -> None:
    """`scripts/check_sources.py` must not carry a second copy of the request."""
    source = (
        Path(__file__).resolve().parents[1] / "scripts" / "check_sources.py"
    ).read_text(encoding="utf-8")

    assert "build_chat_payload" in source


def test_reasoning_effort_is_a_sibling_of_thinking_not_a_child() -> None:
    """Chat Completions takes top-level reasoning_effort; nesting it was ignored."""
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={
                        "thinking": "enabled",
                        "reasoning_effort": "max",
                        "max_tokens": 4096,
                    },
                )
            ],
        },
        settings,
    )

    payload = build_chat_payload(
        settings, "deepseek", "system text", "user text", profile, "post_summary"
    )

    assert payload["thinking"] == {"type": "enabled"}
    assert payload["reasoning_effort"] == "max"
    assert "reasoning_effort" not in payload["thinking"]
    assert payload["max_tokens"] == THINKING_SAFE_MAX_TOKENS


def test_thinking_does_not_raise_an_omitted_or_already_safe_max_tokens() -> None:
    payload = apply_thinking_token_floor({"thinking": {"type": "enabled"}, "temperature": 0.2})
    assert "max_tokens" not in payload

    payload = apply_thinking_token_floor(
        {"thinking": {"type": "enabled"}, "max_tokens": THINKING_SAFE_MAX_TOKENS}
    )
    assert payload["max_tokens"] == THINKING_SAFE_MAX_TOKENS

    payload = apply_thinking_token_floor({"thinking": {"type": "disabled"}, "max_tokens": 64})
    assert payload["max_tokens"] == 64

    payload = apply_thinking_token_floor({"max_tokens": 4096}, thinking_on=True)
    assert payload["max_tokens"] == THINKING_SAFE_MAX_TOKENS


def test_unset_thinking_still_lifts_a_tight_authoring_cap() -> None:
    """Blank thinking on V4 is still thinking; a 4096 cap would empty the body."""
    settings = tuning_settings()
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={"max_tokens": 4096},
                )
            ],
        },
        settings,
    )

    payload = build_chat_payload(
        settings, "deepseek", "system text", "user text", profile, "post_summary"
    )

    assert "thinking" not in payload
    assert payload["max_tokens"] == THINKING_SAFE_MAX_TOKENS


def test_extract_chat_completion_ignores_reasoning_and_survives_null_content() -> None:
    filled = extract_chat_completion(
        {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": "The post body.",
                        "reasoning_content": "I will write a post...",
                    },
                }
            ]
        }
    )
    assert filled.text == "The post body."

    empty = extract_chat_completion(
        {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": None, "reasoning_content": "thinking..."},
                }
            ],
            "usage": {"completion_tokens_details": {"reasoning_tokens": 4096}},
        },
        max_tokens=4096,
    )
    assert empty.text is None
    assert empty.finish_reason == "length"
    assert empty.reasoning_tokens == 4096
    assert "finish_reason=length" in empty.empty_detail
    assert "reasoning_tokens=4096" in empty.empty_detail
    assert "max_tokens=4096" in empty.empty_detail

    parts = extract_chat_completion(
        {"choices": [{"message": {"content": [{"type": "text", "text": " Hello "}]}}]}
    )
    assert parts.text == "Hello"


def test_length_finish_retries_without_max_tokens_and_keeps_the_answer() -> None:
    settings = tuning_settings(
        content_provider="deepseek",
        deepseek_api_key="k",
        deepseek_model="deepseek-v4-flash",
    )
    profile = validate_profile_payload(
        {
            "active_preset_id": "warm",
            "presets": [
                preset_payload(
                    content_provider="deepseek",
                    text_params={"thinking": "enabled", "max_tokens": 4096},
                )
            ],
        },
        settings,
    )
    generator = ContentGenerator(settings=settings)
    generator.set_generation_profile(profile)
    calls: list[dict[str, object]] = []

    def fake_post(url, payload, **kwargs):
        calls.append(dict(payload))
        if "max_tokens" in payload:
            return {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "", "reasoning_content": "…"},
                    }
                ],
                "usage": {"completion_tokens_details": {"reasoning_tokens": 16384}},
            }
        return {"choices": [{"finish_reason": "stop", "message": {"content": "Готовый пост."}}]}

    generator._post_json = fake_post  # type: ignore[method-assign]

    answer = generator._complete_text(
        "deepseek", "system", "user", kind="post_summary"
    )

    assert answer == "Готовый пост."
    assert generator._last_completion_error is None
    assert len(calls) == 2
    assert calls[0]["max_tokens"] == THINKING_SAFE_MAX_TOKENS
    assert "max_tokens" not in calls[1]


def test_empty_length_completion_names_the_budget_in_the_error() -> None:
    settings = tuning_settings(
        content_provider="deepseek",
        deepseek_api_key="k",
        deepseek_model="deepseek-v4-flash",
    )
    generator = ContentGenerator(settings=settings)

    def fake_post(url, payload, **kwargs):
        return {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": "", "reasoning_content": "…"},
                }
            ],
            "usage": {"completion_tokens_details": {"reasoning_tokens": 512}},
        }

    generator._post_json = fake_post  # type: ignore[method-assign]

    assert generator._complete_text("deepseek", "system", "user") is None
    assert "finish_reason=length" in (generator._last_completion_error or "")
    assert "reasoning_tokens=512" in (generator._last_completion_error or "")
    logs = generator.drain_prompt_logs()
    assert logs[-1]["response"].startswith("(no answer: empty completion")


def test_the_vision_catalogue_entry_is_not_offered_as_plain_text() -> None:
    vision = next(
        model
        for model in builtin_models("deepseek")
        if model["id"] == "deepseek-v4-flash-vision-exp"
    )
    assert "vision" in vision["label"].lower()
    assert "text" in vision["label"].lower()
