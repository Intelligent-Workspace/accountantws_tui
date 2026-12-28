"""Finds personal data in a piece of text and rewrites it with tokens."""
from __future__ import annotations

import re
from collections import Counter

from .categories import Category
from .detectors import DetectionContext, Detector, build_detectors
from .findings import Finding, resolve_overlaps
from .tokens import TokenFactory


class TextRedactor:
    def __init__(self, categories: frozenset[Category], context: DetectionContext, tokens: TokenFactory):
        self._categories = categories
        self._detectors: list[Detector] = build_detectors(categories, context)
        self.tokens = tokens

    _STRAIGHT = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " ", "\u2009": " ", "\u202f": " "})

    def find(self, text: str, strict: bool = False) -> list[Finding]:
        """Detectors see curly quotes and special spaces as plain ones (same length, so positions still line up).
        `strict` drops findings that were only guessed from a nearby label: used when checking a result, where a
        wrong guess must not be able to reject good output."""
        text = text.translate(self._STRAIGHT)
        found: list[Finding] = []
        for detector in self._detectors:
            found.extend(detector.detect(text))
        found = [f for f in found if not (strict and (f.guessed or f.label_based))]
        return resolve_overlaps(found)

    def name_in_field(self, label: str, value: str) -> Finding | None:
        """`value` is the whole content of a form field whose label (above or beside it) asks for a name: "Robert" under
        "spouse's first name and middle initial". Short, capitalised, letters-only text is taken to be a name."""
        from .detectors.names import is_plain_name, label_asks_for_name
        if Category.NAME in self._categories and label_asks_for_name(label) and is_plain_name(value):
            return Finding(Category.NAME, 0, len(value), value, re.sub(r"[^0-9a-z]", "", value.casefold()))
        return None

    def replace(self, text: str) -> tuple[str, list[Finding]]:
        findings = self.find(text)
        pieces, cursor = [], 0
        for finding in findings:
            pieces += [text[cursor:finding.start], self.tokens.token(finding)]
            cursor = finding.end
        pieces.append(text[cursor:])
        return "".join(pieces), findings

    def redact_filename(self, name: str) -> str:
        """Same detectors on a file or folder name; tokens are written without brackets so they are filesystem-safe."""
        findings = self.find(name)
        pieces, cursor = [], 0
        for finding in findings:
            pieces += [name[cursor:finding.start], self.tokens.token(finding, bracketed=False)]
            cursor = finding.end
        pieces.append(name[cursor:])
        return "".join(pieces)

    @staticmethod
    def count(findings: list[Finding]) -> Counter:
        return Counter(f.category for f in findings)
