from __future__ import annotations

import threading
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Checkbox, Input, Label, ProgressBar, RadioButton, RadioSet, Select, Static

from ...api import Category, UploadType
from ...domain import (INTERRUPTED_BY_NETWORK, BulkError, BulkProgress, BulkReport, BulkRequest, ClientSelection, SelectionMode, StateFileError, InvalidYearError, parse_years)
from ...platform_support import open_folder
from .base import Page


class BulkDownloadPage(Page):
    """Download the files of many clients. Safe to stop and start again: see domain/bulk_download.py."""

    slug = "bulk"
    title = "Bulk download"

    def compose(self) -> ComposeResult:
        yield Label("Which clients")
        with RadioSet(id="selection"):
            yield RadioButton("All active clients", True, id="all_active")
            yield RadioButton("Active clients with a business of this type", id="by_type")
        yield Select([], prompt="Choose a business type", allow_blank=True, disabled=True, id="business_type")
        yield Label("Tax years (leave empty for every year; several: 2023, 2024 or a range 2021-2024)")
        yield Input(id="bulk_year", placeholder="2024")
        with Horizontal(classes="checks"):
            yield Checkbox("Personal", True, id="bulk_personal")
            yield Checkbox("Business", True, id="bulk_business")
        with Horizontal(classes="checks"):
            yield Checkbox("Received from client", True, id="bulk_fromclient")
            yield Checkbox("Internal", True, id="bulk_internal")
            yield Checkbox("Sent to client", False, id="bulk_toclient")
        yield Checkbox("Also redact employer ID numbers (EIN)", False, id="bulk_redact_ein")
        yield Checkbox("Use each client's name for the folder and keep the original file names (easy to find; the files are still redacted)", True, id="bulk_real_names")
        yield Static("Files are always redacted. Personal data of other people (a spouse, children) is only found when named, so bulk downloads redact the client's own name.", id="bulk_note")
        yield Label("Save to (the plan and the records of what was downloaded are kept in this folder; use a new folder for a fresh download)")
        yield Input(self.services.settings.download_dir, id="bulk_destination")
        with Horizontal(classes="checks"):
            yield Button("Preview", id="bulk_preview")
            yield Button("Start / continue", id="bulk_start", variant="primary")
            yield Button("Stop", id="bulk_stop", disabled=True)
        yield Static("", id="status")
        yield ProgressBar(id="progress", show_eta=False)
        yield Static("", id="result")
        yield Button("Open folder", id="open_folder", classes="hidden")
        yield Button("Copy the result text", id="copy_result", classes="hidden")

    def on_mount(self) -> None:
        self.query_one("#progress").add_class("hidden")
        self._last_folder: Path | None = None
        self._result_text = ""
        self._stop = threading.Event()
        self._types_loaded = False

    def on_show(self) -> None:
        if not self._types_loaded:
            self._types_loaded = True
            self._load_business_types()

    # ---------------------------------------------------------------- choosing the clients
    @on(RadioSet.Changed, "#selection")
    def selection_changed(self, event: RadioSet.Changed) -> None:
        self.query_one("#business_type", Select).disabled = event.pressed.id != "by_type"

    @work(thread=True)
    def _load_business_types(self) -> None:
        try:
            types = self.services.bulk.business_types()
        except Exception as error:
            self._types_loaded = False   # try again next time the page is shown
            self.app.call_from_thread(self._show_result, f"Could not load the business types: {error}", "warning")
        else:
            self.app.call_from_thread(self._show_business_types, types)

    def _show_business_types(self, types: list[str]) -> None:
        self.query_one("#business_type", Select).set_options([(name, name) for name in types])

    # ---------------------------------------------------------------- actions
    @on(Button.Pressed, "#bulk_preview")
    def preview(self) -> None:
        request = self._read_request()
        if request is not None:
            self._enter_running_state(preview=True)
            self._preview(request)

    @on(Button.Pressed, "#bulk_start")
    def start(self) -> None:
        request = self._read_request()
        if request is None:
            return
        self.services.settings.download_dir = str(request.destination)
        self._stop.clear()
        self._enter_running_state()
        self._run(request)

    @on(Button.Pressed, "#bulk_stop")
    def stop(self) -> None:
        self._stop.set()
        self.query_one("#bulk_stop", Button).disabled = True
        self.query_one("#status", Static).update("Stopping: waiting for the current step to end (a page of a large scan, or a slow connection, can take up to a minute). "
                                                 "Nothing is lost: continue later with Start / continue.")

    @on(Button.Pressed, "#open_folder")
    def open_folder(self) -> None:
        if self._last_folder is not None:
            try:
                open_folder(self._last_folder)
            except OSError as error:
                self.app.notify(f"Could not open the folder: {error.strerror or error}. It is at {self._last_folder}", title="Open folder", severity="warning", timeout=15)

    def _read_request(self) -> BulkRequest | None:
        year = self.query_one("#bulk_year", Input).value.strip()
        categories = frozenset(c for c in Category if self.query_one(f"#bulk_{c.value}", Checkbox).value)
        upload_types = frozenset(u for u in UploadType if self.query_one(f"#bulk_{u.value}", Checkbox).value)
        destination = self.query_one("#bulk_destination", Input).value.strip()
        try:
            years = parse_years([year])
        except InvalidYearError as error:
            self._show_result(f"{str(error)[0].upper()}{str(error)[1:]}.", "warning")
            return None
        if not categories or not upload_types or not destination:
            self._show_result("Enter a folder, and tick at least one category and one kind of file.", "warning")
            return None
        if self.query_one("#by_type", RadioButton).value:
            business_type = self.query_one("#business_type", Select)
            if business_type.is_blank():
                self._show_result("Choose a business type, or choose all active clients.", "warning")
                return None
            selection = ClientSelection(SelectionMode.BUSINESS_TYPE, str(business_type.value))
        else:
            selection = ClientSelection(SelectionMode.ALL_ACTIVE)
        return BulkRequest(selection, Path(destination).expanduser(), years, categories, upload_types,
                           redact_ein=self.query_one("#bulk_redact_ein", Checkbox).value,
                           real_names=self.query_one("#bulk_real_names", Checkbox).value)

    # ---------------------------------------------------------------- work
    @work(thread=True)
    def _preview(self, request: BulkRequest) -> None:
        try:
            preview = self.services.bulk.preview(request)
        except Exception as error:
            self.app.call_from_thread(self._finish_with_message, self._explain(error), "warning")
        else:
            text = f"{preview.clients} client(s) would be downloaded" + (f". An unfinished download in this folder would be continued: {preview.remaining} client(s) left." if preview.resuming
                                                                         else ". Nothing has been downloaded.")
            self.app.call_from_thread(self._finish_with_message, text, "information")

    @work(thread=True)
    def _run(self, request: BulkRequest) -> None:
        try:
            report = self.services.bulk.run(request, lambda update: self.app.call_from_thread(self._show_progress, update), self._stop.is_set)
        except Exception as error:
            self.app.call_from_thread(self._finish_with_message, self._explain(error), "error" if not isinstance(error, (BulkError, StateFileError)) else "warning")
        else:
            self.app.call_from_thread(self._finish_with_report, report, request)

    @staticmethod
    def _explain(error: Exception) -> str:
        return str(error) if isinstance(error, (BulkError, StateFileError)) else f"Failed: {error}"

    # --------------------------------------------------------- presentation
    def _enter_running_state(self, preview: bool = False) -> None:
        for button in ("#bulk_start", "#bulk_preview"):
            self.query_one(button, Button).disabled = True
        self.query_one("#bulk_stop", Button).disabled = preview
        self.query_one("#open_folder").add_class("hidden")
        self.query_one("#progress").remove_class("hidden")
        self.query_one("#progress", ProgressBar).update(total=None, progress=0)
        self.query_one("#status", Static).update("Looking up the clients" if preview else "Starting")
        self._show_result("", "information")

    def _show_progress(self, update: BulkProgress) -> None:
        where = f"Client {update.client_position} of {update.client_total} ({update.folder}): " if update.client_total else ""
        files = f" [{update.files_done}/{update.files_total}]" if update.files_total else ""
        stopping = "Stopping, finishing: " if self._stop.is_set() else ""
        self.query_one("#status", Static).update(f"{stopping}{where}{update.message}{files}")
        self.query_one("#progress", ProgressBar).update(total=update.client_total or None, progress=update.clients_done)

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
        for button in ("#bulk_start", "#bulk_preview"):
            self.query_one(button, Button).disabled = False
        self.query_one("#bulk_stop", Button).disabled = True
        self.query_one("#status", Static).update("")
        self.query_one("#progress").add_class("hidden")

    def _finish_with_message(self, text: str, severity: str) -> None:
        self._leave_running_state()
        self._show_result(text, severity)
        self.app.notify(text, title="Bulk download", severity=severity, timeout=10)
        self.app.bell()

    def _finish_with_report(self, report: BulkReport, request: BulkRequest) -> None:
        self._leave_running_state()
        lines = [f"{report.clients_done} of {report.clients_total} client(s) done in {report.destination}",
                 f"{report.files_redacted} file(s) redacted this time, {report.files_already_handled} already downloaded earlier."]
        if report.interrupted == INTERRUPTED_BY_NETWORK:
            lines.append("The network went away, so the download stopped. Press Start / continue with the same options to carry on where it stopped.")
        elif report.interrupted:
            lines.append("Stopped. Press Start / continue with the same options to carry on.")
        if report.failed_clients:
            lines.append(f"{len(report.failed_clients)} client(s) had problems (they are tried again next time):")
            lines += [f"  - {folder}: {reason}" for _client_id, folder, reason in report.failed_clients]
        if report.unredacted_paths:
            lines.append(f"{len(report.unredacted_paths)} file(s) could NOT be redacted. They were saved UNREDACTED in 'unredacted' folders so you can redact them by hand:")
            lines += [f"  - {path}" for path in report.unredacted_paths]
        severity = "error" if report.unredacted_paths or report.interrupted == INTERRUPTED_BY_NETWORK else "warning" if report.failed_clients or report.interrupted else "information"
        self._show_result("\n".join(lines), severity)
        headline = f"{report.clients_done}/{report.clients_total} clients done" + (", stopped" if report.interrupted else "") + (f", {len(report.unredacted_paths)} NOT redacted" if report.unredacted_paths else "")
        self.app.notify(headline, title="Bulk download finished", severity=severity, timeout=20 if severity == "error" else 15)
        self._last_folder = request.destination
        self.query_one("#open_folder").remove_class("hidden")
        self.app.bell()
