"""The chat client of Discovery v2 (`app/discovery/llm_client.py`, step DS-1.5).

- What a request carries, and nothing more: the body of each provider is
  compared key for key; the owner reaches DeepSeek as a hash, never as an id,
  a login or a mail.
- A request is paid for inside `discovery_billing` only, outside both service
  locks, and leaves one ledger row with the bare model id and a price.
- What comes back: an answer, a completion the provider's filter cut off, a
  failed transport, a body that is not JSON -- each a `Completion` the votes
  can read, never an exception.
- The transport is `app.http_client.direct` unless a test gives its own.
"""

from __future__ import annotations

import hashlib
import json
import re
from urllib.error import URLError

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.discovery import llm_client, paid
from app.discovery.llm_client import DiscoveryChat
from tests._topic_policy import (
    DISCOVERY_SETTINGS,
    FakeTransport,
    add_moderator,
    chat_bytes,
    discovery_service,
    ledger_rows,
    verdict_answer,
)

SYSTEM = "Системная часть: только JSON."
USER = "Пользовательская часть с данными между метками."


def _chat(service, transport) -> DiscoveryChat:
    return DiscoveryChat(service.settings, post_bytes=transport, record_usage=service._store_usage)


def _ask_both(service, transport, owner: str, payer: str | None = None):
    chat = _chat(service, transport)
    with paid.discovery_billing(service, owner, payer=payer):
        first = chat.ask_deepseek(kind="policy_check", system=SYSTEM, user=USER, max_tokens=400, owner=owner)
        second = chat.ask_alice(kind="policy_check", system=SYSTEM, user=USER, max_tokens=400)
    return first, second


def test_each_body_carries_what_its_provider_needs_and_nothing_more(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes(verdict_answer("allowed")), "yandexai": chat_bytes("{}")})

    _ask_both(service, transport, owner)

    (deepseek,) = transport.sent_to("deepseek")
    (alice,) = transport.sent_to("yandexai")
    assert set(deepseek.body) == {
        "model", "messages", "temperature", "max_tokens", "response_format", "thinking", "user_id",
    }
    assert set(alice.body) == {"model", "messages", "temperature", "max_tokens", "response_format"}
    for request in (deepseek, alice):
        assert request.body["messages"] == [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER},
        ]
        assert (request.body["temperature"], request.body["max_tokens"]) == (0, 400)
        assert request.body["response_format"] == {"type": "json_object"}
        assert request.max_bytes == llm_client.MAX_ANSWER_BYTES
        assert request.timeout == 40
    assert deepseek.body["model"] == service.settings.discovery_llm_model
    assert deepseek.body["thinking"] == {"type": "disabled"}
    assert alice.body["model"] == f"gpt://{DISCOVERY_SETTINGS['discovery_yandex_folder_id']}/aliceai-llm-flash"
    assert deepseek.url == service.settings.deepseek_base_url
    assert alice.url == "https://llm.api.cloud.yandex.net/v1/chat/completions"


def test_the_owner_reaches_deepseek_as_a_hash_and_alice_not_at_all(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service, login="editor.private")
    transport = FakeTransport({"deepseek": chat_bytes("{}"), "yandexai": chat_bytes("{}")})

    _ask_both(service, transport, owner)

    user_id = transport.sent_to("deepseek")[0].body["user_id"]
    assert user_id == hashlib.sha256(f"ainewsdesk-owner:{owner}".encode()).hexdigest()
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,512}", user_id)
    for request in transport.requests:
        sent = json.dumps(request.body, ensure_ascii=False)
        assert owner not in sent
        assert "editor.private" not in sent


def test_the_headers_name_the_key_and_the_folder(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes("{}"), "yandexai": chat_bytes("{}")})

    _ask_both(service, transport, owner)

    deepseek, alice = transport.sent_to("deepseek")[0], transport.sent_to("yandexai")[0]
    assert deepseek.headers["Authorization"] == f"Bearer {DISCOVERY_SETTINGS['deepseek_api_key']}"
    assert alice.headers["Authorization"] == f"Api-Key {DISCOVERY_SETTINGS['discovery_yandex_api_key']}"
    folder = DISCOVERY_SETTINGS["discovery_yandex_folder_id"]
    assert (alice.headers["x-folder-id"], alice.headers["OpenAI-Project"]) == (folder, folder)


def test_every_request_leaves_a_priced_ledger_row_with_the_bare_model_on_the_payers_bill(settings) -> None:
    service = discovery_service(settings, discovery_alice_model="aliceai-llm-flash/latest")
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes("{}"), "yandexai": chat_bytes("{}")})

    first, second = _ask_both(service, transport, owner, payer=service.admin_account_id)

    assert transport.sent_to("yandexai")[0].body["model"].endswith("/aliceai-llm-flash/latest")
    assert (first.model, second.model) == (service.settings.discovery_llm_model, "aliceai-llm-flash")
    rows = ledger_rows(service)
    assert [(row["provider"], row["model"], row["kind"], row["status"]) for row in rows] == [
        ("deepseek", service.settings.discovery_llm_model, "policy_check", "ok"),
        ("yandexai", "aliceai-llm-flash", "policy_check", "ok"),
    ]
    assert {row["account_id"] for row in rows} == {service.admin_account_id}
    assert all(row["cost_micros"] is not None and row["cost_micros"] > 0 for row in rows)


def test_a_completion_the_filter_cut_off_is_blocked_not_an_answer(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport(
        {
            "deepseek": chat_bytes("Извините, не могу.", finish_reason="content_filter"),
            "yandexai": chat_bytes("", finish_reason="content_filter"),
        }
    )

    first, second = _ask_both(service, transport, owner)

    for completion in (first, second):
        assert (completion.blocked, completion.text, completion.ok) == (True, None, False)
        assert completion.error == "content_filter"
    assert [row["status"] for row in ledger_rows(service)] == ["empty", "empty"]


@pytest.mark.parametrize(
    ("answer", "error", "status"),
    [
        (URLError("connection refused"), "transport", "failed"),
        (b"<html>not json</html>", "not_json", "failed"),
        (chat_bytes(None), "empty", "empty"),
    ],
)
def test_a_request_that_brought_no_answer_is_a_completion_with_a_code(settings, answer, error, status) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": answer, "yandexai": answer})

    first, second = _ask_both(service, transport, owner)

    assert (first.error, second.error) == (error, error)
    assert not first.ok and not second.ok
    assert [row["status"] for row in ledger_rows(service)] == [status, status]


def test_a_provider_without_a_key_is_not_asked(settings) -> None:
    service = discovery_service(settings, deepseek_api_key="", discovery_yandex_folder_id="")
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes("{}"), "yandexai": chat_bytes("{}")})

    first, second = _ask_both(service, transport, owner)

    assert (first.error, second.error) == ("not_configured", "not_configured")
    assert transport.requests == []
    assert ledger_rows(service) == []


def test_the_default_transport_is_the_direct_one(settings) -> None:
    """Gate Q5: no proxy from the environment, a verified certificate, https only -- `app.http_client.DirectTransport`,
    whose timeout bounds the whole call (G-S2 F-1)."""

    from app.discovery import llm_client
    from app.discovery.policy.topic_level import TopicLevel
    from app.http_client import DirectTransport

    service = discovery_service(settings)

    assert isinstance(llm_client.TRANSPORT, DirectTransport) and llm_client.TRANSPORT.whole_call
    assert DiscoveryChat(service.settings, record_usage=service._store_usage).post_bytes == llm_client.TRANSPORT.post_bytes
    assert TopicLevel(service).chat().post_bytes == llm_client.TRANSPORT.post_bytes


def test_a_plain_http_address_never_leaves_and_the_vote_fails(settings) -> None:
    """The direct transport refuses `http` before any socket; the vote is a failed one, with no price."""

    service = discovery_service(settings, discovery_alice_url="http://llm.example.test/v1/chat/completions")
    owner = add_moderator(service)
    chat = DiscoveryChat(service.settings, record_usage=service._store_usage)

    with paid.discovery_billing(service, owner):
        answer = chat.ask_alice(kind="policy_check", system=SYSTEM, user=USER, max_tokens=400)

    assert (answer.ok, answer.error) == (False, "transport")
    assert [(row["provider"], row["status"], row["cost_micros"]) for row in ledger_rows(service)] == [
        ("yandexai", "failed", None)
    ]


def test_a_request_outside_a_paid_context_is_refused_before_the_transport(settings) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes("{}")})

    with pytest.raises(RuntimeError, match="no paid context is open"):
        _chat(service, transport).ask_deepseek(kind="policy_check", system=SYSTEM, user=USER, max_tokens=400, owner=owner)

    assert transport.requests == []


@pytest.mark.parametrize("lock", ["db.lock", "generation_lock"])
def test_a_request_under_a_service_lock_is_refused_before_the_transport(settings, lock: str) -> None:
    service = discovery_service(settings)
    owner = add_moderator(service)
    transport = FakeTransport({"deepseek": chat_bytes("{}")})
    chat = _chat(service, transport)
    held = service.db.lock if lock == "db.lock" else service.generation_lock

    with paid.discovery_billing(service, owner), held, pytest.raises(RuntimeError, match=lock):
        chat.ask_deepseek(kind="policy_check", system=SYSTEM, user=USER, max_tokens=400, owner=owner)

    assert transport.requests == []


@pytest.mark.parametrize(
    ("model", "bare"),
    [
        ("aliceai-llm-flash", "aliceai-llm-flash"),
        ("aliceai-llm-flash/latest", "aliceai-llm-flash"),
        ("gpt://b1gfolder/aliceai-llm-flash/latest", "aliceai-llm-flash"),
        ("gpt://b1gfolder/aliceai-llm", "aliceai-llm"),
        ("deepseek-v4-flash", "deepseek-v4-flash"),
    ],
)
def test_the_ledger_prices_the_bare_model_id(model: str, bare: str) -> None:
    assert llm_client.bare_model_id(model) == bare


@pytest.mark.parametrize("value", ["aliceai llm", "aliceai-llm-flash/la test", "aliceai-llm-flash/" + "x" * 17, ""])
def test_an_alice_model_that_is_not_an_id_stops_the_start(value: str) -> None:
    with pytest.raises(ValidationError, match="discovery_alice_model"):
        Settings(discovery_alice_model=value)


def test_the_discovery_switches_are_off_in_code() -> None:
    defaults = Settings()
    assert (defaults.discovery_enabled, defaults.discovery_live_enabled) == (False, False)
    assert (defaults.discovery_yandex_api_key, defaults.discovery_yandex_folder_id) == ("", "")
    assert defaults.discovery_alice_model == "aliceai-llm-flash"
