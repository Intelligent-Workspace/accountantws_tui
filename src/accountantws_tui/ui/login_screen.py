from __future__ import annotations

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label

from ..api import ApiError, ApiSession, Credentials
from ..config import Settings


class LoginScreen(Screen):
    """Asks for server, firm code and credentials. Hands a logged-in session to the app."""

    def __init__(self, settings: Settings):
        super().__init__()
        self._settings = settings

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="form"):
            yield Label("Server URL")
            yield Input(self._settings.base_url, id="base_url")
            yield Label("Admin code")
            yield Input(self._settings.admin_code, id="admin_code")
            yield Label("Email")
            yield Input(self._settings.email, id="email")
            yield Label("Password")
            yield Input(password=True, id="password")
            yield Button("Log in", id="login", variant="primary")
            yield Label("", id="status")
        yield Footer()

    @on(Button.Pressed, "#login")
    @on(Input.Submitted)
    def submit(self) -> None:
        self.query_one("#status", Label).update("Logging in...")
        self._login(*(self.query_one(f"#{name}", Input).value.strip() for name in ("base_url", "admin_code", "email")),
                    self.query_one("#password", Input).value)

    @work(thread=True)
    def _login(self, base_url: str, admin_code: str, email: str, password: str) -> None:
        session = ApiSession(base_url)
        try:
            session.login(Credentials(admin_code, email, password))
        except ApiError as error:
            session.close()
            self.app.call_from_thread(self.query_one("#status", Label).update, f"Login failed: {error}")
        except Exception as error:  # network problems, bad URL
            session.close()
            self.app.call_from_thread(self.query_one("#status", Label).update, f"Cannot reach server: {error}")
        else:
            self._settings.base_url, self._settings.admin_code, self._settings.email = base_url, admin_code, email
            self.app.call_from_thread(self.app.logged_in, session)
