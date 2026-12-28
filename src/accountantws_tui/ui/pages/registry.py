"""The list of pages, in sidebar order. Add new features here."""
from __future__ import annotations

from .base import PageSpec
from .export_page import ExportFilesPage
from .find_client_page import FindClientPage


def default_pages() -> list[PageSpec]:
    return [PageSpec.of(ExportFilesPage), PageSpec.of(FindClientPage)]
