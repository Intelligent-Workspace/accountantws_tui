from enum import IntEnum


class ExitCode(IntEnum):
    """Exit codes an agent can branch on. `describe_exit_codes()` publishes them (command: `exit-codes`)."""

    OK = 0
    PARTIAL = 1        # some files failed, the rest were saved
    USAGE = 2          # bad or missing arguments
    LOGIN_FAILED = 3
    NOT_FOUND = 4      # e.g. no client with that email
    SERVER_ERROR = 5   # server or network problem
    UNREDACTABLE = 6   # some files could not be redacted; kept UNREDACTED in an `unredacted` folder
    STATE_FILE = 7     # the bulk download's own files in the destination folder cannot be used (damaged, or an unfinished run with other options)


MEANINGS = {
    ExitCode.OK: "Everything succeeded.",
    ExitCode.PARTIAL: "The command ran but some files could not be downloaded. The rest were saved; see `failures` in the JSON result.",
    ExitCode.USAGE: "Bad or missing arguments, or missing connection details (URL, admin code, login email, password). Nothing was done; fix the command and retry.",
    ExitCode.LOGIN_FAILED: "The server rejected the login (wrong email, password or admin code). Do not retry with the same details.",
    ExitCode.NOT_FOUND: "The thing asked for does not exist, for example no client has that email.",
    ExitCode.SERVER_ERROR: "The server or network failed (unreachable, unexpected response). Retrying later may help.",
    ExitCode.UNREDACTABLE: "Some files could not be redacted (unsupported type, unreadable scan, password-protected...) ; they were kept UNREDACTED in a separate `unredacted` folder and are listed with their path under `unredactable` in the JSON result. The other files were redacted and saved. Do not open the unredacted files and do not try to redact them yourself: hand them to a person.",
    ExitCode.STATE_FILE: "A bulk download could not start: a file it keeps in the destination folder (`bulk_run.json`, `downloaded_files.json`, `file_map.json`) is damaged or cannot be written, or the folder holds an unfinished bulk download with other options. Nothing was downloaded. Fix the folder (move the damaged file away) or use another folder; do not delete state files to get past it without telling a person.",
}


def describe_exit_codes() -> list[dict]:
    return [{"code": int(code), "name": code.name.lower(), "meaning": MEANINGS[code]} for code in ExitCode]
