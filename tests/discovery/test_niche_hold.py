"""A niche the gates of its own plan send back: the v1 edition and the topics' searches stay as they were.

Finding P-2 of the red team of gate G-S2 (role 2). The rule «три снятых
подряд» of `07` §1.2 (step DS-2.9, `QueryPlanner.plan` ->
`BriefDesk.hold_for_review`) fires on every plan, the catalogue's of the niche
included (`CatalogDesk._build_slugs` takes `@niche` like any topic). The niche's
version in force then waits for the administrator and is no longer
`query_basis`; before the fix two things changed without a word to anybody:

- v1: a moderator's prompts take their edition from the niche (U-12,
  `app/service.py`, `BriefDesk.edition_for`) -- the shadow's catalogue changed
  the voice of the moderator's v1 posts (I-D5, R-D18: v1 in the shadow works as
  today);
- v2: every topic's plan was built without the niche -- its geography,
  languages and exclusions dropped, the search of a regional topic national.

Both now rest on the niche's last allowed version (`BriefDesk.last_allowed`);
an administrator's «no» to it, or a newer version in force, ends that. The
niche is held the way the planner holds it: three queries of its catalogue's
plan stopped by gate Q3(a).
"""

from __future__ import annotations

import json

import pytest

from app.discovery import modes
from app.discovery.brief import check_brief
from app.discovery.planner import PURPOSE_CATALOG, PlanRefused
from tests._topic_policy import add_moderator, discovery_service
from tests.discovery.test_planner import (
    GOOD_QUERIES,
    STOPPED_IN_A_ROW,
    _registered,
    answering,
    in_force,
    plan_answer,
    planner,
    query,
)
from tests.test_owner_edition import MORTGAGE_PLAN
from tests.test_topic_brief import EDITION_HINT, NICHE_TEXT, RESTRICTED, Voices, _desk, brief_answer

NICHE = "@niche"
TOPIC = "housing"
KAZAN_OUTLET = "издания новостей рынка недвижимости Казани"
# A second niche of the same moderator, told apart by its subject.
OTHER_HINT = {**EDITION_HINT, "subject_ru": "строительства Татарстана", "subject_en": "Tatarstan construction"}


@pytest.fixture()
def service(settings):
    return discovery_service(settings)


def _shadow_owner(service) -> str:
    owner = add_moderator(service, "editor.niche")
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    return owner


def _niche_in_force(service, owner: str) -> None:
    _registered(service)
    fields, _ = check_brief(brief_answer(edition_hint=EDITION_HINT), NICHE_TEXT, level="niche")
    in_force(service, owner, fields, slug=NICHE, level="niche")


def _hold_the_niche(service, owner: str, version: int = 1) -> None:
    """The niche's catalogue plan, three of its queries in a row stopped by gate Q3(a)."""

    in_a_row = plan_answer(*(query(text) for text in STOPPED_IN_A_ROW[:3]), *GOOD_QUERIES)
    with pytest.raises(PlanRefused) as held:
        planner(service, answering(in_a_row)).plan(owner, NICHE, actor="system:catalog", purpose=PURPOSE_CATALOG)
    assert held.value.code == "held_for_review"
    assert service.briefs.version(owner, NICHE, version).state == "pending_approval"
    assert service.briefs.query_basis(owner, NICHE) is None


def _edit_the_niche(service, owner: str, hint: dict, *, votes=RESTRICTED):
    """The moderator's new version of the niche, through level T: «на одобрении» under a restricted category."""

    fields, _ = check_brief(brief_answer(edition_hint=hint), NICHE_TEXT, level="niche")
    return _desk(service, Voices(votes=votes)).save(owner, level="niche", source_text=NICHE_TEXT, fields=fields, actor="moderator:x")


# --- v1: the moderator's edition -------------------------------------------------------------------


def test_a_held_niche_keeps_the_edition_of_the_moderators_v1_posts(service) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    before = service.editorial_for(owner).edition
    assert before is not None and before.outlet_ru == KAZAN_OUTLET

    _hold_the_niche(service, owner)

    after = service.editorial_for(owner).edition
    assert after == before


def test_the_v1_post_of_a_moderator_whose_niche_is_held_is_written_as_before_the_hold(service, sample_raw_items) -> None:
    """The prompts of the day of v1, byte for byte: the hold of the shadow's search is no change to the moderator's post."""

    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    service.editorial_for(owner).update_topic_plan(MORTGAGE_PLAN, actor="moderator:x")
    before = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=owner)

    _hold_the_niche(service, owner)
    after = service.ingest_and_prepare(sample_raw_items, scheduled_post_date="2026-09-14", owner_account_id=owner)

    old, new = _prompts(service, before.draft_id), _prompts(service, after.draft_id)
    assert old["post_summary"]["system_prompt"].startswith(f"Ты аналитический редактор {KAZAN_OUTLET}.")
    assert {kind: entry["system_prompt"] for kind, entry in new.items()} == {kind: entry["system_prompt"] for kind, entry in old.items()}
    assert new["image_generation"]["user_prompt"] == old["image_generation"]["user_prompt"]


def test_an_edit_awaiting_a_decision_keeps_the_held_niches_edition_until_it_is_approved(service) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    before = service.editorial_for(owner).edition
    _hold_the_niche(service, owner)

    edit = _edit_the_niche(service, owner, OTHER_HINT)
    assert edit.state == "pending_approval"
    # The held version gave way to the edit (`_insert`); without the hold it would still be in force.
    assert service.briefs.version(owner, NICHE, 1).state == "superseded"
    assert service.editorial_for(owner).edition == before

    service.briefs.decide(owner, NICHE, edit.version, decision="approve", actor="admin:alexa")
    assert service.editorial_for(owner).edition.outlet_ru == "издания новостей строительства Татарстана"


def test_a_rejected_edit_leaves_the_held_niches_edition_as_the_version_in_force_would_be_left(service) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    before = service.editorial_for(owner).edition
    _hold_the_niche(service, owner)
    edit = _edit_the_niche(service, owner, OTHER_HINT)

    service.briefs.decide(owner, NICHE, edit.version, decision="reject", actor="admin:alexa", comment="не то")

    assert service.editorial_for(owner).edition == before


@pytest.mark.parametrize("decision", ["reject", "needs_changes"])
def test_the_administrators_no_to_the_held_niche_ends_its_edition(service, decision: str) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    _hold_the_niche(service, owner)
    assert service.editorial_for(owner).edition is not None

    service.briefs.decide(owner, NICHE, 1, decision=decision, actor="admin:alexa", comment="ниша не годится")

    assert service.briefs.last_allowed(owner, NICHE) is None
    assert service.editorial_for(owner).edition is None


def test_a_niche_never_in_force_gives_no_edition_as_before(service) -> None:
    owner = _shadow_owner(service)

    _edit_the_niche(service, owner, EDITION_HINT)

    assert service.briefs.last_allowed(owner, NICHE) is None
    assert service.editorial_for(owner).edition is None


# --- v2: what a topic's plan inherits --------------------------------------------------------------


def _topic_in_force(service, owner: str) -> None:
    # A topic that leaves its place to the niche (Б23): no geography, no place in its words.
    topic_answer = brief_answer(
        label_ru="Рынок жилья",
        label_en="Housing market",
        geography=None,
        entities=[],
        keywords=["новостройки", "ипотека"],
    )
    topic_fields, _ = check_brief(topic_answer, "Новостройки, ипотека и застройщики.", level="topic")
    in_force(service, owner, topic_fields, slug=TOPIC)


def test_a_held_niche_does_not_drop_its_geography_from_the_topics_plans(service) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    _topic_in_force(service, owner)

    with_niche = planner(service).plan(owner, TOPIC, actor="test", use_model=False)
    assert any("Казан" in item.text for item in with_niche.queries), [item.text for item in with_niche.queries]

    _hold_the_niche(service, owner)

    held = planner(service).plan(owner, TOPIC, actor="test", use_model=False)
    assert [item.text for item in held.queries] == [item.text for item in with_niche.queries]


def test_a_rejected_niche_leaves_the_topics_plans_without_it(service) -> None:
    owner = _shadow_owner(service)
    _niche_in_force(service, owner)
    _topic_in_force(service, owner)
    _hold_the_niche(service, owner)

    service.briefs.decide(owner, NICHE, 1, decision="reject", actor="admin:alexa", comment="ниша не годится")

    plan = planner(service).plan(owner, TOPIC, actor="test", use_model=False)
    assert not any("Казан" in item.text for item in plan.queries), [item.text for item in plan.queries]


def _prompts(service, draft_id: str) -> dict[str, dict[str, str]]:
    row = service.db.conn.execute("SELECT metadata_json FROM post_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
    entries = json.loads(json.loads(row["metadata_json"])["prompt_logs_json"])
    return {entry["kind"]: entry for entry in entries}
