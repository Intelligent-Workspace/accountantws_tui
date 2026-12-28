from __future__ import annotations

from dataclasses import dataclass

from ..barcodes import BarcodeFinder
from ..marks import PagePlanner
from ..ocr import OcrEngine
from ..text_engine import TextRedactor


@dataclass(frozen=True)
class Toolkit:
    """The shared parts every file handler needs."""

    text: TextRedactor
    planner: PagePlanner
    ocr: OcrEngine
    barcodes: BarcodeFinder
