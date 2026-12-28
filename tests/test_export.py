from pathlib import Path

from accountantws_tui.api import ApiError, Category, Client, ClientFile, UploadType
from accountantws_tui.domain import ClientFilesExporter, ClientNotFoundError, ExportRequest
from accountantws_tui.domain.paths import FilePathPlanner, safe_part
import pytest

ANN = Client(7, "Ann Lee", "ann@example.com")


def make(file_id, name, year=2024, cat=Category.PERSONAL, up=UploadType.FROM_CLIENT, bns=""):
    return ClientFile(file_id, 7, name, year, cat, up, "W2", bns, 1, "")


class FakeClients:
    def find_by_email(self, email):
        return ANN if email == "ann@example.com" else None


class FakeDocuments:
    def __init__(self, files, failing=()):
        self.files, self.failing, self.listed, self.saved = files, set(failing), [], []

    def list_files(self, client, category, upload_type):
        self.listed.append((category, upload_type))
        return [f for f in self.files if f.category is category and f.upload_type is upload_type]

    def download(self, file, destination: Path):
        if file.id in self.failing:
            raise ApiError("boom")
        self.saved.append((file.id, destination))


def request(tmp_path, cats=frozenset(Category), ups=frozenset({UploadType.FROM_CLIENT, UploadType.INTERNAL}), year=2024):
    return ExportRequest("ann@example.com", year, cats, ups, tmp_path, redact=False)   # these tests are about listing and layout; redaction has its own tests


def test_only_requested_year_category_and_types_are_listed_and_downloaded(tmp_path):
    docs = FakeDocuments([make(1, "a.pdf"), make(2, "old.pdf", year=2022), make(3, "t.pdf", up=UploadType.TO_CLIENT),
                          make(4, "b.pdf", cat=Category.BUSINESS, bns="Acme")])
    report = ClientFilesExporter(FakeClients(), docs).export(request(tmp_path, cats=frozenset({Category.PERSONAL})))
    assert [i for i, _ in docs.saved] == [1]
    assert set(docs.listed) == {(Category.PERSONAL, UploadType.FROM_CLIENT), (Category.PERSONAL, UploadType.INTERNAL)}
    assert len(report.saved) == 1


def test_unknown_email_raises(tmp_path):
    with pytest.raises(ClientNotFoundError):
        ClientFilesExporter(FakeClients(), FakeDocuments([])).export(ExportRequest("x@y.com", 2024, frozenset(Category), frozenset(UploadType), tmp_path, redact=False))


def test_one_failure_does_not_stop_the_rest(tmp_path):
    docs = FakeDocuments([make(1, "a.pdf"), make(2, "b.pdf"), make(3, "c.pdf")], failing={2})
    report = ClientFilesExporter(FakeClients(), docs).export(request(tmp_path))
    assert [i for i, _ in docs.saved] == [1, 3]
    assert [f.file.id for f in report.failures] == [2] and report.failures[0].reason == "boom"


def test_progress_messages_are_reported(tmp_path):
    updates = []
    ClientFilesExporter(FakeClients(), FakeDocuments([make(1, "a.pdf"), make(2, "b.pdf")])).export(request(tmp_path), updates.append)
    assert any("a.pdf" in u.message for u in updates)
    counted = [(u.completed, u.total) for u in updates if u.total is not None]
    assert counted[0] == (0, 2) and counted[-1] == (2, 2)
    assert [c for c, _ in counted] == sorted(c for c, _ in counted)


def test_layout_and_duplicate_names(tmp_path):
    planner = FilePathPlanner(tmp_path, "Ann Lee_7")
    a = planner.path_for(make(1, "w2.pdf"))
    b = planner.path_for(make(2, "w2.pdf"))
    c = planner.path_for(make(3, "k1.pdf", cat=Category.BUSINESS, up=UploadType.INTERNAL, bns="Acme LLC"))
    assert a == tmp_path / "Ann Lee_7" / "2024" / "personal" / "from_client" / "redacted" / "w2.pdf"
    assert b.name == "w2_2.pdf"
    assert c == tmp_path / "Ann Lee_7" / "2024" / "business" / "Acme LLC" / "internal" / "redacted" / "k1.pdf"
    d = planner.path_for(make(4, "old.doc"), redacted=False)   # the last folder tells redacted and unredacted files apart
    assert d == tmp_path / "Ann Lee_7" / "2024" / "personal" / "from_client" / "unredacted" / "old.doc"
    assert planner.path_for(make(5, "old.doc"), redacted=False).name == "old_5.doc" and planner.path_for(make(6, "w2.pdf")).name == "w2_6.pdf"


def test_server_supplied_names_cannot_escape_the_folder(tmp_path):
    planner = FilePathPlanner(tmp_path, "../../etc")
    path = planner.path_for(make(1, "../../../evil.sh"))
    assert tmp_path.resolve() in path.resolve().parents
    assert path.name == "evil.sh"
    assert safe_part("..") == "unnamed" and safe_part("a/b:c") == "b_c"
