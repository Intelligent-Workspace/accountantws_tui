from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import ContentSwitcher, Footer, Header, OptionList
from textual.widgets.option_list import Option

from ..services import Services
from .pages import PageSpec


class MainScreen(Screen):
    """The shell: a sidebar listing the pages, and the selected page beside it."""

    BINDINGS = [("escape", "app.logout", "Log out")]

    def __init__(self, services: Services, pages: list[PageSpec]):
        super().__init__()
        self._services = services
        self._specs = {spec.slug: spec for spec in pages}

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(*(Option(spec.title, id=spec.slug) for spec in self._specs.values()), id="sidebar")
            with ContentSwitcher(initial=next(iter(self._specs)), id="content"):
                for spec in self._specs.values():
                    yield spec.build(self._services)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#sidebar", OptionList).highlighted = 0

    @on(OptionList.OptionHighlighted, "#sidebar")
    def show_page(self, event: OptionList.OptionHighlighted) -> None:
        self.query_one("#content", ContentSwitcher).current = event.option.id
        self.query_one(f"#{event.option.id}").on_show()
