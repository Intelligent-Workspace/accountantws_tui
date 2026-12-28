from __future__ import annotations

from textual import on, work
from textual.app import ComposeResult
from textual.widgets import Button, Input, Label, Static

from .base import Page


class FindClientPage(Page):
    """Look up a client by email."""

    slug = "find_client"
    title = "Find a client"

    def compose(self) -> ComposeResult:
        yield Label("Client email")
        yield Input(id="email", placeholder="client@example.com")
        yield Button("Find", id="find", variant="primary")
        yield Static("", id="result")

    @on(Button.Pressed, "#find")
    @on(Input.Submitted, "#email")
    def start(self) -> None:
        email = self.query_one("#email", Input).value.strip()
        if not email:
            self._show("Enter an email.", "warning")
            return
        self.query_one("#find", Button).disabled = True
        self._show("Searching...", "information")
        self._search(email)

    @work(thread=True)
    def _search(self, email: str) -> None:
        try:
            client = self.services.clients.find_by_email(email)
        except Exception as error:
            self.app.call_from_thread(self._done, f"Failed: {error}", "error")
        else:
            if client is None:
                self.app.call_from_thread(self._done, f"No client with email {email}", "warning")
            else:
                self.app.call_from_thread(self._done, f"{client.full_name} (id {client.id})\n{client.email}", "information")

    def _done(self, text: str, severity: str) -> None:
        self.query_one("#find", Button).disabled = False
        self._show(text, severity)
        self.app.notify(text.splitlines()[0], title="Find a client", severity=severity, timeout=8)

    def _show(self, text: str, severity: str) -> None:
        result = self.query_one("#result", Static)
        result.remove_class("ok", "warning", "error")
        result.add_class("ok" if severity == "information" else severity)
        result.update(text)
