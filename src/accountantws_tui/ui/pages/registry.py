"""The list of pages, in sidebar order. Add new features here."""
from __future__ import annotations

from .base import PageSpec
from .bulk_page import BulkDownloadPage
from .export_page import ExportFilesPage
from .find_client_page import FindClientPage


def default_pages() -> list[PageSpec]:
    return [PageSpec.of(ExportFilesPage), PageSpec.of(BulkDownloadPage), PageSpec.of(FindClientPage)]
