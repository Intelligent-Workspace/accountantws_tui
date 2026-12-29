"""Use case: download a client's files for one year, redacting personal data on the way."""
from __future__ import annotations

import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from ..api import ApiError, Category, Client, ClientFile, ConnectionFailedError, UploadType
from .outcomes import FAILED, REDACTED, UNREDACTED, FileOutcome
from .paths import FilePathPlanner, client_folder, client_root
from .state_files import ClientLedger, SectionFileMap
from ..platform_support import make_private
from .names import people_from_names
from .redaction import CannotRedact, Category as PiiCategory, KnownPerson, RedactedFile, RedactionCancelled, categories_for


class ClientFinder(Protocol):
    def find_by_email(self, email: str) -> Client | None: ...


class DocumentSource(Protocol):
    def list_files(self, client: Client, category: Category, upload_type: UploadType) -> list[ClientFile]: ...

    def download(self, file: ClientFile, destination: Path) -> None: ...


class ClientRedactor(Protocol):
    """Redacts files for one client (see domain/redaction/pipeline.py)."""

    def redact(self, source: Path, destination: Path) -> RedactedFile: ...

    def redact_name(self, name: str) -> str: ...


class RedactionFactory(Protocol):
    def for_client(self, known_people: tuple[KnownPerson, ...], categories: frozenset[PiiCategory], cancelled: Callable[[], bool] | None = None) -> ClientRedactor: ...


@dataclass(frozen=True)
class ExportRequest:
    email: str
    year: int | None   # None: every year (bulk download)
    categories: frozenset[Category]
    upload_types: frozenset[UploadType]
    destination: Path
    redact: bool = True        # the TUI may turn this off; the CLI never does
    redact_ein: bool = False   # employer ID numbers are only redacted when asked
    extra_names: tuple[str, ...] = ()   # more people to redact besides the client (see domain/names.py); ignored when redaction is off
    years: frozenset[int] = frozenset()   # several years (bulk download); when given it replaces `year`. Files without a year are not included
    real_names: bool = False   # name the folder after the client and keep the original file names (easy to find by hand). Default: tokens, safe to show an agent


@dataclass(frozen=True)
class FileFailure:
    file: ClientFile
    reason: str
    safe_name: str = ""   # the file name with personal data redacted (for output that may be seen by others, e.g. the CLI)
    connection: bool = False   # the server could not be reached (as opposed to the server refusing this file): trying later may work


@dataclass(frozen=True)
class ClientRunOptions:
    """Extras for `export_client` that only a long run over many clients needs."""

    skip_ids: frozenset[int] = frozenset()                 # files already handled by an earlier run: not listed, not downloaded
    reserved_paths: tuple[Path, ...] = ()                  # paths saved by earlier runs: a new file with the same name gets its id added
    folder: str | None = None                              # the client's folder name, when it was decided earlier (so it does not change between runs)
    on_file: Callable[[FileOutcome], None] | None = None   # called after every file
    should_stop: Callable[[], bool] | None = None          # asked before every file: True ends this client early
    pass_number: int = 1                                   # which pass of a bulk download this is (written into the ledger)


@dataclass(frozen=True)
class SavedFile:
    path: Path
    name: str
    safe_name: str
    redactions: Counter = field(default_factory=Counter)   # PiiCategory -> how many
    redacted: bool = True   # False only when redaction was switched off (TUI): the file is in an `unredacted` folder


@dataclass(frozen=True)
class UnredactedFile:
    """A file that could not be redacted. It is NOT lost: an unredacted copy was kept (owner-only) in an `unredacted` folder."""

    file: ClientFile
    reason: str
    safe_name: str
    path: Path


@dataclass
class ExportReport:
    client: Client | None = None
    client_safe_name: str = ""
    redaction_enabled: bool = True
    redact_ein: bool = False
    real_names: bool = False   # the folder and file names on disk are the real ones (always true when redaction is off)
    warnings: list[str] = field(default_factory=list)   # things the person should know that are not failures (shown by both front ends)
    extra_names: int = 0   # HOW MANY extra names were used (never the names themselves: they are personal data)
    skipped: int = 0   # files left out because an earlier run already handled them (see ClientRunOptions.skip_ids)
    stopped: bool = False   # ended early because `should_stop` said so
    saved: list[SavedFile] = field(default_factory=list)
    failures: list[FileFailure] = field(default_factory=list)       # could not be downloaded
    unredactable: list[UnredactedFile] = field(default_factory=list)   # could not be redacted; saved UNREDACTED for manual redaction

    @property
    def downloaded(self) -> list[Path]:
        """Files saved in a `redacted` folder (what an agent may use)."""
        return [item.path for item in self.saved if item.redacted]


class _StopRequested(Exception):
    """Internal: Stop was pressed while the files were being listed."""


class ClientNotFoundError(Exception):
    pass


class RedactionUnavailableError(Exception):
    """Redaction was requested but no redaction service is configured. We never fall back to saving unredacted files."""


@dataclass(frozen=True)
class ExportProgress:
    """A progress report. `total` is None until the file list is known."""

    message: str
    completed: int = 0
    total: int | None = None


ProgressCallback = Callable[[ExportProgress], None]

PRIVATE_WARNING = ("Could not restrict the unredacted copies to your account (the file system may not support it). "
                   "Check who can open the destination folder.")


def known_people(client: Client) -> tuple[KnownPerson, ...]:
    first, last = client.first_name.strip(), client.last_name.strip()
    if not (first or last):
        parts = client.full_name.split()
        first, last = (parts[0], parts[-1]) if len(parts) > 1 else (client.full_name.strip(), "")
    return (KnownPerson(first, last),)


class ClientFilesExporter:
    """Finds the client, lists the wanted files, downloads them, redacts them. One bad file does not stop the rest."""

    def __init__(self, clients: ClientFinder, documents: DocumentSource, redaction: RedactionFactory | None = None):
        self._clients = clients
        self._documents = documents
        self._redaction = redaction

    def export(self, request: ExportRequest, progress: ProgressCallback | None = None) -> ExportReport:
        say = progress or (lambda update: None)
        self._require_redaction(request)
        say(ExportProgress(f"Looking up {request.email}"))
        client = self._clients.find_by_email(request.email)
        if client is None:
            raise ClientNotFoundError(f"No client with email {request.email}")
        return self.export_client(client, request, progress)

    def export_client(self, client: Client, request: ExportRequest, progress: ProgressCallback | None = None,
                      options: ClientRunOptions = ClientRunOptions()) -> ExportReport:
        """Everything `export` does once the client is known."""
        say = progress or (lambda update: None)
        self._require_redaction(request)
        # the client, and the extra names the user gave (a spouse, children...): all of them are matched the same way. Invalid names raise InvalidNameError before anything is downloaded.
        extras = people_from_names(request.extra_names) if request.redact else ()
        people, wanted = known_people(client) + extras, categories_for(request.redact_ein)
        if not request.redact:
            redactor = None
        elif options.should_stop is None:
            redactor = self._redaction.for_client(people, wanted)
        else:   # a run that can be stopped: the redaction checks between pages, so a long scan does not keep the person waiting
            redactor = self._redaction.for_client(people, wanted, cancelled=options.should_stop)
        report = ExportReport(client=client, client_safe_name=redactor.redact_name(client.full_name) if redactor else client.full_name,
                              redaction_enabled=redactor is not None, redact_ein=request.redact_ein,
                              extra_names=len(extras))
        try:
            files, report.skipped = self._wanted_files(client, request, say, options.skip_ids, options.should_stop)
        except _StopRequested:
            report.stopped = True
            return report
        say(ExportProgress(f"{len(files)} file(s) to download", 0, len(files)))
        # By default the folder is `client_<id>` and file names are redacted: a client's name is personal data too, and the paths are printed by the CLI.
        # With real names (a person looking for files by hand) the folder is `<client name>_<id>` and the file names are the original ones. The CONTENT is redacted either way.
        real = request.real_names or redactor is None
        report.real_names = real
        folder = options.folder or client_folder(client.full_name, client.id, real)
        planner = FilePathPlanner(request.destination, folder, clean=None if real else redactor.redact_name)
        planner.reserve(options.reserved_paths)
        clean_business = (lambda text: text) if real else redactor.redact_name
        records = self._records(request, folder, redactor, options)
        for done, file in enumerate(files):
            if options.should_stop is not None and options.should_stop():
                report.stopped = True
                return report
            shown = redactor.redact_name(file.name) if redactor else file.name   # progress may be read by others: never the raw name
            say(ExportProgress(f"{'Downloading and redacting' if redactor else 'Downloading'} {shown}", done, len(files)))
            try:
                outcome = self._handle(file, planner, redactor, report, clean_business(file.business_name) if file.business_name else "")
            except RedactionCancelled:   # stopped in the middle of a file: nothing of it was saved, it is done next time
                report.stopped = True
                return report
            records(outcome)
            if options.on_file is not None:
                options.on_file(outcome)
        say(ExportProgress("Finished", len(files), len(files)))
        return report

    @staticmethod
    def _records(request: ExportRequest, folder: str, redactor: ClientRedactor | None, options: ClientRunOptions) -> Callable[[FileOutcome], None]:
        """The records every download keeps in the client's folder, single or bulk, so the folder looks the same either way:
        `file_map.json` in the section (metadata of each file) and `downloaded_files.json` (ids already handled; see state_files.py).
        Files saved with redaction switched off are in the map but NOT in the ledger: a later bulk download must still redact them."""
        ledger = ClientLedger(client_root(request.destination, folder))   # raises StateFileError when the existing ledger is damaged: before anything is downloaded

        def record(outcome: FileOutcome) -> None:
            if outcome.status == FAILED:
                return
            SectionFileMap.record(outcome)   # the map first: the ledger is what says "done", so a crash between the two just repeats this file
            if redactor is not None:
                ledger.record(outcome, options.pass_number)
        return record

    def _require_redaction(self, request: ExportRequest) -> None:
        if request.redact and self._redaction is None:
            raise RedactionUnavailableError("Redaction is on but no redaction service is configured")

    def _wanted_files(self, client: Client, request: ExportRequest, say: ProgressCallback, skip_ids: frozenset[int],
                      should_stop: Callable[[], bool] | None = None) -> tuple[list[ClientFile], int]:
        files: list[ClientFile] = []
        skipped = 0
        for category in Category:
            for upload_type in UploadType:
                if category in request.categories and upload_type in request.upload_types:
                    if should_stop is not None and should_stop():
                        raise _StopRequested
                    say(ExportProgress(f"Listing {category.value} / {upload_type.value}"))
                    for file in self._documents.list_files(client, category, upload_type):
                        if not self._year_wanted(request, file):
                            continue
                        if file.id in skip_ids:
                            skipped += 1
                        else:
                            files.append(file)
        return files, skipped

    @staticmethod
    def _year_wanted(request: ExportRequest, file: ClientFile) -> bool:
        if request.years:
            return file.year in request.years
        return request.year is None or file.year == request.year

    def _handle(self, file: ClientFile, planner: FilePathPlanner, redactor: ClientRedactor | None, report: ExportReport, safe_business: str) -> FileOutcome:
        safe_name = redactor.redact_name(file.name) if redactor else file.name
        try:
            if redactor is None:   # redaction switched off (TUI only): everything is saved as it is, in an `unredacted` folder
                destination = planner.path_for(file, redacted=False)
                self._documents.download(file, destination)
                report.saved.append(SavedFile(destination, file.name, safe_name, redacted=False))
                return FileOutcome(file, UNREDACTED, destination, safe_name, safe_business, "redaction was switched off")
            # The original goes to a private temporary folder first, and is deleted afterwards.
            with tempfile.TemporaryDirectory(prefix="awstui_") as private:
                original = Path(private) / f"{file.id}{Path(file.name).suffix}"
                self._documents.download(file, original)
                try:
                    result = redactor.redact(original, planner.path_for(file, redacted=True))
                except CannotRedact as error:
                    kept = self._keep_unredacted(original, planner.path_for(file, redacted=False), report)
                    report.unredactable.append(UnredactedFile(file, str(error), safe_name, kept))
                    return FileOutcome(file, UNREDACTED, kept, safe_name, safe_business, str(error))
            report.saved.append(SavedFile(result.path, file.name, safe_name, result.counts))
            return FileOutcome(file, REDACTED, result.path, safe_name, safe_business, redactions=result.counts)
        except ApiError as error:
            connection = isinstance(error, ConnectionFailedError)
            report.failures.append(FileFailure(file, str(error), safe_name, connection))
            return FileOutcome(file, FAILED, None, safe_name, safe_business, str(error), connection_failed=connection)
        except OSError as error:
            reason = f"could not save the file ({error.strerror or type(error).__name__})"
            report.failures.append(FileFailure(file, reason, safe_name))
            return FileOutcome(file, FAILED, None, safe_name, safe_business, reason)

    @staticmethod
    def _keep_unredacted(original: Path, destination: Path, report: ExportReport) -> Path:
        """Keep the raw file for manual redaction, readable by the owner only (permission bits, or on Windows an access list)."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        folder_private = make_private(destination.parent, is_dir=True)
        shutil.copyfile(original, destination)
        file_private = make_private(destination, is_dir=False)
        if not (folder_private and file_private) and PRIVATE_WARNING not in report.warnings:
            report.warnings.append(PRIVATE_WARNING)
        return destination
