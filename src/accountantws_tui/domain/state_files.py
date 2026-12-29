"""The small JSON files a bulk download keeps in the destination folder, and how they are read and written safely.

* `bulk_run.json`       (destination root)   the plan: which clients, and how far the run got      -> RunPlan
* `downloaded_files.json` (each client folder) the ids of the files already handled               -> ClientLedger
* `file_map.json`       (each section folder: from_client, internal...) metadata per file, for agents -> SectionFileMap

All three are written atomically (a temporary file, then a rename), so a crash or a power cut never leaves a half-written file. A file
that cannot be read is never silently replaced: that would mean downloading everything again or forgetting what was done. The person
is told, and decides (move the file away to start over)."""
from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..platform_support import make_private
from .outcomes import FAILED, FileOutcome

PLAN_FILE = "bulk_run.json"
LEDGER_FILE = "downloaded_files.json"
MAP_FILE = "file_map.json"
VERSION = 1


class StateFileError(Exception):
    """A state file could not be read or written. The message names the file, never its contents (they may hold names)."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path: Path) -> dict | None:
    """The file's content, or None when it does not exist yet."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as error:
        raise StateFileError(f"{path.name} could not be read ({error.strerror or type(error).__name__}): {path}") from None
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise StateFileError(f"{path.name} is damaged or was written by another version of this app. Move it away to start over, "
                             f"or restore a copy: {path}")
    return data


def write_json(path: Path, data: dict, private: bool = False) -> None:
    """`private`: only the current user may open the file. Done on the temporary file, because the rename gives the file its permissions."""
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if private:
            make_private(temporary, is_dir=False)
        os.replace(temporary, path)   # atomic, also on Windows
    except OSError as error:
        raise StateFileError(f"{path.name} could not be saved ({error.strerror or type(error).__name__}): {path}") from None


# ------------------------------------------------------------------------------------------------ the plan
PENDING, DONE, FAILED_CLIENT = "pending", "done", "failed"


@dataclass
class PlanClient:
    id: int
    folder: str                 # the client's folder name inside the destination (decided once, when the plan is made)
    status: str = PENDING       # pending: not finished (or interrupted); done: every file handled; failed: tried, something went wrong (retried on resume)
    error: str = ""
    redacted: int = 0           # files of THIS pass, counted from the client's ledger
    unredacted: int = 0
    failed: int = 0


@dataclass
class RunPlan:
    settings: dict
    clients: list[PlanClient]
    pass_number: int = 1        # a finished plan is followed by a new pass (it looks for NEW files); an unfinished one is resumed
    created: str = field(default_factory=now)
    updated: str = field(default_factory=now)

    @property
    def unfinished(self) -> bool:
        return any(client.status != DONE for client in self.clients)

    def todo(self) -> list[PlanClient]:
        return [client for client in self.clients if client.status != DONE]

    def count(self, status: str) -> int:
        return sum(1 for client in self.clients if client.status == status)

    @classmethod
    def load(cls, path: Path) -> "RunPlan | None":
        data = read_json(path)
        if data is None:
            return None
        try:
            clients = [PlanClient(int(row["id"]), str(row["folder"]), str(row.get("status", PENDING)), str(row.get("error", "")),
                                  int(row.get("redacted", 0)), int(row.get("unredacted", 0)), int(row.get("failed", 0))) for row in data["clients"]]
            if any(client.status not in (PENDING, DONE, FAILED_CLIENT) for client in clients) or not isinstance(data["settings"], dict):
                raise ValueError
            return cls(data["settings"], clients, int(data.get("pass", 1)), str(data.get("created", "")), str(data.get("updated", "")))
        except (KeyError, TypeError, ValueError):
            raise StateFileError(f"{path.name} is damaged. Move it away to start over, or restore a copy: {path}") from None

    def save(self, path: Path) -> None:
        self.updated = now()
        write_json(path, {
            "version": VERSION,
            "about": "The plan of a bulk download. Re-run the same bulk download on this folder to continue where it stopped.",
            "pass": self.pass_number, "created": self.created, "updated": self.updated, "settings": self.settings,
            "clients": [{"id": c.id, "folder": c.folder, "status": c.status, "error": c.error,
                         "redacted": c.redacted, "unredacted": c.unredacted, "failed": c.failed} for c in self.clients],
        }, private=True)   # in real-names mode it holds client names


# ------------------------------------------------------------------------------------------------ the ledger of one client
class ClientLedger:
    """The ids of the files already handled for one client: saved redacted, or kept unredacted (they will not be tried again).
    A file that failed is not in here, so the next run tries it again. It holds no names, only ids, outcomes and relative paths."""

    def __init__(self, client_folder: Path):
        self._folder = client_folder
        self._path = client_folder / LEDGER_FILE
        data = read_json(self._path)
        self._files: dict[str, dict] = dict(data["files"]) if data and isinstance(data.get("files"), dict) else {}

    def handled_ids(self) -> frozenset[int]:
        return frozenset(int(key) for key in self._files)

    def saved_paths(self) -> tuple[Path, ...]:
        return tuple(self._folder / entry["path"] for entry in self._files.values() if entry.get("path"))

    def record(self, outcome: FileOutcome, pass_number: int) -> None:
        try:
            relative = outcome.path.relative_to(self._folder).as_posix()
        except ValueError:
            relative = str(outcome.path)
        self._files[str(outcome.file.id)] = {"status": outcome.status, "path": relative, "pass": pass_number, "at": now()}
        write_json(self._path, {"version": VERSION, "about": "File ids already downloaded for this client. Delete this file to download everything again.",
                                "files": self._files})

    def counts(self, pass_number: int) -> Counter:
        """How many files of this pass ended with each status."""
        return Counter(entry["status"] for entry in self._files.values() if entry.get("pass") == pass_number)

    def unredacted_paths(self, pass_number: int) -> list[Path]:
        return [self._folder / entry["path"] for entry in self._files.values() if entry.get("pass") == pass_number and entry.get("status") != "redacted" and entry.get("path")]


# ------------------------------------------------------------------------------------------------ the file map of one section
class SectionFileMap:
    """`file_map.json` in each section folder (`from_client`, `to_client`, `internal`): the metadata of every file saved there, so a program
    or an agent working on the files does not have to guess. It lists exactly what the file paths already show (the redacted
    business name, the redacted file name), never more."""

    ABOUT = ("Metadata of the files saved in this folder (one entry per file). `file` is relative to this folder. Files with "
             "`agent_may_read: false` could not be redacted: they are kept for a person to redact by hand. Never open them.")

    @classmethod
    def record(cls, outcome: FileOutcome) -> None:
        if outcome.status == FAILED or outcome.path is None:
            return
        section = outcome.path.parent.parent          # <section>/<redacted|unredacted>/<file>
        path = section / MAP_FILE
        data = read_json(path) or {"version": VERSION, "about": cls.ABOUT, "files": []}
        entry = cls._entry(outcome, section)
        files = [item for item in data["files"] if item.get("file_id") != entry["file_id"]] + [entry]
        data["files"] = sorted(files, key=lambda item: item["file_id"])
        write_json(path, data)

    @staticmethod
    def _entry(outcome: FileOutcome, section: Path) -> dict:
        file = outcome.file
        redacted = outcome.status == "redacted"
        entry = {
            "file": outcome.path.relative_to(section).as_posix(),
            "file_id": file.id,
            "file_type": file.document_type,             # what kind of document it is, as filed in AccountantWS (W2, 1099-INT, Bank statement...)
            "extension": outcome.path.suffix.lower(),
            "year": file.year,
            "category": file.category.value,              # personal | business
            "business_name": outcome.safe_business,       # "" for personal files
            "upload_type": file.upload_type.value,        # fromclient | toclient | internal
            "section": section.name,                      # from_client | to_client | internal
            "client_id": file.client_id,
            "version": file.version,
            "uploaded_at": file.uploaded_at,
            "redaction": "redacted" if redacted else "not_redacted",
            "agent_may_read": redacted,
        }
        if redacted:
            entry["redactions"] = {category.value: count for category, count in sorted(outcome.redactions.items(), key=lambda item: item[0].value)}
        else:
            entry["reason"] = outcome.reason
        return entry
