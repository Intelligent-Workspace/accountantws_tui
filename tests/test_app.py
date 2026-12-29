import asyncio

import pytest

import httpx

from accountantws_tui.api import ApiSession, ClientsApi, Credentials, DocumentsApi
from accountantws_tui.app import AccountantWsApp
from accountantws_tui.config import Settings
from accountantws_tui.domain import ClientFilesExporter, ExportRequest
from accountantws_tui.api import Category, UploadType
from accountantws_tui.ui.pages.export_page import ExportFilesPage
from accountantws_tui.ui.login_screen import LoginScreen
from accountantws_tui.ui.main_screen import MainScreen
from fake_server import BASE, FakeServer, file_row, pdf_bytes
from accountantws_tui.domain import RedactionUnavailableError
from accountantws_tui.domain.redaction import KeyStore, RedactionService


def test_settings_roundtrip_and_ignores_unknown_keys(tmp_path):
    path = tmp_path / "s.json"
    Settings(base_url="https://x", admin_code="1_A", email="e@x.com").save(path)
    path.write_text(path.read_text().replace("{", '{"junk": 1,', 1))
    assert Settings.load(path).admin_code == "1_A"
    assert Settings.load(tmp_path / "missing.json") == Settings()


def _exporter(server, tmp_path):
    session = ApiSession(BASE, transport=httpx.MockTransport(server))
    session.login(Credentials("3_Firm", "boss@firm.com", "secret"))
    return ClientFilesExporter(ClientsApi(session), DocumentsApi(session), RedactionService(KeyStore(tmp_path / "key", env={})))


def _request(tmp_path, **kw):
    return ExportRequest("ann@example.com", 2024, frozenset(Category), frozenset({UploadType.FROM_CLIENT, UploadType.INTERNAL}), tmp_path / "out", **kw)


def test_end_to_end_export_through_fake_server(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.files[("business", "internal")] = [file_row(6, "k1.pdf", bns="Acme")]
    server.blobs.update({5: pdf_bytes("Taxpayer name: Ann Lee|SSN 123-45-6789"), 6: pdf_bytes()})
    report = _exporter(server, tmp_path).export(_request(tmp_path))
    assert not report.failures and not report.unredactable and report.redaction_enabled
    assert (tmp_path / "out/client_7/2024/personal/from_client/redacted/w2.pdf").exists()
    assert (tmp_path / "out/client_7/2024/business/Acme/internal/redacted/k1.pdf").exists()
    assert not list((tmp_path / "out").rglob("unredacted"))   # nothing needed the fallback folder
    import pymupdf
    text = pymupdf.open(tmp_path / "out/client_7/2024/personal/from_client/redacted/w2.pdf")[0].get_text()
    assert "123-45-6789" not in text and "Ann Lee" not in text and "[SSN-" in text
    assert report.saved[0].redactions and not [p for p in (tmp_path / "out").rglob("*") if "Ann" in str(p)]


def test_redaction_off_saves_the_raw_file_in_an_unredacted_folder(tmp_path):   # only the TUI can ask for this
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes("SSN 123-45-6789")
    report = _exporter(server, tmp_path).export(_request(tmp_path, redact=False))
    assert not report.redaction_enabled
    import pymupdf
    assert "123-45-6789" in pymupdf.open(tmp_path / "out/Ann Lee_7/2024/personal/from_client/unredacted/w2.pdf")[0].get_text()
    assert report.saved[0].redacted is False and report.downloaded == []   # nothing counts as redacted


def test_unredactable_file_is_kept_in_the_unredacted_folder_and_never_in_the_redacted_one(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf"), file_row(6, "scan.doc"), file_row(7, "notes.txt"), file_row(8, "ok.pdf")]
    server.blobs.update({5: pdf_bytes(), 6: b"legacy 123-45-6789", 7: b"123-45-6789", 8: pdf_bytes()})
    report = _exporter(server, tmp_path).export(_request(tmp_path))
    assert [f.file.name for f in report.unredactable] == ["scan.doc", "notes.txt"] and len(report.saved) == 2
    base = tmp_path / "out/client_7/2024/personal/from_client"
    assert sorted(p.name for p in (base / "redacted").iterdir()) == ["ok.pdf", "w2.pdf"]
    assert sorted(p.name for p in (base / "unredacted").iterdir()) == ["notes.txt", "scan.doc"]
    assert [f.path for f in report.unredactable] == [base / "unredacted" / "scan.doc", base / "unredacted" / "notes.txt"]
    assert (base / "unredacted" / "scan.doc").read_bytes() == b"legacy 123-45-6789"          # an exact copy, ready for manual redaction
    assert b"123-45-6789" not in b"".join(p.read_bytes() for p in (base / "redacted").iterdir())   # and none of it in the redacted folder
    import stat
    import sys
    if sys.platform != "win32":   # Windows has no permission bits (there the access list is replaced instead: tests/test_platform.py)
        assert stat.S_IMODE((base / "unredacted" / "scan.doc").stat().st_mode) == 0o600 and stat.S_IMODE((base / "unredacted").stat().st_mode) == 0o700
    assert report.downloaded == [base / "redacted" / "w2.pdf", base / "redacted" / "ok.pdf"]


def test_a_crash_inside_redaction_leaves_nothing_in_the_redacted_folder(tmp_path, monkeypatch):
    from accountantws_tui.domain.redaction.files.pdf import PdfRedactor
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()
    def boom(self, path):
        raise ValueError("library exploded")
    monkeypatch.setattr(PdfRedactor, "_verify", boom)   # runs after the output file was written
    report = _exporter(server, tmp_path).export(_request(tmp_path))
    assert report.unredactable and "unexpectedly" in report.unredactable[0].reason and not report.saved
    files = [p for p in (tmp_path / "out").rglob("*") if p.is_file() and p.suffix != ".json"]   # the records (file_map, ledger) are not downloaded files
    assert [p.parent.name for p in files] == ["unredacted"] and not list((tmp_path / "out").rglob("redacted/*"))   # only the raw copy, in its own folder


def test_originals_are_downloaded_to_a_private_temp_folder_and_deleted(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()
    exporter = _exporter(server, tmp_path)
    seen = []
    real = exporter._documents.download
    exporter._documents.download = lambda file, destination: (seen.append(destination), real(file, destination))[1]
    exporter.export(_request(tmp_path))
    assert seen and not str(seen[0]).startswith(str(tmp_path / "out")) and not seen[0].exists()   # (a copy is kept only if redaction failed)


def test_redaction_requested_without_a_service_refuses_to_run(tmp_path):
    session = ApiSession(BASE, transport=httpx.MockTransport(FakeServer()))
    session.login(Credentials("3_Firm", "boss@firm.com", "secret"))
    with pytest.raises(RedactionUnavailableError):
        ClientFilesExporter(ClientsApi(session), DocumentsApi(session)).export(_request(tmp_path))


def test_app_starts_on_login_and_switches_to_export_after_login(tmp_path):
    async def scenario():
        server = FakeServer()
        session = ApiSession(BASE, transport=httpx.MockTransport(server))
        session.login(Credentials("3_Firm", "boss@firm.com", "secret"))
        app = AccountantWsApp(Settings(download_dir=str(tmp_path)), settings_path=tmp_path / 'settings.json')
        async with app.run_test() as pilot:
            assert isinstance(app.screen, LoginScreen)
            app.logged_in(session)
            await pilot.pause()
            assert isinstance(app.screen, MainScreen)
    asyncio.run(scenario())
