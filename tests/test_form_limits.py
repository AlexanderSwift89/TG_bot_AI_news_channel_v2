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

from annotated_types import Ge, Le, MaxLen, MinLen

from app import budget, channel_showcase, topic_plan, usage_rate_sync
from app.api import surfaces as surfaces_api
from app.api.accounts import (
    AccessRequest,
    CreateAccountRequest,
    CredentialsChangeRequest,
    EmailChallengeRequest,
    LoginRequest,
    LoginVerifyRequest,
    RegisterRequest,
    UnlinkIdentityRequest,
)
from app.api.requests import (
    BodyLengthRequest,
    CatalogExcludeRequest,
    CatalogSourceRequest,
    DraftEditRequest,
    ModerationActionRequest,
    ModerationRequest,
    ReviewAgainRequest,
)
from app.api.settings import GenerationPresetRequest, LanguageQuotaRequest, TopicDefinitionRequest
from app.api.surfaces import SurfaceAccountRequest, SurfaceContentRequest, SurfaceReviewRequest
from app.api.usage import UsageRateRequest
from app.auth_accounts import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.site_publisher import MAX_MANUAL_SCHEDULE_DAYS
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
    assert limits["passwordMin"] == MIN_PASSWORD_LENGTH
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
    # A manual price: six decimals are one micro-unit, the ceiling a million
    # units (`app/usage_rate_sync.py`).
    assert 10 ** limits["priceFraction"] == usage_rate_sync.MICRO
    assert limits["priceMax"] * usage_rate_sync.MICRO == usage_rate_sync._PRICE_LIMIT_MICROS
    # The schedule window of the desk and the channels.
    assert limits["scheduleDays"] == MAX_MANUAL_SCHEDULE_DAYS
    # The name in a channel showcase's address (`app/channel_showcase.py`): the
    # desk's own bound, not the looser one of the request model.
    assert limits["channelShowcaseSlug"] == channel_showcase.SLUG_MAX_CHARS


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


# --- the markup repeats the server's bounds (FORMS 8) ---------------------------

# Every text field of the console the service bounds, and the pydantic field it
# is sent as. `maxlength` is the same number, so a field cannot take a value the
# service would refuse as too long -- the refusal a reader could not place.
STATIC_MAXLENGTH = {
    "comment": (ModerationActionRequest, "comment_text"),
    "digestComment": (ModerationActionRequest, "comment_text"),
    "editBodyRu": (DraftEditRequest, "body_ru"),
    "editBodyEn": (DraftEditRequest, "body_en"),
    "editTextGuidance": (DraftEditRequest, "text_guidance"),
    "editImageGuidance": (DraftEditRequest, "image_guidance"),
    "editImagePrompt": (DraftEditRequest, "image_prompt"),
    "digestEditBodyRu": (DraftEditRequest, "body_ru"),
    "digestEditBodyEn": (DraftEditRequest, "body_en"),
    "digestEditTextGuidance": (DraftEditRequest, "text_guidance"),
    "digestEditImageGuidance": (DraftEditRequest, "image_guidance"),
    "digestEditImagePrompt": (DraftEditRequest, "image_prompt"),
    "usageRateModelCustom": (UsageRateRequest, "model"),
    "usageRatePrice": (UsageRateRequest, "price"),
    "usageRateNote": (UsageRateRequest, "note"),
    "adminInviteLogin": (CreateAccountRequest, "login"),
    "adminInviteEmail": (CreateAccountRequest, "email"),
    "accessRequestNote": (AccessRequest, "note"),
    "securityEmailInput": (EmailChallengeRequest, "email"),
    "securityYandexPassword": (UnlinkIdentityRequest, "current_password"),
    "securityCurrentPassword": (CredentialsChangeRequest, "current_password"),
    "securityNewLogin": (CredentialsChangeRequest, "new_login"),
    "surfaceEditBody": (SurfaceContentRequest, "body"),
    "surfaceAccountName": (SurfaceAccountRequest, "title"),
    "tuningNameInput": (GenerationPresetRequest, "name"),
    "loginInput": (LoginRequest, "login"),
    # Sign-in reads a password of any length the service reads. Registration
    # shares the field; the password rule, not a silent cut, holds it there.
    "passwordInput": (LoginRequest, "password"),
    "authRegisterEmail": (RegisterRequest, "email"),
    # The catalogue of a topic's sources (step DS-2.10): «Добавить свой» and «Исключить сайт».
    "catalogAddInput": (CatalogSourceRequest, "address"),
    "catalogExcludeInput": (CatalogExcludeRequest, "address"),
}

# Whole numbers typed into `type=number`: `min`/`max` are the service's
# `ge`/`le`, so the spinner cannot walk past a bound the service holds.
STATIC_NUMBER_BOUNDS = {
    "reviewRoundsInput": (ReviewAgainRequest, "rounds"),
    "digestReviewRoundsInput": (ReviewAgainRequest, "rounds"),
    "surfaceReviewRoundsInput": (SurfaceReviewRequest, "rounds"),
    "quotaInput": (LanguageQuotaRequest, "ru_percent"),
    "bodyLengthMinInput": (BodyLengthRequest, "min_chars"),
    "bodyLengthMaxInput": (BodyLengthRequest, "max_chars"),
    "generateMinCharsInput": (BodyLengthRequest, "min_chars"),
    "generateMaxCharsInput": (BodyLengthRequest, "max_chars"),
}

# Emailed codes are six digits by design; the service allows a little more, so
# a pasted code with a space still arrives. The field stays at six.
CODE_FIELDS = ("authCodeInput", "securityEmailCodeInput", "securityCredentialsCodeInput")

TEXT_TYPES = {"text", "email", "password", "search", "tel", "url"}


def _tags() -> list[tuple[str, dict[str, str]]]:
    return [
        (match.group(1), dict(re.findall(r'([\w-]+)="([^"]*)"', match.group(0))))
        for match in re.finditer(r"<(input|textarea)\b[^>]*>", fe.index(), re.S)
    ]


def _tag_of(element_id: str) -> dict[str, str]:
    for _name, attributes in _tags():
        if attributes.get("id") == element_id:
            return attributes
    raise AssertionError(f"no field #{element_id} in index.html")


_CONSTRAINT = {MaxLen: "max_length", MinLen: "min_length", Ge: "ge", Le: "le"}


def _limit(model, field: str, kind) -> int:
    for item in model.model_fields[field].metadata:
        if isinstance(item, kind):
            return getattr(item, _CONSTRAINT[kind])
    raise AssertionError(f"{model.__name__}.{field} has no {kind.__name__}")


def test_each_text_field_holds_its_server_bound() -> None:
    for element_id, (model, field) in STATIC_MAXLENGTH.items():
        attributes = _tag_of(element_id)
        expected = str(_limit(model, field, MaxLen))
        assert attributes.get("maxlength") == expected, (element_id, model.__name__, field, expected)
    # The requests that carry the same field carry the same bound.
    assert _limit(ModerationRequest, "comment_text", MaxLen) == _limit(ModerationActionRequest, "comment_text", MaxLen)
    assert _limit(RegisterRequest, "login", MaxLen) == _limit(LoginRequest, "login", MaxLen)


def test_each_whole_number_field_holds_the_services_range() -> None:
    for element_id, (model, field) in STATIC_NUMBER_BOUNDS.items():
        attributes = _tag_of(element_id)
        assert attributes.get("type") == "number", element_id
        assert attributes.get("min") == str(_limit(model, field, Ge)), element_id
        assert attributes.get("max") == str(_limit(model, field, Le)), element_id


def test_a_code_field_is_six_digits_within_the_services_bound() -> None:
    for element_id in CODE_FIELDS:
        attributes = _tag_of(element_id)
        assert attributes.get("maxlength") == "6", element_id
        assert _limit(LoginVerifyRequest, "code", MaxLen) >= 6
        # No `pattern`: it would refuse a pasted code with a space in it.
        assert "pattern" not in attributes, element_id


def test_every_text_field_of_the_console_is_bounded() -> None:
    """The completeness gate: a new `<textarea>` or text `<input>` without a
    `maxlength` fails here, so its bound is decided when it is added. The one
    exception is a new password: `maxlength` would silently cut a pasted
    password, and its length is the password rule's to check."""

    unbounded = []
    for name, attributes in _tags():
        if name == "input" and attributes.get("type", "text") not in TEXT_TYPES:
            continue
        if attributes.get("autocomplete") == "new-password":
            continue
        if "maxlength" not in attributes:
            unbounded.append(attributes.get("id", "<no id>"))
    assert unbounded == []


def test_a_new_password_is_never_cut() -> None:
    new_passwords = [attributes for _name, attributes in _tags() if attributes.get("autocomplete") == "new-password"]
    assert new_passwords, "no new-password field: the exemption above exempts nothing"
    for attributes in new_passwords:
        assert "maxlength" not in attributes, attributes.get("id")


def test_the_generated_fields_read_their_bounds_from_field_limits() -> None:
    """The fields the script builds: a channel's settings and secrets, and a
    topic's two names. Their bounds come from `FIELD_LIMITS`, pinned above."""

    script = fe.app_js()
    builder = fe.function_body(
        script, "spec.config_fields.concat(spec.secret_fields).forEach(", "wrapper.append(label, input)"
    )
    assert "input.maxLength = field.secret ? FIELD_LIMITS.surfaceSecret : FIELD_LIMITS.surfaceConfig;" in builder
    rows = fe.function_body(script, "function renderTopicRows(", 'keywords.classList.add("wide")')
    assert rows.count("FIELD_LIMITS.topicLabel") == 2
    assert "input.maxLength = maxLength" in fe.function_body(
        script, "function buildTopicField(", "function renderTopicRows("
    )


def test_the_surface_limits_repeat_the_server_bounds() -> None:
    limits = field_limits()
    assert limits["surfaceConfig"] == surfaces_api.SURFACE_CONFIG_VALUE_MAX
    assert limits["surfaceSecret"] == surfaces_api.SURFACE_SECRET_VALUE_MAX
