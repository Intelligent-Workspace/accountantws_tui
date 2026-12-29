"""Builds the redaction pipeline for one client. Built once at login; `for_client` is cheap."""
from __future__ import annotations

from typing import Callable

from .barcodes import BarcodeFinder
from .categories import Category
from .detectors import DetectionContext, KnownPerson
from .files.image import ImageRedactor
from .files.ooxml import OoxmlRedactor
from .files.pdf import PdfRedactor
from .files.toolkit import Toolkit
from .marks import PagePlanner
from .ocr import OcrEngine
from .pipeline import RedactionPipeline
from .text_engine import TextRedactor
from .tokens import KeyStore, TokenFactory


class RedactionService:
    def __init__(self, key_store: KeyStore, ocr: OcrEngine | None = None, barcodes: BarcodeFinder | None = None):
        self._key_store = key_store
        self._tokens: TokenFactory | None = None
        self._ocr = ocr or OcrEngine()
        self._barcodes = barcodes or BarcodeFinder()

    def for_client(self, known_people: tuple[KnownPerson, ...], categories: frozenset[Category], cancelled: Callable[[], bool] | None = None) -> RedactionPipeline:
        if self._tokens is None:   # the key is only created when something is actually redacted
            self._tokens = TokenFactory(self._key_store.load_or_create())
        text = TextRedactor(categories, DetectionContext(known_people), self._tokens)
        planner = PagePlanner(text, self._barcodes, self._tokens, barcodes_enabled=Category.BARCODE in categories)
        kit = Toolkit(text, planner, self._ocr, self._barcodes, cancelled or (lambda: False))
        images = ImageRedactor(kit)
        return RedactionPipeline([PdfRedactor(kit), images, OoxmlRedactor(kit, images)], text)
