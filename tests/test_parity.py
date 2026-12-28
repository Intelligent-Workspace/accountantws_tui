"""Every feature must exist in both front ends (see CLAUDE.md)."""
from accountantws_tui.cli.commands import default_commands
from accountantws_tui.ui.pages import default_pages


def test_every_page_has_a_command_and_vice_versa():
    pages = {spec.slug for spec in default_pages()}
    commands = {command.feature for command in default_commands() if command.feature is not None}  # meta commands have no page
    assert pages == commands, f"only in TUI: {pages - commands}; only in CLI: {commands - pages}"


def test_command_names_are_unique():
    names = [command.name for command in default_commands()]
    assert len(names) == len(set(names))
