"""Where CLI output goes. stdout holds ONLY the result; everything else goes to stderr."""
from __future__ import annotations

import json
from typing import TextIO

from .exit_codes import ExitCode


class Output:
    def __init__(self, stdout: TextIO, stderr: TextIO, as_json: bool, quiet: bool = False):
        self._stdout, self._stderr, self.as_json, self._quiet = stdout, stderr, as_json, quiet

    def progress(self, text: str) -> None:
        if not self._quiet:
            print(text, file=self._stderr)

    def result(self, payload: dict, text: str) -> None:
        print(json.dumps(payload, indent=2) if self.as_json else text, file=self._stdout)

    def error(self, code: str, message: str, exit_code: ExitCode) -> None:
        print(f"error: {message}", file=self._stderr)
        if self.as_json:
            document = {"error": {"code": code, "message": message, "exit_code": int(exit_code), "exit_code_name": exit_code.name.lower()}}
            print(json.dumps(document, indent=2), file=self._stdout)
