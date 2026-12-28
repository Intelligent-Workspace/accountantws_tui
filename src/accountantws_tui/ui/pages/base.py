"""What every page of the app has in common."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, ClassVar

from textual.containers import Vertical

from ...services import Services


class Page(Vertical):
    """One screen of functionality shown in the main area.

    To add a feature: subclass Page, set `slug` and `title`, build its widgets in
    `compose`, then list it in `ui/pages/registry.py`. Nothing else changes.
    """

    slug: ClassVar[str]
    title: ClassVar[str]

    def __init__(self, services: Services):
        super().__init__(id=self.slug, classes="page")
        self.services = services

    def on_show(self) -> None:
        """Called each time the page is brought to the front. Override if useful."""


@dataclass(frozen=True)
class PageSpec:
    slug: str
    title: str
    build: Callable[[Services], Page]

    @classmethod
    def of(cls, page_class: type[Page]) -> "PageSpec":
        return cls(page_class.slug, page_class.title, page_class)
