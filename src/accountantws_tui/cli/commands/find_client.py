from __future__ import annotations

import argparse

from ...services import Services
from ..errors import CommandError
from ..exit_codes import ExitCode
from ..output import Output
from .base import Command


class FindClientCommand(Command):
    feature = "find_client"
    name = "find-client"
    help = "Look up a client by email."
    examples = ("accountantws-tui find-client --email ann@example.com --json",)
    output_example = {"client": {"id": 7, "name": "Ann Lee", "email": "ann@example.com"}}

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--email", required=True, help="the client's email address")

    def run(self, args: argparse.Namespace, services: Services, out: Output) -> ExitCode:
        client = services.clients.find_by_email(args.email)
        if client is None:
            raise CommandError(ExitCode.NOT_FOUND, "client_not_found", f"No client with email {args.email}")
        out.result({"client": {"id": client.id, "name": client.full_name, "email": client.email}},
                   f"{client.full_name} (id {client.id}) <{client.email}>")
        return ExitCode.OK
