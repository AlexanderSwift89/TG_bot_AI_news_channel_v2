"""Who may attach a channel, who may publish to it, and what never leaves.

Two gates, and the split is the point. Credentials are `admin_auth`: an outbound
bot token is a service-wide secret whose blast radius is the channel itself.
Publishing is `moderator_auth`: deciding what goes out is editorial work, and
holding the key to the channel is not the same job.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.editorial_review import MESSENGER_QUALITY_CRITERIA
from app.moderation_api import build_app
from app.service import AINewsService
from app.surfaces.local import LocalPublisher


@pytest.fixture()
def app(surface_service: AINewsService, email_outbox, monkeypatch):
    monkeypatch.setattr(
        "app.surface_service.build_publisher",
        lambda kind, *, secrets, config: LocalPublisher(secrets=secrets, config=config),
    )
    return build_app(settings=surface_service.settings, service=surface_service)


@pytest.fixture()
def client(app) -> TestClient:
    """An unauthenticated caller."""

    return TestClient(app)


@pytest.fixture()
def admin(app, surface_service: AINewsService, sign_in) -> TestClient:
    """A signed-in administrator.

    Credentials routes are `admin_auth`, and the shared `X-Moderator-Token`
    deliberately cannot reach it -- a token that lives in `.env` and is pasted
    into curl commands is the wrong thing to hold the key to a public channel.
    """

    signed = TestClient(app)
    sign_in(
        signed,
        surface_service.settings.moderator_login,
        surface_service.settings.moderator_password,
    )
    return signed


def _token(settings: Settings) -> dict[str, str]:
    """The shared operations token: reaches `moderator_auth`, never `admin_auth`."""

    return {"X-Moderator-Token": settings.moderator_token}


def test_an_anonymous_caller_sees_nothing(client: TestClient) -> None:
    assert client.get("/api/surfaces").status_code == 401
    assert client.post("/api/surfaces", json={"kind": "telegram", "title": "x"}).status_code == 401


def test_the_shared_token_can_read_but_neither_publishes_nor_holds_the_credentials(
    client: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    """The split that makes the two gates worth having.

    `MODERATOR_TOKEN` lives in `.env` and gets pasted into curl commands and
    deploy scripts. It is the right credential for "run the pipeline" and the
    wrong one for "attach a bot token to a public channel", so it reaches
    `moderator_auth` and is refused by `admin_auth`.
    """

    headers = _token(surface_service.settings)

    assert client.get("/api/surfaces", headers=headers).status_code == 200
    # Since surface-moderation-gate-v1 / registry N-12 the token does not
    # publish either: posting to a channel is attributable editorial work.
    refused = client.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/publish",
        json={"entity_kind": "post"},
        headers=headers,
    )
    assert refused.status_code in {401, 403}, refused.text

    for method, path in (
        ("post", "/api/surfaces"),
        ("patch", f"/api/surfaces/{telegram_surface}"),
        ("delete", f"/api/surfaces/{telegram_surface}"),
        ("post", f"/api/surfaces/{telegram_surface}/check"),
    ):
        response = getattr(client, method)(
            path,
            headers=headers,
            **({"json": {"kind": "telegram", "title": "x", "config": {"chat_id": "@x"}}}
               if method in {"post", "patch"} and not path.endswith("/check") else {}),
        )
        assert response.status_code == 403, f"{method.upper()} {path} let the token through"


def test_a_surface_can_be_created_and_listed(
    admin: TestClient, client: TestClient, surface_service: AINewsService
) -> None:
    created = admin.post(
        "/api/surfaces",
        json={
            "kind": "telegram",
            "title": "@channel",
            "enabled": True,
            "config": {"chat_id": "@channel"},
            "secrets": {"bot_token": "123456789:REALTOKEN"},
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["kind"] == "telegram"
    assert body["has_secret"] is True

    listed = client.get("/api/surfaces", headers=_token(surface_service.settings))
    assert listed.status_code == 200
    assert [entry["title"] for entry in listed.json()["surfaces"]] == ["@channel"]


def test_the_token_never_comes_back_out_of_the_api(
    client: TestClient, surface_service: AINewsService, telegram_surface: str
) -> None:
    """The one assertion that matters most in this file."""

    listed = client.get("/api/surfaces", headers=_token(surface_service.settings))

    assert "123456789:TESTTOKEN" not in listed.text
    assert "TESTTOKEN" not in listed.text
    assert listed.json()["surfaces"][0]["secret_hint"] == "...OKEN"


def test_the_credential_form_is_described_by_the_api(
    client: TestClient, surface_service: AINewsService
) -> None:
    """The console renders its form from this, so the two cannot disagree."""

    kinds = client.get("/api/surfaces", headers=_token(surface_service.settings)).json()["kinds"]
    by_kind = {entry["kind"]: entry for entry in kinds}

    assert set(by_kind) == {"telegram", "dzen", "max"}
    assert by_kind["telegram"]["delivery"] == "push"
    assert by_kind["telegram"]["body_limit"] == 1024
    assert [f["name"] for f in by_kind["telegram"]["secret_fields"]] == ["bot_token"]
    assert [f["name"] for f in by_kind["telegram"]["config_fields"]] == ["chat_id"]
    # A pull surface has to be labelled as one: the console shows a different
    # promise about when the material actually appears.
    assert by_kind["dzen"]["delivery"] == "pull"
    assert by_kind["max"]["delivery"] == "push"
    assert by_kind["max"]["body_limit"] == 4000
    # One messenger budget: a MAX post is the Telegram post, so both kinds ask
    # the model for the same 700 characters whatever their platform caps are.
    assert by_kind["max"]["adapt_budget"] == 700
    assert by_kind["telegram"]["adapt_budget"] == 700
    assert [f["name"] for f in by_kind["max"]["secret_fields"]] == ["bot_token"]
    assert [f["name"] for f in by_kind["max"]["config_fields"]] == ["chat_id"]


def test_a_bad_kind_is_refused(admin: TestClient) -> None:
    response = admin.post(
        "/api/surfaces",
        json={"kind": "vkontakte", "title": "x", "config": {}, "secrets": {}},
    )
    assert response.status_code == 400
    assert "vkontakte" in response.text


def test_a_missing_required_field_is_refused(admin: TestClient) -> None:
    response = admin.post(
        "/api/surfaces",
        json={
            "kind": "telegram", "title": "@x", "config": {},
            "secrets": {"bot_token": "1:AA"},
        },
    )
    assert response.status_code == 400
    assert "Канал" in response.text


def test_max_rejects_a_named_chat_id_on_save(admin: TestClient) -> None:
    """MAX has no `@name`; the form must refuse it before a token is stored."""

    response = admin.post(
        "/api/surfaces",
        json={
            "kind": "max",
            "title": "MAX",
            "config": {"chat_id": "@channel"},
            "secrets": {"bot_token": "tok"},
        },
    )
    assert response.status_code == 400
    assert "целым числом" in response.text


def test_publishing_reports_each_surface_separately(
    admin: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    response = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/publish",
        json={"entity_kind": "post", "surface_ids": []},
        headers=_token(surface_service.settings),
    )

    assert response.status_code == 200, response.text
    surfaces = response.json()["surfaces"]
    assert len(surfaces) == 1
    assert surfaces[0]["state"] == "published"


def test_scheduling_in_the_past_is_refused(
    admin: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    """The desk's refusal, coded (`form-input-contracts-v1`): it used to be a
    bare 400 here while the same moment on the desk was 422
    `publish_time_invalid`. The rest of the window is in `test_request_bounds.py`."""

    response = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/publish",
        json={"entity_kind": "post", "publish_at": "2020-01-01T09:00"},
        headers=_token(surface_service.settings),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "publish_time_invalid"
    assert "future" in response.text


def test_publishing_with_no_configured_surface_says_so(
    admin: TestClient, surface_service: AINewsService, approved_draft
) -> None:
    response = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/publish",
        json={"entity_kind": "post"},
        headers=_token(surface_service.settings),
    )

    assert response.status_code == 400
    assert "no enabled surfaces" in response.text


def test_an_empty_version_clears_the_override_instead_of_publishing_nothing(
    admin: TestClient, surface_service: AINewsService, telegram_surface: str, approved_draft
) -> None:
    admin.put(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/content",
        json={"entity_kind": "post", "body": "Своя версия."},
        headers=_token(surface_service.settings),
    )
    assert surface_service.surfaces.describe(
        telegram_surface, "post", approved_draft.draft_id
    )["has_override"]

    admin.put(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/content",
        json={"entity_kind": "post", "body": "  "},
    )

    described = surface_service.surfaces.describe(
        telegram_surface, "post", approved_draft.draft_id
    )
    assert described["has_override"] is False


def test_credential_changes_are_journalled(
    admin: TestClient, surface_service: AINewsService
) -> None:
    """Who attached a bot token to which channel has to be answerable later."""

    admin.post(
        "/api/surfaces",
        json={
            "kind": "telegram", "title": "@audited", "config": {"chat_id": "@audited"},
            "secrets": {"bot_token": "1:AA"},
        },
    )

    events = surface_service.db.conn.execute(
        "SELECT event_type, reason FROM security_events WHERE event_type = 'surface_saved'"
    ).fetchall()
    assert len(events) == 1
    assert "telegram:@audited" in events[0]["reason"]


def test_the_dispatch_ops_route_exists_for_an_external_scheduler(
    client: TestClient, surface_service: AINewsService
) -> None:
    response = client.post("/ops/surfaces/dispatch", headers=_token(surface_service.settings))

    assert response.status_code == 200
    assert response.json() == {"dispatched": []}


def test_a_shared_version_is_edited_where_it_lives(
    admin: TestClient, surface_service: AINewsService,
    telegram_surface: str, max_surface: str, approved_draft,
) -> None:
    """MAX carries the Telegram version; a version written to MAX would never go out."""

    response = admin.put(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{max_surface}/content",
        json={"entity_kind": "post", "body": "Своя версия MAX."},
    )
    assert response.status_code == 400
    assert "общая с Telegram" in response.json()["detail"]

    response = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{max_surface}/adapt",
        json={"entity_kind": "post"},
    )
    assert response.status_code == 400

    listed = admin.get(
        f"/api/moderation/{approved_draft.draft_id}/surfaces?entity_kind=post",
    ).json()["surfaces"]
    by_kind = {entry["kind"]: entry for entry in listed}
    assert by_kind["max"]["shared_from"]["surface_id"] == telegram_surface
    assert by_kind["max"]["kind_title_ru"] == "MAX"
    # Both cards offer the buttons; the console sends MAX's to the holder.
    assert "edit" in by_kind["max"]["actions"]
    assert "edit" in by_kind["telegram"]["actions"]
    assert by_kind["telegram"]["effective_body"] == approved_draft.body_ru


def _messenger_override() -> str:
    return (
        "LLM и агенты: Оркестраторы вышли из лабораторий\n\n"
        "🚀 Команды ставят агентов в прод и сравнивают стоимость сопровождения.\n\n"
        "📊 Разница видна на скорости проверки гипотез и на числе инцидентов.\n\n"
        "💡 Вывод: оркестрация стала рабочей практикой, а не демо."
    )


def test_extra_messenger_review_cycles_are_idempotent(
    admin: TestClient,
    surface_service: AINewsService,
    telegram_surface: str,
    approved_draft,
) -> None:
    configured = surface_service.settings.model_copy(
        update={"content_provider": "deepseek", "deepseek_api_key": "k"}
    )
    surface_service.settings = configured
    surface_service.generator.settings = configured
    surface_service.surfaces.settings = configured
    surface_service.surfaces.save_override(
        surface_id=telegram_surface,
        entity_kind="post",
        entity_key=approved_draft.draft_id,
        title=None,
        body=_messenger_override(),
        image_url=None,
        adapted_by="telegram",
        actor="moderator",
        strip_review=False,
    )

    calls: list[str] = []
    scores = {criterion.key: 5 for criterion in MESSENGER_QUALITY_CRITERIA}
    approval = json.dumps(
        {"verdict": "approve", "scores": scores, "issues": [], "summary": "готово"},
        ensure_ascii=False,
    )

    def complete(*, kind: str, **kwargs: object) -> str:
        calls.append(kind)
        # The fact-checker reads every version of the short text since the
        # chain change (`editorial-chain-handoff-v1`): a clean ledger here.
        if kind.endswith("fact_check"):
            return '{"claims": [], "advisory_notes": []}'
        return approval

    surface_service.generator._complete_text = complete  # type: ignore[method-assign]
    first = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/review",
        json={"entity_kind": "post", "rounds": 2, "request_id": "surface-review-1"},
    )
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["rounds"] == 1
    assert payload["ready"] is True
    assert payload["body_changed"] is False
    assert payload["request_id"] == "surface-review-1"
    assert "messenger_editorial_review" in calls

    before = list(calls)
    second = admin.post(
        f"/api/moderation/{approved_draft.draft_id}/surfaces/{telegram_surface}/review",
        json={"entity_kind": "post", "rounds": 2, "request_id": "surface-review-1"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["request_id"] == "surface-review-1"
    assert calls == before
