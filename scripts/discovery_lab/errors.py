"""Errors the lab raises on purpose, each with the exit code the CLI returns."""

from __future__ import annotations

from collections.abc import Iterable


class LabError(Exception):
    """A refusal or failure the CLI reports as one line, without a traceback."""

    exit_code = 1


class LabConfigError(LabError):
    """The lab is not set up to do what was asked: wrong paths, missing files."""

    exit_code = 2


class ContractError(LabError):
    """A file does not follow the data contract of `docs/discovery/10-lab.md`."""

    exit_code = 2

    def __init__(self, source: str, problems: Iterable[str]) -> None:
        self.source = source
        self.problems = list(problems)
        shown = "; ".join(self.problems[:10])
        more = f" (+{len(self.problems) - 10} more)" if len(self.problems) > 10 else ""
        super().__init__(f"{source}: {shown}{more}")


class MissingLabCredentials(LabError):
    """A live call was asked for while `.env.lab` lacks the variables it needs.

    Carries the variable names only: the message ends up in terminals and logs.
    """

    exit_code = 2

    def __init__(self, names: Iterable[str], purpose: str) -> None:
        self.names = sorted(set(names))
        super().__init__(
            f"{purpose}: missing in .env.lab: {', '.join(self.names)} "
            "(access status: docs/discovery/00-registry.md, «Доступы лаборатории»)"
        )


class ChannelNotImplemented(LabError):
    """A contract channel whose live recorder has not been written yet."""

    exit_code = 2


class PipelineNotAssembled(LabError):
    """A candidate name from the brief that is not built in the lab yet."""

    exit_code = 2


class BudgetStop(LabError):
    """Paid calls stop: the budget is unset or 80 % of it is spent (brief §4, rule 3)."""

    exit_code = 3


class ReplayMiss(LabError):
    """A replay needed a recorded input (usually a model answer) that is not there."""

    exit_code = 1


class SecretLeakError(LabError):
    """A record about to be written still contains the value of a lab secret."""

    exit_code = 1
