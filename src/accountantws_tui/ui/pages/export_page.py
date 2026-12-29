from __future__ import annotations

from datetime import date
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Checkbox, Input, Label, ProgressBar, Static

from ...api import Category, UploadType
from ...platform_support import open_folder
from ...domain import ClientNotFoundError, ExportProgress, ExportReport, ExportRequest, InvalidNameError, parse_extra_names
from .base import Page


class ExportFilesPage(Page):
    """Download a client's files for one year."""

    slug = "export"
    title = "Download client files"

    def compose(self) -> ComposeResult:
        yield Label("Client email")
        yield Input(id="email", placeholder="client@example.com")
        yield Label("Tax year")
        yield Input(str(date.today().year - 1), id="year")
        with Horizontal(classes="checks"):
            yield Checkbox("Personal", True, id="personal")
            yield Checkbox("Business", True, id="business")
        with Horizontal(classes="checks"):
            yield Checkbox("Received from client", True, id="fromclient")
            yield Checkbox("Internal", True, id="internal")
            yield Checkbox("Sent to client", False, id="toclient")
        yield Checkbox("Redact personal information (recommended)", True, id="redact")
        yield Checkbox("Also redact employer ID numbers (EIN)", False, id="redact_ein")
        yield Checkbox("Use the client's name for the folder and keep the original file names (easy to find; the files are still redacted)", True, id="real_names")
        yield Label("Also redact these names (optional: a spouse, children... separate with ;)")
        yield Input(id="extra_names", placeholder="Maria Lopez; Lopez, Carlos; Sofia")
        yield Static("", id="redact_warning")
        yield Label("Save to")
        yield Input(self.services.settings.download_dir, id="destination")
        yield Button("Download", id="download", variant="primary")
        yield Static("", id="status")
        yield ProgressBar(id="progress", show_eta=False)
        yield Static("", id="result")
        yield Button("Open folder", id="open_folder", classes="hidden")
        yield Button("Copy the result text", id="copy_result", classes="hidden")

    @on(Checkbox.Changed, "#redact")
    def redaction_toggled(self, event: Checkbox.Changed) -> None:
        # The choice is never saved: redaction is on again every time the app starts.
        warning = self.query_one("#redact_warning", Static)
        warning.update("" if event.value else "WARNING: files will be saved WITHOUT redaction and will contain personal information.")
        self.query_one("#redact_ein").disabled = not event.value
        self.query_one("#extra_names").disabled = not event.value   # the names are only used for redaction
        self.query_one("#real_names").disabled = not event.value    # with redaction off the real names are always used

    def on_mount(self) -> None:
        self.query_one("#progress").add_class("hidden")
        self._last_folder: Path | None = None
        self._result_text = ""

    # ---------------------------------------------------------------- actions
    @on(Button.Pressed, "#download")
    def start(self) -> None:
        request = self._read_request()
        if request is None:
            return
        self.services.settings.download_dir = str(request.destination)
        self._enter_running_state()
        self._run(request)

    @on(Button.Pressed, "#open_folder")
    def open_folder(self) -> None:
        if self._last_folder is not None:
            try:
                open_folder(self._last_folder)
            except OSError as error:   # no file manager here (a server, a bare container...): say so instead of crashing the app
                self.app.notify(f"Could not open the folder: {error.strerror or error}. It is at {self._last_folder}", title="Open folder", severity="warning", timeout=15)

    def _read_request(self) -> ExportRequest | None:
        email = self.query_one("#email", Input).value.strip()
        year = self.query_one("#year", Input).value.strip()
        categories = frozenset(c for c in Category if self.query_one(f"#{c.value}", Checkbox).value)
        upload_types = frozenset(u for u in UploadType if self.query_one(f"#{u.value}", Checkbox).value)
        if not email or not year.isdigit() or not categories or not upload_types:
            self._show_result("Enter an email and a numeric year, and tick at least one category and one kind of file.", "warning")
            return None
        redact = self.query_one("#redact", Checkbox).value
        try:   # like the client's own name, these are never saved: the field is empty again every time the app starts
            extra_names = parse_extra_names([self.query_one("#extra_names", Input).value]) if redact else ()
        except InvalidNameError as error:
            self._show_result(f"{str(error)[0].upper()}{str(error)[1:]}. Fix the names under \"Also redact these names\".", "warning")
            return None
        return ExportRequest(email, int(year), categories, upload_types, Path(self.query_one("#destination", Input).value).expanduser(),
                             redact=redact, redact_ein=self.query_one("#redact_ein", Checkbox).value, extra_names=extra_names,
                             real_names=self.query_one("#real_names", Checkbox).value)

    # ---------------------------------------------------------------- work
    @work(thread=True)
    def _run(self, request: ExportRequest) -> None:
        try:
            report = self.services.exporter.export(request, lambda update: self.app.call_from_thread(self._show_progress, update))
        except ClientNotFoundError as error:
            self.app.call_from_thread(self._finish_with_message, str(error), "warning")
        except Exception as error:
            self.app.call_from_thread(self._finish_with_message, f"Failed: {error}", "error")
        else:
            self.app.call_from_thread(self._finish_with_report, report, request)

    # --------------------------------------------------------- presentation
    def _enter_running_state(self) -> None:
        self.query_one("#download", Button).disabled = True
        self.query_one("#open_folder").add_class("hidden")
        self.query_one("#progress").remove_class("hidden")
        self.query_one("#progress", ProgressBar).update(total=None, progress=0)
        self.call_after_refresh(self.query_one("#progress").scroll_visible)
        self._show_result("", "information")

    def _show_progress(self, update: ExportProgress) -> None:
        self.query_one("#status", Static).update(update.message)
        self.query_one("#progress", ProgressBar).update(total=update.total, progress=update.completed)

    @on(Button.Pressed, "#copy_result")
    def copy_result(self) -> None:
        self.app.copy_to_clipboard(self._result_text)
        self.app.notify("The result text is on the clipboard.", title="Copied", timeout=4)

    def _show_result(self, text: str, severity: str) -> None:
        self._result_text = text
        self.query_one("#copy_result").set_class(not text, "hidden")   # only when there is something to copy
        result = self.query_one("#result", Static)
        result.remove_class("ok", "warning", "error")
        result.add_class({"information": "ok"}.get(severity, severity))
        result.update(text)
        if text:
            self.call_after_refresh(result.scroll_visible)

    def _leave_running_state(self) -> None:
        self.query_one("#download", Button).disabled = False
        self.query_one("#status", Static).update("")
        self.query_one("#progress").add_class("hidden")

    def _finish_with_message(self, text: str, severity: str) -> None:
        self._leave_running_state()
        self._show_result(text, severity)
        self.app.notify(text, title="Download not completed", severity=severity, timeout=10)
        self.app.bell()

    def _finish_with_report(self, report: ExportReport, request: ExportRequest) -> None:
        self._leave_running_state()
        ok, failed, blocked = len(report.saved), len(report.failures), len(report.unredactable)
        if ok == 0 and failed == 0 and blocked == 0:
            self._show_result(f"No files found for {report.client.full_name} in {request.year} with these options.", "warning")
            self.app.notify("No matching files found", title="Nothing to download", severity="warning", timeout=10)
            self.app.bell()
            return
        kind = "redacted file(s)" if report.redaction_enabled else "file(s) WITHOUT redaction (in the 'unredacted' folders)"
        lines = [f"Saved {ok} {kind} for {report.client.full_name} to {request.destination}"]
        lines += [f"Note: {warning}" for warning in report.warnings]
        if blocked:
            lines.append(f"{blocked} file(s) could NOT be redacted. They were saved UNREDACTED in 'unredacted' folders so you can redact them by hand:")
            for item in report.unredactable:
                lines += [f"  - {item.file.name}: {item.reason}", f"      {item.path}"]
        if failed:
            lines.append(f"{failed} file(s) could not be downloaded:")
            lines += [f"  - {item.file.name}: {item.reason}" for item in report.failures]
        severity = "error" if blocked else "warning" if failed or not report.redaction_enabled else "information"
        self._show_result("\n".join(lines), severity)
        headline = f"{ok} saved" + (f", {blocked} NOT redacted (see 'unredacted' folders)" if blocked else "") + (f", {failed} failed" if failed else "")
        self.app.notify(headline, title="Download finished", severity=severity if severity != "information" else "information", timeout=20 if blocked else 15)
        if ok:
            self._last_folder = request.destination
            self.query_one("#open_folder").remove_class("hidden")
        self.app.bell()
