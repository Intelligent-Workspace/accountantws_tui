from __future__ import annotations

from pathlib import Path

from textual.app import App

from .api import ApiSession
from .config import DEFAULT_PATH, Settings
from .services import Services
from .ui.login_screen import LoginScreen
from .ui.main_screen import MainScreen
from .ui.pages import PageSpec, default_pages

STYLES = """
#form { padding: 1 2; height: auto; }
#sidebar { width: 28; border-right: solid $primary; }
.page { padding: 1 2; height: 1fr; overflow-y: auto; }
.checks { height: auto; }
.hidden { display: none; }
#progress { margin: 1 0; }
#status { color: $text-muted; }
#result { margin-top: 1; padding: 0 1; height: auto; }
#result.ok { color: $success; border-left: thick $success; }
#result.warning { color: $warning; border-left: thick $warning; }
#result.error { color: $error; border-left: thick $error; }
"""


class AccountantWsApp(App):
    TITLE = "AccountantWS tools"
    CSS = STYLES

    def __init__(self, settings: Settings | None = None, settings_path: Path = DEFAULT_PATH, pages: list[PageSpec] | None = None):
        super().__init__()
        self._settings_path = settings_path
        self._settings = settings or Settings.load(settings_path)
        self._pages = pages if pages is not None else default_pages()
        self._session: ApiSession | None = None

    def on_mount(self) -> None:
        self.push_screen(LoginScreen(self._settings))

    def logged_in(self, session: ApiSession) -> None:
        """Called by the login screen. This is the one place the object graph is wired together."""
        self._session = session
        self._settings.save(self._settings_path)
        self.switch_screen(MainScreen(Services.build(session, self._settings, self._settings_path.parent), self._pages))

    def action_logout(self) -> None:
        self._close_session()
        self.switch_screen(LoginScreen(self._settings))

    def on_unmount(self) -> None:
        self._close_session()
        self._settings.save(self._settings_path)

    def _close_session(self) -> None:
        if self._session:
            self._session.close()
            self._session = None
