from __future__ import annotations

import argparse
from pathlib import Path

from ...api import Category, UploadType
from ...domain import (INTERRUPTED_BY_NETWORK, BulkError, BulkProgress, BulkReport, BulkRequest, ClientSelection, NoSuchBusinessType, SelectionMode,
                       StateFileError, UnfinishedRunConflict, InvalidYearError, parse_years)
from ...services import Services
from ..errors import CommandError
from ..exit_codes import ExitCode
from ..output import Output
from .base import Command

DEFAULT_KINDS = (UploadType.FROM_CLIENT, UploadType.INTERNAL)


class BulkDownloadCommand(Command):
    feature = "bulk"
    name = "bulk-download"
    help = ("Download the files of many clients: all active clients (--active), or the active clients that have a business of one type (--business-type). "
            "Everything is redacted like `export-files` (always on, no extra names). It can be stopped and run again: the plan is kept in "
            "`bulk_run.json` in the destination folder and a run only continues the clients not yet done; each client folder keeps "
            "`downloaded_files.json` (the ids already handled) so a later run only downloads NEW files; each section folder (from_client, internal...) "
            "has a `file_map.json` with the metadata of every file there (file_type, year, category, business_name, upload_type, redaction status...). "
            "Use a new empty --dest for a fresh download. If the network goes away the run stops after 5 failures in a row (exit code 5, "
            "`interrupted: network`): run the same command again later.")
    examples = (
        "accountantws-tui bulk-download --active --year 2024 --dest ./bulk --json",
        "accountantws-tui bulk-download --business-type \"S Corp\" --year 2024 --dest ./bulk --json",
        "accountantws-tui bulk-download --active --year 2022-2024 --dest ./bulk --json      # three years; also --year 2023,2024 or --year 2023 --year 2024",
        "accountantws-tui bulk-download --active --dest ./bulk --json      # every year; run it again later: only new files are downloaded",
        "accountantws-tui bulk-download --list-business-types --json",
        "accountantws-tui bulk-download --active --year 2024 --dest ./bulk --dry-run --json      # how many clients, nothing downloaded",
    )
    output_example = {
        "destination": "./bulk",
        "plan_file": "./bulk/bulk_run.json",
        "pass": 1,
        "resumed": False,
        "complete": True,
        "interrupted": None,
        "real_names": False,
        "selection": {"mode": "business_type", "business_type": "s corp"},
        "years": [2023, 2024],
        "clients": {"total": 3, "done": 2, "failed": 1, "pending": 0},
        "files": {"redacted": 12, "unredacted": 1, "failed": 2, "already_handled": 0},
        "failed_clients": [{"id": 9, "reason": "2 file(s) could not be downloaded"}],
        "unredactable": ["./bulk/client_7/2024/personal/from_client/unredacted/old.doc"],
    }

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--active", action="store_true", help="every active client")
        group.add_argument("--business-type", metavar="TYPE", help="active clients that own an active business of this type (see --list-business-types)")
        group.add_argument("--list-business-types", action="store_true", help="print the business types in use and exit; downloads nothing")
        parser.add_argument("--year", action="append", default=[], metavar="YEARS",
                            help="tax year(s): 2024, a list 2023,2024, or a range 2021-2024; repeat for more (default: every year, also files without a year)")
        parser.add_argument("--category", action="append", choices=[c.value for c in Category], help="personal and/or business (default: both)")
        parser.add_argument("--kind", action="append", choices=[u.value for u in UploadType],
                            help="fromclient, internal, toclient (default: fromclient and internal)")
        parser.add_argument("--dest", type=Path, help="folder to save into and to keep the plan in (default: the saved download folder). Use a new folder for a fresh download")
        parser.add_argument("--redact-ein", action="store_true", help="also redact employer ID numbers (EINs); off by default")
        parser.add_argument("--real-names", action="store_true",
                            help="folders named `<client name>_<id>` and the original file names, for a person to find things by hand. Paths in the result and the "
                                 "state files then contain real names: do not use it when the output goes to an agent")
        parser.add_argument("--dry-run", action="store_true", help="only say how many clients would be downloaded (and whether an unfinished run would be continued)")
        # There is deliberately NO flag to switch redaction off, and no --name: names are the same for every client. tests/test_cli.py checks this.

    def run(self, args: argparse.Namespace, services: Services, out: Output) -> ExitCode:
        bulk = services.bulk
        if args.list_business_types:
            types = bulk.business_types()
            out.result({"business_types": types}, "\n".join(types) if types else "No business types in use.")
            return ExitCode.OK
        if not args.active and not args.business_type:
            raise CommandError(ExitCode.USAGE, "no_selection", "Say which clients: --active, or --business-type TYPE (see --list-business-types).")
        request = BulkRequest(
            selection=ClientSelection(SelectionMode.ALL_ACTIVE) if args.active else self._business_selection(args.business_type),
            destination=(args.dest or Path(services.settings.download_dir)).expanduser(),
            years=self._years(args),
            categories=frozenset(Category(c) for c in (args.category or [c.value for c in Category])),
            upload_types=frozenset(UploadType(k) for k in args.kind) if args.kind else frozenset(DEFAULT_KINDS),
            redact_ein=args.redact_ein,
            real_names=args.real_names,
        )
        try:
            if args.dry_run:
                preview = bulk.preview(request)
                out.result({"dry_run": True, "clients": preview.clients, "resuming": preview.resuming, "remaining": preview.remaining},
                           f"{preview.clients} client(s) would be downloaded" + (f"; an unfinished run would be continued ({preview.remaining} left)." if preview.resuming else "."))
                return ExitCode.OK
            report = bulk.run(request, lambda update: self._report_progress(out, update))
        except NoSuchBusinessType as error:
            raise CommandError(ExitCode.NOT_FOUND, "business_type_not_found", str(error)) from None
        except UnfinishedRunConflict as error:
            raise CommandError(ExitCode.STATE_FILE, "unfinished_run_conflict", str(error)) from None
        except (StateFileError, BulkError) as error:
            raise CommandError(ExitCode.STATE_FILE, "state_file", str(error)) from None
        out.result(self._payload(report, request), self._text(report))
        if report.interrupted == INTERRUPTED_BY_NETWORK:
            return ExitCode.SERVER_ERROR
        if report.unredacted_paths:
            return ExitCode.UNREDACTABLE
        return ExitCode.PARTIAL if report.failed_clients or report.files_failed else ExitCode.OK

    @staticmethod
    def _years(args: argparse.Namespace) -> frozenset[int]:
        try:
            return parse_years(args.year)
        except InvalidYearError as error:
            raise CommandError(ExitCode.USAGE, "invalid_year", f"{error}. Nothing was downloaded.") from None

    @staticmethod
    def _business_selection(name: str) -> ClientSelection:
        try:
            return ClientSelection(SelectionMode.BUSINESS_TYPE, name)
        except ValueError:
            raise CommandError(ExitCode.USAGE, "no_selection", "--business-type needs a type (see --list-business-types).") from None

    @staticmethod
    def _report_progress(out: Output, update: BulkProgress) -> None:
        where = f"[client {update.client_position}/{update.client_total}, id {update.client_id}] " if update.client_total else ""
        files = f" [{update.files_done}/{update.files_total}]" if update.files_total else ""
        out.progress(f"{where}{update.message}{files}")   # never the folder: with --real-names it holds the client's name

    @staticmethod
    def _payload(report: BulkReport, request: BulkRequest) -> dict:
        # Safe to hand to an agent unless --real-names was used (`real_names`): ids, counts and the paths of the files that need a person.
        return {
            "destination": str(report.destination),
            "plan_file": str(report.plan_path),
            "pass": report.pass_number,
            "resumed": report.resumed,
            "complete": report.complete,
            "interrupted": report.interrupted,
            "real_names": request.real_names,
            "selection": request.settings()["selection"],
            "years": sorted(request.years),   # empty: every year
            "clients": {"total": report.clients_total, "done": report.clients_done, "failed": report.clients_failed, "pending": report.clients_pending},
            "files": {"redacted": report.files_redacted, "unredacted": report.files_unredacted, "failed": report.files_failed,
                      "already_handled": report.files_already_handled},
            "failed_clients": [{"id": client_id, "reason": reason} for client_id, _folder, reason in report.failed_clients],
            "unredactable": [str(path) for path in report.unredacted_paths],
        }

    @staticmethod
    def _text(report: BulkReport) -> str:
        lines = [f"Bulk download pass {report.pass_number}{' (continued)' if report.resumed else ''}: {report.clients_done} of {report.clients_total} client(s) done, "
                 f"{report.files_redacted} file(s) redacted, {report.files_already_handled} already downloaded earlier."]
        if report.interrupted == INTERRUPTED_BY_NETWORK:
            lines.append("The network went away. Run the same command again to continue where it stopped.")
        elif report.interrupted:
            lines.append("Stopped. Run the same command again to continue.")
        if report.failed_clients:
            lines.append(f"{len(report.failed_clients)} client(s) had problems (they are tried again next run):")
            lines += [f"  - client {client_id}: {reason}" for client_id, _folder, reason in report.failed_clients]
        if report.unredacted_paths:
            lines.append(f"{len(report.unredacted_paths)} file(s) could NOT be redacted. They are kept UNREDACTED for manual redaction (do not open them):")
            lines += [f"  - {path}" for path in report.unredacted_paths]
        return "\n".join(lines)
