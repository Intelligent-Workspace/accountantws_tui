from __future__ import annotations

import argparse
from typing import Sequence

from ..exit_codes import ExitCode
from ..output import Output
from ..usage_guide import UsageGuide
from .base import Command


class UsageCommand(Command):
    """Meta command: prints the agent guide. Built from the other commands, so it is never out of date."""

    feature = None
    needs_connection = False
    name = "usage"
    help = "Print a Markdown guide on how to use this tool (run this first)."

    def __init__(self, commands: Sequence[Command]):
        self._commands = commands  # the full registry, including this command

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        pass

    def run(self, args: argparse.Namespace, services, out: Output) -> ExitCode:
        markdown = UsageGuide(self._commands).render()
        out.result({"usage_markdown": markdown}, markdown)
        return ExitCode.OK
