from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from ..categories import Category
from ..findings import Finding


@dataclass(frozen=True)
class KnownPerson:
    """Someone we know by name (from the AccountantWS API), matched exactly."""

    first_name: str
    last_name: str
    middle_name: str = ""


@dataclass(frozen=True)
class DetectionContext:
    known_people: tuple[KnownPerson, ...] = field(default_factory=tuple)


class Detector(Protocol):
    category: Category

    def detect(self, text: str) -> list[Finding]: ...


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)
