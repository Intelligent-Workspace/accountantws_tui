"""Tax identifiers: SSN/ITIN and EIN."""
from __future__ import annotations

import re

from ..categories import Category
from ..findings import Finding
from .base import digits

_SEP = r"[ \t]?[-.\u2010-\u2015 ][ \t]?"   # hyphen, en/em dash, dot or space, optionally with a space on each side
_SSN_FORMATTED = re.compile(rf"(?<![\dA-Za-z.-])(\d{{3}}){_SEP}(\d{{2}}){_SEP}(\d{{4}})(?![\d-]|\.\d)")
_SSN_LAST4 = re.compile(r"(?i:\blast\s*(?:4|four)(?:\s+digits)?\s+of\s+(?:ssn|social\s+security(?:\s+(?:number|no\.?))?|itin|tin))[\s:.#-]{0,10}(\d{4})(?!\d)")
_SSN_MASKED = re.compile(r"(?<![\dA-Za-z-])[Xx*#]{3}([- ])[Xx*#]{2}\1\d{4}(?![\d-])")
_SSN_LABELLED = re.compile(
    r"(?i:\b(?:ssn|s\.s\.n\.?|social\s+security(?:\s+(?:number|no\.?|#))?|itin|tin|taxpayer\s+identification(?:\s+number)?)\b)[\s:.#-]{0,15}(\d{9})(?!\d)")
_EIN_FORMATTED = re.compile(r"(?<![\d-])(\d{2})-(\d{7})(?![\d-])")
_EIN_LABELLED = re.compile(r"(?i:\b(?:ein|employer\s+identification(?:\s+number)?|fein)\b)[\s:.#-]{0,15}(\d{9})(?!\d)")
_EIN_PREFIXES = {f"{n:02d}" for n in [*range(1, 7), *range(10, 17), *range(20, 28), *range(30, 49), *range(50, 69), *range(71, 78), *range(80, 89), *range(90, 96), 98, 99]}


class SsnDetector:
    category = Category.SSN

    def detect(self, text: str) -> list[Finding]:
        found = []
        for match in _SSN_FORMATTED.finditer(text):
            area, group, serial = match.groups()
            if area != "000" and serial != "0000":   # these never occur in real SSNs (and are what placeholders look like). A middle "00" is kept: a routing number written in boxes has it.
                found.append(Finding(self.category, match.start(), match.end(), match.group(), digits(match.group())))
        for match in _SSN_LAST4.finditer(text):
            found.append(Finding(self.category, match.start(1), match.end(1), match.group(1), match.group(1), label_based=True))
        for match in _SSN_MASKED.finditer(text):
            found.append(Finding(self.category, match.start(), match.end(), match.group()))
        for match in _SSN_LABELLED.finditer(text):
            found.append(Finding(self.category, match.start(1), match.end(1), match.group(1), match.group(1), label_based=True))
        return found


class EinDetector:
    category = Category.EIN

    def detect(self, text: str) -> list[Finding]:
        found = [Finding(self.category, m.start(), m.end(), m.group(), digits(m.group()))
                 for m in _EIN_FORMATTED.finditer(text) if m.group(1) in _EIN_PREFIXES]
        found += [Finding(self.category, m.start(1), m.end(1), m.group(1), m.group(1), label_based=True) for m in _EIN_LABELLED.finditer(text)]
        return found
