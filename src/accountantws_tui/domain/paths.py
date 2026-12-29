"""Where each downloaded file goes on disk."""
from __future__ import annotations

import re
from pathlib import Path, PurePath
from typing import Callable

from ..api import Category, ClientFile
from ..platform_support import MAX_COMPONENT, is_reserved_windows_name, path_limit, shorten_name

_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
REDACTED_FOLDER, UNREDACTED_FOLDER = "redacted", "unredacted"
UPLOAD_FOLDERS = {"fromclient": "from_client", "toclient": "to_client", "internal": "internal"}


def safe_part(text: str, fallback: str = "unnamed") -> str:
    """Make server-supplied text safe as ONE path component on every system: no separators, no '..', no trailing dot or space,
    not a Windows device name (CON, NUL, COM1...), and not longer than MAX_COMPONENT characters (the extension is kept)."""
    cleaned = _UNSAFE.sub("_", PurePath(text).name if text else "").strip(" .")
    if cleaned and is_reserved_windows_name(cleaned):
        cleaned = "_" + cleaned
    return shorten_name(cleaned, MAX_COMPONENT) or fallback


def client_folder(client_name: str, client_id: int, real_names: bool) -> str:
    """The folder's name for one client: `<name>_<id>` (real names, easy to find by hand) or `client_<id>` (safe to show an agent)."""
    return f"{client_name}_{client_id}" if real_names else f"client_{client_id}"


def client_root(destination: Path, folder: str) -> Path:
    """Where everything of one client is saved."""
    return destination / safe_part(folder, "client")


_AUTO = object()


class FilePathPlanner:
    """Lays files out as  <client>/<year>/<personal | business/<name>>/<from_client|internal>/<redacted|unredacted>/<file>.

    The last folder says what is inside: `redacted` holds files that went through redaction, `unredacted` holds files that
    could not be redacted (kept so they can be redacted by hand) or were downloaded with redaction switched off.

    Remembers what it has handed out, so two files with the same name never overwrite
    each other: the second one gets its file id added to the name.
    """

    def __init__(self, root: Path, client_folder: str, clean: Callable[[str], str] | None = None, max_path: int | None | object = _AUTO):
        self._root = client_root(root, client_folder)
        self._max_path = path_limit() if max_path is _AUTO else max_path   # Windows refuses paths of 260 characters; None: no limit
        self._used: set[Path] = set()
        self._clean = clean or (lambda text: text)   # e.g. redact personal data out of file and business names

    def reserve(self, paths) -> None:
        """Paths saved by an earlier run: a new file with the same name must not overwrite them."""
        self._used.update(Path(path) for path in paths)

    def path_for(self, file: ClientFile, redacted: bool = True) -> Path:
        folder = self._root / (str(file.year) if file.year else "no_year")
        if file.category is Category.BUSINESS:
            folder = folder / "business" / safe_part(self._clean(file.business_name), "business")
        else:
            folder = folder / "personal"
        folder = folder / UPLOAD_FOLDERS[file.upload_type.value] / (REDACTED_FOLDER if redacted else UNREDACTED_FOLDER)
        name = Path(safe_part(self._clean(file.name), f"file_{file.id}"))
        path = self._build(folder, name.stem, "", name.suffix, file)
        if path in self._used:   # same name twice: the second gets its file id added
            path = self._build(folder, name.stem, f"_{file.id}", name.suffix, file)
        self._used.add(path)
        return path

    def _build(self, folder: Path, stem: str, tag: str, suffix: str, file: ClientFile) -> Path:
        """folder / stem + tag + suffix. On Windows a path may not be longer than the limit: the BEGINNING of the stem is cut by what is
        too much, so the tag (the file id that keeps two names apart) and the extension stay. If even a short name does not fit, the
        folders are too deep: the file gets the shortest name there is, and if that still fails the save is reported as a failed file."""
        path = folder / f"{stem}{tag}{suffix}"
        if self._max_path is None or len(str(path)) <= self._max_path:
            return path
        keep = len(stem) - (len(str(path)) - self._max_path)
        if keep >= 8:
            return folder / f"{stem[:keep].rstrip(' .')}{tag}{suffix}"
        return folder / f"file_{file.id}{suffix}"
