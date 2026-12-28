"""Bank details: routing numbers, account numbers, card numbers, IBANs."""
from __future__ import annotations

import re

from ..categories import Category
from ..findings import Finding
from .base import digits

_ROUTING = re.compile(r"(?i:\b(?:routing|aba|rtn)\b)[^\d]{0,30}?(?<!\d)(\d{9})(?!\d)")   # the ABA checksum below keeps this precise
_ACCOUNT = re.compile(r"(?i:\b(?:account|acct|a/c)\.?(?:\s*(?:number|no\.?|num|#))?)[\s:.#-]{0,15}((?:[\dXx*]\s?-?){3,19}\d)(?!\d)")
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b")


def aba_checksum_ok(number: str) -> bool:
    d = [int(c) for c in number]
    return len(d) == 9 and (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def luhn_ok(number: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(number)):
        digit = int(char)
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit * 2 > 9 else digit * 2
        total += digit
    return total % 10 == 0


def iban_ok(value: str) -> bool:
    compact = re.sub(r"\s", "", value).upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


class BankDetector:
    category = Category.BANK

    def detect(self, text: str) -> list[Finding]:
        found = []
        for match in _ROUTING.finditer(text):
            if aba_checksum_ok(match.group(1)):
                found.append(Finding(self.category, match.start(1), match.end(1), match.group(1), match.group(1), label_based=True))
        for match in _ACCOUNT.finditer(text):
            if len(digits(match.group(1))) >= 4:
                found.append(Finding(self.category, match.start(1), match.end(1), match.group(1), digits(match.group(1)), label_based=True))
        for match in _CARD.finditer(text):
            number = digits(match.group())
            if 13 <= len(number) <= 19 and luhn_ok(number):
                found.append(Finding(self.category, match.start(), match.end(), match.group(), number))
        for match in _IBAN.finditer(text):
            if iban_ok(match.group()):
                found.append(Finding(self.category, match.start(), match.end(), match.group(), re.sub(r"\s", "", match.group()).upper()))
        return found
