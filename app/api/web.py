"""The document, its brand assets, the runtime config and the two health probes.

First group moved out of `build_app()` because it is the one that depends on the
least: no authentication, no domain logic, and the only database access is the
`SELECT 1` in `/readyz`. Everything it needs arrives through `deps`.

Route paths, media types and cache headers are unchanged -- `deploy/smoke-test.sh`
asserts several of them literally, and the frontend build lists the same files.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse

from app.api.deps import get_scheduler_marks, get_service, get_settings, get_static_dir, get_web_ui_path
from app.config import Settings
from app.discovery.extract import THREADS
from app.service import AINewsService

router = APIRouter()

# Brand assets are served by name from a fixed table rather than by a route per
# file: adding one used to mean a new handler here plus edits in the frontend
# build, the SFTP list and the smoke test. The table is an allow-list, so a
# filename never reaches the filesystem unless it appears here -- path traversal
# is impossible by construction.
BRAND_ASSETS: dict[str, str] = {
    "favicon.ico": "image/x-icon",
    "apple-touch-icon.png": "image/png",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "site.webmanifest": "application/manifest+json",
    # The link preview of the landing page (`presale-landing-leads-v1`).
    "og-business.png": "image/png",
}


# Files the document links to -- a stylesheet, a script -- as opposed to the
# brand assets above. The static build stamps their URLs with a content hash
# (`scripts/build_frontend.py`, the same list); here, on the API origin, they
# are served `no-store` like the document itself, because this origin is
# local development and a stale stylesheet next to a fresh document is exactly
# the confusion a developer should never have to debug.
DOCUMENT_ASSETS: dict[str, str] = {
    "styles.css": "text/css",
    "i18n.js": "application/javascript",
    "app.js": "application/javascript",
    # The landing and policy pages have their own script and stylesheet.
    "landing.css": "text/css",
    "landing.js": "application/javascript",
    # And so does a channel's showcase (channel-showcase-v1).
    "channel-showcase.js": "application/javascript",
}

# The pages of the pre-sale, served as their Russian source the way `/` and
# `/en/` are: the production artifact is the one with the English edition.
# A channel's showcase has one edition; `/c/` is its fragment form.
PAGES: dict[str, str] = {
    "business": "business/index.html",
    "en/business": "business/index.html",
    "privacy": "privacy/index.html",
    "en/privacy": "privacy/index.html",
    # The page of the crawler of Discovery v2, which its User-Agent names.
    "bot": "bot/index.html",
    "en/bot": "bot/index.html",
    "c": "c/index.html",
}


def _static_asset(static_dir: Path, filename: str, media_type: str, cache_control: str = "public, max-age=86400") -> FileResponse:
    path = static_dir / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="asset is not available")
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": cache_control},
    )


def _document(web_ui_path: Path) -> FileResponse:
    if not web_ui_path.exists():
        raise HTTPException(status_code=404, detail="web ui is not available")
    return FileResponse(web_ui_path, headers={"Cache-Control": "no-store"})


@router.get("/", include_in_schema=False)
def web_ui(web_ui_path: Path = Depends(get_web_ui_path)) -> FileResponse:
    return _document(web_ui_path)


@router.get("/en", include_in_schema=False)
@router.get("/en/", include_in_schema=False)
def web_ui_en(web_ui_path: Path = Depends(get_web_ui_path)) -> FileResponse:
    """The English locale, mirroring the `/en/` directory of the static build.

    Serves the same document: the language is chosen client-side, and the
    production artifact is the one that carries English metadata in its head.
    """

    return _document(web_ui_path)


def _register_page(prefix: str, source: str) -> None:
    @router.get(f"/{prefix}", include_in_schema=False, name=f"page_{prefix.replace('/', '_')}")
    @router.get(f"/{prefix}/", include_in_schema=False, name=f"page_{prefix.replace('/', '_')}_slash")
    def _page(static_dir: Path = Depends(get_static_dir)) -> FileResponse:
        return _document(static_dir / source)


for _prefix, _source in PAGES.items():
    _register_page(_prefix, _source)


@router.get("/c/{slug}/{token}", include_in_schema=False)
def channel_showcase_page(slug: str, token: str, static_dir: Path = Depends(get_static_dir)) -> FileResponse:
    """A channel's showcase in the path form of its address (channel-showcase-v1, D2).

    On the static host `c/.htaccess` answers `/c/<slug>/<token>` with the
    page; this is the same for local development. The page reads the token
    from its own address and asks the API; the two segments are never used
    here, and never reach the filesystem.
    """

    return _document(static_dir / PAGES["c"])


def _register_static_asset(filename: str, media_type: str, cache_control: str) -> None:
    @router.get(f"/{filename}", include_in_schema=False, name=f"asset_{filename.replace('.', '_')}")
    def _asset(static_dir: Path = Depends(get_static_dir)) -> FileResponse:
        return _static_asset(static_dir, filename, media_type, cache_control)


for _filename, _media_type in BRAND_ASSETS.items():
    _register_static_asset(_filename, _media_type, "public, max-age=86400")
for _filename, _media_type in DOCUMENT_ASSETS.items():
    _register_static_asset(_filename, _media_type, "no-store")


@router.get("/runtime-config.js", include_in_schema=False)
def runtime_config(settings: Settings = Depends(get_settings)) -> Response:
    payload = {
        "apiBaseUrl": settings.public_api_base_url.rstrip("/"),
        "yandexLoginEnabled": settings.yandex_oauth_enabled,
    }
    return Response(
        content=f"window.SIGNAL_DESK_CONFIG = Object.freeze({json.dumps(payload)});",
        media_type="application/javascript",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/healthz")
async def healthcheck() -> dict[str, str]:
    # Deliberately does not touch SQLite. Publication holds `db.lock` for as
    # long as the image provider takes -- minutes in the worst case -- and a
    # probe that waits on the same connection turns a slow cover into a
    # container restart in the middle of publishing. Liveness is "the process
    # answers"; readiness of the database belongs to /readyz.
    #
    # `async` matters as much as the missing query: a plain `def` handler runs
    # in the bounded anyio worker pool, shared with every other sync endpoint.
    # If enough of those park on `db.lock` the pool is exhausted and liveness
    # queues behind them -- which is the failure this endpoint exists to avoid.
    # On the event loop it cannot be starved by blocked workers.
    return {"status": "ok"}


@router.get("/readyz")
def readiness(
    service: AINewsService = Depends(get_service),
    jobs: dict[str, dict[str, object]] = Depends(get_scheduler_marks),
) -> dict[str, object]:
    # Separate from /healthz on purpose: this one is allowed to block on the
    # shared connection, so it must never be wired to a restart policy. The
    # status stays "ok" for the same reason; the marks of the background jobs
    # are for an external probe to read -- a job whose `last_finished_at` is
    # far behind its `last_started_at` is hung, one whose marks are old is dead.
    # Anyone can read this route, so a mark is a time, a number or the class
    # of a failure, never the text of an exception (`PeriodicJob`).
    #
    # `registers` -- whether the synchronisation of the topic policy's
    # registers is on, and `ok` or `stale` for each mandatory register (I-D11
    # of docs/discovery/stage2/plan.md): codes, from memory, so the probe
    # never waits for a writer that holds `db.lock` (I-D12).
    service.db.conn.execute("SELECT 1").fetchone()
    registers = service.register_freshness.report(sync_enabled=service.settings.policy_sync_enabled)
    # Aggregates and codes of v2, from memory (I-D12, step DS-3.9): breaker
    # states and how long each has not been closed, the hour's requests, the
    # canary, the abandoned extraction threads, and the runs -- active, and
    # ended by state in the last day -- as the `discovery` job last counted
    # them. No owner, topic, brief, query or address. The job's own last turn
    # and its length are its marks under `jobs`.
    discovery = {
        "search": service.search_client.report(),
        "extraction": THREADS.stats(),
        "runs": service.discovery_job.run_marks(),
    }
    return {"status": "ok", "jobs": jobs, "registers": registers, "discovery": discovery}
