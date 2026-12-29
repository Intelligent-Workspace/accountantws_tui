"""Pressing Stop must not leave a person waiting for a whole file: redaction checks between pages, listing between lists."""
import json
import time
from pathlib import Path

import pymupdf
import pytest

from accountantws_tui.api import Category, UploadType
from accountantws_tui.domain import BulkDownloader, BulkRequest, ClientFilesExporter, ClientSelection
from accountantws_tui.domain.redaction import RedactionCancelled, RedactionService
from accountantws_tui.domain.redaction.tokens import KeyStore
from redaction_fixtures import make_scanned_pdf, pipeline
from test_bulk_download import ANN, FakeClients, FakeDocuments, FakeRedaction, make, plan_of, request


def ten_page_scan(folder: Path) -> Path:
    one = make_scanned_pdf(folder / "one.pdf")
    document = pymupdf.open()
    for _ in range(10):
        document.insert_pdf(pymupdf.open(one))
    document.save(folder / "ten.pdf")
    return folder / "ten.pdf"


def test_redaction_of_a_long_scan_stops_between_pages_and_leaves_nothing_behind(tmp_path):
    source = ten_page_scan(tmp_path)
    redactor = RedactionService(KeyStore(tmp_path / "key", {"ACCOUNTANTWS_REDACTION_KEY": "k"})).for_client((), frozenset(), cancelled=lambda: True)
    started = time.time()
    with pytest.raises(RedactionCancelled):
        redactor.redact(source, tmp_path / "out.pdf")
    assert time.time() - started < 2.0 and not (tmp_path / "out.pdf").exists()    # ten pages take several seconds: it did not get through them


def test_without_a_stop_request_the_same_scan_is_redacted(tmp_path):
    result = pipeline(tmp_path).redact(ten_page_scan(tmp_path), tmp_path / "out.pdf")
    assert result.path.exists()


class CancellableRedaction(FakeRedaction):
    """Behaves like the real one when stopped in the middle of a file."""

    def for_client(self, people, categories, cancelled=None):
        base = super().for_client(people, categories)
        parent_redact = base.redact

        class Redactor:
            def redact(self, source, destination):
                if cancelled is not None and cancelled():
                    raise RedactionCancelled("stopped")
                return parent_redact(source, destination)
            redact_name = staticmethod(base.redact_name)
        return Redactor()


def test_stopping_in_the_middle_of_a_file_saves_nothing_of_it_and_the_next_run_does_it(tmp_path):
    docs = FakeDocuments([make(10, 1, "a.pdf"), make(11, 1, "b.pdf")])
    stop = {"now": False}
    original = docs.download

    def stopping(file, destination):
        original(file, destination)
        if file.id == 11:
            stop["now"] = True       # Stop pressed while the second file is being redacted
    docs.download = stopping
    bulk = BulkDownloader(FakeClients([ANN]), ClientFilesExporter(None, docs, CancellableRedaction()))
    report = bulk.run(request(tmp_path), should_stop=lambda: stop["now"])
    assert report.interrupted == "stopped" and plan_of(tmp_path)["clients"][0]["status"] == "pending"
    ledger = json.loads((tmp_path / "out" / "client_1" / "downloaded_files.json").read_text())["files"]
    assert set(ledger) == {"10"} and not (tmp_path / "out" / "client_1" / "2024" / "personal" / "from_client" / "redacted" / "b.pdf").exists()
    stop["now"] = False
    docs.download = original
    docs.downloaded.clear()
    again = bulk.run(request(tmp_path))
    assert again.complete and docs.downloaded == [11]


def test_stop_is_noticed_while_the_files_of_a_client_are_being_listed(tmp_path):
    docs = FakeDocuments([make(10, 1, "a.pdf")])
    calls = []
    original = docs.list_files

    def listing(client, category, upload_type):
        calls.append((category, upload_type))
        return original(client, category, upload_type)
    docs.list_files = listing
    bulk = BulkDownloader(FakeClients([ANN]), ClientFilesExporter(None, docs, FakeRedaction()))
    report = bulk.run(request(tmp_path, categories=frozenset(Category), upload_types=frozenset(UploadType)), should_stop=lambda: len(calls) >= 2)
    assert report.interrupted == "stopped" and len(calls) == 2 and docs.downloaded == []     # 6 lists were wanted; it stopped after 2
