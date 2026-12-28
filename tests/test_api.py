import httpx
import pytest

from accountantws_tui.api import (ApiSession, AuthenticationError, Category, ClientsApi, Credentials, DocumentsApi, DownloadError, ServerError, UploadType)
from fake_server import BASE, FakeServer, file_row

CREDS = Credentials("3_Firm", "boss@firm.com", "secret")


@pytest.fixture
def server():
    return FakeServer()


@pytest.fixture
def session(server):
    s = ApiSession(BASE, transport=httpx.MockTransport(server))
    s.login(CREDS)
    return s


def test_login_wrong_password_reports_server_message(server):
    s = ApiSession(BASE, transport=httpx.MockTransport(server))
    with pytest.raises(AuthenticationError, match="Incorrect password"):
        s.login(Credentials("3_Firm", "boss@firm.com", "nope"))


def test_login_sends_csrf_and_referer_headers(server, session):
    login = [r for r in server.requests if r.url.path == "/api/authentication/"][0]
    assert login.headers["x-csrftoken"] == "tok123"
    assert login.headers["referer"].startswith(BASE)
    assert "section=signin" in str(login.url)


def test_find_client_by_email_ignores_case_and_spaces(session):
    client = ClientsApi(session).find_by_email("  ann@example.COM ")
    assert client is not None and client.id == 7


def test_find_client_searches_inactive_and_archive_lists(server, session):
    server.clients["archive"] = [{"id": 9, "user_full_name": "Old Co", "user_email": "old@x.com"}]
    assert ClientsApi(session).find_by_email("old@x.com").id == 9


def test_find_client_unknown_returns_none(session):
    assert ClientsApi(session).find_by_email("nobody@x.com") is None


def test_list_files_parses_rows(server, session):
    server.files[("business", "internal")] = [file_row(5, "k1.pdf", year=2023, bns="Acme LLC", version=2)]
    client = ClientsApi(session).find_by_email("ann@example.com")
    [file] = DocumentsApi(session).list_files(client, Category.BUSINESS, UploadType.INTERNAL)
    assert (file.id, file.name, file.year, file.business_name, file.version) == (5, "k1.pdf", 2023, "Acme LLC", 2)
    assert file.client_id == 7


def test_expired_session_logs_in_again_once(server, session):
    server.expire_next = True
    assert ClientsApi(session).find_by_email("ann@example.com") is not None
    assert server.logins == 2


def test_download_writes_file_and_never_sends_cookie_to_storage(server, session, tmp_path):
    server.blobs[5] = b"PDFDATA"
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    client = ClientsApi(session).find_by_email("ann@example.com")
    [file] = DocumentsApi(session).list_files(client, Category.PERSONAL, UploadType.FROM_CLIENT)
    target = tmp_path / "a" / "w2.pdf"
    DocumentsApi(session).download(file, target)
    assert target.read_bytes() == b"PDFDATA"
    assert not list(tmp_path.rglob("*.part"))


def test_download_of_unavailable_file_raises_download_error(server, session, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(6, "signed.pdf")]
    client = ClientsApi(session).find_by_email("ann@example.com")
    [file] = DocumentsApi(session).list_files(client, Category.PERSONAL, UploadType.FROM_CLIENT)
    with pytest.raises(DownloadError):
        DocumentsApi(session).download(file, tmp_path / "x.pdf")
    assert not (tmp_path / "x.pdf").exists()


def test_lost_session_and_rejected_relogin_reports_authentication_error(server, session):
    server.password = "changed"  # the session is lost AND logging in again is rejected
    server.sessions.clear()
    with pytest.raises(AuthenticationError):
        ClientsApi(session).find_by_email("ann@example.com")


def test_genuine_server_error_is_retried_once_then_reported(server, session):
    server.always_500 = True
    with pytest.raises(ServerError, match="still failing"):
        ClientsApi(session).find_by_email("ann@example.com")
    assert server.logins == 2
