"""Discovery v2 lab: record channels once, replay candidates offline, measure them.

Stage 1 of Discovery v2 measures search pipelines on recorded inputs
(`docs/discovery/00-team-prompt.md` §6, role 10). Everything here runs outside
`app/`: the lab may import the product code (the v1 adapter does), the product
code never imports the lab. How to run it and the data contract are in
`docs/discovery/10-lab.md`.

Why a regular package inside the `scripts/` namespace. `scripts/` has no
`__init__.py` and stays a namespace package: the existing tests already import
`scripts.build_frontend` that way under pytest's `pythonpath = ["."]`. This
directory has one, so its modules import each other by the absolute names
`scripts.discovery_lab.*` -- the same names the tests use -- and the CLI runs as

    python -m scripts.discovery_lab.run <command>

from the repository root. `-m` puts the current directory first on `sys.path`,
which also shadows the stale copy of `app` that lives in the user site-packages
of the development machine; from any other directory `PYTHONPATH=<repo root>`
does the same. `pipelines.v1.ensure_repo_app()` refuses to run against any
other copy of `app`.
"""

from __future__ import annotations

from pathlib import Path

# Bumped when a file format written by the lab changes; stored in every raw
# record and run manifest so a replay can tell which recorder wrote its input.
LAB_VERSION = "0.1.0"

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]

# `data/` is git-ignored: raw responses and article texts never reach git
# (brief §4, rule 6). Overridden by `--data-root` or `DISCOVERY_LAB_DATA_ROOT`.
DEFAULT_DATA_ROOT = REPO_ROOT / "data" / "discovery_lab"
# `.env.*` is git-ignored; the lab never reads `.env`, which holds production keys.
DEFAULT_ENV_FILE = REPO_ROOT / ".env.lab"
# Where the approved topic set (decision Р-Д2) is expected once it exists.
DEFAULT_TOPICS_FILE = PACKAGE_DIR / "topics.json"
# Golden labels written by role 9 (`tests/discovery/golden/<topic>/<day>.json`).
DEFAULT_LABELS_DIR = REPO_ROOT / "tests" / "discovery" / "golden"
# Cost journal of paid calls; one per lab machine.
DEFAULT_JOURNAL_NAME = "costs.jsonl"

_APP_CHECKED: list[Path] = []


def ensure_repo_app() -> None:
    """Refuse to run against any `app` but the one next to this lab.

    The development machine has an outdated copy of the package in its user
    site-packages; a script started from another directory imports that copy
    and would canonicalise URLs or select sources by yesterday's rules.
    """
    if _APP_CHECKED:
        return
    import app  # the product package, imported only to locate it
    from scripts.discovery_lab.errors import LabConfigError

    expected = (REPO_ROOT / "app").resolve()
    actual = Path(app.__file__).resolve().parent
    if actual != expected:
        raise LabConfigError(
            f"imported app from {actual}, expected {expected}: run from the repository root "
            "(python -m scripts.discovery_lab.run ...) or set PYTHONPATH to it"
        )
    _APP_CHECKED.append(actual)


FIXTURES_DIR = PACKAGE_DIR / "fixtures"
# The offline world of the dry run: synthetic topics, a canned channel and
# labels for one fixed day, so `record --dry-run`, `replay --dry-run` and
# `metrics --dry-run` reproduce the same table on any machine.
FIXTURE_DAY = "2026-10-05"
FIXTURE_TOPICS_FILE = FIXTURES_DIR / "topics.example.json"
FIXTURE_LABELS_DIR = FIXTURES_DIR / "golden"
DRY_RUN_SUBDIR = "dry-run"
