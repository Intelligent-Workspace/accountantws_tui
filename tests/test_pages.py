import asyncio

import httpx
from textual.widgets import Button, Checkbox, ContentSwitcher, Input, Label, OptionList, Static

from accountantws_tui.api import ApiSession, Credentials
from accountantws_tui.app import AccountantWsApp
from accountantws_tui.config import Settings
from accountantws_tui.ui.pages import Page, PageSpec, default_pages
from fake_server import BASE, FakeServer, file_row, pdf_bytes


def run(scenario):
    asyncio.run(scenario())


def make_app(tmp_path, server, pages=None):
    session = ApiSession(BASE, transport=httpx.MockTransport(server))
    session.login(Credentials("3_Firm", "boss@firm.com", "secret"))
    app = AccountantWsApp(Settings(download_dir=str(tmp_path / "out")), settings_path=tmp_path / "s.json", pages=pages)
    return app, session


async def submit_export(app, pilot, email="ann@example.com"):
    page = app.screen.query_one("#export")
    page.query_one("#email", Input).value = email
    page.query_one("#year", Input).value = "2024"
    page.query_one("#download", Button).press()
    await app.workers.wait_for_complete()
    await pilot.pause()
    return page


def test_successful_download_shows_summary_notification_and_open_folder(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            result = page.query_one("#result", Static)
            assert "Saved 1 redacted file(s) for Ann Lee" in str(result.render())
            assert result.has_class("ok")
            assert page.query_one("#progress").has_class("hidden")
            assert not page.query_one("#download", Button).disabled
            assert not page.query_one("#open_folder").has_class("hidden")
            assert any(n.title == "Download finished" and n.severity == "information" for n in app._notifications)
    run(scenario)


def test_unknown_client_shows_warning(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, FakeServer())
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot, email="nobody@x.com")
            assert "No client with email" in str(page.query_one("#result", Static).render())
            assert page.query_one("#result").has_class("warning")
            assert any(n.severity == "warning" for n in app._notifications)
    run(scenario)


def test_partial_failure_lists_the_failed_file(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "ok.pdf"), file_row(6, "signed.pdf")]
    server.blobs[5] = pdf_bytes()  # file 6 has no blob -> server says "error"

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            text = str(page.query_one("#result", Static).render())
            assert "Saved 1 redacted file(s)" in text and "1 file(s) could not be downloaded" in text and "signed.pdf" in text
            assert page.query_one("#result").has_class("warning")
    run(scenario)


def test_no_matching_files_says_so(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, FakeServer())
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            assert "No files found" in str(page.query_one("#result", Static).render())
    run(scenario)


def test_invalid_form_does_not_start_a_download(tmp_path):
    server = FakeServer()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            page.query_one("#year", Input).value = "abc"
            page.query_one("#download", Button).press()
            await pilot.pause()
            assert "numeric year" in str(page.query_one("#result", Static).render())
            assert not any(r.url.path == "/api/userlist/" for r in server.requests)
    run(scenario)


class HelloPage(Page):
    slug = "hello"
    title = "Hello"

    def compose(self):
        yield Label("hello page body", id="body")


def test_new_pages_appear_in_sidebar_and_can_be_switched_to(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, FakeServer(), pages=default_pages() + [PageSpec.of(HelloPage)])
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            sidebar = app.screen.query_one("#sidebar", OptionList)
            assert [sidebar.get_option_at_index(i).prompt for i in range(sidebar.option_count)] == ["Download client files", "Bulk download", "Find a client", "Hello"]
            switcher = app.screen.query_one("#content", ContentSwitcher)
            assert switcher.current == "export"
            sidebar.highlighted = 3
            await pilot.pause()
            assert switcher.current == "hello"
    run(scenario)


def test_find_client_page_shows_client_and_not_found(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, FakeServer())
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            app.screen.query_one("#sidebar", OptionList).highlighted = 2
            await pilot.pause()
            page = app.screen.query_one("#find_client")
            for email, expected in (("ann@example.com", "Ann Lee (id 7)"), ("nobody@x.com", "No client with email nobody@x.com")):
                page.query_one("#email", Input).value = email
                page.query_one("#find", Button).press()
                await app.workers.wait_for_complete()
                await pilot.pause()
                assert expected in str(page.query_one("#result", Static).render())
    run(scenario)



def test_redaction_is_on_by_default_warns_when_off_and_is_never_remembered(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, FakeServer())
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            redact, ein = page.query_one("#redact", Checkbox), page.query_one("#redact_ein", Checkbox)
            assert redact.value is True and ein.value is False
            redact.value = False
            await pilot.pause()
            assert "WITHOUT redaction" in str(page.query_one("#redact_warning", Static).render()) and ein.disabled
            redact.value = True
            await pilot.pause()
            assert str(page.query_one("#redact_warning", Static).render()) == "" and not ein.disabled
        import json
        saved = json.loads((tmp_path / "s.json").read_text()) if (tmp_path / "s.json").exists() else {}
        assert not [key for key in saved if "redact" in key]   # nothing about redaction is written to the settings file
    run(scenario)


def test_unchecking_redaction_in_the_tui_saves_the_raw_file(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes("SSN 123-45-6789")

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            app.screen.query_one("#export").query_one("#redact", Checkbox).value = False
            await pilot.pause()
            page = await submit_export(app, pilot)
            assert "WITHOUT redaction" in str(page.query_one("#result", Static).render())
            assert page.query_one("#result").has_class("warning")
    run(scenario)
    import pymupdf
    assert "123-45-6789" in pymupdf.open(tmp_path / "out/Ann Lee_7/2024/personal/from_client/unredacted/w2.pdf")[0].get_text()


def test_unredactable_files_are_shown_by_name_in_red(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf"), file_row(6, "Ann old return.doc")]
    server.blobs.update({5: pdf_bytes(), 6: b"legacy"})

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            text = str(page.query_one("#result", Static).render())
            assert "could NOT be redacted" in text and "UNREDACTED" in text and "Ann old return.doc" in text and "old Office format" in text
            assert "unredacted" in text.split("old Office format")[1]   # the path of the kept copy is shown
            assert page.query_one("#result").has_class("error")
            assert any(n.severity == "error" and "NOT redacted" in n.message for n in app._notifications)
    run(scenario)
    kept = list((tmp_path / "out").rglob("*.doc"))
    assert len(kept) == 1 and kept[0].parent.name == "unredacted"   # kept for manual redaction, never in the redacted folder


# ------------------------------------------------------------------------------------------------ extra names to redact
def _stranger_server():
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "Maria Lopez w2.pdf")]
    server.blobs[5] = pdf_bytes("Signed by Maria Lopez and Carlos Lopez|Taxpayer Ann Lee")
    return server


def _saved_text(tmp_path):
    import pymupdf
    files = list((tmp_path / "out").rglob("redacted/*.pdf"))
    assert len(files) == 1
    return files[0], "".join(page.get_text() for page in pymupdf.open(files[0]))


def test_names_typed_in_the_field_are_redacted_like_the_client(tmp_path):
    server = _stranger_server()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            assert page.query_one("#extra_names", Input).value == ""          # empty at every start: never remembered
            page.query_one("#extra_names", Input).value = "Maria Lopez; Lopez, Carlos"
            await submit_export(app, pilot)
            assert "Saved 1 redacted file(s)" in str(page.query_one("#result", Static).render())
    run(scenario)
    path, text = _saved_text(tmp_path)
    assert "Lopez" not in text and "Maria" not in text and "Ann" not in text          # the CONTENT is redacted
    assert path.name == "Maria Lopez w2.pdf" and "Ann Lee_7" in str(path)             # the TUI keeps the real names on disk by default


def test_without_names_only_the_client_is_redacted(tmp_path):
    server = _stranger_server()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            await submit_export(app, pilot)
    run(scenario)
    _, text = _saved_text(tmp_path)
    assert "Lopez" in text and "Ann" not in text


def test_a_bad_name_is_explained_and_nothing_is_downloaded(tmp_path):
    server = _stranger_server()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            page.query_one("#extra_names", Input).value = "Maria Lopez; 123-45-6789"
            page = await submit_export(app, pilot)
            result = page.query_one("#result", Static)
            assert result.has_class("warning") and "Name 2 contains a digit" in str(result.render()) and "6789" not in str(result.render())
            assert not page.query_one("#download", Button).disabled
    run(scenario)
    assert not list((tmp_path / "out").rglob("*.pdf")) if (tmp_path / "out").exists() else True


def test_the_names_field_is_off_when_redaction_is_off_and_the_names_are_not_used(tmp_path):
    server = _stranger_server()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            assert not page.query_one("#extra_names", Input).disabled
            page.query_one("#redact", Checkbox).value = False
            await pilot.pause()
            assert page.query_one("#extra_names", Input).disabled
            page.query_one("#extra_names", Input).value = "123-45-6789"          # would be refused, but is not read when redaction is off
            await submit_export(app, pilot)
            assert "WITHOUT redaction" in str(page.query_one("#result", Static).render())
            page.query_one("#redact", Checkbox).value = True
            await pilot.pause()
            assert not page.query_one("#extra_names", Input).disabled
    run(scenario)


def test_the_names_are_not_saved_in_the_settings(tmp_path):
    server = _stranger_server()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            app.screen.query_one("#export").query_one("#extra_names", Input).value = "Maria Lopez"
            await submit_export(app, pilot)
    run(scenario)
    saved = (tmp_path / "s.json")
    assert not saved.exists() or "Lopez" not in saved.read_text()


# ------------------------------------------------------------------------------------------------ real names on disk
def test_by_default_the_folder_is_the_clients_name_and_the_file_names_are_kept_but_the_content_is_redacted(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "Ann Lee w2.pdf")]
    server.blobs[5] = pdf_bytes("Taxpayer Ann Lee SSN 123-45-6789")

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            assert page.query_one("#real_names", Checkbox).value is True and not page.query_one("#real_names", Checkbox).disabled
            await submit_export(app, pilot)
    run(scenario)
    saved = tmp_path / "out/Ann Lee_7/2024/personal/from_client/redacted/Ann Lee w2.pdf"
    assert saved.exists()
    text = _text_of_pdf(saved)
    assert "123-45-6789" not in text and "Ann" not in text


def test_unticking_real_names_gives_the_redacted_layout(tmp_path):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "Ann Lee w2.pdf")]
    server.blobs[5] = pdf_bytes()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            app.screen.query_one("#export").query_one("#real_names", Checkbox).value = False
            await submit_export(app, pilot)
    run(scenario)
    files = list((tmp_path / "out").rglob("*.pdf"))
    assert len(files) == 1 and "client_7" in str(files[0]) and "Ann" not in str(files[0]) and files[0].parent.name == "redacted"


def test_the_real_names_box_is_off_when_redaction_is_off_because_real_names_are_then_always_used(tmp_path):
    server = FakeServer()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            page.query_one("#redact", Checkbox).value = False
            await pilot.pause()
            assert page.query_one("#real_names", Checkbox).disabled
            page.query_one("#redact", Checkbox).value = True
            await pilot.pause()
            assert not page.query_one("#real_names", Checkbox).disabled
    run(scenario)


def _text_of_pdf(path):
    import pymupdf
    return "".join(page.get_text() for page in pymupdf.open(path))


# ------------------------------------------------------------------------------------------------ platform behaviour
def test_open_folder_opens_the_download_folder_and_a_system_without_a_file_manager_gets_a_message_not_a_crash(tmp_path, monkeypatch):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()
    opened = []

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            monkeypatch.setattr("accountantws_tui.ui.pages.export_page.open_folder", lambda folder: opened.append(folder))
            page.query_one("#open_folder", Button).press()
            await pilot.pause()
            assert opened == [tmp_path / "out"]
            def no_file_manager(folder):
                raise FileNotFoundError(2, "No such file or directory", "xdg-open")
            monkeypatch.setattr("accountantws_tui.ui.pages.export_page.open_folder", no_file_manager)
            page.query_one("#open_folder", Button).press()
            await pilot.pause()
            assert any(n.severity == "warning" and "Could not open the folder" in n.message and str(tmp_path / "out") in n.message for n in app._notifications)
    run(scenario)


def test_a_privacy_warning_is_shown_in_the_result(tmp_path, monkeypatch):
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(6, "old.doc")]
    server.blobs[6] = b"legacy"
    monkeypatch.setattr("accountantws_tui.domain.export.make_private", lambda *args, **kwargs: False)

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = await submit_export(app, pilot)
            assert "Note: Could not restrict the unredacted copies" in str(page.query_one("#result", Static).render())
    run(scenario)


def test_copy_and_paste_go_through_the_system_clipboard(tmp_path, monkeypatch):
    copied, system = [], {"text": "pasted from elsewhere"}
    monkeypatch.setattr("accountantws_tui.app.copy_to_system_clipboard", lambda text: copied.append(text) or True)
    monkeypatch.setattr("accountantws_tui.app.read_system_clipboard", lambda: system["text"])

    async def scenario():
        app, session = make_app(tmp_path, FakeServer())
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            app.copy_to_clipboard("copied in the app")
            assert copied == ["copied in the app"]                       # reaches the system clipboard, not only the terminal's escape code
            assert app.clipboard == "pasted from elsewhere"               # Ctrl+V in a field pastes what was copied in other programs
            field = app.screen.query_one("#email", Input)
            field.focus()
            await pilot.press("ctrl+v")
            assert field.value == "pasted from elsewhere"
            system["text"] = ""                                           # nothing readable on the system clipboard: the app's own copy is used
            assert app.clipboard == "copied in the app"
    run(scenario)


def test_the_result_text_can_be_copied_with_a_button(tmp_path, monkeypatch):
    copied = []
    monkeypatch.setattr("accountantws_tui.app.copy_to_system_clipboard", lambda text: copied.append(text) or True)
    server = FakeServer()
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()

    async def scenario():
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            app.logged_in(session)
            await pilot.pause()
            page = app.screen.query_one("#export")
            assert page.query_one("#copy_result").has_class("hidden")
            page = await submit_export(app, pilot)
            assert not page.query_one("#copy_result").has_class("hidden")
            page.query_one("#copy_result", Button).press()
            await pilot.pause()
            assert copied and copied[0].startswith("Saved 1 redacted file(s) for Ann Lee")
    run(scenario)
