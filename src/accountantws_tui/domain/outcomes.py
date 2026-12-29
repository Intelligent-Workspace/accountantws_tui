"""What happened to one file (shared by the exporter and the state files a download keeps)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..api import ClientFile

REDACTED, UNREDACTED, FAILED = "redacted", "unredacted", "failed"


@dataclass(frozen=True)
class FileOutcome:
    """What happened to one file, handed to `ClientRunOptions.on_file` right after it was handled (bulk download keeps its records from this)."""

    file: ClientFile
    status: str                   # REDACTED (saved redacted), UNREDACTED (kept unredacted for a person), FAILED (not saved)
    path: Path | None             # where it was saved; None when it failed
    safe_name: str                # the file name with personal data redacted
    safe_business: str            # the business name as it appears in the folder name (redacted unless real names are used)
    reason: str = ""              # why it is UNREDACTED or FAILED
    redactions: Counter = field(default_factory=Counter)
    connection_failed: bool = False
