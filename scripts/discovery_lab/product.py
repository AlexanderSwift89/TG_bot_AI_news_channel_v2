"""The lab's bridge to the product code: keyless settings and a frozen clock.

Two things make today's code (`app/`) replayable without touching it:

* `keyless_settings()` builds `Settings` with `model_construct`, which reads
  neither `.env` nor the process environment. A `ContentGenerator` built on it
  has no provider key whatever the machine has configured, so the v1 adapter
  cannot reach DeepSeek or GigaChat even by mistake.
* `frozen_clock()` pins the product's `utc_now_naive` to the recorded moment.
  `quality_score` (`app/ingestion.py`) gives fresh items a bonus that decays
  over 48 hours, and the feed parsers date an undated entry "now"; without the
  pin a replay next week would rank the same inputs differently.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any
from unittest import mock

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import to_utc

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.config import Settings

# Every product module that reads the clock while sources are parsed, normalised
# or selected. Each imported `utc_now_naive` by name, so each is patched where
# it is looked up; `mock.patch` fails loudly if a refactor removes one.
CLOCK_TARGETS: tuple[str, ...] = (
    "app.ingestion.utc_now_naive",
    "app.sources.utc_now_naive",
    "app.content_generation.utc_now_naive",
)

# Settings fields that carry a credential or reach the network. All empty.
_KEYLESS: dict[str, Any] = {
    "deepseek_api_key": "",
    "gigachat_api_key": "",
    "gnews_api_key": "",
    "yandex_art_api_key": "",
    "yandex_art_folder_id": "",
    "rss_urls": [],
    "source_provider": "local",
    "app_env": "test",
}


def keyless_settings(**overrides: Any) -> Settings:
    """Product `Settings` with defaults, `overrides`, and no credential at all."""
    ensure_repo_app()
    from app.config import Settings

    values = dict(overrides)
    values.update({name: list(value) if isinstance(value, list) else value for name, value in _KEYLESS.items()})
    return Settings.model_construct(**values)


@contextmanager
def frozen_clock(moment: datetime) -> Iterator[None]:
    """Run product code as if it were `moment` (aware or naive UTC).

    `mock.patch` imports each target module itself, so the patch holds even
    for a module nothing has imported yet.
    """
    ensure_repo_app()
    naive = to_utc(moment).replace(tzinfo=None)
    with ExitStack() as stack:
        for target in CLOCK_TARGETS:
            stack.enter_context(mock.patch(target, lambda: naive))
        yield
