from __future__ import annotations

import argparse

from ..exit_codes import ExitCode, describe_exit_codes
from ..output import Output
from .base import Command


class ExitCodesCommand(Command):
    """Meta command: documents the CLI itself, so it has no TUI page and needs no login."""

    feature = None
    needs_connection = False
    name = "exit-codes"
    help = "List the exit codes this tool returns and what they mean."

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        pass

    def run(self, args: argparse.Namespace, services, out: Output) -> ExitCode:
        codes = describe_exit_codes()
        out.result({"exit_codes": codes}, "\n".join(f"{c['code']}  {c['name']:<13} {c['meaning']}" for c in codes))
        return ExitCode.OK
