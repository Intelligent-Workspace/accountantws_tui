"""Turning findings into marks: boxes on a page to black out, each with its token."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .barcodes import BarcodeFinder
from .categories import Category
from .layout import Box, PageText
from .text_engine import TextRedactor
from .tokens import TokenFactory


OCR_NAME_CONFIDENCE = 85   # a field value read by OCR is taken as a name only if every word was read at least this confidently


@dataclass(frozen=True)
class Mark:
    box: Box
    token: str


@dataclass(frozen=True)
class Planned:
    """One finding and the box(es) that cover it (one per line it spans)."""

    category: Category
    marks: tuple[Mark, ...]
    matched: str = ""        # the text that was found, squeezed to letters and digits (to check later that it is gone)
    guessed: bool = False    # found only because of a label nearby, so it may be a mistake


def squeeze(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.casefold())


def intersects(a: Box, b: Box) -> bool:
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


class PagePlanner:
    """Decides what to black out on one page (from its words, and from its picture)."""

    def __init__(self, text: TextRedactor, barcodes: BarcodeFinder, tokens: TokenFactory, barcodes_enabled: bool):
        self._text, self._barcodes, self._tokens, self._barcodes_enabled = text, barcodes, tokens, barcodes_enabled

    def plan_text(self, page: PageText) -> list[Planned]:
        """Whole-page pass (text as it reads), then a pass in which every field value is read together with the labels around it
        (forms put the label above the value, with other labels in between)."""
        planned = [self._planned(f, page.boxes_for(f.start, f.end))
                   for f in self._text.find(page.text) if self._trusted(f, page.words_for(f.start, f.end))]
        for cluster in page.clusters():
            planned += self._plan_cluster(cluster)
        return drop_covered(planned)

    def plan_text_strict(self, page: PageText) -> list[Planned]:
        """Only what is certain (no label-based guesses, no per-field contexts): used to check a finished file."""
        return [self._planned(f, page.boxes_for(f.start, f.end)) for f in self._text.find(page.text, strict=True)]

    def _planned(self, finding, boxes) -> Planned:
        return Planned(finding.category, tuple(Mark(box, self._tokens.token(finding)) for box in boxes), squeeze(finding.value), finding.guessed)

    @staticmethod
    def _trusted(finding, words) -> bool:
        """A name guessed from a label is only believed when OCR read all of its words confidently."""
        if not finding.guessed:
            return True
        confidences = [w.confidence for w in words if w.confidence is not None]
        return not confidences or min(confidences) >= OCR_NAME_CONFIDENCE

    def _plan_cluster(self, cluster) -> list[Planned]:
        if cluster.leads_text or not looks_like_value(cluster.page_text.text):   # a label (or a sentence) is not a field's content
            return []
        seen, planned = set(), []
        for context in cluster.contexts:
            confident = cluster.min_confidence is None or cluster.min_confidence >= OCR_NAME_CONFIDENCE   # OCR noise must not become a "name"
            field_name = self._text.name_in_field(context, cluster.page_text.text) if confident else None
            if field_name is not None and (0, len(cluster.page_text.text)) not in seen:
                seen.add((0, len(cluster.page_text.text)))
                planned.append(self._planned(field_name, cluster.page_text.boxes_for(0, len(cluster.page_text.text))))
            prefix = context + "\n"
            for f in self._text.find(prefix + cluster.page_text.text):
                if f.start < len(prefix) or (f.start, f.end) in seen or not self._trusted(f, cluster.page_text.words_for(f.start - len(prefix), f.end - len(prefix))):
                    continue
                seen.add((f.start, f.end))
                start, end = f.start - len(prefix), f.end - len(prefix)
                planned.append(self._planned(f, cluster.page_text.boxes_for(start, end)))
        return planned

    def plan_barcodes(self, image) -> list[Planned]:
        if not self._barcodes_enabled:
            return []
        return [Planned(Category.BARCODE, (Mark(box, self._tokens.token_for(Category.BARCODE.value, text)),)) for box, text in self._barcodes.find(image)]


_CONNECTORS = {"of", "and", "the", "in", "to", "for", "a", "an", "or", "on", "at", "de", "van", "von", "la", "el"}


def looks_like_value(text: str) -> bool:
    """Values on forms are short and mostly capitalised or numeric ("Ann M", "1234 Maple Street", "123-45-6789"); the labels and
    sentences around them are mostly lowercase words ("Home address (number and street)"). Used to avoid reading a label as a value."""
    words = text.split()
    if not words or len(words) > 10:
        return False
    texty = [w for w in words if any(c.isalpha() for c in w) and not any(c.isdigit() or c == "@" for c in w)]
    if not texty:
        return True
    lowercase = [w for w in texty if w.strip("(\"'").lower() not in _CONNECTORS and w.lstrip("(\"'")[:1].islower()]
    return len(lowercase) / len(texty) <= 0.34


def _contains(outer: Box, inner: Box, slack: float = 0.5) -> bool:
    return outer.x0 - slack <= inner.x0 and outer.y0 - slack <= inner.y0 and inner.x1 <= outer.x1 + slack and inner.y1 <= outer.y1 + slack


def drop_covered(planned: list[Planned]) -> list[Planned]:
    """Remove a finding whose boxes all lie inside another finding's box (the same value found twice). Every
    value stays covered; only the double counting goes. When two cover each other, the first one is kept."""
    kept: list[Planned] = []
    for index, item in enumerate(planned):
        covered = any(
            other_index != index and all(any(_contains(m2.box, m1.box) for m2 in other.marks) for m1 in item.marks)
            and (other_index < index or not all(any(_contains(m1.box, m2.box) for m1 in item.marks) for m2 in other.marks))
            for other_index, other in enumerate(planned))
        if not covered:
            kept.append(item)
    return kept


def count_new(planned: list[Planned], already: list[Planned]) -> list[Planned]:
    """Findings from a second source (OCR) that do not overlap anything the first source (text layer) already found."""
    existing = [m.box for p in already for m in p.marks]
    return [p for p in planned if not any(intersects(m.box, e) for m in p.marks for e in existing)]


def tally(planned: list[Planned]) -> Counter:
    return Counter(p.category for p in planned)


def outside_black_boxes(planned: list[Planned], image) -> list[Planned]:
    """Findings from re-reading a redacted picture, minus those that lie inside a black box. A black box is our own redaction;
    OCR sometimes reads its white token text badly, and a garbled token must not look like personal data."""
    grey = np.asarray(image.convert("L"), dtype=np.float32)
    height, width = grey.shape

    def dark(box: Box) -> bool:
        x0, y0, x1, y1 = max(int(box.x0), 0), max(int(box.y0), 0), min(int(box.x1) + 1, width), min(int(box.y1) + 1, height)
        return x1 > x0 and y1 > y0 and float(grey[y0:y1, x0:x1].mean()) < 110

    return [p for p in planned if not all(dark(m.box) for m in p.marks)]


def dark_word_predicate(image):
    """True for a word lying inside a black box of the picture (white text on black is one of our own tokens, read back by OCR)."""
    grey = np.asarray(image.convert("L"), dtype=np.float32)
    height, width = grey.shape

    def is_dark(word) -> bool:
        box = word.box
        x0, y0, x1, y1 = max(int(box.x0), 0), max(int(box.y0), 0), min(int(box.x1) + 1, width), min(int(box.y1) + 1, height)
        return x1 > x0 and y1 > y0 and float(grey[y0:y1, x0:x1].mean()) < 110

    return is_dark


def describe(planned: list["Planned"]) -> str:
    """Which kinds of data were found, for an error message (never the data itself): "2 ssn, 1 phone"."""
    counts = Counter(p.category.value for p in planned)
    return ", ".join(f"{n} {name}" for name, n in sorted(counts.items()))
