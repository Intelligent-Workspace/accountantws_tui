"""Use case: download the files of many clients (all active clients, or the active clients with a business of one type).

A bulk download can take hours, so it is built to be stopped and started again:

* Before anything is downloaded the list of clients is written to `bulk_run.json` in the destination folder, and every client is
  marked `done` as it finishes. Run the same bulk download on the same folder and only the clients not yet done are worked on.
* Each client folder holds `downloaded_files.json`: the ids of the files already handled. A later run (even much later, when new files
  have been uploaded) downloads and redacts only the files that are not in it.
* Each section folder (`from_client`, `internal`...) holds `file_map.json`: the metadata of each file, for programs and agents.
* A fresh download is a fresh folder: nothing outside the destination folder is read or kept.

When the network goes away (5 files or clients in a row cannot reach the server) the run stops by itself and says so. Run it again
later. Redaction is always on in a bulk download; extra names are not supported (they are the same for every client, which is rarely right)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol

from ..api import ApiError, Business, Category, Client, ConnectionFailedError, UploadType
from .export import ClientRunOptions, ExportProgress, ExportReport, ExportRequest
from .outcomes import FAILED, FileOutcome
from .paths import client_folder, client_root
from .state_files import (DONE, FAILED_CLIENT, PENDING, PLAN_FILE, ClientLedger, PlanClient, RunPlan, StateFileError)

NETWORK_FAILURE_LIMIT = 5   # this many files or clients in a row that cannot reach the server: stop, the run can be continued later

INTERRUPTED_BY_NETWORK, INTERRUPTED_BY_USER = "network", "stopped"


class SelectionMode(str, Enum):
    ALL_ACTIVE = "all_active"
    BUSINESS_TYPE = "business_type"


@dataclass(frozen=True)
class ClientSelection:
    mode: SelectionMode = SelectionMode.ALL_ACTIVE
    business_type: str = ""   # SelectionMode.BUSINESS_TYPE: active clients with at least one active business of this type

    def __post_init__(self) -> None:
        if self.mode is SelectionMode.BUSINESS_TYPE and not self.business_type.strip():
            raise ValueError("a business type is needed")


@dataclass(frozen=True)
class BulkRequest:
    selection: ClientSelection
    destination: Path
    years: frozenset[int] = frozenset()   # empty: every year (files without a year are then included too)
    categories: frozenset[Category] = frozenset(Category)
    upload_types: frozenset[UploadType] = frozenset({UploadType.FROM_CLIENT, UploadType.INTERNAL})
    redact_ein: bool = False
    real_names: bool = False  # folders named `<client name>_<id>` and the original file names (a person looks for things by hand)

    def settings(self) -> dict:
        """What identifies a run: an unfinished run is only continued with the same settings."""
        return {"selection": {"mode": self.selection.mode.value, "business_type": normal(self.selection.business_type)}, "years": sorted(self.years),
                "categories": sorted(c.value for c in self.categories), "kinds": sorted(u.value for u in self.upload_types),
                "redact_ein": self.redact_ein, "real_names": self.real_names}


class BulkError(Exception):
    """The bulk download cannot start (the message says why and what to do)."""


class UnfinishedRunConflict(BulkError):
    """The folder holds an unfinished bulk download with other settings."""


class NoSuchBusinessType(BulkError):
    pass


@dataclass(frozen=True)
class BulkProgress:
    message: str                 # already free of personal data (file names are redacted)
    client_position: int = 0     # which client is being worked on (1-based) ...
    client_total: int = 0        # ... out of how many in the plan
    clients_done: int = 0
    folder: str = ""             # the client's folder name: the real name in real-names mode, so only the TUI shows it
    files_done: int = 0
    files_total: int | None = None
    client_id: int = 0


@dataclass
class BulkPreview:
    clients: int         # how many clients are in the run
    resuming: bool       # an unfinished run in the folder will be continued
    remaining: int       # clients still to do


@dataclass
class BulkReport:
    destination: Path
    plan_path: Path
    pass_number: int
    resumed: bool
    clients_total: int = 0
    clients_done: int = 0
    clients_failed: int = 0
    clients_pending: int = 0
    failed_clients: list[tuple[int, str, str]] = field(default_factory=list)   # (client id, folder, reason)
    files_redacted: int = 0
    files_unredacted: int = 0
    files_failed: int = 0
    files_already_handled: int = 0   # skipped in this run: an earlier run did them
    unredacted_paths: list[Path] = field(default_factory=list)
    interrupted: str | None = None   # INTERRUPTED_BY_NETWORK | INTERRUPTED_BY_USER | None

    @property
    def complete(self) -> bool:
        return self.clients_done == self.clients_total


class ClientSource(Protocol):
    def list_active(self) -> list[Client]: ...

    def list_businesses(self) -> list[Business]: ...


class ClientExporter(Protocol):
    def export_client(self, client: Client, request: ExportRequest, progress: Callable[[ExportProgress], None] | None = None,
                      options: ClientRunOptions = ...) -> ExportReport: ...


BulkProgressCallback = Callable[[BulkProgress], None]


def normal(text: str) -> str:
    return " ".join(text.split()).casefold()


class _Run:
    """What one run remembers while it goes."""

    def __init__(self, stop: Callable[[], bool] | None):
        self.consecutive_connection_failures = 0
        self.skipped = 0
        self._stop = stop

    def should_stop(self) -> bool:
        return self.consecutive_connection_failures >= NETWORK_FAILURE_LIMIT or (self._stop is not None and self._stop())

    def saw(self, outcome: FileOutcome) -> None:
        if outcome.status == FAILED and outcome.connection_failed:
            self.consecutive_connection_failures += 1
        else:
            self.consecutive_connection_failures = 0   # the server answered

    @property
    def network_is_down(self) -> bool:
        return self.consecutive_connection_failures >= NETWORK_FAILURE_LIMIT


class BulkDownloader:
    def __init__(self, clients: ClientSource, exporter: ClientExporter):
        self._clients = clients
        self._exporter = exporter

    # ------------------------------------------------------------------ before the run
    def business_types(self) -> list[str]:
        """The business types in use (by active businesses), for a person to choose from."""
        return sorted({business.type_name.strip() for business in self._clients.list_businesses() if business.type_name.strip()}, key=str.casefold)

    def preview(self, request: BulkRequest) -> BulkPreview:
        """What a run would do, without downloading or writing anything."""
        plan = self._existing_plan(request)
        if plan is not None:
            return BulkPreview(len(plan.clients), True, len(plan.todo()))
        selected = self._select(request.selection)
        return BulkPreview(len(selected), False, len(selected))

    # ------------------------------------------------------------------ the run
    def run(self, request: BulkRequest, progress: BulkProgressCallback | None = None, should_stop: Callable[[], bool] | None = None) -> BulkReport:
        say = progress or (lambda update: None)
        destination = request.destination.expanduser()
        plan_path = destination / PLAN_FILE
        plan = self._existing_plan(request)
        resumed = plan is not None
        if plan is not None:
            say(BulkProgress(f"Continuing an unfinished download: {len(plan.todo())} of {len(plan.clients)} clients left"))
            people = {client.id: client for client in self._clients.list_active()}   # their names are needed for redaction; the plan keeps none
        else:
            say(BulkProgress("Listing the clients"))
            selected = self._select(request.selection)
            previous = self._load_plan(plan_path)
            plan = RunPlan(request.settings(), [PlanClient(client.id, client_folder(client.full_name, client.id, request.real_names)) for client in selected],
                           pass_number=previous.pass_number + 1 if previous else 1)
            people = {client.id: client for client in selected}
            plan.save(plan_path)
        run = _Run(should_stop)
        interrupted = self._work_through(plan, plan_path, people, request, run, say)
        return self._report(plan, plan_path, destination, resumed, run, interrupted)

    def _work_through(self, plan: RunPlan, plan_path: Path, people: dict[int, Client], request: BulkRequest, run: _Run, say: BulkProgressCallback) -> str | None:
        destination = request.destination.expanduser()
        for position, entry in enumerate(plan.clients, 1):
            if entry.status == DONE:
                continue
            if run.should_stop():
                return INTERRUPTED_BY_NETWORK if run.network_is_down else INTERRUPTED_BY_USER
            client = people.get(entry.id)
            if client is None:
                entry.status, entry.error = FAILED_CLIENT, "no longer an active client"
                plan.save(plan_path)
                continue
            self._work_on_client(entry, client, plan, destination, request, run, say, position)
            plan.save(plan_path)
        # A client still pending now was either cut short on purpose (error "interrupted") or could not even be listed because the server could not be reached.
        if run.network_is_down or any(entry.status == PENDING and entry.error != "interrupted" for entry in plan.clients):
            return INTERRUPTED_BY_NETWORK
        return INTERRUPTED_BY_USER if any(entry.status == PENDING for entry in plan.clients) else None

    def _work_on_client(self, entry: PlanClient, client: Client, plan: RunPlan, destination: Path, request: BulkRequest, run: _Run,
                        say: BulkProgressCallback, position: int) -> None:
        total = len(plan.clients)

        def tell(update: ExportProgress) -> None:
            say(BulkProgress(update.message, position, total, plan.count(DONE), entry.folder, update.completed, update.total, entry.id))

        try:
            ledger = ClientLedger(client_root(destination, entry.folder))

            options = ClientRunOptions(skip_ids=ledger.handled_ids(), reserved_paths=ledger.saved_paths(), folder=entry.folder,
                                       on_file=run.saw, should_stop=run.should_stop, pass_number=plan.pass_number)   # the exporter writes the ledger and the file maps
            report = self._exporter.export_client(client, self._export_request(request, destination), tell, options)
            run.skipped += report.skipped
        except ConnectionFailedError as error:    # could not even list this client's files
            run.consecutive_connection_failures += 1
            entry.error = str(error)
            return
        except (ApiError, StateFileError) as error:
            run.consecutive_connection_failures = 0
            entry.status, entry.error = FAILED_CLIENT, str(error)
            return
        counts = ClientLedger(client_root(destination, entry.folder)).counts(plan.pass_number)   # read again: the exporter wrote it
        entry.redacted, entry.unredacted, entry.failed = counts["redacted"], counts["unredacted"], len(report.failures)
        if report.stopped:   # asked to stop, or the network went away: the client stays pending and is continued next time
            entry.status, entry.error = PENDING, "interrupted"
        elif report.failures:
            entry.status, entry.error = FAILED_CLIENT, f"{len(report.failures)} file(s) could not be downloaded"
        else:
            entry.status, entry.error = DONE, ""

    @staticmethod
    def _export_request(request: BulkRequest, destination: Path) -> ExportRequest:
        return ExportRequest("", None, request.categories, request.upload_types, destination, redact=True,
                             redact_ein=request.redact_ein, real_names=request.real_names, years=request.years)

    # ------------------------------------------------------------------ the plan
    def _existing_plan(self, request: BulkRequest) -> RunPlan | None:
        """The unfinished plan in the folder, when it can be continued; None when a new pass starts (no plan, or the last one finished)."""
        plan = self._load_plan(request.destination.expanduser() / PLAN_FILE)
        if plan is None or not plan.unfinished:
            return None
        if plan.settings != request.settings():
            raise UnfinishedRunConflict("This folder holds an unfinished bulk download with different options (clients, year, kinds of files or names). "
                                        "Run it again with the same options to finish it, or use another folder.")
        return plan

    @staticmethod
    def _load_plan(path: Path) -> RunPlan | None:
        return RunPlan.load(path)

    def _select(self, selection: ClientSelection) -> list[Client]:
        active = self._clients.list_active()
        if selection.mode is SelectionMode.ALL_ACTIVE:
            return active
        wanted = normal(selection.business_type)
        businesses = self._clients.list_businesses()
        if wanted not in {normal(business.type_name) for business in businesses}:
            raise NoSuchBusinessType(f"No active business has the type \"{selection.business_type.strip()}\". Check the spelling against the list of business types.")
        owners = {business.client_id for business in businesses if normal(business.type_name) == wanted}
        return [client for client in active if client.id in owners]

    # ------------------------------------------------------------------ the result
    def _report(self, plan: RunPlan, plan_path: Path, destination: Path, resumed: bool, run: _Run, interrupted: str | None) -> BulkReport:
        report = BulkReport(destination, plan_path, plan.pass_number, resumed, clients_total=len(plan.clients), clients_done=plan.count(DONE),
                            clients_failed=plan.count(FAILED_CLIENT), clients_pending=plan.count(PENDING), files_already_handled=run.skipped,
                            interrupted=interrupted)
        for entry in plan.clients:
            report.files_redacted += entry.redacted
            report.files_unredacted += entry.unredacted
            report.files_failed += entry.failed
            if entry.status == FAILED_CLIENT:
                report.failed_clients.append((entry.id, entry.folder, entry.error))
            if entry.unredacted:
                try:
                    report.unredacted_paths += ClientLedger(client_root(destination, entry.folder)).unredacted_paths(plan.pass_number)
                except StateFileError:
                    pass   # the damaged ledger was already reported for this client
        return report
