"""Reading text from pixels with Tesseract. Single-threaded and with fixed settings, so the same
image always gives the same words."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import numpy as np
import pytesseract
from PIL import Image

from ...platform_support import TESSERACT_ENV, find_tesseract
from .files.base import CannotRedact
from .layout import Box, PageText, Word, merge_comb_digits

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # Tesseract's threading is a source of run-to-run differences

LOW_CONFIDENCE = 50
MAX_LOW_CONFIDENCE_SHARE = 0.20   # more than this share of low-confidence words: refuse the file
UNREAD_CONTENT_SHARE = 0.005   # share of clearly non-background pixels above which "no words found" is not believable


@dataclass(frozen=True)
class OcrPage:
    page_text: PageText
    low_confidence_share: float
    content_share: float = 0.0   # how much of the picture is not plain background

    @property
    def has_text(self) -> bool:
        return bool(self.page_text.words)

    @property
    def poorly_read(self) -> bool:
        """Many words were read with low confidence, so what was (not) found cannot be trusted."""
        return self.has_text and self.low_confidence_share > MAX_LOW_CONFIDENCE_SHARE

    @property
    def unread_content(self) -> bool:
        """The picture clearly has content but OCR found no words at all (a blurred or very poor scan)."""
        return not self.has_text and self.content_share > UNREAD_CONTENT_SHARE

    @property
    def too_unclear(self) -> bool:
        return self.poorly_read or self.unread_content


class OcrEngine:
    # psm 11 ("sparse text") reads forms and scans far more reliably than page-layout analysis (psm 3): a form is boxes and
    # labels, not paragraphs. It does not group words into lines, so `_rows` does that from the word positions.
    CONFIG = "--oem 1 --psm 11"

    def __init__(self, command: str | None = None):
        # Where tesseract is: asked for, else TESSERACT_CMD, the PATH, or where its installer puts it (Windows' does not add it to the PATH).
        found = command or find_tesseract()
        if found:
            pytesseract.pytesseract.tesseract_cmd = found

    def read(self, image: Image.Image) -> OcrPage:
        try:
            data = pytesseract.image_to_data(image.convert("RGB"), lang="eng", config=self.CONFIG, output_type=pytesseract.Output.DICT)
        except pytesseract.TesseractNotFoundError:
            # not a crash: the file is kept unredacted for a person (fail closed), with a reason that says how to fix it
            raise CannotRedact(f"scans and pictures need the Tesseract program, which was not found: install it, or set {TESSERACT_ENV} to its full path (see the README)") from None
        found, low = [], 0
        for i, text in enumerate(data["text"]):
            if not text.strip() or float(data["conf"][i]) < 0:
                continue
            left, top, width, height = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            found.append((self._without_box_borders(text.strip()), Box(left, top, left + width, top + height), float(data["conf"][i])))
            low += float(data["conf"][i]) < LOW_CONFIDENCE
        words = self._rows(found)
        return OcrPage(PageText(merge_comb_digits(words)), low / len(words) if words else 0.0, self._content_share(image))

    @staticmethod
    def _without_box_borders(text: str) -> str:
        """The lines of a comb box (one digit per box) are read as [ ] | around the digits: "[8]2]" is really "82"."""
        stripped = re.sub(r"[\[\]|]", "", text)
        return stripped if stripped.isdigit() else text

    @staticmethod
    def _rows(found: list[tuple[str, Box, float]]) -> list[Word]:
        """Put the words into reading order: rows from top to bottom, words in a row from left to right. A word joins the
        current row when its vertical centre is within half a line height of the row's."""
        ordered = sorted(found, key=lambda item: ((item[1].y0 + item[1].y1) / 2, item[1].x0))
        rows: list[list[tuple[str, Box, float]]] = []
        for item in ordered:
            centre, height = (item[1].y0 + item[1].y1) / 2, max(item[1].height, 1.0)
            if rows:
                row = rows[-1]
                row_centre = sum((b.y0 + b.y1) / 2 for _, b, _ in row) / len(row)
                if abs(centre - row_centre) < max(height, row[0][1].height) * 0.5:
                    row.append(item)
                    continue
            rows.append([item])
        return [Word(text, box, index, None, conf) for index, row in enumerate(rows) for text, box, conf in sorted(row, key=lambda it: it[1].x0)]

    @staticmethod
    def _content_share(image: Image.Image) -> float:
        grey = np.asarray(image.convert("L"), dtype=np.int16)
        return float(np.mean(np.abs(grey - np.median(grey)) > 40))
