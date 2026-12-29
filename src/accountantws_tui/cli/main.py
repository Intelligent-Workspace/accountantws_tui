"""The headless entry point: `accountantws-tui <command> [options]`."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Mapping, Sequence, TextIO

import httpx

from ..api import ApiError, ApiSession, AuthenticationError
from ..config import DEFAULT_PATH, Settings
from ..domain import ClientNotFoundError, StateFileError
from ..services import Services
from .commands import Command, default_commands
from .connection import add_common_arguments, add_output_arguments, resolve_connection
from .errors import CommandError
from .exit_codes import ExitCode
from .output import Output


def build_parser(commands: Sequence[Command]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="accountantws-tui", allow_abbrev=False, description="AccountantWS tools (run with no arguments for the interactive TUI).",
                                     epilog="New here? Run `accountantws-tui usage` for a Markdown guide. Exit codes: `accountantws-tui exit-codes`.")
    add_common_arguments(parser, is_subcommand=False)
    subparsers = parser.add_subparsers(dest="command", metavar="command", required=True)
    for command in commands:
        sub = subparsers.add_parser(command.name, help=command.help, description=command.help, allow_abbrev=False)
        command.add_arguments(sub)
        if command.needs_connection:
            add_common_arguments(sub, is_subcommand=True)
        else:
            add_output_arguments(sub, is_subcommand=True)
    return parser


def main(argv: Sequence[str], *, env: Mapping[str, str] | None = None, stdin: TextIO | None = None,
         stdout: TextIO | None = None, stderr: TextIO | None = None, transport: httpx.BaseTransport | None = None,
         settings_path: Path = DEFAULT_PATH, commands: Sequence[Command] | None = None) -> int:
    env = os.environ if env is None else env
    stdin, stdout, stderr = stdin or sys.stdin, stdout or sys.stdout, stderr or sys.stderr
    commands = commands if commands is not None else default_commands()
    parser = build_parser(commands)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_:  # argparse already printed its message to stderr
        return ExitCode.USAGE if exit_.code else ExitCode.OK
    out = Output(stdout, stderr, as_json=args.json, quiet=args.quiet)
    command = next(c for c in commands if c.name == args.command)
    try:
        return _run(command, args, out, env, stdin, transport, settings_path)
    except CommandError as error:
        out.error(error.key, str(error), error.exit_code)
        return error.exit_code
    except AuthenticationError as error:
        out.error("login_failed", f"Login failed: {error}", ExitCode.LOGIN_FAILED)
        return ExitCode.LOGIN_FAILED
    except StateFileError as error:
        out.error("state_file", str(error), ExitCode.STATE_FILE)
        return ExitCode.STATE_FILE
    except ClientNotFoundError as error:
        out.error("client_not_found", str(error), ExitCode.NOT_FOUND)
        return ExitCode.NOT_FOUND
    except (ApiError, httpx.HTTPError) as error:
        out.error("server_error", f"Server or network problem: {error}", ExitCode.SERVER_ERROR)
        return ExitCode.SERVER_ERROR


def _run(command: Command, args, out: Output, env, stdin, transport, settings_path) -> ExitCode:
    if not command.needs_connection:
        return command.run(args, None, out)
    settings = Settings.load(settings_path)
    connection = resolve_connection(args, env, stdin, settings)
    session = ApiSession(connection.base_url, transport=transport)
    try:
        session.login(connection.credentials)
        return command.run(args, Services.build(session, settings, Path(settings_path).parent, env), out)
    finally:
        session.close()
