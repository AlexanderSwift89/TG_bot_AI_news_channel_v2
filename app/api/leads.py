"""Applications from the landing page: the public intake and the administrator's desk.

A factory like `accounts_router`, because the mail sender is built once in
`build_app` and handed over rather than kept on `app.state`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.auth import AuthContext, admin_auth, client_ip, user_agent, verify_browser_origin
from app.api.errors import moderation_error
from app.api.requests import LeadRequest, LeadStatusRequest
from app.config import Settings
from app.email_sender import EmailSender
from app.leads import LEAD_STATUSES, LeadSubmission, accept_lead, serialize_lead, throttle_retry_after
from app.security_audit import EVENT_LEAD_DELETED, EVENT_LEAD_UPDATED, OUTCOME_SUCCESS, record_event
from app.service import AINewsService


def leads_router(settings: Settings, service: AINewsService, email_sender: EmailSender) -> APIRouter:
    router = APIRouter()

    def leads_intake_enabled() -> None:
        """404 while `LEADS_ENABLED` is off.

        Not 403 and not 503: the address does not exist until the operator
        decides it does, and a probe learns nothing. A dependency on the
        route rather than a check in the handler, so it answers before the
        body is validated -- a 422 on an empty probe would announce a form.
        The name has no `_auth` suffix on purpose: it is not a gate of the
        access matrix (`tests/test_auth_matrix.py`).
        """

        if not settings.leads_enabled:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")

    @router.post(
        "/api/public/leads",
        dependencies=[Depends(leads_intake_enabled), Depends(verify_browser_origin)],
    )
    def submit_lead(payload: LeadRequest, request: Request, response: Response) -> dict[str, str]:
        ip = client_ip(request)
        agent = user_agent(request)
        retry_after = throttle_retry_after(service.db, settings, ip)
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many requests; try again later",
                headers={"Retry-After": str(retry_after)},
            )
        accept_lead(
            service.db,
            settings,
            email_sender,
            LeadSubmission(**payload.model_dump(exclude={"consent"})),
            ip=ip,
            user_agent=agent,
        )
        # Always the same answer, with nothing to enumerate: a honeypot hit
        # and a merged repeat look exactly like a fresh application.
        response.status_code = status.HTTP_202_ACCEPTED
        return {"status": "accepted"}

    # --- the administrator's desk ------------------------------------------
    #
    # `admin_auth` on every route: a named person, never the operations token.
    # None of them looks at `LEADS_ENABLED` -- switching the intake off must
    # not hide what was already collected, least of all from the erasure a
    # data subject may ask for. An unknown id is `lead not found`, the same
    # 404 `not_found` as everything else the console asks for by id.

    @router.get("/api/admin/leads")
    def admin_leads(
        auth: AuthContext = Depends(admin_auth),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        lead_status: str = Query(default="all", alias="status", pattern="^(all|" + "|".join(LEAD_STATUSES) + ")$"),
    ) -> dict[str, object]:
        rows, total = service.db.list_leads(
            limit=limit,
            offset=offset,
            status=None if lead_status == "all" else lead_status,
        )
        return {
            "items": [serialize_lead(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "status": lead_status,
        }

    @router.patch("/api/admin/leads/{lead_id}")
    def admin_update_lead(
        lead_id: str,
        payload: LeadStatusRequest,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        changed = service.db.update_lead_status(
            lead_id,
            payload.status,
            closed_reason=payload.closed_reason,
            admin_note=payload.admin_note,
            by=auth.audit_actor,
        )
        if not changed:
            raise moderation_error("lead not found")
        record_event(
            service.db,
            EVENT_LEAD_UPDATED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=client_ip(request),
            user_agent=user_agent(request),
            payload={"lead_id": lead_id, "status": payload.status, "closed_reason": payload.closed_reason},
        )
        return {"item": serialize_lead(service.db.find_lead(lead_id))}

    @router.delete("/api/admin/leads/{lead_id}")
    def admin_delete_lead(
        lead_id: str,
        request: Request,
        auth: AuthContext = Depends(admin_auth),
    ) -> dict[str, object]:
        if not service.db.delete_lead(lead_id):
            raise moderation_error("lead not found")
        record_event(
            service.db,
            EVENT_LEAD_DELETED,
            OUTCOME_SUCCESS,
            account_id=auth.account_id,
            session_id=auth.session_id,
            ip=client_ip(request),
            user_agent=user_agent(request),
            payload={"lead_id": lead_id},
        )
        return {"ok": True}

    return router
