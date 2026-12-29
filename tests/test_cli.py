import io
import json
from pathlib import Path

import httpx
import pytest

from accountantws_tui.cli import main
from accountantws_tui.cli.exit_codes import ExitCode
from fake_server import BASE, FakeServer, file_row, pdf_bytes

ENV = {"ACCOUNTANTWS_URL": BASE, "ACCOUNTANTWS_ADMIN_CODE": "3_Firm", "ACCOUNTANTWS_EMAIL": "boss@firm.com", "ACCOUNTANTWS_PASSWORD": "secret", "ACCOUNTANTWS_REDACTION_KEY": "test-key"}


def invoke(server, argv, env=ENV, stdin="", tmp_path=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, env=env, stdin=io.StringIO(stdin), stdout=out, stderr=err, transport=httpx.MockTransport(server),
                settings_path=(tmp_path / "settings.json") if tmp_path else Path("/nonexistent/settings.json"))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def server():
    s = FakeServer()
    s.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    s.files[("business", "internal")] = [file_row(6, "k1.pdf", bns="Acme")]
    s.blobs.update({5: pdf_bytes(), 6: pdf_bytes()})
    return s


def test_export_json_output_is_one_document_and_files_are_saved(server, tmp_path):
    code, out, err = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path / "o")])
    assert code == ExitCode.OK
    data = json.loads(out)  # stdout is exactly one JSON document
    assert data["client"]["id"] == 7 and data["counts"] == {"downloaded": 2, "failed": 0, "unredactable": 0}
    assert data["client"]["name"].startswith("NAME-") and "Ann" not in out   # the CLI never prints the client's name
    assert len(list((tmp_path / "o").rglob("*.pdf"))) == 2 and len(data["downloaded"]) == 2 and "client_7" in data["downloaded"][0]
    assert all(path.split("/")[-2] == "redacted" for path in data["downloaded"])
    assert data["redaction"]["enabled"] is True and data["redaction"]["ein"] is False
    assert "Downloading and redacting w2.pdf" in err  # progress goes to stderr


def test_export_text_output_and_quiet(server, tmp_path):
    code, out, err = invoke(server, ["--quiet", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    assert code == 0 and out.startswith("Downloaded 2 redacted file(s) for NAME-") and err == ""


def test_export_respects_category_and_kind_flags(server, tmp_path):
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--category", "personal", "--dest", str(tmp_path)])
    assert json.loads(out)["counts"]["downloaded"] == 1
    server.files[("personal", "toclient")] = [file_row(8, "sent.pdf")]
    server.blobs[8] = pdf_bytes()
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--category", "personal", "--kind", "toclient", "--dest", str(tmp_path)])
    assert [p.split("/")[-1] for p in json.loads(out)["downloaded"]] == ["sent.pdf"]


def test_partial_failure_exit_code_and_report(server, tmp_path):
    server.files[("personal", "fromclient")].append(file_row(9, "signed.pdf"))  # no blob -> cannot be produced
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    data = json.loads(out)
    assert code == ExitCode.PARTIAL and data["counts"] == {"downloaded": 2, "failed": 1, "unredactable": 0} and data["failures"][0]["name"] == "signed.pdf"


def test_client_not_found(server, tmp_path):
    code, out, err = invoke(server, ["--json", "export-files", "--email", "nobody@x.com", "--year", "2024", "--dest", str(tmp_path)])
    assert code == ExitCode.NOT_FOUND
    assert json.loads(out)["error"]["code"] == "client_not_found" and "error:" in err


def test_find_client(server):
    code, out, _ = invoke(server, ["--json", "find-client", "--email", "ANN@example.com"])
    assert code == 0 and json.loads(out)["client"] == {"id": 7, "name": "Ann Lee", "email": "Ann@Example.com"}
    code, out, _ = invoke(server, ["find-client", "--email", "ann@example.com"])
    assert out.strip() == "Ann Lee (id 7) <Ann@Example.com>"


def test_wrong_password_exit_code(server):
    code, out, err = invoke(server, ["--json", "find-client", "--email", "a@b.com"], env={**ENV, "ACCOUNTANTWS_PASSWORD": "bad"})
    assert code == ExitCode.LOGIN_FAILED and json.loads(out)["error"]["code"] == "login_failed"
    assert "bad" not in out + err


def test_password_from_stdin_and_missing_details(server):
    env = {k: v for k, v in ENV.items() if k != "ACCOUNTANTWS_PASSWORD"}
    assert invoke(server, ["find-client", "--email", "ann@example.com", "--password-stdin"], env=env, stdin="secret\n")[0] == 0
    code, out, err = invoke(server, ["--json", "find-client", "--email", "ann@example.com"], env=env)  # no password anywhere, must NOT prompt
    assert code == ExitCode.USAGE and "password" in err and json.loads(out)["error"]["code"] == "missing_connection_details"


def test_no_password_flag_exists(server):
    code, _, err = invoke(server, ["find-client", "--email", "a@b.com", "--password", "secret"])
    assert code == ExitCode.USAGE


def test_bad_arguments_exit_code_2(server):
    assert invoke(server, ["export-files", "--email", "a@b.com"])[0] == ExitCode.USAGE  # --year missing
    assert invoke(server, ["export-files", "--email", "a@b.com", "--year", "2024", "--kind", "nope"])[0] == ExitCode.USAGE
    assert invoke(server, [])[0] == ExitCode.USAGE
    assert invoke(server, ["--help"])[0] == ExitCode.OK


def test_flags_override_env_and_saved_settings(server, tmp_path):
    from accountantws_tui.config import Settings
    Settings(base_url="https://wrong.example", admin_code="x", email="x@x.com").save(tmp_path / "settings.json")
    code, _, _ = invoke(server, ["find-client", "--email", "ann@example.com", "--url", BASE, "--admin-code", "3_Firm", "--login-email", "boss@firm.com"],
                        env={"ACCOUNTANTWS_PASSWORD": "secret"}, tmp_path=tmp_path)
    assert code == 0  # url/admin/email from flags beat the saved wrong values


def test_unreachable_server_is_a_server_error(tmp_path):
    def boom(request):
        raise httpx.ConnectError("refused")
    out, err = io.StringIO(), io.StringIO()
    code = main(["find-client", "--email", "a@b.com"], env=ENV, stdin=io.StringIO(), stdout=out, stderr=err, transport=httpx.MockTransport(boom), settings_path=tmp_path / "s.json")
    assert code == ExitCode.SERVER_ERROR


def test_global_flags_work_before_or_after_the_command(server):
    after = invoke(server, ["find-client", "--email", "ann@example.com", "--json"])
    before = invoke(server, ["--json", "find-client", "--email", "ann@example.com"])
    assert after[0] == before[0] == 0 and json.loads(after[1]) == json.loads(before[1])


def test_exit_codes_command_needs_no_login_and_matches_the_enum(server):
    code, out, _ = invoke(server, ["exit-codes", "--json"], env={})  # no connection details at all
    assert code == 0
    listed = json.loads(out)["exit_codes"]
    assert [c["code"] for c in listed] == [int(c) for c in ExitCode]
    assert all(c["meaning"] for c in listed) and {"ok", "partial", "usage", "login_failed", "not_found", "server_error", "unredactable", "state_file"} == {c["name"] for c in listed}
    assert server.requests == []  # never contacted the server
    text = invoke(server, ["exit-codes"], env={})[1]
    assert "login_failed" in text


def test_error_documents_carry_the_exit_code(server):
    _, out, _ = invoke(server, ["--json", "find-client", "--email", "nobody@x.com"])
    error = json.loads(out)["error"]
    assert error["exit_code"] == 4 and error["exit_code_name"] == "not_found"


def test_usage_guide_is_markdown_needs_no_login_and_covers_every_command(server):
    code, out, _ = invoke(server, ["usage"], env={})
    assert code == 0 and server.requests == []
    assert out.startswith("# accountantws-tui: usage guide for agents")
    from accountantws_tui.cli.commands import default_commands
    for command in default_commands():
        assert f"### `{command.name}`" in out
    for name in ("ACCOUNTANTWS_PASSWORD", "--password-stdin", "## Exit codes", "login_failed", "--year", "Repeatable"):
        assert name in out
    assert "| `--password`" not in out and "--password " not in out  # never advertises a password flag
    wrapped = json.loads(invoke(server, ["usage", "--json"], env={})[1])
    assert wrapped["usage_markdown"].strip() == out.strip()


def test_every_command_documents_itself():
    from accountantws_tui.cli.commands import default_commands
    import argparse
    for command in default_commands():
        parser = argparse.ArgumentParser(add_help=False)
        command.add_arguments(parser)
        assert all(a.help for a in parser._actions), f"{command.name}: every flag needs help text"
        if command.needs_connection:
            assert command.examples, f"{command.name}: add at least one example"
            assert command.output_example is not None, f"{command.name}: add an output_example"


def test_documented_json_examples_match_real_output(server, tmp_path):
    from accountantws_tui.cli.commands import default_commands
    runs = {"find-client": ["find-client", "--email", "ann@example.com", "--json"],
            "export-files": ["export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path), "--json"]}
    server.files[("personal", "fromclient")].append(file_row(9, "signed.pdf"))  # no blob: a download failure
    server.files[("personal", "fromclient")].append(file_row(10, "old.doc"))
    server.blobs[10] = b"x"                                                    # cannot be redacted
    for command in default_commands():
        if command.name in runs:
            actual = json.loads(invoke(server, runs[command.name])[1])
            assert set(actual) == set(command.output_example), command.name
            for key, value in command.output_example.items():
                if isinstance(value, dict):
                    assert set(actual[key]) == set(value), f"{command.name}.{key}"
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    assert set(actual[key][0]) == set(value[0]), f"{command.name}.{key}[0]"


def test_unredactable_files_are_kept_in_unredacted_folder_listed_with_path_and_exit_code_6(server, tmp_path):
    server.files[("personal", "fromclient")].append(file_row(10, "old return.doc"))
    server.blobs[10] = b"legacy"
    code, out, err = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    data = json.loads(out)
    assert code == ExitCode.UNREDACTABLE == 6
    [item] = data["unredactable"]
    assert item["id"] == 10 and item["name"] == "old return.doc" and "old Office format" in item["reason"]
    assert item["path"].split("/")[-2] == "unredacted" and (tmp_path / "client_7" / "2024" / "personal" / "from_client" / "unredacted" / "old return.doc").read_bytes() == b"legacy"
    assert data["counts"] == {"downloaded": 2, "failed": 0, "unredactable": 1}
    assert item["path"] not in data["downloaded"] and not list(tmp_path.rglob("redacted/*.doc"))
    text_code, text_out, _ = invoke(server, ["export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    assert text_code == 6 and "could NOT be redacted" in text_out and "UNREDACTED" in text_out and "old return.doc" in text_out and "unredacted/old return.doc" in text_out


def test_file_names_in_cli_output_are_redacted(server, tmp_path):
    server.files[("personal", "fromclient")].append(file_row(10, "Ann Lee SSN 123-45-6789.doc"))
    server.blobs[10] = b"x"
    code, out, err = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    assert code == 6 and "Ann" not in out + err and "6789" not in out + err
    item = json.loads(out)["unredactable"][0]
    assert "NAME-" in item["name"] and "NAME-" in item["path"] and "Ann" not in item["path"]   # the kept copy's path is redacted too
    assert list(tmp_path.rglob("unredacted/NAME-*"))


def test_there_is_no_way_to_switch_redaction_off_from_the_cli(server, tmp_path, monkeypatch):
    # no flag...
    for flag in ("--no-redact", "--redact=false", "--redact", "--skip-redaction", "--unredacted"):
        assert invoke(server, ["export-files", "--email", "ann@example.com", "--year", "2024", flag])[0] == ExitCode.USAGE
    # ...no environment variable or saved setting, and the request the command builds always has redaction on
    from accountantws_tui.cli.commands.export_files import ExportFilesCommand
    import argparse
    seen = []
    class Spy:
        def export(self, request, progress):
            seen.append(request)
            raise RuntimeError("stop")
    from accountantws_tui.services import Services
    from accountantws_tui.config import Settings
    parser = argparse.ArgumentParser()
    ExportFilesCommand().add_arguments(parser)
    args = parser.parse_args(["--email", "a@b.com", "--year", "2024"])
    with pytest.raises(RuntimeError):
        ExportFilesCommand().run(args, Services(Settings(), Spy(), None), None)
    assert seen[0].redact is True
    spoof = {**ENV, "ACCOUNTANTWS_REDACT": "0", "REDACT": "false", "ACCOUNTANTWS_NO_REDACTION": "1"}
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)], env=spoof)
    assert json.loads(out)["redaction"]["enabled"] is True
    import re
    option_names = [o for a in _export_parser()._actions for o in a.option_strings]
    assert [o for o in option_names if "redact" in o] == ["--redact-ein"]


def _export_parser():
    import argparse
    from accountantws_tui.cli.commands.export_files import ExportFilesCommand
    parser = argparse.ArgumentParser()
    ExportFilesCommand().add_arguments(parser)
    return parser


def test_redact_ein_flag_is_passed_through(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes("EIN 12-3456789")
    off = json.loads(invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path / "a")])[1])
    on = json.loads(invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--redact-ein", "--dest", str(tmp_path / "b")])[1])
    assert off["redaction"]["files"][0]["counts"].get("ein") is None and on["redaction"]["ein"] is True and on["redaction"]["files"][0]["counts"]["ein"] == 1


def test_usage_guide_explains_redaction_and_exit_6(server):
    out = invoke(server, ["usage"], env={})[1]
    assert "## Redaction (always on in the CLI)" in out and "cannot be switched off" in out and "`unredactable`" in out
    assert "| 6 | `unredactable` |" in out and "--redact-ein" in out and "`unredacted/` (NOT safe" in out and "NEVER open" in out


# ------------------------------------------------------------------------------------------------ extra names (--name, --names-file)
def _text_of(path):
    import pymupdf
    return "".join(page.get_text() for page in pymupdf.open(path))


def _export(server, tmp_path, *extra, json_out=True):
    argv = (["--json"] if json_out else []) + ["export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path), *extra]
    return invoke(server, argv)


def _one_file_with_a_stranger(server):
    server.files[("personal", "fromclient")] = [file_row(5, "Maria Lopez w2.pdf")]
    server.blobs[5] = pdf_bytes("Signed by Maria Lopez and Carlos Lopez|Taxpayer Ann Lee")


def test_name_flag_redacts_the_extra_people_in_the_files_and_in_the_file_names(server, tmp_path):
    _one_file_with_a_stranger(server)
    code, out, err = _export(server, tmp_path / "plain")                    # without the flag only the client is known
    plain = json.loads(out)
    saved = Path(plain["redaction"]["files"][0]["path"])
    assert "Lopez" in _text_of(saved) and plain["redaction"]["extra_names"] == 0
    code, out, err = _export(server, tmp_path / "named", "--name", "Maria Lopez", "--name", "Lopez, Carlos")
    data = json.loads(out)
    assert code == 0 and data["redaction"]["extra_names"] == 2
    item = data["redaction"]["files"][0]
    assert "Lopez" not in _text_of(item["path"]) and "Lopez" not in item["path"] and "Lopez" not in item["name"]
    assert "Ann" not in _text_of(item["path"])                              # the client is still redacted
    assert item["counts"]["name"] >= 3


def test_names_file_ignores_blank_lines_and_comments(server, tmp_path):
    _one_file_with_a_stranger(server)
    names = tmp_path / "names.txt"
    names.write_text("# family\n\nMaria Lopez\n   \n  # another comment\nCarlos Lopez\n", encoding="utf-8")
    code, out, err = _export(server, tmp_path / "out", "--names-file", str(names))
    data = json.loads(out)
    assert code == 0 and data["redaction"]["extra_names"] == 2
    assert "Lopez" not in _text_of(data["redaction"]["files"][0]["path"])


def test_name_and_names_file_are_combined_and_repeats_count_once(server, tmp_path):
    _one_file_with_a_stranger(server)
    names = tmp_path / "names.txt"
    names.write_text("Carlos Lopez\nmaria lopez\n", encoding="utf-8")
    code, out, _ = _export(server, tmp_path / "out", "--name", "Maria Lopez", "--names-file", str(names))
    assert json.loads(out)["redaction"]["extra_names"] == 2


def test_the_extra_names_are_never_printed_or_logged(server, tmp_path):
    _one_file_with_a_stranger(server)
    for json_out in (True, False):
        code, out, err = _export(server, tmp_path / str(json_out), "--name", "Maria Lopez", "--name", "Carlos Lopez", json_out=json_out)
        assert "Lopez" not in out + err and "Maria" not in out + err and "Carlos" not in out + err
    text = _export(server, tmp_path / "t", "--name", "Maria Lopez", json_out=False)[1]
    assert "Also redacted 1 extra name(s)" in text


def test_a_bad_name_is_a_usage_error_that_does_not_repeat_it_and_nothing_is_downloaded(server, tmp_path):
    _one_file_with_a_stranger(server)
    code, out, err = _export(server, tmp_path / "out", "--name", "Maria Lopez", "--name", "123-45-6789")
    error = json.loads(out)["error"]
    assert code == ExitCode.USAGE and error["exit_code_name"] == "usage" and error["code"] == "invalid_name"
    assert "name 2" in error["message"] and "6789" not in out + err
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").rglob("*.pdf"))


def test_an_unreadable_names_file_is_a_usage_error(server, tmp_path):
    code, out, _ = _export(server, tmp_path / "out", "--names-file", str(tmp_path / "nope.txt"))
    error = json.loads(out)["error"]
    assert code == ExitCode.USAGE and error["code"] == "names_file_unreadable"


def test_the_extra_names_never_switch_redaction_off_and_the_request_carries_them():
    import argparse
    from accountantws_tui.cli.commands.export_files import ExportFilesCommand
    parser = argparse.ArgumentParser()
    ExportFilesCommand().add_arguments(parser)
    args = parser.parse_args(["--email", "a@b.com", "--year", "2024", "--name", "Maria Lopez; Sofia", "--name", "maria lopez"])
    assert ExportFilesCommand._extra_names(args) == ("Maria Lopez", "Sofia")
    assert [o for a in parser._actions for o in a.option_strings if "redact" in o] == ["--redact-ein"]   # still the only redaction flag


def test_usage_guide_and_help_explain_the_extra_names(server, capsys):
    guide = invoke(server, ["usage"], env={})[1]
    assert "--name" in guide and "--names-file" in guide and "`redaction.extra_names`" in guide and "never printed or saved" in guide
    assert invoke(server, ["export-files", "--help"], env={})[0] == ExitCode.OK      # argparse prints --help on the real stdout
    help_text = capsys.readouterr().out
    assert "--name NAME" in help_text and "--names-file FILE" in help_text and "never printed or saved" in help_text.replace("\n", " ").replace("  ", " ")


# ------------------------------------------------------------------------------------------------ --real-names
def test_by_default_the_cli_folder_and_file_names_are_tokens_and_the_result_says_so(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "Ann Lee w2.pdf")]
    code, out, err = _export(server, tmp_path)
    data = json.loads(out)
    path = data["redaction"]["files"][0]["path"]
    assert data["real_names"] is False and "client_7" in path and "Ann" not in path + out + err


def test_real_names_flag_uses_the_clients_name_and_the_original_file_names(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(5, "Ann Lee w2.pdf")]
    server.blobs[5] = pdf_bytes("Taxpayer Ann Lee SSN 123-45-6789")
    code, out, err = _export(server, tmp_path, "--real-names")
    data = json.loads(out)
    path = Path(data["redaction"]["files"][0]["path"])
    assert code == 0 and data["real_names"] is True
    assert path == tmp_path / "Ann Lee_7/2024/personal/from_client/redacted/Ann Lee w2.pdf" and path.exists()
    text = _text_of(path)
    assert "123-45-6789" not in text and "Ann" not in text                        # the CONTENT is still redacted
    assert "Ann" not in err and '"name": "NAME-' in out                          # the names printed besides the paths stay redacted (progress too)
    assert "NAME-" in data["client"]["name"] and "Ann" not in data["client"]["name"]


def test_real_names_keeps_a_file_that_cannot_be_redacted_under_its_real_name_in_unredacted(server, tmp_path):
    server.files[("personal", "fromclient")] = [file_row(10, "Ann old return.doc")]
    server.blobs[10] = b"x"
    code, out, _ = _export(server, tmp_path, "--real-names")
    item = json.loads(out)["unredactable"][0]
    assert code == 6 and Path(item["path"]) == tmp_path / "Ann Lee_7/2024/personal/from_client/unredacted/Ann old return.doc"


def test_real_names_never_switches_redaction_off():
    import argparse
    from accountantws_tui.cli.commands.export_files import ExportFilesCommand
    parser = argparse.ArgumentParser()
    ExportFilesCommand().add_arguments(parser)
    assert parser.parse_args(["--email", "a@b.com", "--year", "2024", "--real-names"]).real_names is True
    assert [o for a in parser._actions for o in a.option_strings if "redact" in o] == ["--redact-ein"]


def test_export_files_keeps_the_file_map_and_ledger_and_a_damaged_ledger_gives_exit_7(server, tmp_path):
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    assert code == 0
    mapped = json.loads((tmp_path / "client_7" / "2024" / "personal" / "from_client" / "file_map.json").read_text())["files"][0]
    assert mapped["file"] == "redacted/w2.pdf" and mapped["file_type"] == "W2" and (tmp_path / "client_7" / "downloaded_files.json").exists()
    (tmp_path / "client_7" / "downloaded_files.json").write_text("garbage")
    code, out, _ = invoke(server, ["--json", "export-files", "--email", "ann@example.com", "--year", "2024", "--dest", str(tmp_path)])
    assert code == ExitCode.STATE_FILE and json.loads(out)["error"]["code"] == "state_file"
    assert (tmp_path / "client_7" / "downloaded_files.json").read_text() == "garbage"
