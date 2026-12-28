"""Builds the Markdown guide printed by `accountantws-tui usage`, from the real command definitions."""
from __future__ import annotations

import argparse
import json
from typing import Sequence

from .commands.base import Command
from .exit_codes import describe_exit_codes

CONNECTION = """\
## Connecting

Every command except {no_login} logs in to an AccountantWS server first. Give the details by flag,
environment variable or saved settings (in that order of priority):

| What | Flag | Environment variable |
|---|---|---|
| Server URL, e.g. `https://api.example.com` (host only, no `/api`) | `--url` | `ACCOUNTANTWS_URL` |
| Firm code, e.g. `3_Example_Firm` (required, even for admins) | `--admin-code` | `ACCOUNTANTWS_ADMIN_CODE` |
| Email to log in with | `--login-email` | `ACCOUNTANTWS_EMAIL` |
| Password | `--password-stdin` (first line of stdin) | `ACCOUNTANTWS_PASSWORD` |

There is no `--password` flag: arguments are visible to other processes. The tool never prompts for anything.
The login decides what you can see: an admin sees every client, an employee only their own clients.
"""

OUTPUT = """\
## Output rules

- Add `--json` and stdout is exactly ONE JSON document: the result (or an error document). Parse stdout only.
- Progress messages and human-readable errors go to stderr. `--quiet` silences progress.
- `--json`, `--quiet` and the connection flags can go before or after the command name.
- On failure the exit code tells you what happened (table below) and, with `--json`, stdout holds
  `{"error": {"code", "message", "exit_code", "exit_code_name"}}`.
"""

REDACTION = """\
## Redaction (always on in the CLI)

Every file `export-files` saves has personal data removed first, by fixed rules (no AI, so the same file always gives the same result):
names, SSN/ITIN, street addresses, bank details (routing, account, card, IBAN), dates of birth, phone numbers, emails,
driver's licence / state ID / passport numbers, IRS PINs, health insurance IDs and barcodes/QR codes. Employer ID numbers (EIN) are
redacted only with `--redact-ein`. Dollar amounts are kept. This cannot be switched off from the CLI (no flag, variable or setting).

- Removed values are replaced by a token like `[SSN-KTBHRQZD]`. The same value always gets the same token in every file, so you can tell
  that two documents mention the same person without seeing who.
- Folders are `client_<id>` and file names are redacted too. Names printed in the result are redacted the same way (`NAME-HGKQLWXB`).
  With `--real-names` (a person finding files by hand, not an agent) the folder is `<client name>_<id>` and the original file names are kept; the file contents are still
  redacted, but every path printed in the result then contains the real names (`real_names: true`), so do not use it when the output is for an agent.
- Supported: PDF (text and scanned), images (JPG, PNG, TIFF, GIF, BMP, WebP, HEIC...), Word/Excel/PowerPoint (`.docx .xlsx .pptx` and templates).
- Every file ends up in one of two folders, the last folder of its path: `redacted/` (safe to use) or `unredacted/` (NOT safe: raw personal data).
  A file goes to `unredacted/` when it cannot be redacted: unsupported or old Office format (`.doc/.xls/.ppt`), macro-enabled file, password-protected,
  unreadable scan, a picture format that cannot be checked, or verification failed. Those files are listed under `unredactable` with a reason and
  their `path`, and the exit code is 6. NEVER open, read or process anything in an `unredacted/` folder; hand those ids to a person who redacts them by hand.
  Only the paths in `downloaded` are redacted.
- The client's own name is always redacted. Rules cannot recognise a name they were not told, so to also redact other people (a spouse, children, a business partner)
  the person running the command gives their names with `--name "Maria Lopez"` (repeat it) or `--names-file FILE` (one name per line). Each is redacted the way the client's
  name is, in every way of writing it, in the files and in file names. The names are never printed or saved: the result only says how many were used (`redaction.extra_names`).
- Redaction is rule-based, so it is reliable for structured data (numbers, dates, addresses) and weaker for free-text names of people the system does not know.
  Treat redacted output as strongly reduced risk, not a guarantee.
"""

WORKFLOW = """\
## Suggested workflow

1. Run `accountantws-tui usage` once (this guide) and set the connection variables.
2. Check the client exists: `find-client --email ... --json` (exit 4 means no such client).
3. Run the feature command with `--json`, then read the exit code first and the JSON second.
4. Exit 1 is partial success: the files in `downloaded` are saved, retry or report those in `failures`.
   Exit 6 means some files could not be redacted and were kept unredacted in an `unredacted/` folder: report the ids in `unredactable` to a person and do not open them.
5. Never retry on exit 3 (bad login) with the same details; retry on exit 5 later.
"""


class UsageGuide:
    def __init__(self, commands: Sequence[Command]):
        self._commands = commands

    def render(self) -> str:
        no_login = ", ".join(f"`{c.name}`" for c in self._commands if not c.needs_connection)
        parts = ["# accountantws-tui: usage guide for agents\n",
                 "A command-line tool that reads AccountantWS data through its HTTP API and adds its own features.\n",
                 "Commands: " + ", ".join(f"`{c.name}`" for c in self._commands) + ".\n",
                 CONNECTION.replace("{no_login}", no_login), OUTPUT, self._exit_codes(), REDACTION, "## Commands\n"]
        parts += [self._command(command) for command in self._commands]
        parts.append(WORKFLOW)
        return "\n".join(parts).rstrip() + "\n"

    # ---------------------------------------------------------------- sections
    @staticmethod
    def _exit_codes() -> str:
        rows = "\n".join(f"| {c['code']} | `{c['name']}` | {c['meaning']} |" for c in describe_exit_codes())
        return f"## Exit codes\n\n| Code | Name | Meaning |\n|---|---|---|\n{rows}\n\n`accountantws-tui exit-codes --json` lists them in machine form.\n"

    def _command(self, command: Command) -> str:
        lines = [f"### `{command.name}`\n", f"{command.help}\n"]
        arguments = self._arguments(command)
        if arguments:
            lines += ["| Flag | Required | Description |", "|---|---|---|", *arguments, ""]
        if not command.needs_connection:
            lines.append("Needs no login.\n")
        if command.examples:
            lines += ["Examples:\n", "```", *command.examples, "```\n"]
        if command.output_example is not None:
            lines += ["`--json` result:\n", "```json", json.dumps(command.output_example, indent=2), "```\n"]
        return "\n".join(lines)

    @staticmethod
    def _arguments(command: Command) -> list[str]:
        parser = argparse.ArgumentParser(add_help=False)
        command.add_arguments(parser)
        rows = []
        for action in parser._actions:
            description = action.help or ""
            if action.choices:
                description += f" Choices: {', '.join(map(str, action.choices))}."
            if isinstance(action, argparse._AppendAction):
                description += " Repeatable."
            rows.append(f"| `{' / '.join(action.option_strings)}` | {'yes' if action.required else 'no'} | {description} |")
        return rows
