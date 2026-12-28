"""Personal details found by label or by shape: date of birth, phone, email, IDs, PINs, health IDs."""
from __future__ import annotations

import re

from ..categories import Category
from ..findings import Finding
from .base import digits

_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE = rf"(?:\d{{1,2}}[/.\-]\d{{1,2}}[/.\-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|\d{{1,2}}\s+{_MONTH}\.?,?\s+\d{{4}})"
_DOB = re.compile(rf"(?i:\b(?:date\s+of\s+birth|birth\s*date|birthday|d\.?o\.?b\.?|born(?:\s+on)?|date\s+born)\b)(?:\s*\([^)\n]{{0,25}}\))?[\s:.#\-]{{0,20}}({_DATE})", re.I)
_PHONE = re.compile(r"(?<![\d.])(?:\+?1[\s.-]?)?(?:\(\s?[2-9]\d{2}\s?\)|[2-9]\d{2})[\s.\-/]{0,2}[2-9]\d{2}[\s.\-/]?\d{4}(?![\d-])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_GOV_ID = re.compile(r"(?i:\b(?:driver'?s?\s+licen[sc]e|d\.?l\.?|licen[sc]e|state\s+id|identification|passport)(?:\s*(?:number|no\.?|num|#))?)[\s:.#\-]{0,12}([A-Za-z0-9][A-Za-z0-9\-]{4,19})(?![A-Za-z0-9])")
_PIN = re.compile(r"(?i:\b(?:ip\s*pin|identity\s+protection\s+pin|e-?file\s+pin|self[- ]select\s+pin|pin)\b)[^\d]{0,70}?(?<!\d)(\d{5,6})(?!\d)")
_HEALTH = re.compile(r"(?i:\b(?:medicare|medicaid|health\s+(?:insurance\s+)?(?:id|number|policy)|member\s+id|subscriber\s+id|policy\s+(?:number|no\.?|#))(?:\s*(?:number|no\.?|num|#|id))?)[\s:.#\-]{0,12}([A-Za-z0-9][A-Za-z0-9\-]{5,19})(?![A-Za-z0-9])")


def _labelled(category: Category, pattern: re.Pattern, text: str, needs_digit: bool = False) -> list[Finding]:
    found = []
    for match in pattern.finditer(text):
        value = match.group(1)
        if needs_digit and not any(c.isdigit() for c in value):
            continue
        found.append(Finding(category, match.start(1), match.end(1), value, re.sub(r"[^0-9A-Za-z]", "", value).casefold(), label_based=True))
    return found


class DobDetector:
    category = Category.DOB

    def detect(self, text: str) -> list[Finding]:
        return _labelled(self.category, _DOB, text)


class PhoneDetector:
    category = Category.PHONE

    def detect(self, text: str) -> list[Finding]:
        found = []
        for match in _PHONE.finditer(text):
            number = digits(match.group())
            found.append(Finding(self.category, match.start(), match.end(), match.group(), number[-10:]))
        return found


class EmailDetector:
    category = Category.EMAIL

    def detect(self, text: str) -> list[Finding]:
        return [Finding(self.category, m.start(), m.end(), m.group(), m.group().casefold()) for m in _EMAIL.finditer(text)]


_PTIN = re.compile(r"(?<![A-Za-z0-9])P\d{8}(?![A-Za-z0-9])")   # tax preparer ID number


class GovernmentIdDetector:
    category = Category.GOVERNMENT_ID

    def detect(self, text: str) -> list[Finding]:
        found = _labelled(self.category, _GOV_ID, text, needs_digit=True)
        found += [Finding(self.category, m.start(), m.end(), m.group(), m.group().casefold()) for m in _PTIN.finditer(text)]
        return found


class PinDetector:
    category = Category.PIN

    def detect(self, text: str) -> list[Finding]:
        return _labelled(self.category, _PIN, text)


class HealthIdDetector:
    category = Category.HEALTH_ID

    def detect(self, text: str) -> list[Finding]:
        return _labelled(self.category, _HEALTH, text, needs_digit=True)
