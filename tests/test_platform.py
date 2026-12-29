"""What differs between macOS, Linux and Windows. The operating system and the commands are passed in, so every branch runs on any machine."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from accountantws_tui.api import Category, ClientFile, UploadType
from accountantws_tui.domain.paths import FilePathPlanner, safe_part
from accountantws_tui.platform_support import (WINDOWS_MAX_PATH, find_tesseract, is_reserved_windows_name, make_private, open_folder, path_limit,
                                               shorten_name)


# ------------------------------------------------------------------------------------------------ 1. Tesseract
def exists_in(*paths):
    return lambda candidate: candidate in paths


def test_the_variable_wins_and_a_wrong_one_is_not_quietly_replaced():
    env = {"TESSERACT_CMD": r'"D:\tools\tesseract.exe"'}
    assert find_tesseract(env, "win32", which=lambda n: "C:/path/tesseract", exists=exists_in(r"D:\tools\tesseract.exe")) == r"D:\tools\tesseract.exe"
    assert find_tesseract(env, "win32", which=lambda n: "C:/path/tesseract", exists=exists_in()) is None


def test_the_path_comes_next():
    assert find_tesseract({}, "linux", which=lambda n: "/usr/bin/tesseract", exists=exists_in()) == "/usr/bin/tesseract"


def test_on_windows_the_installers_folders_are_tried_because_the_installer_does_not_use_the_path():
    exe = str(Path("C:/Program Files") / "Tesseract-OCR" / "tesseract.exe")
    env = {"ProgramFiles": "C:/Program Files", "LOCALAPPDATA": "C:/Users/me/AppData/Local"}
    assert find_tesseract(env, "win32", which=lambda n: None, exists=exists_in(exe)) == exe
    per_user = str(Path("C:/Users/me/AppData/Local") / "Programs" / "Tesseract-OCR" / "tesseract.exe")
    assert find_tesseract(env, "win32", which=lambda n: None, exists=exists_in(per_user)) == per_user
    assert find_tesseract(env, "win32", which=lambda n: None, exists=exists_in()) is None


def test_on_mac_and_linux_the_usual_install_folders_are_tried():
    assert find_tesseract({}, "darwin", which=lambda n: None, exists=exists_in("/opt/homebrew/bin/tesseract")) == "/opt/homebrew/bin/tesseract"
    assert find_tesseract({}, "linux", which=lambda n: None, exists=exists_in()) is None


def test_the_ocr_engine_uses_what_it_found_and_says_how_to_fix_a_missing_tesseract(monkeypatch):
    import pytesseract
    from PIL import Image
    from accountantws_tui.domain.redaction.files.base import CannotRedact
    from accountantws_tui.domain.redaction.ocr import OcrEngine
    monkeypatch.setattr(pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    OcrEngine(command=r"D:\tools\tesseract.exe")
    assert pytesseract.pytesseract.tesseract_cmd == r"D:\tools\tesseract.exe"

    def missing(*args, **kwargs):
        raise pytesseract.TesseractNotFoundError()
    monkeypatch.setattr(pytesseract, "image_to_data", missing)
    with pytest.raises(CannotRedact, match="TESSERACT_CMD"):        # the file is kept for a person, with the way to fix it
        OcrEngine(command="x").read(Image.new("RGB", (10, 10)))


# ------------------------------------------------------------------------------------------------ 2. open a folder
def test_each_system_opens_a_folder_its_own_way():
    calls = []
    open_folder(Path("/tmp/x"), "darwin", popen=lambda args: calls.append(args))
    open_folder(Path("/tmp/x"), "linux", popen=lambda args: calls.append(args))
    open_folder(Path("C:/x"), "win32", startfile=lambda path: calls.append(["startfile", path]))
    assert calls == [["open", "/tmp/x"], ["xdg-open", "/tmp/x"], ["startfile", str(Path("C:/x"))]]


def test_a_missing_opener_is_an_oserror_for_the_caller_to_report():
    def no_xdg(args):
        raise FileNotFoundError(2, "No such file or directory", "xdg-open")
    with pytest.raises(OSError):
        open_folder(Path("/tmp/x"), "linux", popen=no_xdg)
    if not hasattr(os, "startfile"):
        with pytest.raises(OSError):
            open_folder(Path("C:/x"), "win32")


# ------------------------------------------------------------------------------------------------ 3. private files and folders
@pytest.mark.skipif(sys.platform == "win32", reason="permission bits do not exist on Windows")
def test_on_posix_a_folder_is_0700_and_a_file_0600(tmp_path):
    folder, file = tmp_path / "d", tmp_path / "f"
    folder.mkdir(); file.write_text("x")
    assert make_private(folder, is_dir=True) and make_private(file, is_dir=False)
    assert (folder.stat().st_mode & 0o777, file.stat().st_mode & 0o777) == (0o700, 0o600)


def test_a_failed_chmod_is_reported_as_false_not_raised(tmp_path):
    assert make_private(tmp_path / "missing", is_dir=False, platform="linux") is False


def test_on_windows_the_access_list_is_replaced_with_only_this_user():
    seen = []
    env = {"USERNAME": "pat", "USERDOMAIN": "FIRM"}
    run = lambda command, **kwargs: seen.append((command, kwargs))
    assert make_private(Path("C:/data/unredacted"), is_dir=True, platform="win32", env=env, run=run)
    assert make_private(Path("C:/data/unredacted/a.pdf"), is_dir=False, platform="win32", env=env, run=run)
    folder_cmd, file_cmd = seen[0][0], seen[1][0]
    assert folder_cmd == ["icacls", str(Path("C:/data/unredacted")), "/inheritance:r", "/grant:r", "FIRM\\pat:(OI)(CI)F"]   # inherited rights removed, new files inherit
    assert file_cmd[-1] == "FIRM\\pat:F" and seen[0][1]["check"] is True


@pytest.mark.parametrize("error", [subprocess.CalledProcessError(5, "icacls"), FileNotFoundError("icacls")])
def test_when_icacls_fails_it_is_false_not_a_crash(error):
    def broken(command, **kwargs):
        raise error
    assert make_private(Path("C:/x"), is_dir=True, platform="win32", env={"USERNAME": "pat"}, run=broken) is False


# ------------------------------------------------------------------------------------------------ 4. file names and long paths
@pytest.mark.parametrize("name", ["CON", "con.pdf", "NUL.tar.gz", "com1", "LPT9.txt", "Aux", "prn.docx"])
def test_windows_device_names_are_prefixed_on_every_system(name):
    assert is_reserved_windows_name(name) and safe_part(name) == "_" + name


@pytest.mark.parametrize("name", ["console.pdf", "com10.pdf", "nullify.txt", "w2.pdf", "contact.docx"])
def test_ordinary_names_that_only_look_similar_are_untouched(name):
    assert not is_reserved_windows_name(name) and safe_part(name) == name


@pytest.mark.parametrize("raw,expected", [("report. ", "report"), ("name .", "name"), ("tax  ", "tax"), ("...", "unnamed"), (" .hidden", "hidden"), ("a/b:c.pdf", "b_c.pdf")])
def test_no_trailing_dots_or_spaces_which_windows_cannot_store(raw, expected):
    assert safe_part(raw) == expected


def test_a_very_long_name_is_cut_but_keeps_its_extension():
    name = "x" * 300 + ".pdf"
    cut = safe_part(name)
    assert len(cut) == 120 and cut.endswith(".pdf") and shorten_name("short.pdf", 120) == "short.pdf"


def file_named(name, file_id=1, year=2024):
    return ClientFile(file_id, 7, name, year, Category.PERSONAL, UploadType.FROM_CLIENT, "W2", "", 1, "")


def test_the_windows_limit_is_below_the_real_one_and_other_systems_have_none():
    assert path_limit("win32") == WINDOWS_MAX_PATH < 260 and path_limit("linux") is None and path_limit("darwin") is None


def test_a_path_that_is_too_long_gets_a_shorter_file_name_not_a_failure(tmp_path):
    planner = FilePathPlanner(tmp_path, "Ann Lee_7", max_path=len(str(tmp_path)) + 70)
    path = planner.path_for(file_named("a very long descriptive file name for a tax document that goes on and on.pdf"))
    assert len(str(path)) <= len(str(tmp_path)) + 70 and path.suffix == ".pdf" and path.name.startswith("a very long")


def test_two_long_names_that_become_the_same_stay_different(tmp_path):
    planner = FilePathPlanner(tmp_path, "Ann Lee_7", max_path=len(str(tmp_path)) + 70)
    long_a = "same beginning for both of these files but they end differently A.pdf"
    long_b = "same beginning for both of these files but they end differently B.pdf"
    first, second = planner.path_for(file_named(long_a, 1)), planner.path_for(file_named(long_b, 2))
    assert first != second and len(str(second)) <= len(str(tmp_path)) + 70


def test_folders_too_deep_to_fit_use_the_shortest_name_and_never_an_error(tmp_path):
    deep = FilePathPlanner(tmp_path, "Ann Lee_7", max_path=10).path_for(file_named("w2.pdf", 9))
    assert deep.name == "file_9.pdf"                      # cannot fit at all: as short as possible; saving may then fail and is reported
    unlimited = FilePathPlanner(tmp_path, "Ann Lee_7", max_path=None).path_for(file_named("n" * 100 + ".pdf"))
    assert unlimited.name == "n" * 100 + ".pdf"           # no limit on this system: nothing is cut


def test_the_id_that_keeps_two_names_apart_is_never_the_part_that_gets_cut(tmp_path):
    planner = FilePathPlanner(tmp_path, "Ann Lee_7", max_path=len(str(tmp_path)) + 70)
    names = {planner.path_for(file_named("same beginning for both of these files but they end differently.pdf", i)).name for i in range(1, 6)}
    assert len(names) == 5 and all(name.endswith(".pdf") for name in names)


# ------------------------------------------------------------------------------------------------ the warning when a file cannot be made private
def _unredactable_export(tmp_path, monkeypatch, private):
    from accountantws_tui.domain import ClientFilesExporter, ExportRequest
    from accountantws_tui.domain.redaction.files.base import CannotRedact
    from accountantws_tui.api import Client
    monkeypatch.setattr("accountantws_tui.domain.export.make_private", lambda *args, **kwargs: private)

    class Clients:
        def find_by_email(self, email): return Client(7, "Ann Lee", "ann@example.com", "Ann", "Lee")

    class Documents:
        def list_files(self, client, category, upload_type):
            return [file_named("a.doc", 1), file_named("b.doc", 2)] if (category, upload_type) == (Category.PERSONAL, UploadType.FROM_CLIENT) else []
        def download(self, file, destination): destination.write_bytes(b"raw")

    class Factory:
        def for_client(self, people, categories):
            class Redactor:
                def redact(self, source, destination): raise CannotRedact("old format")
                def redact_name(self, name): return "NAME-X"
            return Redactor()
    request = ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path)
    return ClientFilesExporter(Clients(), Documents(), Factory()).export(request)


def test_when_the_unredacted_copies_cannot_be_made_private_the_report_says_so_once(tmp_path, monkeypatch):
    report = _unredactable_export(tmp_path, monkeypatch, private=False)
    assert len(report.unredactable) == 2 and len(report.warnings) == 1 and "restrict" in report.warnings[0]     # two files, one warning


def test_no_warning_when_they_are_private(tmp_path, monkeypatch):
    assert _unredactable_export(tmp_path, monkeypatch, private=True).warnings == []


def test_the_cli_and_the_tui_show_the_warning(tmp_path, monkeypatch):
    import io, json
    import httpx
    from accountantws_tui.cli import main
    from fake_server import BASE, FakeServer, file_row
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(10, "old.doc")]
    server.blobs[10] = b"x"
    monkeypatch.setattr("accountantws_tui.domain.export.make_private", lambda *args, **kwargs: False)
    env = {"ACCOUNTANTWS_URL": BASE, "ACCOUNTANTWS_ADMIN_CODE": "3_Firm", "ACCOUNTANTWS_EMAIL": "boss@firm.com", "ACCOUNTANTWS_PASSWORD": "secret", "ACCOUNTANTWS_REDACTION_KEY": "k"}
    results = {}
    for mode, flags in (("json", ["--json"]), ("text", [])):
        out, err = io.StringIO(), io.StringIO()
        main(flags + ["export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path / mode)], env=env, stdin=io.StringIO(""), stdout=out, stderr=err,
             transport=httpx.MockTransport(server), settings_path=Path("/nonexistent/settings.json"))
        results[mode] = out.getvalue()
    assert len(json.loads(results["json"])["warnings"]) == 1
    assert "Note: Could not restrict the unredacted copies" in results["text"]


# ------------------------------------------------------------------------------------------------ the system clipboard
from accountantws_tui.platform_support import copy_to_system_clipboard, read_system_clipboard  # noqa: E402


class _Ran:
    def __init__(self, stdout=b""):
        self.calls, self.stdout = [], stdout

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return self


@pytest.mark.parametrize("platform,tool", [("darwin", "pbcopy"), ("win32", "clip")])
def test_copying_uses_the_system_tool(platform, tool):
    run = _Ran()
    assert copy_to_system_clipboard("Zoë Lee", platform, which=lambda name: None, run=run) is True
    command, kwargs = run.calls[0]
    assert command == [tool]
    assert kwargs["input"] == (("﻿Zoë Lee").encode("utf-16-le") if platform == "win32" else "Zoë Lee".encode("utf-8"))   # accents survive on Windows too


def test_on_linux_the_first_tool_that_is_installed_is_used():
    run = _Ran()
    assert copy_to_system_clipboard("x", "linux", which=lambda name: "/usr/bin/xclip" if name == "xclip" else None, run=run)
    assert run.calls[0][0] == ["xclip", "-selection", "clipboard"]
    assert read_system_clipboard("linux", which=lambda name: "/x" if name == "wl-copy" else None, run=_Ran(b"hi")) == "hi"


def test_without_any_tool_nothing_is_copied_and_nothing_is_read():
    run = _Ran()
    assert copy_to_system_clipboard("x", "linux", which=lambda name: None, run=run) is False and not run.calls
    assert read_system_clipboard("linux", which=lambda name: None, run=run) is None


def test_a_failing_tool_is_reported_not_raised():
    def broken(*args, **kwargs):
        raise OSError("no such program")
    assert copy_to_system_clipboard("x", "darwin", run=broken) is False and read_system_clipboard("darwin", run=broken) is None


def test_reading_normalises_line_breaks_and_powershells_final_one():
    assert read_system_clipboard("darwin", run=_Ran(b"a\r\nb")) == "a\nb"
    assert read_system_clipboard("win32", run=_Ran(b"a\r\nb\r\n")) == "a\nb"
    assert read_system_clipboard("darwin", run=_Ran(None)) is None
