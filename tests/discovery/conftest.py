"""Fixtures of the discovery lab tests, and a guarantee that none of them reaches the network.

The suite as a whole keeps the network out by mocking `app.http_client`; the
lab adds its own code that will fetch (channels, model clients), so here any
socket connection or DNS lookup fails the test outright instead of trusting
that every path was mocked.
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest


class NetworkAccessInLabTest(RuntimeError):
    pass


def _refuse(*args, **kwargs):
    raise NetworkAccessInLabTest("network access from a discovery lab test")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)


@pytest.fixture()
def lab_root(tmp_path: Path) -> Path:
    """A data root of its own for each test; the dry run writes under `dry-run/`."""
    return tmp_path / "lab"


@pytest.fixture()
def empty_env(tmp_path: Path):
    """A lab environment with nothing set, whatever the machine has."""
    from scripts.discovery_lab.env import load_lab_env

    return load_lab_env(tmp_path / ".env.lab", environ={})
