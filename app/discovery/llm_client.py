"""The chat client of Discovery v2: DeepSeek and Alice AI LLM Flash, without state, one paid request at a time.

The tasks of Discovery -- the votes of the topic policy (step DS-1.5), the
brief (1.6), later the query plan and the grades -- call their models through
this client and not through the shared generator: it keeps no state of a call,
so it needs no `generation_lock` (decision R-D10, ADR-D02), and its body is its
own -- `response_format`, the model of `DISCOVERY_LLM_MODEL` (R-D36) -- which
`build_chat_payload` of the generator does not build. What it shares with the
generator is the reading of an answer (`extract_chat_completion`, which knows
a completion a provider's filter cut off, PR #34) and the ledger row
(`chat_usage_record`).

A paid module (`PAID_MODULES` of `app/discovery/paid.py`). `_send` is the only
function that reaches the transport, and its first statement is
`require_billing(provider=..., model=...)`: outside `discovery_billing`, under
`db.lock` or `generation_lock`, or for a pair the ledger cannot price, the
request is refused before it is built (I-D2, I-D3, I-D8; the AST test of
`tests/test_owner_billing.py` holds the first statement). The ledger row names
the bare model id (clarification U-8): `aliceai-llm-flash`, never the URI
`gpt://<folder>/...` the request carries -- the folder is no price key.

What a request carries and nothing more: the model, the two messages, a zero
temperature, the answer's ceiling and `response_format: json_object`; for
DeepSeek also thinking off and `user_id`, the sha256 of the owner's account
id -- DeepSeek's documented field for telling users apart, never a login or a
mail. Alice gets no user field: none is documented for it.

The transport is `app.http_client`'s `DirectTransport` (step DS-1.3b): no proxy
from the environment whatever it says (gate Q5 of the policy), a verified
certificate without a second try, https only -- made with `whole_call=True`:
`CHAT_COMPLETION_TIMEOUT_SECONDS` is the deadline of the whole call, not of
each read of its socket (G-S2 F-1). DeepSeek holds a request it cannot serve
yet open up to ten minutes with empty lines, each of which would start a
socket's timeout again, and the planner asks twice; on the thread that also
cuts every owner's run a call may not take longer than its 40 seconds. A test
or the lab hands its own transport in its place. Each answer is read up to
`MAX_ANSWER_BYTES`.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.config import Settings
from app.content_generation import (
    CHAT_COMPLETION_TIMEOUT_SECONDS,
    extract_chat_completion,
    uses_standard_sampling,
)
from app.discovery.paid import require_billing
from app.http_client import DirectTransport, short_error
from app.usage_tracking import UsageRecord, chat_usage_record, error_code, new_call_id, stamp_scope

logger = logging.getLogger(__name__)

PROVIDER_DEEPSEEK = "deepseek"
# AI Studio on the ledger: the provider of the embeddings and of Alice AI LLM
# Flash in `BUILTIN_RATES` (`app/usage_pricing.py`, step DS-0.5).
PROVIDER_YANDEX = "yandexai"

# A JSON answer of a few hundred tokens is a few kilobytes; a quarter of a
# megabyte is a ceiling no honest answer reaches.
MAX_ANSWER_BYTES = 256 * 1024

# The transport of every call of this client unless one is handed in: its
# timeout is the deadline of the whole call (see the docstring).
TRANSPORT = DirectTransport(whole_call=True)

ERROR_NOT_CONFIGURED = "not_configured"
ERROR_TRANSPORT = "transport"
ERROR_NOT_JSON = "not_json"
ERROR_EMPTY = "empty"
ERROR_FILTERED = "content_filter"


class PostBytes(Protocol):
    """Send `data` to `url` and return the answer's body, read up to `max_bytes`: `DirectTransport.post_bytes`'s shape."""

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes: ...


def owner_user_id(account_id: str | None) -> str | None:
    """The `user_id` DeepSeek is told: a hash of the owner's account id, in its alphabet `[a-zA-Z0-9_-]`."""

    if not account_id:
        return None
    return hashlib.sha256(f"ainewsdesk-owner:{account_id}".encode()).hexdigest()


def bare_model_id(model: str) -> str:
    """`gpt://<folder>/<model>/<branch>` or `<model>/<branch>` -> `<model>`: what the ledger prices."""

    text = str(model or "").strip()
    if text.startswith("gpt://"):
        text = text.removeprefix("gpt://").partition("/")[2]
    return text.partition("/")[0]


@dataclass(frozen=True, slots=True)
class Completion:
    """One answer, or why there is none. `error` is a code, never a provider's text."""

    provider: str
    model: str
    text: str | None = None
    blocked: bool = False
    finish_reason: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.text is not None and not self.blocked


class DiscoveryChat:
    """The two models of Discovery behind one way of asking. Holds settings, a transport and a ledger sink."""

    def __init__(
        self,
        settings: Settings,
        *,
        record_usage: Callable[[UsageRecord], None],
        post_bytes: PostBytes | None = None,
    ) -> None:
        self.settings = settings
        # Named for the transports of `app/http_client.py`, so the AST test of
        # the paid modules sees `self.post_bytes(...)` for what it is.
        self.post_bytes: PostBytes = post_bytes or TRANSPORT.post_bytes
        self._sink = record_usage

    @property
    def deepseek_model(self) -> str:
        return self.settings.discovery_llm_model

    @property
    def alice_model(self) -> str:
        return bare_model_id(self.settings.discovery_alice_model)

    # --- the bodies ---------------------------------------------------------------------------

    def deepseek_body(self, *, kind: str, system: str, user: str, max_tokens: int, owner: str | None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.deepseek_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        if uses_standard_sampling(kind):
            # V4 thinks unless told not to; a structured task must not spend
            # its ceiling on reasoning (`build_chat_payload` does the same).
            body["thinking"] = {"type": "disabled"}
        user_id = owner_user_id(owner)
        if user_id:
            body["user_id"] = user_id
        return body

    def alice_body(self, *, system: str, user: str, max_tokens: int) -> dict[str, Any]:
        folder = self.settings.discovery_yandex_folder_id
        return {
            "model": f"gpt://{folder}/{self.settings.discovery_alice_model}",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }

    # --- asking -------------------------------------------------------------------------------

    def ask_deepseek(self, *, kind: str, system: str, user: str, max_tokens: int, owner: str | None) -> Completion:
        if not self.settings.deepseek_api_key:
            return Completion(PROVIDER_DEEPSEEK, self.deepseek_model, error=ERROR_NOT_CONFIGURED)
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = self.deepseek_body(kind=kind, system=system, user=user, max_tokens=max_tokens, owner=owner)
        return self._send(
            provider=PROVIDER_DEEPSEEK,
            model=self.deepseek_model,
            url=self.settings.deepseek_base_url,
            headers=headers,
            body=body,
            kind=kind,
        )

    def ask_alice(self, *, kind: str, system: str, user: str, max_tokens: int) -> Completion:
        key = self.settings.discovery_yandex_api_key
        folder = self.settings.discovery_yandex_folder_id
        if not key or not folder:
            return Completion(PROVIDER_YANDEX, self.alice_model, error=ERROR_NOT_CONFIGURED)
        # The headers the Images API of the same host already answers to
        # (`build_images_headers`): `x-folder-id` for the native hosts,
        # `OpenAI-Project` for the OpenAI-compatible way of naming the folder.
        headers = {
            "Authorization": f"Api-Key {key}",
            "x-folder-id": folder,
            "OpenAI-Project": folder,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = self.alice_body(system=system, user=user, max_tokens=max_tokens)
        return self._send(
            provider=PROVIDER_YANDEX,
            model=self.alice_model,
            url=self.settings.discovery_alice_url,
            headers=headers,
            body=body,
            kind=kind,
        )

    def _send(
        self,
        *,
        provider: str,
        model: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        kind: str,
    ) -> Completion:
        """One paid request: billed first, sent, read, put on the ledger whatever it answered."""

        require_billing(provider=provider, model=model)
        call_id = new_call_id()
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            raw = self.post_bytes(
                url, data, headers=headers, timeout=CHAT_COMPLETION_TIMEOUT_SECONDS, max_bytes=MAX_ANSWER_BYTES
            )
        except Exception as exc:  # noqa: BLE001 - a failed vote is an answer of its own
            detail = short_error(exc)
            # The code alone: a provider's error body may echo the request.
            logger.warning("discovery chat request failed: provider=%s kind=%s error=%s", provider, kind, error_code(detail))
            self._record(call_id, kind, provider, model, response=None, error=detail, has_text=False)
            return Completion(provider, model, error=ERROR_TRANSPORT)
        try:
            response = json.loads(raw.decode("utf-8"))
        except ValueError:
            response = None
        if not isinstance(response, dict):
            self._record(call_id, kind, provider, model, response=None, error="ValueError: not JSON", has_text=False)
            return Completion(provider, model, error=ERROR_NOT_JSON)
        extract = extract_chat_completion(response, max_tokens=body.get("max_tokens"), provider=provider)
        self._record(call_id, kind, provider, model, response=response, error=None, has_text=bool(extract.text))
        if extract.blocked:
            return Completion(provider, model, blocked=True, finish_reason=extract.finish_reason, error=ERROR_FILTERED)
        if not extract.text:
            return Completion(provider, model, finish_reason=extract.finish_reason, error=ERROR_EMPTY)
        return Completion(provider, model, text=extract.text, finish_reason=extract.finish_reason)

    def _record(
        self,
        call_id: str,
        kind: str,
        provider: str,
        model: str,
        *,
        response: dict[str, Any] | None,
        error: str | None,
        has_text: bool,
    ) -> None:
        record = chat_usage_record(
            call_id=call_id,
            kind=kind,
            provider=provider,
            model=model,
            attempt=1,
            round=0,
            response=response,
            error=error,
            has_text=has_text,
        )
        try:
            self._sink(stamp_scope(record))
        except Exception:  # noqa: BLE001 - the ledger is an observer, as in the generator
            logger.exception("usage record dropped: provider=%s kind=%s", provider, kind)
