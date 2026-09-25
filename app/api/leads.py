"""Applications from the landing page: the public intake.

A factory like `accounts_router`, because the mail sender is built once in
`build_app` and handed over rather than kept on `app.state`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.auth import client_ip, user_agent, verify_browser_origin
from app.api.requests import LeadRequest
from app.config import Settings
from app.email_sender import EmailSender
from app.leads import LeadSubmission, accept_lead, throttle_retry_after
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

    return router
