"""Fixtures of the discovery lab tests.

The lab adds code of its own that will fetch (channels, model clients); none of
it reaches the network here, because the guard of the whole suite refuses any
connection or lookup past loopback and fails the test that made it
(`no_network`, `tests/conftest.py`).
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def lab_root(tmp_path: Path) -> Path:
    """A data root of its own for each test; the dry run writes under `dry-run/`."""
    return tmp_path / "lab"


@pytest.fixture()
def empty_env(tmp_path: Path):
    """A lab environment with nothing set, whatever the machine has."""
    from scripts.discovery_lab.env import load_lab_env

    return load_lab_env(tmp_path / ".env.lab", environ={})
