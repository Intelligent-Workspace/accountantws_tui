from .exit_codes import ExitCode


class CommandError(Exception):
    """Raised by a command (or the CLI) to stop with a specific exit code and a machine-readable key."""

    def __init__(self, exit_code: ExitCode, key: str, message: str):
        super().__init__(message)
        self.exit_code, self.key = exit_code, key
