from .base import Command
from .bulk_download import BulkDownloadCommand
from .exit_codes_command import ExitCodesCommand
from .export_files import ExportFilesCommand
from .find_client import FindClientCommand
from .usage_command import UsageCommand


def default_commands() -> list[Command]:
    """Every CLI command. Add new ones here (and a matching page in ui/pages/registry.py)."""
    commands: list[Command] = [ExportFilesCommand(), BulkDownloadCommand(), FindClientCommand(), ExitCodesCommand()]
    commands.append(UsageCommand(commands))
    return commands


__all__ = ["Command", "default_commands"]
