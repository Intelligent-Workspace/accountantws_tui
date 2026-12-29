"""The Bulk download page of the TUI."""
import asyncio
import json
import threading
import time

from textual.widgets import Button, Input, OptionList, RadioButton, Select, Static

from accountantws_tui.api import ApiSession
from accountantws_tui.domain import BulkProgress, BulkReport
from fake_server import FakeServer, file_row, pdf_bytes
from test_pages import make_app

ANN = {"id": 7, "user_full_name": "Ann Lee", "user_email": "ann@example.com", "user_first_name": "Ann", "user_last_name": "Lee"}
BOB = {"id": 8, "user_full_name": "Bob Ray", "user_email": "bob@example.com", "user_first_name": "Bob", "user_last_name": "Ray"}


def server_with_two_clients():
    server = FakeServer()
    server.clients["active"] = [ANN, BOB]
    server.clients["bns_active"] = [{"id": 1, "bns_user_id": 7, "bns_name": "Acme", "bns_type_name": "S Corp"}, {"id": 2, "bns_user_id": 8, "bns_name": "Rays", "bns_type_name": "LLC"}]
    server.files[("personal", "fromclient")] = [file_row(5, "w2.pdf")]
    server.blobs[5] = pdf_bytes()
    return server


async def open_bulk_page(app, session, pilot, tmp_path):
    app.logged_in(session)
    await pilot.pause()
    app.screen.query_one("#sidebar", OptionList).highlighted = 1    # the page loads the business types when it is shown
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()
    page = app.screen.query_one("#bulk")
    page.query_one("#bulk_destination", Input).value = str(tmp_path / "bulk")
    page.query_one("#bulk_year", Input).value = "2024"
    return page


async def press(app, pilot, page, button):
    page.query_one(button, Button).press()
    await app.workers.wait_for_complete()
    await pilot.pause()


def run(scenario):
    asyncio.run(scenario())


def test_the_page_is_in_the_sidebar_and_lists_the_business_types_in_use(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            sidebar = app.screen.query_one("#sidebar", OptionList)
            assert "Bulk download" in [sidebar.get_option_at_index(i).prompt for i in range(sidebar.option_count)]
            assert page.query_one("#business_type", Select).disabled     # only used when "with a business of this type" is chosen
            page.query_one("#by_type", RadioButton).value = True
            await pilot.pause()
            select = page.query_one("#business_type", Select)
            assert not select.disabled and [value for _, value in select._options if value != Select.NULL] == ["LLC", "S Corp"]
    run(scenario)


def test_all_active_clients_are_downloaded_and_the_summary_is_shown(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            await press(app, pilot, page, "#bulk_start")
            result = page.query_one("#result", Static)
            text = str(result.render())
            assert "2 of 2 client(s) done" in text and "2 file(s) redacted this time" in text and result.has_class("ok")
            assert page.query_one("#progress").has_class("hidden") and not page.query_one("#bulk_start", Button).disabled
            assert page.query_one("#bulk_stop", Button).disabled and not page.query_one("#open_folder").has_class("hidden")
            assert any(n.title == "Bulk download finished" and n.severity == "information" for n in app._notifications)
            root = tmp_path / "bulk"
            assert (root / "bulk_run.json").exists() and (root / "Ann Lee_7" / "2024" / "personal" / "from_client" / "file_map.json").exists()    # real names are on by default in the TUI
            assert (root / "Bob Ray_8" / "downloaded_files.json").exists()
    run(scenario)


def test_running_it_again_downloads_nothing_new(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            await press(app, pilot, page, "#bulk_start")
            await press(app, pilot, page, "#bulk_start")
            assert "0 file(s) redacted this time, 2 already downloaded earlier" in str(page.query_one("#result", Static).render())
    run(scenario)


def test_only_the_clients_with_the_chosen_business_type(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            page.query_one("#by_type", RadioButton).value = True
            page.query_one("#business_type", Select).value = "LLC"
            await pilot.pause()
            await press(app, pilot, page, "#bulk_start")
            assert "1 of 1 client(s) done" in str(page.query_one("#result", Static).render())
            assert [c["id"] for c in json.loads((tmp_path / "bulk" / "bulk_run.json").read_text())["clients"]] == [8]
    run(scenario)


def test_a_business_type_must_be_chosen_when_that_option_is_ticked(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            page.query_one("#by_type", RadioButton).value = True
            await pilot.pause()
            await press(app, pilot, page, "#bulk_start")
            result = page.query_one("#result", Static)
            assert "Choose a business type" in str(result.render()) and result.has_class("warning") and not (tmp_path / "bulk").exists()
    run(scenario)


def test_a_year_that_is_not_a_year_is_refused_and_an_empty_year_means_every_year(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            page.query_one("#bulk_year", Input).value = "20x4"
            await press(app, pilot, page, "#bulk_start")
            assert "is not a year" in str(page.query_one("#result", Static).render()) and not (tmp_path / "bulk").exists()
            page.query_one("#bulk_year", Input).value = ""
            await press(app, pilot, page, "#bulk_start")
            assert json.loads((tmp_path / "bulk" / "bulk_run.json").read_text())["settings"]["years"] == []
    run(scenario)


def test_preview_says_how_many_clients_and_downloads_nothing(tmp_path):
    async def scenario():
        server = server_with_two_clients()
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            await press(app, pilot, page, "#bulk_preview")
            assert "2 client(s) would be downloaded" in str(page.query_one("#result", Static).render())
            assert not (tmp_path / "bulk").exists() and not [r for r in server.requests if r.url.host == "storage.test.example"]
    run(scenario)


def test_a_damaged_plan_is_explained_and_the_page_stays_usable(tmp_path):
    async def scenario():
        server = server_with_two_clients()
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            (tmp_path / "bulk").mkdir()
            (tmp_path / "bulk" / "bulk_run.json").write_text("garbage")
            await press(app, pilot, page, "#bulk_start")
            result = page.query_one("#result", Static)
            assert "bulk_run.json is damaged" in str(result.render()) and result.has_class("warning")
            assert not page.query_one("#bulk_start", Button).disabled          # the page is usable again
    run(scenario)


def test_stop_ends_the_run_and_says_how_to_continue(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            started = {"yes": False}
            release = threading.Event()   # the fake run ends only when the test has looked at the page

            def slow_run(request, progress=None, should_stop=None):
                progress(BulkProgress("Downloading and redacting NAME-X", 1, 2, 0, "Ann Lee_7", 0, 3, 7))
                started["yes"] = True
                while not should_stop():
                    time.sleep(0.01)
                release.wait(5)
                return BulkReport(request.destination, request.destination / "bulk_run.json", 1, False, clients_total=2, clients_pending=2, interrupted="stopped")
            page.services.bulk.run = slow_run
            page.query_one("#bulk_start", Button).press()
            for _ in range(200):
                await pilot.pause(0.01)
                if started["yes"]:
                    break
            await pilot.pause()
            assert "Client 1 of 2 (Ann Lee_7): Downloading and redacting NAME-X [0/3]" in str(page.query_one("#status", Static).render())
            assert not page.query_one("#bulk_stop", Button).disabled and page.query_one("#bulk_start", Button).disabled
            page.query_one("#bulk_stop", Button).press()
            await pilot.pause()
            assert "Stopping: waiting for the current step to end" in str(page.query_one("#status", Static).render())
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            result = page.query_one("#result", Static)
            assert "Stopped. Press Start / continue" in str(result.render()) and result.has_class("warning")
            assert not page.query_one("#bulk_start", Button).disabled and page.query_one("#bulk_stop", Button).disabled
    run(scenario)


def test_a_network_failure_is_shown_as_an_error_with_the_way_to_carry_on(tmp_path):
    async def scenario():
        app, session = make_app(tmp_path, server_with_two_clients())
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            page.services.bulk.run = lambda request, progress=None, should_stop=None: BulkReport(
                request.destination, request.destination / "bulk_run.json", 1, False, clients_total=3, clients_done=1, clients_pending=2, interrupted="network")
            await press(app, pilot, page, "#bulk_start")
            result = page.query_one("#result", Static)
            assert "The network went away" in str(result.render()) and "carry on where it stopped" in str(result.render()) and result.has_class("error")
    run(scenario)


def test_files_that_could_not_be_redacted_are_listed_as_errors(tmp_path):
    async def scenario():
        server = server_with_two_clients()
        server.files[("personal", "fromclient")] = [file_row(5, "old.doc")]
        server.blobs[5] = b"\xd0\xcf\x11\xe0 raw"
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            await press(app, pilot, page, "#bulk_start")
            result = page.query_one("#result", Static)
            assert "2 file(s) could NOT be redacted" in str(result.render()) and result.has_class("error")
            assert any(n.severity == "error" for n in app._notifications)
    run(scenario)


def test_several_years_can_be_typed_as_a_list_or_a_range(tmp_path):
    async def scenario():
        server = server_with_two_clients()
        server.files[("personal", "fromclient")] = [file_row(5, "a.pdf", year=2024), file_row(6, "b.pdf", year=2022), file_row(7, "c.pdf", year=2019)]
        server.blobs.update({6: pdf_bytes(), 7: pdf_bytes()})
        app, session = make_app(tmp_path, server)
        async with app.run_test() as pilot:
            page = await open_bulk_page(app, session, pilot, tmp_path)
            page.query_one("#bulk_year", Input).value = "2021-2022, 2024"
            await press(app, pilot, page, "#bulk_start")
            assert json.loads((tmp_path / "bulk" / "bulk_run.json").read_text())["settings"]["years"] == [2021, 2022, 2024]
            assert "4 file(s) redacted this time" in str(page.query_one("#result", Static).render())     # 2 files x 2 clients; 2019 is left out
            page.query_one("#bulk_year", Input).value = "2024-2022"
            await press(app, pilot, page, "#bulk_start")
            assert "backwards" in str(page.query_one("#result", Static).render())
    run(scenario)
