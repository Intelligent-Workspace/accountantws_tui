from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..barcodes import BarcodeFinder
from ..marks import PagePlanner
from ..ocr import OcrEngine
from ..text_engine import TextRedactor
from .base import RedactionCancelled


@dataclass(frozen=True)
class Toolkit:
    """The shared parts every file handler needs."""

    text: TextRedactor
    planner: PagePlanner
    ocr: OcrEngine
    barcodes: BarcodeFinder
    cancelled: Callable[[], bool] = lambda: False   # asked between pages: a long scan must be able to stop when the person presses Stop

    def check_cancelled(self) -> None:
        if self.cancelled():
            raise RedactionCancelled("stopped")
