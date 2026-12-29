"""`accountantws-tui bulk-download` end to end: fake server, real redaction, real files."""
import json
from pathlib import Path

import httpx
import pytest

from accountantws_tui.cli.exit_codes import ExitCode
from fake_server import FakeServer, file_row, pdf_bytes
from test_cli import ENV, invoke

ANN = {"id": 7, "user_full_name": "Ann Lee", "user_email": "ann@example.com", "user_first_name": "Ann", "user_last_name": "Lee"}
BOB = {"id": 8, "user_full_name": "Bob Ray", "user_email": "bob@example.com", "user_first_name": "Bob", "user_last_name": "Ray"}
BUSINESSES = [{"id": 1, "bns_user_id": 7, "bns_name": "Acme", "bns_type_name": "S Corp"}, {"id": 2, "bns_user_id": 8, "bns_name": "Rays", "bns_type_name": "LLC"}]


@pytest.fixture
def server():
    s = FakeServer()
    s.clients["active"] = [ANN, BOB]
    s.clients["bns_active"] = BUSINESSES
    s.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    s.files[("business", "internal")] = [file_row(6, "k1.pdf", bns="Acme")]
    s.blobs.update({5: pdf_bytes(), 6: pdf_bytes()})
    return s


def bulk(server, tmp_path, *args, json_out=True, **kwargs):
    argv = (["--json"] if json_out else []) + ["bulk-download", "--dest", str(tmp_path / "bulk"), *args]
    return invoke(server, argv, **kwargs)


def plan(tmp_path):
    return json.loads((tmp_path / "bulk" / "bulk_run.json").read_text())


def test_all_active_clients_are_downloaded_redacted_with_plan_ledger_and_file_maps(server, tmp_path):
    code, out, err = bulk(server, tmp_path, "--active", "--year", "2024")
    assert code == ExitCode.OK
    data = json.loads(out)      # stdout: exactly one JSON document
    assert data["clients"] == {"total": 2, "done": 2, "failed": 0, "pending": 0} and data["complete"] is True and data["interrupted"] is None
    assert data["files"] == {"redacted": 4, "unredacted": 0, "failed": 0, "already_handled": 0} and data["pass"] == 1 and data["resumed"] is False
    assert data["selection"] == {"mode": "all_active", "business_type": ""} and data["years"] == [2024] and data["real_names"] is False
    root = tmp_path / "bulk"
    assert (root / "client_7" / "2024" / "personal" / "from_client" / "redacted" / "w2.pdf").exists()
    assert (root / "client_8" / "downloaded_files.json").exists()
    mapped = json.loads((root / "client_7" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"][0]
    assert mapped["file"] == "redacted/w2.pdf" and mapped["file_type"] == "W2" and mapped["agent_may_read"] is True and mapped["client_id"] == 7
    assert (root / "client_7" / "2024" / "business" / "Acme" / "internal" / "file_map.json").exists()
    assert "Ann" not in out and "Ann" not in err and "Bob" not in out + err     # nothing an agent sees holds a client's name
    assert "Ann" not in (root / "bulk_run.json").read_text() and "client 1/2, id 7" in err and "Downloading and redacting w2.pdf" in err


def test_running_it_again_only_downloads_new_files(server, tmp_path):
    bulk(server, tmp_path, "--active", "--year", "2024")
    server.files[("personal", "fromclient")].append(file_row(9, "new.pdf"))
    server.blobs[9] = pdf_bytes()
    before = len([r for r in server.requests if r.url.host == "storage.test.example"])
    code, out, _ = bulk(server, tmp_path, "--active", "--year", "2024")
    data = json.loads(out)
    assert code == 0 and data["pass"] == 2 and data["resumed"] is False
    assert data["files"] == {"redacted": 2, "unredacted": 0, "failed": 0, "already_handled": 4}      # new.pdf, once for each client
    assert len([r for r in server.requests if r.url.host == "storage.test.example"]) - before == 2


def test_a_new_folder_downloads_everything_again(server, tmp_path):
    bulk(server, tmp_path, "--active", "--year", "2024")
    code, out, _ = invoke(server, ["--json", "bulk-download", "--active", "--year", "2024", "--dest", str(tmp_path / "fresh")])
    assert json.loads(out)["files"]["redacted"] == 4 and json.loads(out)["pass"] == 1


def test_a_business_type_selects_clients_and_every_file_of_them_is_downloaded(server, tmp_path):
    code, out, _ = bulk(server, tmp_path, "--business-type", "s corp", "--year", "2024")
    data = json.loads(out)
    assert code == 0 and [c["id"] for c in plan(tmp_path)["clients"]] == [7] and data["files"]["redacted"] == 2   # both the personal and the business file
    assert not (tmp_path / "bulk" / "client_8").exists()


def test_every_year_when_no_year_is_given(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "a.pdf", year=2024), file_row(7, "b.pdf", year=2021)]
    server.blobs[7] = pdf_bytes()
    data = json.loads(bulk(server, tmp_path, "--business-type", "S Corp")[1])
    assert data["years"] == [] and data["files"]["redacted"] == 3
    assert (tmp_path / "bulk" / "client_7" / "2021" / "personal" / "from_client" / "redacted" / "b.pdf").exists()


def test_unknown_business_type_is_not_found_and_nothing_is_written(server, tmp_path):
    code, out, _ = bulk(server, tmp_path, "--business-type", "Trust")
    assert code == ExitCode.NOT_FOUND and json.loads(out)["error"]["code"] == "business_type_not_found" and not (tmp_path / "bulk").exists()


def test_the_business_types_in_use_can_be_listed(server, tmp_path):
    code, out, _ = invoke(server, ["--json", "bulk-download", "--list-business-types"])
    assert code == 0 and json.loads(out) == {"business_types": ["LLC", "S Corp"]}
    assert invoke(server, ["bulk-download", "--list-business-types"])[1].splitlines() == ["LLC", "S Corp"]


def test_saying_which_clients_is_required(server, tmp_path):
    code, out, _ = bulk(server, tmp_path)
    assert code == ExitCode.USAGE and json.loads(out)["error"]["code"] == "no_selection"
    assert bulk(server, tmp_path, "--active", "--business-type", "LLC")[0] == ExitCode.USAGE      # not both


def test_dry_run_downloads_and_writes_nothing(server, tmp_path):
    code, out, _ = bulk(server, tmp_path, "--active", "--dry-run")
    assert code == 0 and json.loads(out) == {"dry_run": True, "clients": 2, "resuming": False, "remaining": 2}
    assert not (tmp_path / "bulk").exists() and not [r for r in server.requests if r.url.host == "storage.test.example"]


def test_a_file_that_cannot_be_redacted_is_listed_and_gives_exit_6(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "old.doc")]
    server.blobs[5] = b"\xd0\xcf\x11\xe0 raw"
    code, out, _ = bulk(server, tmp_path, "--business-type", "S Corp", "--year", "2024")
    data = json.loads(out)
    assert code == ExitCode.UNREDACTABLE and data["files"]["unredacted"] == 1 and data["unredactable"][0].endswith("unredacted/old.doc")
    mapped = json.loads((tmp_path / "bulk" / "client_7" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"][0]
    assert mapped["redaction"] == "not_redacted" and mapped["agent_may_read"] is False


class Flaky:
    """The network goes away after `after` file transfers, until `up` is set."""

    def __init__(self, server, after):
        self.server, self.after, self.transfers, self.up = server, after, 0, False

    def __call__(self, request: httpx.Request):
        if not self.up and self.transfers >= self.after:
            raise httpx.ConnectError("network is down")
        if request.url.host == "storage.test.example":
            self.transfers += 1
        return self.server(request)


def test_a_dropped_network_stops_the_run_with_exit_5_and_running_it_again_finishes_exactly_the_rest(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(100 + i, f"f{i}.pdf") for i in range(8)]
    server.blobs.update({100 + i: pdf_bytes() for i in range(8)})
    flaky = Flaky(server, after=3)
    first = bulk(flaky, tmp_path, "--active", "--year", "2024")
    data = json.loads(first[1])
    assert first[0] == ExitCode.SERVER_ERROR and data["interrupted"] == "network" and data["complete"] is False
    assert [c["status"] for c in plan(tmp_path)["clients"]] == ["pending", "pending"] and flaky.transfers == 3
    flaky.up = True
    second = bulk(flaky, tmp_path, "--active", "--year", "2024")
    data = json.loads(second[1])
    assert second[0] == 0 and data["resumed"] is True and data["complete"] is True and data["pass"] == 1
    assert flaky.transfers == 18 and [c["status"] for c in plan(tmp_path)["clients"]] == ["done", "done"]   # 2 clients x 9 files (8 personal + 1 business), each fetched exactly once


def test_another_set_of_options_cannot_continue_an_unfinished_run(server, tmp_path):
    flaky = Flaky(server, after=1)    # one file is saved, then the network goes away: the run is left unfinished
    assert bulk(flaky, tmp_path, "--active", "--year", "2024")[0] == ExitCode.SERVER_ERROR
    code, out, _ = bulk(server, tmp_path, "--active", "--year", "2023")
    assert code == ExitCode.STATE_FILE and json.loads(out)["error"]["code"] == "unfinished_run_conflict" and json.loads(out)["error"]["exit_code_name"] == "state_file"


def test_a_damaged_plan_gives_exit_7(server, tmp_path):
    (tmp_path / "bulk").mkdir()
    (tmp_path / "bulk" / "bulk_run.json").write_text("nope")
    code, out, _ = bulk(server, tmp_path, "--active")
    assert code == ExitCode.STATE_FILE and json.loads(out)["error"]["code"] == "state_file"


def test_a_client_that_fails_is_reported_and_exit_is_partial(server, tmp_path):
    server.blobs.pop(5)    # the server cannot produce this file
    code, out, _ = bulk(server, tmp_path, "--business-type", "S Corp", "--year", "2024")
    data = json.loads(out)
    assert code == ExitCode.PARTIAL and data["clients"]["failed"] == 1 and data["files"]["failed"] == 1 and data["failed_clients"][0]["id"] == 7


def test_real_names_flag_names_the_folder_after_the_client_and_is_reported(server, tmp_path):
    data = json.loads(bulk(server, tmp_path, "--business-type", "S Corp", "--year", "2024", "--real-names")[1])
    assert data["real_names"] is True and (tmp_path / "bulk" / "Ann Lee_7" / "2024" / "personal" / "from_client" / "redacted" / "w2.pdf").exists()


def test_the_cli_has_no_way_to_turn_redaction_off_or_to_add_names_for_every_client(server, tmp_path):
    for flag in (["--no-redact"], ["--redact", "off"], ["--name", "Maria Lopez"], ["--names-file", "x"], ["--unredacted"]):
        assert bulk(server, tmp_path, "--active", *flag)[0] == ExitCode.USAGE
    assert not (tmp_path / "bulk").exists()


def test_the_usage_guide_explains_the_state_files_and_the_file_map(server):
    out = invoke(server, ["usage"], env={})[1]
    assert "`bulk-download`" in out and "## `file_map.json` and the bulk download files" in out and "`file_type`" in out and "`agent_may_read`" in out
    assert "| 7 | `state_file` |" in out and "downloaded_files.json" in out and "bulk_run.json" in out


def test_several_years_as_a_list_a_range_or_repeated_flags(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "a.pdf", year=2024), file_row(7, "b.pdf", year=2022), file_row(8, "c.pdf", year=2021), file_row(9, "d.pdf", year=2019)]
    server.blobs.update({7: pdf_bytes(), 8: pdf_bytes(), 9: pdf_bytes()})
    for index, years in enumerate([["--year", "2021-2022,2024"], ["--year", "2021", "--year", "2022", "--year", "2024"], ["--year", "2021 - 2022", "--year", "2024"]]):
        code, out, _ = invoke(server, ["--json", "bulk-download", "--business-type", "S Corp", "--dest", str(tmp_path / f"d{index}"), *years])
        data = json.loads(out)
        assert code == 0 and data["years"] == [2021, 2022, 2024] and data["files"]["redacted"] == 3 + 1      # a, b, c and the business file (k1: 2024)
    assert not (tmp_path / "d0" / "client_7" / "2019").exists()


def test_a_later_run_with_more_years_only_adds_the_new_years(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "a.pdf", year=2024), file_row(7, "b.pdf", year=2022)]
    server.blobs[7] = pdf_bytes()
    first = json.loads(bulk(server, tmp_path, "--business-type", "S Corp", "--year", "2024")[1])
    second = json.loads(bulk(server, tmp_path, "--business-type", "S Corp", "--year", "2022-2024")[1])
    assert first["files"]["redacted"] == 2 and second["files"] == {"redacted": 1, "unredacted": 0, "failed": 0, "already_handled": 2} and second["pass"] == 2


def test_a_bad_year_is_a_usage_error_and_nothing_is_written(server, tmp_path):
    for bad in ("abc", "24", "2024-2021", "1800", "2020,x"):
        code, out, _ = bulk(server, tmp_path, "--active", "--year", bad)
        assert code == ExitCode.USAGE and json.loads(out)["error"]["code"] == "invalid_year", bad
    assert not (tmp_path / "bulk").exists()
