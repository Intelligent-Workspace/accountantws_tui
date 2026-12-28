"""Use case: download a client's files for one year, redacting personal data on the way."""
from __future__ import annotations

import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from ..api import ApiError, Category, Client, ClientFile, UploadType
from .paths import FilePathPlanner
from ..platform_support import make_private
from .names import people_from_names
from .redaction import CannotRedact, Category as PiiCategory, KnownPerson, RedactedFile, categories_for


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
    def for_client(self, known_people: tuple[KnownPerson, ...], categories: frozenset[PiiCategory]) -> ClientRedactor: ...


@dataclass(frozen=True)
class ExportRequest:
    email: str
    year: int
    categories: frozenset[Category]
    upload_types: frozenset[UploadType]
    destination: Path
    redact: bool = True        # the TUI may turn this off; the CLI never does
    redact_ein: bool = False   # employer ID numbers are only redacted when asked
    extra_names: tuple[str, ...] = ()   # more people to redact besides the client (see domain/names.py); ignored when redaction is off
    real_names: bool = False   # name the folder after the client and keep the original file names (easy to find by hand). Default: tokens, safe to show an agent


@dataclass(frozen=True)
class FileFailure:
    file: ClientFile
    reason: str
    safe_name: str = ""   # the file name with personal data redacted (for output that may be seen by others, e.g. the CLI)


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
    saved: list[SavedFile] = field(default_factory=list)
    failures: list[FileFailure] = field(default_factory=list)       # could not be downloaded
    unredactable: list[UnredactedFile] = field(default_factory=list)   # could not be redacted; saved UNREDACTED for manual redaction

    @property
    def downloaded(self) -> list[Path]:
        """Files saved in a `redacted` folder (what an agent may use)."""
        return [item.path for item in self.saved if item.redacted]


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
        if request.redact and self._redaction is None:
            raise RedactionUnavailableError("Redaction is on but no redaction service is configured")
        say(ExportProgress(f"Looking up {request.email}"))
        client = self._clients.find_by_email(request.email)
        if client is None:
            raise ClientNotFoundError(f"No client with email {request.email}")
        # the client, and the extra names the user gave (a spouse, children...): all of them are matched the same way. Invalid names raise InvalidNameError before anything is downloaded.
        extras = people_from_names(request.extra_names) if request.redact else ()
        redactor = self._redaction.for_client(known_people(client) + extras, categories_for(request.redact_ein)) if request.redact else None
        report = ExportReport(client=client, client_safe_name=redactor.redact_name(client.full_name) if redactor else client.full_name,
                              redaction_enabled=redactor is not None, redact_ein=request.redact_ein,
                              extra_names=len(extras))
        files = self._wanted_files(client, request, say)
        say(ExportProgress(f"{len(files)} file(s) to download", 0, len(files)))
        # By default the folder is `client_<id>` and file names are redacted: a client's name is personal data too, and the paths are printed by the CLI.
        # With real names (a person looking for files by hand) the folder is `<client name>_<id>` and the file names are the original ones. The CONTENT is redacted either way.
        real = request.real_names or redactor is None
        report.real_names = real
        folder = f"{client.full_name}_{client.id}" if real else f"client_{client.id}"
        planner = FilePathPlanner(request.destination, folder, clean=None if real else redactor.redact_name)
        for done, file in enumerate(files):
            shown = redactor.redact_name(file.name) if redactor else file.name   # progress may be read by others: never the raw name
            say(ExportProgress(f"{'Downloading and redacting' if redactor else 'Downloading'} {shown}", done, len(files)))
            self._handle(file, planner, redactor, report)
        say(ExportProgress("Finished", len(files), len(files)))
        return report

    def _wanted_files(self, client: Client, request: ExportRequest, say: ProgressCallback) -> list[ClientFile]:
        files: list[ClientFile] = []
        for category in Category:
            for upload_type in UploadType:
                if category in request.categories and upload_type in request.upload_types:
                    say(ExportProgress(f"Listing {category.value} / {upload_type.value}"))
                    listed = self._documents.list_files(client, category, upload_type)
                    files.extend(file for file in listed if file.year == request.year)
        return files

    def _handle(self, file: ClientFile, planner: FilePathPlanner, redactor: ClientRedactor | None, report: ExportReport) -> None:
        safe_name = redactor.redact_name(file.name) if redactor else file.name
        try:
            if redactor is None:   # redaction switched off (TUI only): everything is saved as it is, in an `unredacted` folder
                destination = planner.path_for(file, redacted=False)
                self._documents.download(file, destination)
                report.saved.append(SavedFile(destination, file.name, safe_name, redacted=False))
                return
            # The original goes to a private temporary folder first, and is deleted afterwards.
            with tempfile.TemporaryDirectory(prefix="awstui_") as private:
                original = Path(private) / f"{file.id}{Path(file.name).suffix}"
                self._documents.download(file, original)
                try:
                    result = redactor.redact(original, planner.path_for(file, redacted=True))
                except CannotRedact as error:
                    kept = self._keep_unredacted(original, planner.path_for(file, redacted=False), report)
                    report.unredactable.append(UnredactedFile(file, str(error), safe_name, kept))
                    return
            report.saved.append(SavedFile(result.path, file.name, safe_name, result.counts))
        except ApiError as error:
            report.failures.append(FileFailure(file, str(error), safe_name))
        except OSError as error:
            report.failures.append(FileFailure(file, f"could not save the file ({error.strerror or type(error).__name__})", safe_name))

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
