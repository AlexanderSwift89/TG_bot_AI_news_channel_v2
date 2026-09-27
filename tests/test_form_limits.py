"""The console's field limits are the service's (`form-input-contracts-v1`).

`FIELD_LIMITS` in `app.js` is the one copy of the server's bounds the console
keeps. A limit that drifts from its server constant either refuses a value the
service would take or lets through one it refuses -- the second as a 422 the
reader cannot place. Each entry is pinned here to the constant or the pydantic
field it repeats; the steps that add entries (the monthly limit, the text
fields, the passwords, the channel showcase) add their rows.
"""

from __future__ import annotations

import re

from annotated_types import MaxLen, MinLen

from app import budget, topic_plan
from app.api.accounts import CreateAccountRequest, EmailChallengeRequest, LoginRequest
from app.api.settings import TopicDefinitionRequest
from app.auth_accounts import MAX_PASSWORD_LENGTH
from tests import _frontend as fe


def field_limits() -> dict[str, int]:
    """The `FIELD_LIMITS` literal of `app.js`, read as text."""

    match = re.search(r"const FIELD_LIMITS = Object\.freeze\(\{(.*?)\}\);", fe.app_js(), re.S)
    assert match, "FIELD_LIMITS is not an Object.freeze literal"
    return {name: int(value) for name, value in re.findall(r"(\w+):\s*([0-9_]+)", match.group(1))}


def _bound(model, field: str, kind) -> int:
    for item in model.model_fields[field].metadata:
        if isinstance(item, kind):
            return item.max_length if kind is MaxLen else item.min_length
    raise AssertionError(f"{model.__name__}.{field} has no {kind.__name__}")


def test_field_limits_repeat_the_server_bounds() -> None:
    limits = field_limits()
    assert limits["login"] == _bound(CreateAccountRequest, "login", MaxLen)
    assert limits["login"] == _bound(LoginRequest, "login", MaxLen)
    assert limits["loginMin"] == _bound(CreateAccountRequest, "login", MinLen)
    assert limits["email"] == _bound(EmailChallengeRequest, "email", MaxLen)
    assert limits["email"] == _bound(CreateAccountRequest, "email", MaxLen)
    assert limits["password"] == MAX_PASSWORD_LENGTH
    assert limits["signInPassword"] == _bound(LoginRequest, "password", MaxLen)
    assert limits["topicLabel"] == topic_plan.MAX_LABEL_CHARS
    assert limits["topicKeyword"] == topic_plan.MAX_KEYWORD_CHARS
    assert limits["topicSlug"] == _bound(TopicDefinitionRequest, "slug", MaxLen)
    # The monthly limit and the exchange rate (`app/budget.py`, OR-2).
    assert limits["budgetMaxRub"] == budget.MAX_MONTHLY_BUDGET_RUB
    assert limits["budgetFraction"] == budget.BUDGET_FRACTION_DIGITS
    assert limits["fxMin"] == budget.FX_MIN_USD_RUB
    assert limits["fxMax"] == budget.FX_MAX_USD_RUB
    assert limits["fxFraction"] == budget.FX_FRACTION_DIGITS


def test_the_budget_fields_carry_their_bounds_in_the_markup() -> None:
    """The limit is at most eight digits, a separator and two decimals, with
    room for the grouping spaces a person types; the rate four digits, a
    separator and four decimals, with room for the same."""

    markup = fe.index()
    for element_id, length in (("usageBudgetLimitInput", 16), ("usageBudgetFxInput", 12)):
        start = markup.rindex("<", 0, markup.index(f'id="{element_id}"'))
        tag = markup[start : markup.index(">", start)]
        assert f'maxlength="{length}"' in tag, element_id
    assert len("10 000 000,00") <= 16
    assert len("1 000,0000") <= 12


def test_field_limits_is_the_only_constants_object() -> None:
    """One object, frozen: a form that wants a bound reads it from here."""

    js = fe.app_js()
    assert js.count("const FIELD_LIMITS =") == 1
    assert "const FIELD_LIMITS = Object.freeze(" in js
