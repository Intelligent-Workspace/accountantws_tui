"""Extra names to redact: people besides the client (a spouse, children, a business partner...) that the person running the
script tells us about. Rules cannot recognise a name they were not told, so a name given here is matched the same way the
client's own name is (see domain/redaction/detectors/names.py): in every way of writing it, in files and in file names.

Both front ends (TUI and CLI) call `parse_extra_names`, so they accept exactly the same input. The names are personal data:
they are never printed, logged or saved (only how many there were is reported)."""
from __future__ import annotations

import re
from collections.abc import Iterable

from .redaction import KnownPerson

MAX_EXTRA_NAMES = 50
MAX_NAME_LENGTH = 100

_SEPARATORS = re.compile(r"[;\r\n]+")   # several names in one entry (the TUI field): separated by ; or new lines. A comma is part of a name ("Lopez, Maria").


class InvalidNameError(ValueError):
    """A name was refused. The message never contains the name: it may end up in output that someone else reads."""


def parse_extra_names(entries: Iterable[str]) -> tuple[str, ...]:
    """Clean up what the user typed: split entries on `;` and new lines, trim and collapse spaces, drop blanks and
    repeats (ignoring case). Raises InvalidNameError for a name that cannot be a name."""
    names: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        for piece in _SEPARATORS.split(entry or ""):
            name = " ".join(piece.split())
            if not name or name.casefold() in seen:
                continue
            number = len(names) + 1
            if len(name) > MAX_NAME_LENGTH:
                raise InvalidNameError(f"name {number} is longer than {MAX_NAME_LENGTH} characters")
            if re.search(r"\d", name):
                raise InvalidNameError(f"name {number} contains a digit; numbers such as an SSN are redacted by the normal rules, give only names here")
            if not re.search(r"[^\W\d_]", name):
                raise InvalidNameError(f"name {number} has no letters")
            seen.add(name.casefold())
            names.append(name)
            if len(names) > MAX_EXTRA_NAMES:
                raise InvalidNameError(f"more than {MAX_EXTRA_NAMES} names were given")
    return tuple(names)


def person_from_name(name: str) -> KnownPerson:
    """"Maria Lopez", "Maria Elena Lopez", "Lopez, Maria" or "de la Cruz, Maria" (the comma form allows a surname of several words).
    One word is a name on its own (a first name or a surname)."""
    if "," in name:
        last, _, rest = name.partition(",")
        last, words = " ".join(last.split()), rest.replace(",", " ").split()
        if last and words:
            return KnownPerson(words[0], last, " ".join(words[1:]))
        name = " ".join((last + " " + rest).replace(",", " ").split())
    words = name.split()
    if len(words) == 1:
        return KnownPerson(words[0], "")
    return KnownPerson(words[0], words[-1], " ".join(words[1:-1]))


def people_from_names(names: Iterable[str]) -> tuple[KnownPerson, ...]:
    return tuple(person_from_name(name) for name in parse_extra_names(names))
