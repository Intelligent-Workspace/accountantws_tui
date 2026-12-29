"""Bulk download: the plan file, the per-client ledger, the per-section file map, resuming, and choosing the clients."""
import json
from collections import Counter
from pathlib import Path

import pytest

from accountantws_tui.api import ApiError, Business, Category, Client, ClientFile, ConnectionFailedError, UploadType
from accountantws_tui.domain import (BulkDownloader, BulkRequest, ClientFilesExporter, ClientSelection, NoSuchBusinessType, SelectionMode,
                                     StateFileError, UnfinishedRunConflict)
from accountantws_tui.domain.bulk_download import NETWORK_FAILURE_LIMIT
from accountantws_tui.domain.redaction import RedactedFile
from accountantws_tui.domain.redaction.categories import Category as Pii
from accountantws_tui.domain.redaction.files.base import CannotRedact

ANN, BOB, CARA = Client(1, "Ann Lee", "ann@x.com", "Ann", "Lee"), Client(2, "Bob Ray", "bob@x.com", "Bob", "Ray"), Client(3, "Cara Poe", "cara@x.com", "Cara", "Poe")


def make(file_id, client_id, name, year=2024, cat=Category.PERSONAL, up=UploadType.FROM_CLIENT, bns="", kind="W2"):
    return ClientFile(file_id, client_id, name, year, cat, up, kind, bns, 1, "01-02-2025 10:00 AM")


class FakeClients:
    def __init__(self, active, businesses=()):
        self.active, self.businesses, self.calls = list(active), list(businesses), 0

    def list_active(self):
        self.calls += 1
        return list(self.active)

    def list_businesses(self):
        return list(self.businesses)


class FakeDocuments:
    def __init__(self, files):
        self.files = list(files)
        self.downloaded: list[int] = []
        self.offline = False
        self.go_offline_after: int | None = None   # go offline after this many downloads
        self.failing: set[int] = set()
        self.list_fails: set[int] = set()

    def list_files(self, client, category, upload_type):
        if self.offline or client.id in self.list_fails:
            raise ConnectionFailedError("Could not reach the server")
        return [f for f in self.files if f.client_id == client.id and f.category is category and f.upload_type is upload_type]

    def download(self, file, destination: Path):
        if self.offline:
            raise ConnectionFailedError("Could not reach the server")
        if file.id in self.failing:
            raise ApiError("Storage returned 404")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"x")
        self.downloaded.append(file.id)
        if self.go_offline_after is not None and len(self.downloaded) >= self.go_offline_after:
            self.offline = True


class FakeRedaction:
    """Copies the file; names are made safe by replacing the person's name. `cannot` file ids cannot be redacted."""

    def __init__(self, cannot=()):
        self.cannot = set(cannot)

    def for_client(self, people, categories, cancelled=None):
        cannot = self.cannot

        class Redactor:
            def redact(self, source, destination):
                if int(source.stem) in cannot:
                    raise CannotRedact("old format")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
                return RedactedFile(destination, Counter({Pii.SSN: 1}))

            def redact_name(self, name):
                return name.replace("Ann", "NAME").replace("Bob", "NAME").replace("Cara", "NAME")
        return Redactor()


def downloader(clients, documents, redaction=None):
    return BulkDownloader(clients, ClientFilesExporter(None, documents, redaction or FakeRedaction()))


def request(tmp_path, selection=None, **kwargs):
    return BulkRequest(selection or ClientSelection(), tmp_path / "out", years=frozenset({2024}), **kwargs)


def plan_of(tmp_path):
    return json.loads((tmp_path / "out" / "bulk_run.json").read_text())


def ledger_of(tmp_path, client_id):
    return json.loads((tmp_path / "out" / f"client_{client_id}" / "downloaded_files.json").read_text())["files"]


FILES = [make(10, 1, "w2.pdf"), make(11, 1, "bank.pdf"), make(20, 2, "w2.pdf"), make(30, 3, "w2.pdf")]


# ------------------------------------------------------------------------------------------------ the plan
def test_the_plan_is_written_before_any_download_and_marks_clients_done(tmp_path):
    docs = FakeDocuments(FILES)
    seen = {}
    original = docs.download

    def spy(file, destination):
        if not seen:   # the very first download: the plan must already be on disk
            seen["plan"] = plan_of(tmp_path)
        original(file, destination)
    docs.download = spy
    report = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    assert [c["status"] for c in seen["plan"]["clients"]] == ["pending"] * 3 and [c["id"] for c in seen["plan"]["clients"]] == [1, 2, 3]
    plan = plan_of(tmp_path)
    assert [c["status"] for c in plan["clients"]] == ["done"] * 3
    assert [(c["redacted"], c["unredacted"], c["failed"]) for c in plan["clients"]] == [(2, 0, 0), (1, 0, 0), (1, 0, 0)]
    assert report.complete and report.files_redacted == 4 and report.pass_number == 1 and not report.resumed


def test_the_plan_holds_no_client_names_by_default(tmp_path):
    downloader(FakeClients([ANN]), FakeDocuments(FILES)).run(request(tmp_path))
    text = (tmp_path / "out" / "bulk_run.json").read_text()
    assert "Ann" not in text and "Lee" not in text and "client_1" in text


def test_real_names_mode_names_the_folder_after_the_client_and_the_plan_remembers_it(tmp_path):
    report = downloader(FakeClients([ANN]), FakeDocuments(FILES)).run(request(tmp_path, real_names=True))
    assert plan_of(tmp_path)["clients"][0]["folder"] == "Ann Lee_1"
    assert (tmp_path / "out" / "Ann Lee_1" / "downloaded_files.json").exists() and report.complete


def test_the_plan_file_is_owner_only_on_posix(tmp_path):
    import sys
    downloader(FakeClients([ANN]), FakeDocuments(FILES)).run(request(tmp_path))
    if sys.platform != "win32":
        assert (tmp_path / "out" / "bulk_run.json").stat().st_mode & 0o077 == 0


# ------------------------------------------------------------------------------------------------ choosing the clients
BUSINESSES = [Business(1, 1, "Acme", "S Corp"), Business(2, 2, "Bobs", "LLC"), Business(3, 2, "More", "S Corp"), Business(4, 9, "Gone", "S Corp")]


def test_active_clients_with_a_business_of_the_type_all_their_files_are_downloaded(tmp_path):
    docs = FakeDocuments(FILES + [make(21, 2, "bns.pdf", cat=Category.BUSINESS, bns="Bobs")])
    report = downloader(FakeClients([ANN, BOB, CARA], BUSINESSES), docs).run(request(tmp_path, ClientSelection(SelectionMode.BUSINESS_TYPE, " s corp ")))
    assert [c["id"] for c in plan_of(tmp_path)["clients"]] == [1, 2]   # Cara owns no S Corp, client 9 is not active
    assert sorted(docs.downloaded) == [10, 11, 20, 21]                  # everything of those clients, not only the matching business's files
    assert plan_of(tmp_path)["settings"]["selection"] == {"mode": "business_type", "business_type": "s corp"} and report.complete


def test_an_unknown_business_type_is_refused_and_nothing_is_written(tmp_path):
    with pytest.raises(NoSuchBusinessType):
        downloader(FakeClients([ANN], BUSINESSES), FakeDocuments(FILES)).run(request(tmp_path, ClientSelection(SelectionMode.BUSINESS_TYPE, "Trust")))
    assert not (tmp_path / "out" / "bulk_run.json").exists()


def test_business_types_are_listed_without_repeats(tmp_path):
    assert downloader(FakeClients([ANN], BUSINESSES + [Business(5, 1, "x", "")]), FakeDocuments([])).business_types() == ["LLC", "S Corp"]


def test_a_business_type_needs_a_name():
    with pytest.raises(ValueError):
        ClientSelection(SelectionMode.BUSINESS_TYPE, "  ")


# ------------------------------------------------------------------------------------------------ stopping and resuming
def test_the_run_stops_by_itself_when_the_network_is_down_and_resumes_where_it_stopped(tmp_path):
    files = [make(i, c, f"f{i}.pdf") for c in (1, 2, 3) for i in range(c * 100, c * 100 + 8)]   # 8 files per client
    docs = FakeDocuments(files)
    docs.go_offline_after = 10                      # client 1 done (8), client 2 gets 2 files, then the connection drops
    clients = FakeClients([ANN, BOB, CARA])
    first = downloader(clients, docs).run(request(tmp_path))
    assert first.interrupted == "network" and not first.complete
    plan = plan_of(tmp_path)
    assert [c["status"] for c in plan["clients"]] == ["done", "pending", "pending"]
    assert len(docs.downloaded) == 10               # it did not keep trying every remaining file: it stopped after 5 failures in a row
    assert NETWORK_FAILURE_LIMIT == 5

    docs.offline, docs.go_offline_after = False, None
    second = downloader(clients, docs).run(request(tmp_path))
    assert second.resumed and second.complete and second.interrupted is None and second.pass_number == 1
    assert sorted(docs.downloaded) == sorted(f.id for f in files)             # every file exactly once
    assert len(docs.downloaded) == len(set(docs.downloaded)) == 24


def test_a_connection_failure_while_listing_counts_towards_the_limit(tmp_path):
    clients = [Client(i, f"Person{i} Lee", f"p{i}@x.com", f"Person{i}", "Lee") for i in range(1, 9)]
    docs = FakeDocuments([])
    docs.offline = True
    report = downloader(FakeClients(clients), docs).run(request(tmp_path))
    assert report.interrupted == "network" and report.clients_done == 0 and report.clients_pending == 8
    assert [c["status"] for c in plan_of(tmp_path)["clients"]] == ["pending"] * 8


def test_a_few_clients_that_cannot_be_listed_still_make_the_run_incomplete_not_ok(tmp_path):
    docs = FakeDocuments(FILES)
    docs.list_fails = {2}
    report = downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path))     # one failure: far below the limit of five in a row
    assert report.interrupted == "network" and not report.complete and report.clients_done == 1 and report.clients_pending == 1
    docs.list_fails = set()
    assert downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path)).complete


def test_a_success_resets_the_count_of_failures_in_a_row(tmp_path):
    docs = FakeDocuments([make(i, 1, f"f{i}.pdf") for i in range(1, 9)])
    outcomes = iter([True, True, True, True, False, True, True, True])   # four failures, one success, then fine: never five in a row

    original = docs.download

    def flaky(file, destination):
        if next(outcomes):
            raise ConnectionFailedError("Could not reach the server")
        original(file, destination)
    docs.download = flaky
    report = downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    assert report.interrupted is None and docs.downloaded == [5] and report.files_failed == 7 and report.clients_failed == 1   # the failed files are retried on resume


def test_a_person_can_stop_the_run_and_continue_later(tmp_path):
    docs = FakeDocuments(FILES)
    stop = {"now": False}
    original = docs.download

    def stopping(file, destination):
        original(file, destination)
        stop["now"] = True   # pressed Stop while the first file was being handled
    docs.download = stopping
    report = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path), should_stop=lambda: stop["now"])
    assert report.interrupted == "stopped" and docs.downloaded == [10]
    assert [c["status"] for c in plan_of(tmp_path)["clients"]] == ["pending"] * 3
    docs.download = original
    stop["now"] = False
    again = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    assert again.complete and sorted(docs.downloaded) == [10, 11, 20, 30]


def test_a_resume_does_not_list_the_clients_again_so_the_plan_stays_fixed(tmp_path):
    docs = FakeDocuments(FILES)
    docs.offline = True
    downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path))
    docs.offline = False
    newcomer = FakeClients([ANN, BOB, CARA])   # Cara became active after the plan was made
    downloader(newcomer, docs).run(request(tmp_path))
    assert [c["id"] for c in plan_of(tmp_path)["clients"]] == [1, 2] and 30 not in docs.downloaded


def test_a_client_that_is_no_longer_active_is_marked_failed_on_resume(tmp_path):
    docs = FakeDocuments(FILES)
    docs.offline = True
    downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path))
    docs.offline = False
    report = downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    assert report.failed_clients == [(2, "client_2", "no longer an active client")] and report.clients_done == 1


def test_a_failed_file_makes_the_client_failed_and_it_is_tried_again_next_time(tmp_path):
    docs = FakeDocuments(FILES)
    docs.failing = {11}
    first = downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    assert first.clients_failed == 1 and first.files_failed == 1 and plan_of(tmp_path)["clients"][0]["error"] == "1 file(s) could not be downloaded"
    assert set(ledger_of(tmp_path, 1)) == {"10"}                      # the failed file is not in the ledger
    docs.failing = set()
    second = downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    assert second.resumed and second.complete and docs.downloaded == [10, 11] and second.files_already_handled == 1


# ------------------------------------------------------------------------------------------------ the ledger: only new files
def test_a_later_run_downloads_only_the_files_that_are_new(tmp_path):
    docs = FakeDocuments(FILES)
    first = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    assert first.complete and len(docs.downloaded) == 4
    docs.files.append(make(12, 1, "new.pdf"))
    docs.downloaded.clear()
    second = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    assert docs.downloaded == [12] and second.pass_number == 2 and not second.resumed and second.complete
    assert second.files_already_handled == 4 and second.files_redacted == 1   # this pass: one new file
    assert set(ledger_of(tmp_path, 1)) == {"10", "11", "12"} and ledger_of(tmp_path, 1)["12"]["pass"] == 2


def test_nothing_is_downloaded_again_when_nothing_changed(tmp_path):
    docs = FakeDocuments(FILES)
    downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    docs.downloaded.clear()
    report = downloader(FakeClients([ANN, BOB, CARA]), docs).run(request(tmp_path))
    assert docs.downloaded == [] and report.complete and report.files_redacted == 0 and report.files_already_handled == 4


def test_a_fresh_folder_downloads_everything_again(tmp_path):
    docs = FakeDocuments(FILES)
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    docs.downloaded.clear()
    fresh = BulkRequest(ClientSelection(), tmp_path / "other", years=frozenset({2024}))
    report = downloader(FakeClients([ANN]), docs).run(fresh)
    assert sorted(docs.downloaded) == [10, 11] and report.pass_number == 1 and (tmp_path / "other" / "client_1" / "2024").is_dir()


def test_deleting_the_ledger_downloads_that_client_again(tmp_path):
    docs = FakeDocuments(FILES)
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    (tmp_path / "out" / "client_1" / "downloaded_files.json").unlink()
    docs.downloaded.clear()
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    assert sorted(docs.downloaded) == [10, 11]


def test_a_new_file_with_the_name_of_an_earlier_one_does_not_overwrite_it(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf")])
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    docs.files.append(make(12, 1, "w2.pdf"))
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    names = sorted(p.name for p in (tmp_path / "out" / "client_1" / "2024" / "personal" / "from_client" / "redacted").iterdir())
    assert names == ["w2.pdf", "w2_12.pdf"]


def test_the_ledger_holds_ids_outcomes_and_relative_paths_but_no_names_of_people(tmp_path):
    downloader(FakeClients([ANN]), FakeDocuments([make(10, 1, "Ann w2.pdf")])).run(request(tmp_path))
    text = (tmp_path / "out" / "client_1" / "downloaded_files.json").read_text()
    entry = ledger_of(tmp_path, 1)["10"]
    assert entry["status"] == "redacted" and entry["path"] == "2024/personal/from_client/redacted/NAME w2.pdf" and "Ann" not in text


# ------------------------------------------------------------------------------------------------ settings and the plan
def test_an_unfinished_run_is_not_continued_with_other_settings(tmp_path):
    docs = FakeDocuments(FILES)
    docs.offline = True
    downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path))
    with pytest.raises(UnfinishedRunConflict):
        downloader(FakeClients([ANN, BOB]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2023})))
    with pytest.raises(UnfinishedRunConflict):
        downloader(FakeClients([ANN, BOB]), docs).preview(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2024}), real_names=True))


def test_a_finished_run_may_be_followed_by_a_run_with_other_settings(tmp_path):
    docs = FakeDocuments(FILES + [make(13, 1, "old.pdf", year=2023)])
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    report = downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2023})))
    assert report.pass_number == 2 and 13 in docs.downloaded and report.complete


def test_every_year_when_no_year_is_given_including_files_without_one(tmp_path):
    docs = FakeDocuments([make(10, 1, "a.pdf", year=2024), make(11, 1, "b.pdf", year=2021), make(12, 1, "c.pdf", year=None)])
    downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset()))
    assert sorted(docs.downloaded) == [10, 11, 12] and (tmp_path / "out" / "client_1" / "no_year").is_dir()


def test_preview_says_how_many_clients_and_whether_it_will_continue(tmp_path):
    docs = FakeDocuments(FILES)
    clients = FakeClients([ANN, BOB, CARA])
    fresh = downloader(clients, docs).preview(request(tmp_path))
    assert (fresh.clients, fresh.resuming, fresh.remaining) == (3, False, 3) and not (tmp_path / "out").exists() and docs.downloaded == []
    docs.go_offline_after = 1
    downloader(clients, docs).run(request(tmp_path))
    later = downloader(clients, docs).preview(request(tmp_path))
    assert (later.clients, later.resuming, later.remaining) == (3, True, 3)


def test_a_damaged_plan_is_reported_and_never_replaced(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "bulk_run.json").write_text("{ not json")
    with pytest.raises(StateFileError, match="bulk_run.json is damaged"):
        downloader(FakeClients([ANN]), FakeDocuments(FILES)).run(request(tmp_path))
    assert (tmp_path / "out" / "bulk_run.json").read_text() == "{ not json"


def test_a_damaged_ledger_fails_that_client_only_and_is_not_overwritten(tmp_path):
    (tmp_path / "out" / "client_1").mkdir(parents=True)
    (tmp_path / "out" / "client_1" / "downloaded_files.json").write_text("garbage")
    docs = FakeDocuments(FILES)
    report = downloader(FakeClients([ANN, BOB]), docs).run(request(tmp_path))
    assert [c[0] for c in report.failed_clients] == [1] and "damaged" in report.failed_clients[0][2] and docs.downloaded == [20]
    assert (tmp_path / "out" / "client_1" / "downloaded_files.json").read_text() == "garbage"


def test_the_plan_is_never_left_half_written(tmp_path):
    downloader(FakeClients([ANN]), FakeDocuments(FILES)).run(request(tmp_path))
    assert not list((tmp_path / "out").rglob("*.tmp"))


# ------------------------------------------------------------------------------------------------ the file map
def section(tmp_path, client_id, *parts):
    return tmp_path / "out" / f"client_{client_id}" / "2024" / Path(*parts)


def test_each_section_gets_a_file_map_with_the_metadata_of_its_files(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf", kind="W2"), make(11, 1, "bank.pdf", kind="Bank statement"),
                          make(12, 1, "sent.pdf", up=UploadType.TO_CLIENT, kind="Return"), make(13, 1, "k1.pdf", cat=Category.BUSINESS, bns="Acme Ann LLC", kind="K-1")])
    downloader(FakeClients([ANN]), docs).run(request(tmp_path, upload_types=frozenset(UploadType)))
    mapped = json.loads((section(tmp_path, 1, "personal", "from_client") / "file_map.json").read_text())
    assert mapped["version"] == 1 and "Never open" in mapped["about"]
    first, second = mapped["files"]
    assert first == {"file": "redacted/w2.pdf", "file_id": 10, "file_type": "W2", "extension": ".pdf", "year": 2024, "category": "personal",
                     "business_name": "", "upload_type": "fromclient", "section": "from_client", "client_id": 1, "version": 1,
                     "uploaded_at": "01-02-2025 10:00 AM", "redaction": "redacted", "agent_may_read": True, "redactions": {"ssn": 1}}
    assert (second["file_id"], second["file_type"]) == (11, "Bank statement")
    assert (section(tmp_path, 1, "personal", "to_client") / "file_map.json").exists()    # every section has its own map
    business = json.loads((section(tmp_path, 1, "business", "NAME LLC".replace("NAME", "Acme NAME"), "from_client") / "file_map.json").read_text())["files"][0]
    assert business["category"] == "business" and business["business_name"] == "Acme NAME LLC"   # the same redacted name the folder has, never the raw one


def test_the_file_map_never_holds_more_than_the_paths_show(tmp_path):
    downloader(FakeClients([ANN]), FakeDocuments([make(10, 1, "Ann w2.pdf")])).run(request(tmp_path))
    text = (section(tmp_path, 1, "personal", "from_client") / "file_map.json").read_text()
    assert "Ann" not in text and "NAME w2.pdf" in text


def test_real_names_mode_keeps_the_real_names_in_the_map_like_the_folder_does(tmp_path):
    downloader(FakeClients([ANN]), FakeDocuments([make(10, 1, "Ann w2.pdf")])).run(request(tmp_path, real_names=True))
    entry = json.loads((tmp_path / "out" / "Ann Lee_1" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"][0]
    assert entry["file"] == "redacted/Ann w2.pdf"


def test_a_file_that_could_not_be_redacted_is_listed_but_flagged_not_for_agents(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf"), make(11, 1, "old.doc")])
    report = downloader(FakeClients([ANN]), docs, FakeRedaction(cannot={11})).run(request(tmp_path))
    entries = {e["file_id"]: e for e in json.loads((section(tmp_path, 1, "personal", "from_client") / "file_map.json").read_text())["files"]}
    assert entries[11]["redaction"] == "not_redacted" and entries[11]["agent_may_read"] is False and entries[11]["file"] == "unredacted/old.doc"
    assert entries[11]["reason"] == "old format" and "redactions" not in entries[11] and entries[10]["agent_may_read"] is True
    assert ledger_of(tmp_path, 1)["11"]["status"] == "unredacted"
    assert report.files_unredacted == 1 and report.clients_done == 1 and [p.name for p in report.unredacted_paths] == ["old.doc"]


def test_an_unredactable_file_is_not_tried_again_on_the_next_run(tmp_path):
    docs = FakeDocuments([make(11, 1, "old.doc")])
    downloader(FakeClients([ANN]), docs, FakeRedaction(cannot={11})).run(request(tmp_path))
    docs.downloaded.clear()
    downloader(FakeClients([ANN]), docs, FakeRedaction(cannot={11})).run(request(tmp_path))
    assert docs.downloaded == []


def test_a_failed_file_is_not_in_the_map(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf"), make(11, 1, "bad.pdf")])
    docs.failing = {11}
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    files = json.loads((section(tmp_path, 1, "personal", "from_client") / "file_map.json").read_text())["files"]
    assert [f["file_id"] for f in files] == [10]


def test_the_map_is_extended_not_rewritten_by_a_later_run(tmp_path):
    docs = FakeDocuments([make(10, 1, "w2.pdf")])
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    docs.files.append(make(12, 1, "new.pdf", kind="1099"))
    downloader(FakeClients([ANN]), docs).run(request(tmp_path))
    files = json.loads((section(tmp_path, 1, "personal", "from_client") / "file_map.json").read_text())["files"]
    assert [(f["file_id"], f["file_type"]) for f in files] == [(10, "W2"), (12, "1099")]


def test_a_damaged_map_fails_the_client_and_is_left_alone(tmp_path):
    folder = section(tmp_path, 1, "personal", "from_client")
    folder.mkdir(parents=True)
    (folder / "file_map.json").write_text("garbage")
    report = downloader(FakeClients([ANN]), FakeDocuments([make(10, 1, "w2.pdf")])).run(request(tmp_path))
    assert report.clients_failed == 1 and "file_map.json is damaged" in report.failed_clients[0][2] and (folder / "file_map.json").read_text() == "garbage"


def test_several_years_are_downloaded_and_the_others_are_not(tmp_path):
    docs = FakeDocuments([make(10, 1, "a.pdf", year=2024), make(11, 1, "b.pdf", year=2022), make(12, 1, "c.pdf", year=2019), make(13, 1, "d.pdf", year=None)])
    downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2022, 2024})))
    assert sorted(docs.downloaded) == [10, 11] and plan_of(tmp_path)["settings"]["years"] == [2022, 2024]


def test_an_unfinished_run_is_not_continued_with_other_years_but_the_same_years_in_another_order_are_the_same_run(tmp_path):
    docs = FakeDocuments(FILES)
    docs.offline = True
    downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2023, 2024})))
    with pytest.raises(UnfinishedRunConflict):
        downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2024})))
    docs.offline = False
    assert downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2024, 2023}))).resumed


def test_wider_years_plus_a_new_file_in_an_already_downloaded_year(tmp_path):
    docs = FakeDocuments([make(10, 1, "a.pdf", year=2024), make(11, 1, "w2.pdf", year=2023), make(12, 1, "b.pdf", year=2022)])
    downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2024})))
    assert docs.downloaded == [10]
    docs.files.append(make(13, 1, "new2024.pdf", year=2024))     # uploaded after the first run
    docs.files.append(make(14, 1, "a.pdf", year=2024))           # and one with the same name as a file already saved
    docs.downloaded.clear()
    report = downloader(FakeClients([ANN]), docs).run(BulkRequest(ClientSelection(), tmp_path / "out", years=frozenset({2022, 2023, 2024})))
    assert sorted(docs.downloaded) == [11, 12, 13, 14]            # 10 is not downloaded again; the new 2024 files and the added years are
    assert report.pass_number == 2 and report.files_already_handled == 1 and report.files_redacted == 4
    names = sorted(p.name for p in (tmp_path / "out" / "client_1" / "2024" / "personal" / "from_client" / "redacted").iterdir())
    assert names == ["a.pdf", "a_14.pdf", "new2024.pdf"]          # the earlier a.pdf is untouched
    mapped = json.loads((tmp_path / "out" / "client_1" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"]
    assert [f["file_id"] for f in mapped] == [10, 13, 14]         # the map kept the first run's entry and added the new ones
    assert sorted(ledger_of(tmp_path, 1)) == ["10", "11", "12", "13", "14"] and ledger_of(tmp_path, 1)["10"]["pass"] == 1
