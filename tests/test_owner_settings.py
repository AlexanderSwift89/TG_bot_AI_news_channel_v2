"""The editorial settings hold their values; the generator is told them.

Seam of the owner model (`owner-editorial-settings-v1`, T1): with several
owners the generator carries whichever selection was applied last, so the
cards the console shows must come from the settings object, and `apply_to`
must be able to put the generator back into this owner's state.
"""

from __future__ import annotations

from app.owner_settings import RuntimeSettingsStore
from app.service import AINewsService


def test_the_runtime_store_round_trips_a_key(service: AINewsService) -> None:
    store = RuntimeSettingsStore(service.db)

    assert store.read("owner_test_key") is None
    assert store.row("owner_test_key") is None

    store.write("owner_test_key", "value", "admin:alexa")
    assert store.read("owner_test_key") == "value"
    row = store.row("owner_test_key")
    assert (row["value"], row["updated_by"]) == ("value", "admin:alexa")
    assert row["updated_at"]

    store.delete("owner_test_key")
    assert store.read("owner_test_key") is None


def test_the_providers_card_reads_the_settings_not_the_generator(service: AINewsService) -> None:
    service.update_provider_settings(content_provider="local", image_provider="local")
    assert service.generator.content_provider_override == "local"

    # Another owner's generation leaves its selection on the shared generator.
    service.generator.set_provider_overrides(content_provider="deepseek", image_provider="yandexart")

    card = service.provider_settings()
    assert card["content_provider"] == "local"
    assert card["image_provider"] == "local"
    assert card["effective_content_provider"] == "local"
    assert card["effective_image_provider"] == "local"

    service.editorial.apply_to(service.generator)
    assert service.generator.content_provider_override == "local"
    assert service.generator.image_provider_override == "local"


def test_apply_to_restores_profile_and_topic_catalogue(service: AINewsService) -> None:
    plan_before = service.generator.topic_catalogue
    profile_before = service.generator.generation_profile
    assert plan_before is not None

    service.generator.set_topic_catalogue(None)
    service.generator.set_generation_profile(None)

    service.editorial.apply_to(service.generator)
    assert service.generator.topic_catalogue is plan_before
    assert service.generator.generation_profile is profile_before


def test_every_owner_resolves_to_the_one_set_for_now(service: AINewsService) -> None:
    assert service.editorial_for(service.admin_account_id) is service.editorial
    assert service.editorial_for("someone-else") is service.editorial
    assert service.editorial_for(None) is service.editorial


def test_a_stored_unknown_provider_reads_as_auto(service: AINewsService) -> None:
    service.db.write_runtime_setting("content_provider", "nonsense", None)
    service.editorial.load()

    assert service.provider_settings()["content_provider"] == "auto"
    assert service.generator.content_provider_override is None
