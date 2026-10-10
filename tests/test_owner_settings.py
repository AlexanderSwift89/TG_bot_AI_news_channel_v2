"""The editorial settings belong to an owner; the generator is told whose.

`EditorialSettings` holds the values and reaches the shared generator in one
place -- `apply_to`, called by `owner_generation` at the start of a generation.
That separation is invisible with one owner and decisive with several: a card
answering "what did *this* moderator choose" must not change what the generator
is about to send for somebody else
(`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.auth_accounts import ROLE_MODERATOR, new_account_id
from app.auth_passwords import hash_password
from app.generation_profile import DEFAULT_PRESET_ID
from app.owner_settings import AccountSettingsStore, RuntimeSettingsStore
from app.service import AINewsService
from app.usage_tracking import current_account


@pytest.fixture()
def moderator_id(service: AINewsService) -> str:
    account_id = new_account_id()
    service.db.insert_account(
        account_id=account_id,
        login="editor.two",
        role=ROLE_MODERATOR,
        password_hash=hash_password("owner-settings-pass"),
        email="editor.two@ainewsdesk.ru",
    )
    return account_id


def test_both_stores_round_trip_a_key(service: AINewsService, moderator_id: str) -> None:
    for store in (RuntimeSettingsStore(service.db), AccountSettingsStore(service.db, moderator_id)):
        assert store.read("owner_test_key") is None
        assert store.row("owner_test_key") is None

        store.write("owner_test_key", "value", "admin:alexa")
        assert store.read("owner_test_key") == "value"
        row = store.row("owner_test_key")
        assert (row["value"], row["updated_by"]) == ("value", "admin:alexa")
        assert row["updated_at"]

        store.write("owner_test_key", "second", "moderator:editor.two")
        assert store.read("owner_test_key") == "second"

        store.delete("owner_test_key")
        assert store.read("owner_test_key") is None


def test_one_owners_rows_are_not_anothers(service: AINewsService, moderator_id: str) -> None:
    admin_store = AccountSettingsStore(service.db, str(service.admin_account_id))
    theirs = AccountSettingsStore(service.db, moderator_id)

    admin_store.write("publish_time", "09:00", None)
    theirs.write("publish_time", "19:00", None)

    assert admin_store.read("publish_time") == "09:00"
    assert theirs.read("publish_time") == "19:00"


def test_the_providers_card_reads_the_settings_not_the_generator(service: AINewsService) -> None:
    service.update_provider_settings(content_provider="local", image_provider="local")

    # Another owner's generation leaves its selection on the shared generator.
    service.generator.set_provider_overrides(content_provider="deepseek", image_provider="yandexart")

    card = service.provider_settings()
    assert card["content_provider"] == "local"
    assert card["image_provider"] == "local"
    assert card["effective_content_provider"] == "local"
    assert card["effective_image_provider"] == "local"

    # Saving does not reach the generator either: the owner's own generation does.
    assert service.generator.content_provider_override == "deepseek"
    with service.owner_generation(service.admin_account_id):
        assert service.generator.content_provider_override == "local"
        assert service.generator.image_provider_override == "local"


def test_apply_to_restores_profile_and_topic_catalogue(service: AINewsService) -> None:
    plan_before = service.generator.topic_catalogue
    profile_before = service.generator.generation_profile
    assert plan_before is not None

    service.generator.set_topic_catalogue(None)
    service.generator.set_generation_profile(None)

    service.editorial.apply_to()
    assert service.generator.topic_catalogue is plan_before
    assert service.generator.generation_profile is profile_before


def test_each_owner_has_their_own_set(service: AINewsService, moderator_id: str) -> None:
    admin_set = service.editorial_for(service.admin_account_id)
    their_set = service.editorial_for(moderator_id)

    assert admin_set is not their_set
    # The facade's delegates speak for the administrator.
    assert service.editorial is admin_set
    assert service.editorial_for(None) is admin_set
    # Looked up again, the same object: a card is five reads, not five queries.
    assert service.editorial_for(moderator_id) is their_set


def test_a_moderators_publication_time_is_not_the_administrators(
    service: AINewsService, moderator_id: str
) -> None:
    theirs = service.editorial_for(moderator_id)
    theirs.update_publish_time("19:30", actor="moderator:editor.two")

    assert theirs.publish_time == "19:30"
    assert service.publish_time == service.settings.publish_time
    assert service.publication_schedule()["is_custom"] is False
    assert theirs.publication_schedule()["is_custom"] is True


def test_the_administrator_reads_what_the_migration_copied(service: AINewsService) -> None:
    """Migration v3 copied the editorial keys into `account_settings` under the
    administrator. A fresh database has none of them, so this writes one the way
    the migration did and asks the facade for it."""

    AccountSettingsStore(service.db, str(service.admin_account_id)).write("publish_time", "07:15", "migration")
    service.editorial_by_owner.invalidate()

    assert service.publish_time == "07:15"
    assert service.publication_schedule()["updated_by"] == "migration"


def test_a_stored_unknown_provider_reads_as_auto(service: AINewsService) -> None:
    AccountSettingsStore(service.db, str(service.admin_account_id)).write("content_provider", "nonsense", None)
    service.editorial_by_owner.invalidate()

    assert service.provider_settings()["content_provider"] == "auto"
    with service.owner_generation(None):
        assert service.generator.content_provider_override is None


def test_the_generation_context_names_the_paying_account(service: AINewsService, moderator_id: str) -> None:
    assert current_account() is None
    with service.owner_generation(moderator_id):
        assert current_account() == moderator_id
    with service.owner_generation(None):
        assert current_account() == service.admin_account_id
    assert current_account() is None


def test_the_topic_plan_of_the_day_is_the_owners(service: AINewsService, moderator_id: str) -> None:
    plan = {
        "topics": [
            {
                "slug": "pharma_rules",
                "label_ru": "Регуляторика фармрынка",
                "label_en": "Pharma regulation",
                "keywords": ["фарма", "регистрация"],
            }
        ],
        "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
    }
    service.editorial_for(moderator_id).update_topic_plan(plan, actor="moderator:editor.two")

    monday = "2026-09-14"
    assert service.resolve_topic_for_date(monday, moderator_id) == "pharma_rules"
    assert service.resolve_topic_for_date(monday) != "pharma_rules"
# --- Every generation runs inside an owner ---------------------------------


APP_DIR = Path(__file__).resolve().parents[1] / "app"

# `@generating` without an owner context, and why it is allowed. The value is
# the method that opens the context instead, asserted below: an entry that stops
# delegating stops being justified. Empty: delegating is not enough for a method
# that reaches the network first -- `ingest_from_sources`, the last entry,
# fetched every feed before the budget was checked (`tests/test_owner_budget.py`).
DELEGATED_GENERATIONS: dict[str, str] = {}


def _decorator_name(node: ast.expr) -> str:
    """`@generating` and `@generating_for("draft_id")` both answer their name."""
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""


def _generations(root: Path = APP_DIR) -> list[tuple[str, str, ast.FunctionDef]]:
    """Every method under `root` decorated as a generation, with which decorator."""
    found: list[tuple[str, str, ast.FunctionDef]] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_bytes().decode("utf-8"))
        for holder in ast.walk(tree):
            if not isinstance(holder, ast.ClassDef):
                continue
            for node in holder.body:
                if not isinstance(node, ast.FunctionDef):
                    continue
                for decorator in node.decorator_list:
                    name = _decorator_name(decorator)
                    if name in {"generating", "generating_for"}:
                        found.append((f"{holder.name}.{node.name}", name, node))
    return found


def _calls(node: ast.AST, attribute: str) -> bool:
    return any(
        isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Attribute)
        and inner.func.attr == attribute
        for inner in ast.walk(node)
    )


def _ownerless(generations: list[tuple[str, str, ast.FunctionDef]]) -> list[str]:
    """The generations that enter no owner and are not on the allow-list."""
    return [
        name
        for name, decorator, node in generations
        if decorator != "generating_for"
        and not _calls(node, "owner_generation")
        and name not in DELEGATED_GENERATIONS
    ]


def test_every_generation_enters_the_owner_of_the_material() -> None:
    """The inventory, not a sample: a new `@generating` has to declare an owner.

    Leaving one out is invisible in every other test -- the generator simply
    keeps whatever settings the previous run left on it, which is right as long
    as there is one owner. With several it silently sends one moderator's preset
    under another's name and bills the wrong account
    (`docs/platform/adr/ADR-002-single-generator-owner-settings.md`).
    """

    generations = _generations()
    # Four in the facade, six on the draft desk, seven on the digest desk, five
    # in the site publisher. A collapse to a handful means the decorator was
    # renamed and this test stopped looking.
    assert len(generations) >= 20, [name for name, _, _ in generations]

    assert _ownerless(generations) == []

    for name, delegate in DELEGATED_GENERATIONS.items():
        node = next(node for found, _, node in generations if found == name)
        assert _calls(node, delegate), f"{name} no longer delegates to {delegate}"


@pytest.mark.xfail(strict=True, reason="DS-0.4b: the inventory reads app/**, not only the top of app/")
def test_a_bare_generation_in_a_subpackage_fails_the_inventory(tmp_path: Path) -> None:
    """Discovery v2 lives in a package of its own, `app/discovery/` (ADR-D02):
    an inventory that reads only the top of `app/` would pass over a bare
    `@generating` there without a word.

    Planted in a temporary tree rather than written into `app/`: one class at
    the top of the tree, the same class one package below. The top one shows
    the planted source is one the inventory reads at all, so the test cannot
    pass by construction; the one below is the case under test.
    """

    planted = (
        "from app.db import generating\n"
        "\n"
        "\n"
        "class {name}:\n"
        "    @generating\n"
        "    def spend(self) -> None:\n"
        "        return None\n"
    )
    root = tmp_path / "app"
    (root / "discovery").mkdir(parents=True)
    (root / "planted.py").write_text(planted.format(name="Planted"), encoding="utf-8")
    (root / "discovery" / "__init__.py").write_text("", encoding="utf-8")
    (root / "discovery" / "client.py").write_text(planted.format(name="PlantedBelow"), encoding="utf-8")

    assert sorted(_ownerless(_generations(root))) == ["Planted.spend", "PlantedBelow.spend"]


def test_two_owners_generate_under_their_own_preset(
    service: AINewsService, moderator_id: str, sample_raw_items
) -> None:
    """The record of a run names the preset of its owner, not of the last run.

    The administrator generates second, so their draft also proves the context
    is left: a preset applied for the moderator must not follow the process
    into the next generation.
    """

    service.editorial_for(moderator_id).update_generation_profile(
        {
            "active_preset_id": "night",
            "presets": [
                {
                    "id": "night",
                    "name": "Ночной выпуск",
                    "content_provider": "local",
                    "content_model": "",
                    "image_provider": "local",
                    "image_model": "",
                    "text_params": {},
                    "image_params": {},
                }
            ],
        },
        actor="moderator:editor.two",
    )

    theirs = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )
    mine = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-15")

    assert _metadata(service, theirs.draft_id)["generation_preset_id"] == "night"
    assert _metadata(service, theirs.draft_id)["generation_preset"] == "Ночной выпуск"
    assert _metadata(service, mine.draft_id)["generation_preset_id"] == DEFAULT_PRESET_ID

    # And the card of each still shows their own, whoever generated last.
    assert service.editorial_for(moderator_id).provider_settings()["active_preset"]["id"] == "night"
    assert service.provider_settings()["active_preset"]["id"] == DEFAULT_PRESET_ID


def test_a_desk_action_on_a_moderators_draft_runs_as_that_moderator(
    service: AINewsService, moderator_id: str, sample_raw_items, monkeypatch
) -> None:
    """`@generating_for("draft_id")` is what puts the desk inside the owner.

    The administrator presses regenerate on somebody else's draft: the call that
    reaches the model must still be theirs, or the line it writes in the ledger
    lands on the wrong account and the English edition is written to the wrong
    preset. Read at the moment of the call, because that is the only moment the
    context exists.
    """

    draft = service.ingest_and_prepare(
        sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=moderator_id
    )
    accounts: list[str | None] = []
    translate = service.generator.translate_to_en

    def recording(*args, **kwargs):
        accounts.append(current_account())
        return translate(*args, **kwargs)

    monkeypatch.setattr(service.generator, "translate_to_en", recording)

    service.drafts.regenerate_draft_translation(
        draft_id=draft.draft_id,
        request_id="owner-desk-translation",
        actor="admin:alexa",
    )

    assert accounts and set(accounts) == {moderator_id}

def test_the_scheduler_works_the_administrators_desk_and_not_a_new_ones(
    service: AINewsService, moderator_id: str
) -> None:
    """The flag that decides whose day the tick prepares, before anybody sets it.

    The administrator keeps the behaviour this service has always had; a
    moderator's desk stays untouched until they ask for it, because the tick
    generating a day is minutes of paid calls on their account.
    """

    assert service.editorial.daily_schedule_enabled is True
    assert service.editorial_for(moderator_id).daily_schedule_enabled is False
    assert service.publication_schedule()["daily_schedule_enabled"] is True


def test_the_automation_flag_is_saved_per_owner(service: AINewsService, moderator_id: str) -> None:
    theirs = service.editorial_for(moderator_id)
    # Automation needs topics, and a moderator starts without any
    # (`moderator-empty-topic-plan-v1`).
    theirs.update_topic_plan(
        {
            "topics": [{"slug": "pharma_rules", "label_ru": "Фарма", "label_en": "Pharma", "keywords": []}],
            "schedule": {str(weekday): "pharma_rules" for weekday in range(5)},
        },
        actor="moderator:editor.two",
    )

    card = theirs.update_daily_schedule(True, actor="moderator:editor.two")

    assert card["daily_schedule_enabled"] is True
    assert theirs.daily_schedule_enabled is True
    assert service.editorial.daily_schedule_enabled is True
    # Off again, and it is off only for them.
    service.editorial.update_daily_schedule(False, actor="admin:alexa")
    assert service.editorial.daily_schedule_enabled is False
    assert service.editorial_for(moderator_id).daily_schedule_enabled is True

def _metadata(service: AINewsService, draft_id: str) -> dict[str, str]:
    row = service.db.conn.execute(
        "SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()
    return json.loads(row["metadata_json"])
