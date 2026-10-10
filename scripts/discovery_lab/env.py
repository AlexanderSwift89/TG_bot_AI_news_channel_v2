"""`.env.lab`: the lab's own credentials, loaded so that no value can be printed.

The lab never reads `.env`: that file holds the production keys, and brief §4
rule 4 keeps production keys out of the lab. Values are kept inside `Secret`,
whose `repr`/`str` are redacted, so a stray `print(env)` or a log line with the
environment in it shows names and never values. `LabEnv.secret_values()` feeds
the leak scan that runs before any raw record is written (`storage.py`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from scripts.discovery_lab import DEFAULT_ENV_FILE
from scripts.discovery_lab.errors import LabConfigError, MissingLabCredentials

# The variables of the registry, «Доступы лаборатории — статус».
LAB_VARIABLES: tuple[str, ...] = (
    "YC_LAB_FOLDER_ID",
    "YC_LAB_API_KEY",
    "DEEPSEEK_LAB_API_KEY",
    "GIGACHAT_LAB_AUTH_KEY",
    "GIGACHAT_LAB_SCOPE",
    "GNEWS_LAB_API_KEY",
)
# Lab settings that may live next to the credentials; not secrets.
LAB_SETTINGS: tuple[str, ...] = (
    "DISCOVERY_LAB_DATA_ROOT",
    "DISCOVERY_LAB_BUDGET_RUB",
)
# The folder id and the scope are identifiers, not credentials: the folder id is
# part of every model URI (`gpt://<folder>/...`) and therefore of the recorded
# requests, so treating it as a secret would make the leak scan refuse them.
SECRET_VARIABLES: frozenset[str] = frozenset(
    {"YC_LAB_API_KEY", "DEEPSEEK_LAB_API_KEY", "GIGACHAT_LAB_AUTH_KEY", "GNEWS_LAB_API_KEY"}
)
_SECRET_SUFFIX = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Shorter values are not scanned for: a three-letter "key" would match half of
# every response body and block recording for nothing.
_MIN_SCANNED_SECRET_CHARS = 8


def is_secret_name(name: str) -> bool:
    return name in SECRET_VARIABLES or bool(_SECRET_SUFFIX.search(name))


def _allowed_env_file(path: Path) -> bool:
    """Only lab files: `.env.lab`, `*.lab`, or the committed example."""
    name = path.name
    return name == ".env.lab" or name.endswith(".lab") or name == "env.lab.example"


class Secret:
    """A credential that does not say its value unless asked by name."""

    __slots__ = ("name", "_value")

    def __init__(self, name: str, value: str) -> None:
        self.name = name
        self._value = value

    def reveal(self) -> str:
        """The value, for the one place that builds the request header."""
        return self._value

    def __bool__(self) -> bool:
        return bool(self._value)

    def __repr__(self) -> str:
        return f"Secret({self.name}=***)"

    __str__ = __repr__


def parse_env_text(text: str) -> dict[str, str]:
    """`KEY=VALUE` lines; `#` comments, blank lines, `export ` and quotes tolerated.

    A malformed line is an error naming the line number only -- never its
    content, which may be a pasted key.
    """
    values: dict[str, str] = {}
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not _NAME.match(name):
            raise LabConfigError(f".env.lab line {number}: expected NAME=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        else:
            # An unquoted value may carry a trailing comment.
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[name] = value
    return values


@dataclass(frozen=True)
class LabEnv:
    """Names and redacted values of the lab environment."""

    source: str
    _values: Mapping[str, str] = field(repr=False)

    def is_set(self, name: str) -> bool:
        return bool(self._values.get(name, ""))

    def value(self, name: str) -> str | None:
        """A non-secret setting (folder id, scope, data root, budget)."""
        if is_secret_name(name):
            raise LabConfigError(f"{name} is a secret: use LabEnv.secret()")
        value = self._values.get(name, "")
        return value or None

    def secret(self, name: str) -> Secret | None:
        value = self._values.get(name, "")
        return Secret(name, value) if value else None

    def require(self, names: Iterable[str], purpose: str) -> None:
        missing = [name for name in names if not self.is_set(name)]
        if missing:
            raise MissingLabCredentials(missing, purpose)

    def secret_values(self) -> tuple[str, ...]:
        """Every secret value and its URL-encoded form, for the leak scan."""
        found: set[str] = set()
        for name, value in self._values.items():
            if not value or not is_secret_name(name) or len(value) < _MIN_SCANNED_SECRET_CHARS:
                continue
            found.add(value)
            found.add(quote(value, safe=""))
        return tuple(sorted(found))

    def describe(self) -> list[tuple[str, str]]:
        """`(name, "set" | "missing")` for the registry variables and lab settings."""
        names = list(LAB_VARIABLES) + list(LAB_SETTINGS)
        names += sorted(name for name in self._values if name not in names)
        return [(name, "set" if self.is_set(name) else "missing") for name in names]

    def __repr__(self) -> str:
        present = [name for name, state in self.describe() if state == "set"]
        return f"LabEnv(source={self.source!r}, set={present})"

    __str__ = __repr__


def load_lab_env(path: Path | None = None, *, environ: Mapping[str, str] | None = None) -> LabEnv:
    """Read `.env.lab` (absent file = empty env), then process variables of the same names.

    The process environment wins for the registry variables and lab settings
    only: a cron job on the lab VM may pass them that way. Other process
    variables -- including the production `DEEPSEEK_API_KEY` -- are never read.
    """
    env_path = Path(path) if path is not None else DEFAULT_ENV_FILE
    if not _allowed_env_file(env_path):
        raise LabConfigError(
            f"refusing to read {env_path.name!r}: the lab reads only .env.lab files "
            "(production keys stay out of the lab, brief §4 rule 4)"
        )
    values: dict[str, str] = {}
    source = "<no file>"
    if env_path.is_file():
        values.update(parse_env_text(env_path.read_text(encoding="utf-8")))
        source = str(env_path)
    process = os.environ if environ is None else environ
    overridden = [name for name in LAB_VARIABLES + LAB_SETTINGS if process.get(name)]
    for name in overridden:
        values[name] = process[name]
    if overridden:
        source = f"{source} + process environment"
    return LabEnv(source=source, _values=values)
