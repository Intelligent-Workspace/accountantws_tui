"""Tax years typed by a person: "2024", "2023, 2024", "2021-2024" (a range), or a mix. Both front ends use `parse_years`, so they accept the same input."""
from __future__ import annotations

import re
from collections.abc import Iterable

MIN_YEAR, MAX_YEAR, MAX_YEARS = 1990, 2100, 40

_SEPARATORS = re.compile(r"[,;\s]+")
_RANGE = re.compile(r"^(\d{4})\s*[-–—]\s*(\d{4})$")
_YEAR = re.compile(r"^\d{4}$")


class InvalidYearError(ValueError):
    """The message says what is wrong and shows the text that was not understood (years are not personal data)."""


def parse_years(entries: Iterable[str]) -> frozenset[int]:
    """The years named by the entries; empty when nothing is named (which means every year). Ranges are inclusive."""
    years: set[int] = set()
    for entry in entries:
        text = re.sub(r"\s*([-–—])\s*", r"\1", entry or "")   # "2021 - 2024" -> "2021-2024"
        for piece in _SEPARATORS.split(text.strip()):
            if not piece:
                continue
            if _YEAR.match(piece):
                first = last = int(piece)
            elif match := _RANGE.match(piece):
                first, last = int(match[1]), int(match[2])
                if first > last:
                    raise InvalidYearError(f"\"{piece}\" is backwards: write the earlier year first")
            else:
                raise InvalidYearError(f"\"{piece}\" is not a year: use 4 digits, like 2024, a list like 2023, 2024, or a range like 2021-2024")
            if first < MIN_YEAR or last > MAX_YEAR:
                raise InvalidYearError(f"\"{piece}\" is outside {MIN_YEAR}-{MAX_YEAR}")
            years.update(range(first, last + 1))
            if len(years) > MAX_YEARS:
                raise InvalidYearError(f"more than {MAX_YEARS} years were given")
    return frozenset(years)
