from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class CannotRedact(Exception):
    """This file could not be redacted safely, so it must not be saved. The message says why."""


class RedactionCancelled(Exception):
    """The person asked to stop while a file was being redacted. Not a failure of the file: nothing is saved and it is redone next time."""


@dataclass(frozen=True)
class RedactedFile:
    path: Path        # where the redacted copy was written (a handler may change the suffix)
    counts: Counter   # Category -> how many pieces were redacted


class FileRedactor(Protocol):
    suffixes: frozenset[str]

    def redact(self, source: Path, destination: Path) -> RedactedFile: ...
