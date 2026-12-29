"""Picks the right file handler and refuses everything it cannot handle safely."""
from __future__ import annotations

from pathlib import Path

from .files.base import CannotRedact, FileRedactor, RedactedFile, RedactionCancelled
from .text_engine import TextRedactor

LEGACY_OFFICE = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx", ".dot": ".dotx", ".xlt": ".xltx", ".pps": ".ppsx"}


class RedactionPipeline:
    def __init__(self, handlers: list[FileRedactor], text: TextRedactor):
        self._handlers = handlers
        self._text = text

    def redact(self, source: Path, destination: Path) -> RedactedFile:
        suffix = destination.suffix.lower()
        for handler in self._handlers:
            if suffix in handler.suffixes:
                return self._run(handler, source, destination)
        if suffix in LEGACY_OFFICE:
            raise CannotRedact(f"old Office format ({suffix}) is not supported; it must be saved as {LEGACY_OFFICE[suffix]} first")
        raise CannotRedact(f"unsupported file type ({suffix or 'no extension'})")

    @staticmethod
    def _run(handler: FileRedactor, source: Path, destination: Path) -> RedactedFile:
        """Fail closed: whatever goes wrong, no output file is left behind and the caller is told it could not be redacted."""
        try:
            return handler.redact(source, destination)
        except Exception as error:
            for leftover in (destination, destination.with_suffix(".png"), destination.with_name(destination.name + ".part")):
                if leftover.exists() and leftover != source:
                    leftover.unlink()
            if isinstance(error, (CannotRedact, RedactionCancelled)):
                raise
            detail = " ".join(str(error).split())[:160]
            raise CannotRedact(f"redaction failed unexpectedly ({type(error).__name__}: {detail}); no redacted copy was produced") from error

    def redact_name(self, name: str) -> str:
        return self._text.redact_filename(name)
