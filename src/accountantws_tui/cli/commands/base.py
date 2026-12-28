"""What every CLI command has in common (the headless twin of ui/pages/base.py)."""
from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from typing import ClassVar

from ...services import Services
from ..exit_codes import ExitCode
from ..output import Output


class Command(ABC):
    """One CLI sub-command.

    `feature` is the id shared with the matching TUI page (`Page.slug`);
    `tests/test_parity.py` checks the two sets are equal.
    """

    feature: ClassVar[str | None]  # None for meta commands that have no TUI page (like `exit-codes`)
    needs_connection: ClassVar[bool] = True
    name: ClassVar[str]
    help: ClassVar[str]
    examples: ClassVar[tuple[str, ...]] = ()      # shown in the usage guide
    output_example: ClassVar[dict | None] = None  # shape of the --json result, shown in the usage guide

    @abstractmethod
    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare this command's own flags."""

    @abstractmethod
    def run(self, args: argparse.Namespace, services: Services | None, out: Output) -> ExitCode:
        """Do the work, print the result through `out`, return an exit code."""
