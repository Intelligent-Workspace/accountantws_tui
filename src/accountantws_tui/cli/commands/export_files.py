from __future__ import annotations

import argparse
from pathlib import Path

from ...api import Category, UploadType
from ...domain import ExportProgress, ExportReport, ExportRequest, InvalidNameError, parse_extra_names
from ...services import Services
from ..errors import CommandError
from ..exit_codes import ExitCode
from ..output import Output
from .base import Command

DEFAULT_KINDS = (UploadType.FROM_CLIENT, UploadType.INTERNAL)


class ExportFilesCommand(Command):
    feature = "export"
    name = "export-files"
    help = ("Download a client's files for one tax year. Personal data (names, SSN, address, bank details, date of birth, phone, email, "
            "IDs, PINs, health IDs, barcodes) is ALWAYS redacted; this cannot be switched off from the CLI. Files that cannot be "
            "redacted are kept UNREDACTED in a separate `unredacted` folder for a person to redact by hand, and are listed under "
            "`unredactable` (exit code 6). Never open those files.")
    examples = (
        "accountantws-tui export-files --email ann@example.com --year 2024 --dest ./out --json",
        "accountantws-tui export-files --email ann@example.com --year 2024 --category personal --kind fromclient --kind internal --dest ./out --json",
        "accountantws-tui export-files --email ann@example.com --year 2024 --redact-ein --dest ./out --json",
        "accountantws-tui export-files --email ann@example.com --year 2024 --real-names --dest ./out   # folder `Ann Lee_7` and original file names, for a person",
        "accountantws-tui export-files --email ann@example.com --year 2024 --name \"Maria Lopez\" --name \"Lopez, Carlos\" --dest ./out --json",
        "accountantws-tui export-files --email ann@example.com --year 2024 --names-file ./family-names.txt --dest ./out --json",
    )
    output_example = {
        "client": {"id": 7, "name": "NAME-HGKQLWXB", "email": "ann@example.com"},
        "year": 2024,
        "destination": "./out",
        "real_names": False,
        "downloaded": ["./out/client_7/2024/personal/from_client/redacted/w2.pdf"],
        "failures": [{"id": 9, "name": "bank.pdf", "reason": "Storage returned 404 for bank.pdf"}],
        "warnings": [],
        "unredactable": [{"id": 11, "name": "old.doc", "reason": "old Office format (.doc) is not supported; it must be saved as .docx first",
                          "path": "./out/client_7/2024/personal/from_client/unredacted/old.doc"}],
        "redaction": {
            "enabled": True,
            "ein": False,
            "extra_names": 2,
            "files": [{"name": "w2.pdf", "path": "./out/client_7/2024/personal/from_client/redacted/w2.pdf", "counts": {"ssn": 1, "name": 2}}],
        },
        "counts": {"downloaded": 1, "failed": 1, "unredactable": 1},
    }

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--email", required=True, help="the client's email address")
        parser.add_argument("--year", required=True, type=int, help="tax year, e.g. 2024")
        parser.add_argument("--category", action="append", choices=[c.value for c in Category],
                            help="which files: personal and/or business (default: both)")
        parser.add_argument("--kind", action="append", choices=[u.value for u in UploadType],
                            help="who uploaded them: fromclient (client sent), internal, toclient (we sent) (default: fromclient and internal)")
        parser.add_argument("--dest", type=Path, help="folder to save into (default: the saved download folder)")
        parser.add_argument("--redact-ein", action="store_true", help="also redact employer ID numbers (EINs); off by default")
        parser.add_argument("--real-names", action="store_true",
                            help="name the folder after the client (`Ann Lee_7`) and keep the original file names, so a person can find things by hand. "
                                 "The file contents are redacted as always, but the paths printed in the result then contain the real names: "
                                 "do not use this when the output goes to an agent")
        parser.add_argument("--name", action="append", default=[], metavar="NAME",
                            help="also redact this person's name, besides the client's own: a spouse, a child, a business partner... "
                                 "Repeat for several (\"Maria Lopez\", \"Lopez, Maria\", a first name or a surname alone). Rules cannot "
                                 "recognise a name they were not told, so give every name you know. Names are never printed or saved")
        parser.add_argument("--names-file", type=Path, metavar="FILE",
                            help="like --name, one name per line (blank lines and lines starting with # are ignored); keeps the names out of the "
                                 "command line and the shell history")
        # There is deliberately NO flag to switch redaction off. tests/test_cli.py checks this.

    def run(self, args: argparse.Namespace, services: Services, out: Output) -> ExitCode:
        request = ExportRequest(
            email=args.email,
            year=args.year,
            categories=frozenset(Category(c) for c in (args.category or [c.value for c in Category])),
            upload_types=frozenset(UploadType(k) for k in args.kind) if args.kind else frozenset(DEFAULT_KINDS),
            destination=(args.dest or Path(services.settings.download_dir)).expanduser(),
            redact=True,
            redact_ein=args.redact_ein,
            extra_names=self._extra_names(args),
            real_names=args.real_names,
        )
        report = services.exporter.export(request, lambda update: self._report_progress(out, update))
        out.result(self._payload(report, request), self._text(report, request))
        if report.unredactable:
            return ExitCode.UNREDACTABLE
        return ExitCode.PARTIAL if report.failures else ExitCode.OK

    @staticmethod
    def _extra_names(args: argparse.Namespace) -> tuple[str, ...]:
        """The --name values and the lines of --names-file. Errors never repeat a name (the output is read by agents)."""
        entries = list(args.name)
        if args.names_file is not None:
            try:
                lines = args.names_file.expanduser().read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError) as error:
                raise CommandError(ExitCode.USAGE, "names_file_unreadable", f"Could not read the names file {args.names_file}: {type(error).__name__}") from None
            entries += [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
        try:
            return parse_extra_names(entries)
        except InvalidNameError as error:
            raise CommandError(ExitCode.USAGE, "invalid_name", f"{error}. Nothing was downloaded.") from None

    @staticmethod
    def _report_progress(out: Output, update: ExportProgress) -> None:
        suffix = f" [{update.completed}/{update.total}]" if update.total else ""
        out.progress(update.message + suffix)

    @staticmethod
    def _payload(report: ExportReport, request: ExportRequest) -> dict:
        # Everything here is safe to hand to an agent: names are shown with personal data redacted (tokens), never raw.
        return {
            "client": {"id": report.client.id, "name": report.client_safe_name, "email": request.email},   # the email the caller gave us
            "year": request.year,
            "destination": str(request.destination),
            "real_names": report.real_names,   # true: folder and file names on disk are the real ones, so the paths below contain them
            "downloaded": [str(path) for path in report.downloaded],
            "warnings": report.warnings,   # things to know that are not failures, e.g. the unredacted copies could not be made private
            "failures": [{"id": f.file.id, "name": f.safe_name, "reason": f.reason} for f in report.failures],
            "unredactable": [{"id": f.file.id, "name": f.safe_name, "reason": f.reason, "path": str(f.path)} for f in report.unredactable],
            "redaction": {
                "enabled": report.redaction_enabled,
                "ein": report.redact_ein,
                "extra_names": report.extra_names,   # how many names were given with --name / --names-file; never the names
                "files": [{"name": item.safe_name, "path": str(item.path), "counts": {c.value: n for c, n in sorted(item.redactions.items(), key=lambda kv: kv[0].value)}}
                          for item in report.saved],
            },
            "counts": {"downloaded": len(report.saved), "failed": len(report.failures), "unredactable": len(report.unredactable)},
        }

    @staticmethod
    def _text(report: ExportReport, request: ExportRequest) -> str:
        lines = [f"Downloaded {len(report.saved)} redacted file(s) for {report.client_safe_name} to {request.destination}"]
        if report.extra_names:
            lines.append(f"Also redacted {report.extra_names} extra name(s) you gave.")
        lines += [f"Note: {warning}" for warning in report.warnings]
        if report.failures:
            lines.append(f"{len(report.failures)} file(s) could not be downloaded:")
            lines += [f"  - {f.safe_name}: {f.reason}" for f in report.failures]
        if report.unredactable:
            lines.append(f"{len(report.unredactable)} file(s) could NOT be redacted. They are kept UNREDACTED for manual redaction (do not open them):")
            lines += [f"  - {f.safe_name} (id {f.file.id}): {f.reason} -> {f.path}" for f in report.unredactable]
        return "\n".join(lines)
