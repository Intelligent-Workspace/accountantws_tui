"""Everything that differs between macOS, Linux and Windows, in one place (standard library only).

The rest of the code never checks the operating system itself. The functions take the operating system, the environment and
the commands they run as arguments (with the real ones as defaults), so each branch is tested on any machine."""
from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

TESSERACT_ENV = "TESSERACT_CMD"

# Windows device names cannot be used as a file or folder name, with or without an extension ("CON", "con.pdf", "NUL.tar.gz").
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
WINDOWS_MAX_PATH = 240   # Windows refuses paths of 260 characters (unless long paths are switched on); stay below it
MAX_COMPONENT = 120      # one file or folder name: far below the 255 limit of every file system, and keeps paths short


def is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "win32"


# ------------------------------------------------------------------------------------------------ private files and folders
def make_private(path: Path, *, is_dir: bool, platform: str | None = None, env: Mapping[str, str] | None = None,
                 run: Callable[..., object] = subprocess.run) -> bool:
    """Restrict a file or folder to the current user. True when it worked.

    macOS and Linux: the owner-only permission bits (0700 folder, 0600 file). Windows has no such bits: `chmod` there only
    toggles read-only, so the access list is replaced instead (`icacls`: no inherited rights, full control for this user only)."""
    if not is_windows(platform):
        try:
            os.chmod(path, 0o700 if is_dir else 0o600)
        except OSError:
            return False
        return True
    environment = os.environ if env is None else env
    user = environment.get("USERNAME") or getpass.getuser()
    domain = environment.get("USERDOMAIN")
    account = f"{domain}\\{user}" if domain else user
    rights = "(OI)(CI)F" if is_dir else "F"   # object and container inherit: everything created inside the folder is private too
    try:
        run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{account}:{rights}"], check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


# ------------------------------------------------------------------------------------------------ Tesseract (OCR)
def find_tesseract(env: Mapping[str, str] | None = None, platform: str | None = None,
                   which: Callable[[str], str | None] = shutil.which, exists: Callable[[str], bool] = os.path.exists) -> str | None:
    """The tesseract program: the TESSERACT_CMD variable, else the PATH, else where its installer puts it (the Windows
    installer does not add itself to the PATH, and a program started from a desktop icon may not see Homebrew's)."""
    environment = os.environ if env is None else env
    chosen = environment.get(TESSERACT_ENV, "").strip().strip('"')
    if chosen:
        return chosen if exists(chosen) else None   # the person said where it is: do not quietly use another one
    on_path = which("tesseract")
    if on_path:
        return on_path
    if is_windows(platform):
        roots = [environment.get(name, "") for name in ("ProgramFiles", "ProgramFiles(x86)")]
        candidates = [str(Path(root) / "Tesseract-OCR" / "tesseract.exe") for root in roots if root]
        if environment.get("LOCALAPPDATA"):
            candidates.append(str(Path(environment["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
        candidates += [r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]
    else:
        candidates = ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract"]
    return next((candidate for candidate in candidates if exists(candidate)), None)


# ------------------------------------------------------------------------------------------------ opening a folder
def open_folder(path: Path, platform: str | None = None, popen: Callable[..., object] = subprocess.Popen,
                startfile: Callable[[str], object] | None = None) -> None:
    """Show a folder in the file manager. Raises OSError when it cannot (the caller tells the person)."""
    system = platform or sys.platform
    if system == "win32":
        opener = startfile or getattr(os, "startfile", None)   # os.startfile exists on Windows only
        if opener is None:
            raise OSError("cannot open folders on this system")
        opener(str(path))
    elif system == "darwin":
        popen(["open", str(path)])
    else:
        popen(["xdg-open", str(path)])


# ------------------------------------------------------------------------------------------------ the system clipboard
def _clipboard_commands(platform: str | None, which: Callable[[str], str | None]) -> tuple[list[str] | None, list[str] | None]:
    """(command that copies stdin to the clipboard, command that prints the clipboard) for this system, or None where there is no tool."""
    system = platform or sys.platform
    if system == "darwin":
        return ["pbcopy"], ["pbpaste"]
    if system == "win32":
        return ["clip"], ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"]
    for copy, paste in ((["wl-copy"], ["wl-paste", "--no-newline"]), (["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-o"]),
                        (["xsel", "--clipboard", "--input"], ["xsel", "--clipboard", "--output"])):
        if which(copy[0]):
            return copy, paste
    return None, None


def copy_to_system_clipboard(text: str, platform: str | None = None, which: Callable[[str], str | None] = shutil.which,
                             run: Callable[..., object] = subprocess.run) -> bool:
    """Put text on the system clipboard with the system's own tool. True when it worked. (A terminal's own clipboard escape code is not
    understood by every terminal, for example not by macOS Terminal, so the app uses this as well.)"""
    command, _ = _clipboard_commands(platform, which)
    if command is None:
        return False
    # Windows `clip` reads the console code page unless the input is UTF-16 with a byte order mark: names with accents would be damaged.
    data = ("\ufeff" + text).encode("utf-16-le") if is_windows(platform) else text.encode("utf-8")
    try:
        run(command, input=data, check=True, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def read_system_clipboard(platform: str | None = None, which: Callable[[str], str | None] = shutil.which,
                          run: Callable[..., object] = subprocess.run) -> str | None:
    """The text on the system clipboard, or None when it cannot be read (no tool, or an empty or non-text clipboard)."""
    _, command = _clipboard_commands(platform, which)
    if command is None:
        return None
    try:
        result = run(command, check=True, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    output = getattr(result, "stdout", None)
    if not isinstance(output, bytes):
        return None
    text = output.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text.removesuffix("\n") if is_windows(platform) else text   # PowerShell adds a final line break


# ------------------------------------------------------------------------------------------------ file names
def is_reserved_windows_name(name: str) -> bool:
    return name.split(".", 1)[0].strip().casefold() in _WINDOWS_RESERVED


def shorten_name(name: str, limit: int) -> str:
    """Cut a file name to `limit` characters, keeping its extension."""
    if len(name) <= limit:
        return name
    suffix = Path(name).suffix
    if not 0 < len(suffix) <= 12:
        return name[:limit].rstrip(" .")
    return name[: max(1, limit - len(suffix))].rstrip(" .") + suffix


def path_limit(platform: str | None = None) -> int | None:
    """The longest whole path to produce, or None when the system has no practical limit."""
    return WINDOWS_MAX_PATH if is_windows(platform) else None

