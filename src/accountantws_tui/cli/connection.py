"""Work out which server and account to use: flag, then environment variable, then saved settings."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Mapping, TextIO

from ..api import Credentials
from ..config import Settings
from .errors import CommandError
from .exit_codes import ExitCode


@dataclass(frozen=True)
class Connection:
    base_url: str
    credentials: Credentials


def add_common_arguments(parser: argparse.ArgumentParser, *, is_subcommand: bool) -> None:
    """Connection and output flags. Added to the main parser AND every sub-command parser so they
    work before or after the command name; on sub-parsers their defaults are suppressed so a value
    given before the command is not overwritten."""
    unset = {"default": argparse.SUPPRESS} if is_subcommand else {}
    group = parser.add_argument_group("connection (flag > environment variable > saved settings)")
    group.add_argument("--url", help="server URL [ACCOUNTANTWS_URL]", **unset)
    group.add_argument("--admin-code", help="firm code, e.g. 3_Example_Firm [ACCOUNTANTWS_ADMIN_CODE]", **unset)
    group.add_argument("--login-email", help="email to log in with [ACCOUNTANTWS_EMAIL]", **unset)
    group.add_argument("--password-stdin", action="store_true", **({"default": argparse.SUPPRESS} if is_subcommand else {}),
                       help="read the password from the first line of stdin (otherwise ACCOUNTANTWS_PASSWORD). "
                            "There is deliberately no --password flag: arguments are visible to other processes.")
    add_output_arguments(parser, is_subcommand=is_subcommand)


def add_output_arguments(parser: argparse.ArgumentParser, *, is_subcommand: bool) -> None:
    output = parser.add_argument_group("output")
    output.add_argument("--json", action="store_true", **({"default": argparse.SUPPRESS} if is_subcommand else {}),
                        help="print the result as one JSON document on stdout")
    output.add_argument("--quiet", action="store_true", **({"default": argparse.SUPPRESS} if is_subcommand else {}),
                        help="no progress messages on stderr")


def resolve_connection(args: argparse.Namespace, env: Mapping[str, str], stdin: TextIO, saved: Settings) -> Connection:
    base_url = args.url or env.get("ACCOUNTANTWS_URL") or saved.base_url
    admin_code = args.admin_code or env.get("ACCOUNTANTWS_ADMIN_CODE") or saved.admin_code
    email = args.login_email or env.get("ACCOUNTANTWS_EMAIL") or saved.email
    password = stdin.readline().rstrip("\r\n") if args.password_stdin else env.get("ACCOUNTANTWS_PASSWORD", "")
    missing = [name for name, value in (("URL", base_url), ("admin code", admin_code), ("login email", email), ("password", password)) if not value]
    if missing:
        raise CommandError(ExitCode.USAGE, "missing_connection_details",
                           f"Missing {', '.join(missing)}. Use --url/--admin-code/--login-email, the ACCOUNTANTWS_* environment "
                           "variables, or saved settings; give the password via ACCOUNTANTWS_PASSWORD or --password-stdin.")
    return Connection(base_url, Credentials(admin_code, email, password))
