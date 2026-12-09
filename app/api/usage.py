"""The spend ledger: what the model providers were paid for, by whom, at what price.

Extracted from `build_app()` as written; the only change is how `settings`
and `service` arrive (`Depends`, from `app.state`) and where the gates come
from (`app.api.auth`). Money is the owner's data: both gates are named-account
gates, so the shared operations token -- which passes `moderator_auth`
everywhere else -- cannot read a budget or trigger a repricing. A moderator
sees only the calls they started by hand; the filter comes from the session,
and the `actor` query parameter is honoured for administrators alone.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app import usage_rate_sync, usage_reports
from app.api.auth import AuthContext, admin_auth, client_ip, moderator_account_auth, user_agent
from app.api.deps import get_service, get_settings
from app.api.errors import CODE_BAD_REQUEST, moderation_error
from app.api.owner_scope import ADMIN_SCOPE, SIGNED_SCOPE, OwnerScope
from app.auth_accounts import serialize_account
from app.budget import BUDGET_FX_SETTING_KEY, fx_from_text, parse_fx, rub_micros_from_text
from app.config import Settings
from app.content_generation import content_provider_configured
from app.security_audit import (
    EVENT_ACCOUNT_BUDGET_SET,
    EVENT_BUDGET_FX_SET,
    EVENT_USAGE_RATE_ADDED,
    EVENT_USAGE_RATES_CHECKED,
    EVENT_USAGE_REPRICED,
    OUTCOME_SUCCESS,
    record_event,
)
from app.service import AINewsService
from app.time_utils import local_date_from_utc, parse_local_datetime, utc_now_naive
from app.usage_pricing import CURRENCY_USD, format_micros

USAGE_EARLIEST_DAY = date(2024, 1, 1)

router = APIRouter()


class UsageRateRequest(BaseModel):
    """A price entered by hand for one provider, model, unit and billing window."""

    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)
    unit: str = Field(min_length=1, max_length=16)
    window: str = Field(default="any", max_length=16)
    currency: str = Field(min_length=3, max_length=3)
    price: str = Field(min_length=1, max_length=32)
    effective_from: str = Field(min_length=10, max_length=25)
    note: str = Field(default="", max_length=200)


class UsageRepriceRequest(BaseModel):
    """Day range to recompute spend for, after a late price-list change."""

    from_day: str = Field(alias="from", min_length=10, max_length=10)
    to_day: str = Field(alias="to", min_length=10, max_length=10)


class BudgetLimitRequest(BaseModel):
    """The monthly ceiling for one account, in roubles; `null` removes it."""

    monthly_budget_rub: str | None = Field(default=None, max_length=32)


class BudgetFxRequest(BaseModel):
    """The USD -> RUB rate a rouble budget is measured with."""

    usd_rub: str = Field(min_length=1, max_length=32)




def _desk_today(settings: Settings) -> str:
    """The current calendar day in the service timezone, never the browser's."""

    return local_date_from_utc(utc_now_naive().isoformat(), settings.timezone) or ""


# Money is the owner's data. Both gates below are named-account gates: the
# shared operations token, which passes `moderator_auth` everywhere else,
# cannot read a budget or trigger a repricing. A moderator sees only the
# calls they started by hand; the filter comes from the session, and the
# `actor` query parameter is honoured for administrators alone.

def _usage_filters(scope: OwnerScope, requested_actor: str | None = None) -> tuple[str | None, str | None]:
    """The `(actor, account)` a spend query is narrowed by.

    A moderator's bill is their material's, whoever pressed the button: the
    scheduler's calls for their day are theirs to pay, so filtering by actor
    would hide the larger half of what they owe. The `actor` parameter stays the
    administrator's, who may also name an owner (`?owner=`) or ask for everybody
    (`?owner=all`).
    """

    if not scope.is_admin:
        return None, scope.viewing
    if scope.all:
        return (requested_actor or "").strip() or None, None
    return (requested_actor or "").strip() or None, scope.viewing

def _usage_anchor(value: str | None, settings: Settings) -> date:
    text = (value or "").strip()
    if not text:
        return date.fromisoformat(_desk_today(settings))
    try:
        anchor = date.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="anchor must be in YYYY-MM-DD format",
        ) from exc
    today = date.fromisoformat(_desk_today(settings))
    if anchor < USAGE_EARLIEST_DAY or anchor > today + timedelta(days=1):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"anchor must be between {USAGE_EARLIEST_DAY.isoformat()} and tomorrow",
        )
    return anchor

@router.get("/api/moderation/usage/overview")
def moderation_usage_overview(
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    actor, account_id = _usage_filters(scope)
    with service.db.lock:
        return usage_reports.overview(
            service.db,
            date.fromisoformat(_desk_today(settings)),
            actor,
            account_id,
        )


@router.get("/api/moderation/budget")
def moderation_budget(
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """This owner's monthly ceiling: the limit, what is spent, what is left.

    `?owner=all` names nobody to bill, so it is refused rather than answered
    with somebody's numbers under the wrong name.
    """

    if scope.all:
        raise moderation_error("a budget belongs to one owner")
    with service.db.lock:
        return service.budget_state(scope.viewing).as_dict()


@router.put("/api/admin/accounts/{account_id}/budget")
def admin_set_account_budget(
    account_id: str,
    payload: BudgetLimitRequest,
    request: Request,
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Set or remove the monthly ceiling of one account.

    A finite ceiling in roubles cannot be enforced while a provider that bills
    in dollars is configured and no exchange rate is stored: half the spend
    would be invisible to the comparison. That is a 422 with its own code, not a
    silent partial limit.
    """

    account = service.db.find_account(account_id)
    if account is None:
        raise moderation_error("account not found")
    limit_micros: int | None = None
    if payload.monthly_budget_rub is not None:
        try:
            limit_micros = rub_micros_from_text(payload.monthly_budget_rub)
        except ValueError as exc:
            raise moderation_error(str(exc)) from exc
        with service.db.lock:
            stored = service.runtime_settings.read(BUDGET_FX_SETTING_KEY)
        if parse_fx(stored) is None and content_provider_configured(settings, "deepseek"):
            raise moderation_error(
                "budget in roubles needs an exchange rate while a provider bills in "
                f"{CURRENCY_USD}"
            )
    with service.db.lock:
        service.db.update_account(account_id, monthly_budget_rub_micros=limit_micros)
        record_event(
            service.db,
            EVENT_ACCOUNT_BUDGET_SET,
            OUTCOME_SUCCESS,
            account_id=scope.auth.account_id,
            target_account_id=account_id,
            session_id=scope.auth.session_id,
            ip=client_ip(request),
            user_agent=user_agent(request),
            payload={"monthly_budget_rub": format_micros(limit_micros)},
        )
        return {
            "message": "monthly budget updated",
            "account": serialize_account(service.db.find_account(account_id), True),
            "budget": service.budget_state(account_id).as_dict(),
        }


@router.put("/api/admin/budget/fx")
def admin_set_budget_fx(
    payload: BudgetFxRequest,
    request: Request,
    scope: OwnerScope = Depends(ADMIN_SCOPE),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The rate every rouble budget converts dollars with. One rate, service-wide.

    Stored as canonical text (`"92,5"` -> `"92.5"`), so the card, the journal
    and the next reader see one spelling of the number that was accepted.
    """

    try:
        rate_text = fx_from_text(payload.usd_rub)
    except ValueError as exc:
        raise moderation_error(str(exc)) from exc
    with service.db.lock:
        service.runtime_settings.write(BUDGET_FX_SETTING_KEY, rate_text, scope.auth.audit_actor)
        record_event(
            service.db,
            EVENT_BUDGET_FX_SET,
            OUTCOME_SUCCESS,
            account_id=scope.auth.account_id,
            session_id=scope.auth.session_id,
            ip=client_ip(request),
            user_agent=user_agent(request),
            payload={"usd_rub": rate_text},
        )
        return {"message": "exchange rate updated", "budget": service.budget_state().as_dict()}

def _usage_range_bounds(from_at: str, to_at: str, settings: Settings) -> tuple[datetime, datetime]:
    """Local `from` / `to` fields as naive-UTC bounds; the defaults are the last 30 days."""

    now_utc = utc_now_naive()
    # A year the zone cannot shift into UTC, or a range pushed past year 1 or
    # 9999 by the defaults below, is an `OverflowError`, not a `ValueError`:
    # it reached the client as a 500.
    try:
        end = parse_local_datetime(to_at, settings.timezone) if to_at.strip() else now_utc + timedelta(minutes=1)
        start = (
            parse_local_datetime(from_at, settings.timezone)
            if from_at.strip()
            else end - timedelta(days=30)
        )
        if to_at.strip() and len(to_at.strip()) == 10:
            # A bare date means the whole of that day.
            end = end + timedelta(days=1)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="from and to must be local moments in YYYY-MM-DDTHH:MM format",
        ) from exc
    earliest = datetime.combine(USAGE_EARLIEST_DAY, datetime.min.time())
    if start < earliest or end > now_utc + timedelta(days=1) or end <= start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"the range must run forward, from {USAGE_EARLIEST_DAY.isoformat()} at the earliest to tomorrow",
        )
    return start, end

def _usage_bucket(bucket: str) -> str:
    if bucket and bucket not in usage_reports.SERIES_BUCKETS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="bucket must be one of hour, day, month, year",
        )
    return bucket

def _usage_points_within_limit(start: datetime, end: datetime, bucket: str, settings: Settings) -> None:
    if usage_reports.series_points(start, end, bucket, settings.timezone) > usage_reports.SERIES_MAX_POINTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"too many points: at most {usage_reports.SERIES_MAX_POINTS} buckets per chart",
        )

@router.get("/api/moderation/usage/summary")
def moderation_usage_summary(
    granularity: str = Query(default=""),
    anchor: str | None = Query(default=None, max_length=10),
    from_at: str = Query(default="", alias="from", max_length=19),
    to_at: str = Query(default="", alias="to", max_length=19),
    bucket: str = Query(default=""),
    actor: str | None = Query(default=None, max_length=128),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """The tab's summary for one range: totals, chart buckets, breakdowns, unpriced reasons.

    The range is either a calendar period (`granularity` + `anchor`: a tile
    or an arrow; the current period ends now) or the chart's own `from` /
    `to` fields (local moments, `YYYY-MM-DDTHH:MM` or dates). `bucket`
    picks the breakdown -- hour, day, month or year -- and defaults per
    period: a day by the hour, a week or a month by the day, a year by the
    month. The response names the resolved range, so the fields can show it.
    """

    bucket = _usage_bucket(bucket)
    now_utc = utc_now_naive()
    today = date.fromisoformat(_desk_today(settings))
    if from_at.strip() or to_at.strip():
        if granularity:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="pass either granularity and anchor or from and to, not both",
            )
        start, end = _usage_range_bounds(from_at, to_at, settings)
        spend_range = usage_reports.range_between(
            start, end, bucket=bucket or "day", timezone=settings.timezone, now_utc=now_utc,
        )
    else:
        granularity = granularity or "month"
        if granularity not in usage_reports.GRANULARITIES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="granularity must be one of day, week, month, year",
            )
        period = usage_reports.period_for(granularity, _usage_anchor(anchor, settings))
        with service.db.lock:
            since = service.db.usage_tracking_since()
        spend_range = usage_reports.range_for_period(
            period, bucket=bucket or None, timezone=settings.timezone,
            now_utc=now_utc, today=today, since=since,
        )
    _usage_points_within_limit(spend_range.from_utc, spend_range.to_utc, spend_range.bucket, settings)
    actor_filter, account_id = _usage_filters(scope, actor)
    with service.db.lock:
        return usage_reports.summary(
            service.db,
            spend_range,
            actor=actor_filter,
            timezone=settings.timezone,
            include_actors=scope.is_admin and not (actor or "").strip(),
            account_id=account_id,
        )

@router.get("/api/moderation/usage/series")
def moderation_usage_series(
    bucket: str = Query(default="day"),
    from_at: str = Query(default="", alias="from", max_length=19),
    to_at: str = Query(default="", alias="to", max_length=19),
    actor: str | None = Query(default=None, max_length=128),
    scope: OwnerScope = Depends(SIGNED_SCOPE),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    """Spend over time alone, in local hours, days, months or years.

    The same buckets the summary carries in `by_period`, for a caller that
    wants only the chart. `from`/`to` are local wall-clock moments
    (`YYYY-MM-DDTHH:MM`) or dates; the defaults are the last 30 days. The
    number of buckets is capped before any query runs, so an hourly year is
    a 422, not a stall.
    """

    bucket = _usage_bucket(bucket) or "day"
    start, end = _usage_range_bounds(from_at, to_at, settings)
    _usage_points_within_limit(start, end, bucket, settings)
    actor_filter, account_id = _usage_filters(scope, actor)
    with service.db.lock:
        return usage_reports.series(
            service.db, start, end, bucket,
            actor=actor_filter,
            timezone=settings.timezone,
            account_id=account_id,
        )

@router.get("/api/moderation/usage/rates", dependencies=[Depends(moderator_account_auth)])
def moderation_usage_rates(
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    configured = {
        "deepseek": settings.deepseek_model,
        "gigachat": settings.gigachat_model,
        "yandexart": settings.yandex_art_model,
    }
    with service.db.lock:
        rates = service.db.list_usage_rates()
        return {
            "rates": usage_reports.rates_payload(rates),
            "models": usage_reports.model_choices(service.db, rates, configured),
            "checks": usage_rate_sync.freshness(service.db, settings),
            "sync_hours": settings.usage_rates_sync_hours,
            "stale_hours": settings.usage_rates_stale_hours,
        }

@router.post("/api/moderation/usage/rates")
def moderation_usage_rate_add(
    payload: UsageRateRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    try:
        result = service.add_usage_rate(payload.model_dump(), actor=auth.audit_actor)
    except ValueError as exc:
        refusal = moderation_error(str(exc))
        # A refusal the table knows carries its code, so the console says it in
        # the reader's language; every other refusal of the form stays what it
        # always was, a 422 with the detail.
        if refusal.code == CODE_BAD_REQUEST:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        raise refusal from exc
    rate = result["rate"]
    record_event(
        service.db,
        EVENT_USAGE_RATE_ADDED,
        OUTCOME_SUCCESS,
        account_id=auth.account_id,
        session_id=auth.session_id,
        ip=client_ip(request),
        user_agent=user_agent(request),
        payload={
            "provider": rate.provider, "model": rate.model, "unit": rate.unit, "window": rate.window,
            "currency": rate.currency, "price_micros": rate.price_micros,
            "effective_from": rate.effective_from, "repriced": result["repriced"],
        },
    )
    return {
        "message": "rate added",
        "rate_id": result["rate_id"],
        "repriced": result["repriced"],
        "superseded_from": result["superseded_from"],
    }

@router.post("/api/moderation/usage/rates/sync")
def moderation_usage_rates_sync(
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    checks = service.sync_usage_rates(actor=auth.audit_actor)
    record_event(
        service.db,
        EVENT_USAGE_RATES_CHECKED,
        OUTCOME_SUCCESS,
        account_id=auth.account_id,
        session_id=auth.session_id,
        ip=client_ip(request),
        user_agent=user_agent(request),
        payload={check.provider: check.status for check in checks},
    )
    with service.db.lock:
        freshness = usage_rate_sync.freshness(service.db, settings)
    return {
        "message": "price list checked",
        "checks": [
            {"provider": c.provider, "status": c.status, "detail": c.detail,
             "rates_found": c.rates_found, "rates_added": c.rates_added}
            for c in checks
        ],
        "freshness": freshness,
    }

@router.post("/api/moderation/usage/reprice")
def moderation_usage_reprice(
    payload: UsageRepriceRequest,
    request: Request,
    auth: AuthContext = Depends(admin_auth),
    settings: Settings = Depends(get_settings),
    service: AINewsService = Depends(get_service),
) -> dict[str, object]:
    from_day = _usage_anchor(payload.from_day, settings)
    to_day = _usage_anchor(payload.to_day, settings)
    if to_day < from_day or (to_day - from_day).days > 366:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="the range must run forward and cover at most a year",
        )
    with service.db.lock:
        changed = service.db.reprice_usage(from_day.isoformat(), to_day.isoformat())
    record_event(
        service.db,
        EVENT_USAGE_REPRICED,
        OUTCOME_SUCCESS,
        account_id=auth.account_id,
        session_id=auth.session_id,
        ip=client_ip(request),
        user_agent=user_agent(request),
        payload={"from": from_day.isoformat(), "to": to_day.isoformat(), "changed": changed},
    )
    return {"message": "usage repriced", "changed": changed}

