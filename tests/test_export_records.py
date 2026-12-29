"""A single-client download keeps the same records in the client folder as a bulk download (file_map.json, downloaded_files.json)."""
import json

from accountantws_tui.api import Category, UploadType
from accountantws_tui.domain import BulkDownloader, BulkRequest, ClientFilesExporter, ClientSelection, ExportRequest
from test_bulk_download import ANN, FILES, FakeClients, FakeDocuments, FakeRedaction, make


class Finder:
    def find_by_email(self, email):
        return ANN


def single(tmp_path, docs, redact=True, **kwargs):
    request = ExportRequest("ann@x.com", 2024, frozenset(Category), frozenset({UploadType.FROM_CLIENT, UploadType.INTERNAL}), tmp_path, redact=redact, **kwargs)
    return ClientFilesExporter(Finder(), docs, FakeRedaction() if redact else None).export(request)


def tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_a_single_download_writes_the_file_map_and_the_ledger(tmp_path):
    single(tmp_path, FakeDocuments([f for f in FILES if f.client_id == 1]))
    section = tmp_path / "client_1" / "2024" / "personal" / "from_client"
    files = json.loads((section / "file_map.json").read_text())["files"]
    assert [(f["file_id"], f["file_type"], f["redaction"], f["agent_may_read"]) for f in files] == [(10, "W2", "redacted", True), (11, "W2", "redacted", True)]
    ledger = json.loads((tmp_path / "client_1" / "downloaded_files.json").read_text())["files"]
    assert set(ledger) == {"10", "11"} and ledger["10"]["status"] == "redacted"


def test_a_single_and_a_bulk_download_leave_the_same_files_in_the_client_folder(tmp_path):
    files = [f for f in FILES if f.client_id == 1] + [make(12, 1, "k1.pdf", cat=Category.BUSINESS, up=UploadType.INTERNAL, bns="Acme")]
    single(tmp_path / "single", FakeDocuments(files))
    BulkDownloader(FakeClients([ANN]), ClientFilesExporter(None, FakeDocuments(files), FakeRedaction())).run(BulkRequest(ClientSelection(), tmp_path / "bulk", years=frozenset({2024})))
    only_in_bulk = set(tree(tmp_path / "bulk")) - set(tree(tmp_path / "single"))
    assert only_in_bulk == {"bulk_run.json"}                       # the plan belongs to the bulk run, nothing else differs
    maps = lambda root: [json.loads(p.read_text()) for p in sorted(root.rglob("file_map.json"))]
    assert maps(tmp_path / "single") == maps(tmp_path / "bulk") and maps(tmp_path / "single")
    assert sorted(json.loads(p.read_text())["files"].keys() for p in (tmp_path / "single").rglob("downloaded_files.json")) == sorted(json.loads(p.read_text())["files"].keys() for p in (tmp_path / "bulk").rglob("downloaded_files.json"))


def test_a_bulk_download_continues_after_a_single_one_and_skips_its_files(tmp_path):
    docs = FakeDocuments([f for f in FILES if f.client_id == 1])
    single(tmp_path / "out", docs)
    docs.downloaded.clear()
    docs.files.append(make(12, 1, "new.pdf"))
    BulkDownloader(FakeClients([ANN]), ClientFilesExporter(None, docs, FakeRedaction())).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2024})))
    assert docs.downloaded == [12]


def test_files_saved_without_redaction_are_in_the_map_but_not_in_the_ledger_so_a_bulk_run_still_redacts_them(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf")])
    single(tmp_path / "out", docs, redact=False)
    entry = json.loads((tmp_path / "out" / "Ann Lee_1" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"][0]
    assert entry["redaction"] == "not_redacted" and entry["agent_may_read"] is False and entry["file"] == "unredacted/w2.pdf"
    assert not (tmp_path / "out" / "Ann Lee_1" / "downloaded_files.json").exists()


def test_a_single_download_does_not_skip_files_it_already_has(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf")])
    single(tmp_path, docs)
    single(tmp_path, docs)
    assert docs.downloaded == [10, 10]       # asking for a download again still downloads (only a bulk run skips)
