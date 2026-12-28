"""Words with positions on a page, and the mapping between text offsets and page boxes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Hashable


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def union(self, other: "Box") -> "Box":
        return Box(min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1))

    def padded(self, amount: float) -> "Box":
        return Box(self.x0 - amount, self.y0 - amount, self.x1 + amount, self.y1 + amount)

    def scaled(self, factor: float) -> "Box":
        return Box(self.x0 * factor, self.y0 * factor, self.x1 * factor, self.y1 * factor)


@dataclass(frozen=True)
class Word:
    text: str
    box: Box
    line: Hashable   # words with the same `line` value are on the same line
    style: Hashable = None   # font and size, when known: a label and the value typed next to it usually differ
    confidence: float | None = None   # OCR confidence 0-100; None for text that came from the file itself


def merge_comb_digits(words: list[Word], min_run: int = 4) -> list[Word]:
    """Forms print an SSN, a routing number... in a row of boxes, one digit per box, so the page holds nine one-digit words and no
    number. Join each such run into one word. A run of nine digits is written as 123-45-6789 for the detectors (it is nearly
    always an SSN, ITIN or EIN; redacting an EIN too is the cautious mistake)."""
    merged: list[Word] = []
    index = 0
    while index < len(words):
        word = words[index]
        run = [word]
        if word.text.isdigit() and len(word.text) <= 8:
            next_index = index + 1
            while next_index < len(words) and _continues_comb(run[-1], words[next_index]):
                run.append(words[next_index])
                next_index += 1
        digit_count = sum(len(w.text) for w in run)
        all_single = all(len(w.text) == 1 for w in run)
        if (all_single and len(run) >= min_run) or (not all_single and len(run) >= 2 and digit_count in (6, 9, 10)):
            digits = "".join(w.text for w in run)
            text = f"{digits[:3]}-{digits[3:5]}-{digits[5:]}" if len(digits) == 9 else digits
            box = run[0].box
            for w in run[1:]:
                box = box.union(w.box)
            merged.append(Word(text, box, word.line, word.style, min(w.confidence for w in run) if run[0].confidence is not None else None))
            index += len(run)
        else:
            merged.append(word)
            index += 1
    return merged


def _continues_comb(previous: Word, candidate: Word) -> bool:
    if not candidate.text.isdigit() or len(candidate.text) > 8:
        return False
    height = max(previous.box.height, candidate.box.height, 1.0)
    same_row = abs((previous.box.y0 + previous.box.y1) / 2 - (candidate.box.y0 + candidate.box.y1) / 2) < height * 0.5
    gap = candidate.box.x0 - previous.box.x1
    return same_row and -height * 0.3 <= gap <= max(height * 1.8, 14.0)


@dataclass(frozen=True)
class Cluster:
    """A run of words that read as one field value or label (a row fragment), with the labels found around it."""

    page_text: "PageText"
    contexts: tuple[str, ...]   # text of nearby clusters above (closest first) and to the left
    leads_text: bool = False    # more text follows right after it on the same line: it is the start of a label or sentence, not a field value

    @property
    def min_confidence(self) -> float | None:
        values = [w.confidence for w in self.page_text.words if w.confidence is not None]
        return min(values) if values else None


class PageText:
    """The words of one page as a single string (spaces within a line, newlines between lines),
    so detectors can run on `text` and each finding can be mapped back to boxes on the page."""

    def __init__(self, words: list[Word]):
        self.words = words
        pieces, self._spans, cursor = [], [], 0
        for index, word in enumerate(words):
            if index:
                separator = "\n" if word.line != words[index - 1].line else " "
                pieces.append(separator)
                cursor += 1
            pieces.append(word.text)
            self._spans.append((cursor, cursor + len(word.text)))
            cursor += len(word.text)
        self.text = "".join(pieces)

    def clusters(self) -> list[Cluster]:
        """Group the words into row fragments (split at wide gaps) and note, for each, the text of the nearest fragments above it
        (labels on forms sit above their value) and the fragment to its left. Detectors then read a value together with its label."""
        groups: list[list[Word]] = []
        for word in self.words:   # words arrive line by line, left to right
            if groups:
                last = groups[-1][-1]
                height = max(word.box.height, 1.0)
                if word.line == last.line and last.style == word.style and -height * 0.3 <= word.box.x0 - last.box.x1 <= height * 1.5:
                    groups[-1].append(word)
                    continue
            groups.append([word])
        boxes = [_union([w.box for w in g]) for g in groups]
        texts = [" ".join(w.text for w in g) for g in groups]
        clusters = []
        for index, group in enumerate(groups):
            box, height = boxes[index], max(group[0].box.height, 1.0)
            above = [(box.y0 - boxes[j].y1, j) for j in range(len(groups)) if j != index
                     and -height * 0.5 <= box.y0 - boxes[j].y1 <= height * 6 and boxes[j].x0 < box.x1 and boxes[j].x1 > box.x0]
            left = [j for j in range(len(groups)) if j != index and abs((boxes[j].y0 + boxes[j].y1) / 2 - (box.y0 + box.y1) / 2) < height * 0.5
                    and 0 <= box.x0 - boxes[j].x1 <= height * 12]
            contexts = [texts[j] for _, j in sorted(above)[:3]] + [texts[j] for j in sorted(left, key=lambda j: -boxes[j].x1)[:1]]
            right = [j for j in range(len(groups)) if j != index and abs((boxes[j].y0 + boxes[j].y1) / 2 - (box.y0 + box.y1) / 2) < height * 0.5
                     and 0 <= boxes[j].x0 - box.x1 <= height * 3]
            nearest = min(right, key=lambda j: boxes[j].x0) if right else None
            leads = nearest is not None and texts[nearest][:1].islower()   # "Under" | "penalties of perjury, I declare ...": the start of a sentence
            clusters.append(Cluster(PageText(group), tuple(contexts), leads))
        return clusters

    def split_where(self, predicate) -> list["PageText"]:
        """The page cut into pieces at every word for which `predicate` is true (those words are dropped). Used when checking a
        result: our own redaction tokens must not act as labels for the text next to them, so nothing is read across one."""
        pieces, current = [], []
        for word in self.words:
            if predicate(word):
                if current:
                    pieces.append(PageText(current))
                current = []
            else:
                current.append(word)
        if current:
            pieces.append(PageText(current))
        return pieces

    def words_for(self, start: int, end: int) -> list[Word]:
        return [word for word, (word_start, word_end) in zip(self.words, self._spans) if word_start < end and start < word_end]

    def boxes_for(self, start: int, end: int) -> list[Box]:
        """One box per line of the page that the span [start, end) touches (whole words, so we over-cover rather than leave a sliver)."""
        per_line: dict = {}
        for word, (word_start, word_end) in zip(self.words, self._spans):
            if word_start < end and start < word_end:
                existing = per_line.get(word.line)
                per_line[word.line] = word.box if existing is None else existing.union(word.box)
        return list(per_line.values())


def _union(boxes: list[Box]) -> Box:
    result = boxes[0]
    for box in boxes[1:]:
        result = result.union(box)
    return result
