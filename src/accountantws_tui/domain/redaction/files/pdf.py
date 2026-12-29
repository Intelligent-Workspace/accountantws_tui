from __future__ import annotations

import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image

from ..layout import Box, PageText, Word, merge_comb_digits
from ..marks import Mark, Planned, count_new, dark_word_predicate, describe, intersects, outside_black_boxes, squeeze, tally
from .base import CannotRedact, RedactedFile
from .toolkit import Toolkit

OCR_DPI = 200
OFF_PAGE_PADDING = 5000        # points added on every side while working, so text placed outside the page is still seen
MIN_WORDS_FOR_TEXT_PAGE = 10   # a page with fewer words than this is treated as a picture and read with OCR
MIN_PICTURE_POINTS = 6         # pictures smaller than this (in points) on either side cannot hold readable text
TOKEN_WORD = re.compile(r"^\[?[A-Z]{2,6}-[BCDFGHJKLMNPQRSTVWXZ]{8}\]?$")   # what our own redaction tokens look like
MIN_VALUE_LENGTH = 3           # shorter matches ("M", "5B") are too ambiguous to look for again


@dataclass
class Expectations:
    """What the redaction promised, so the finished file can be checked against exactly that (and not re-judged by guessing again)."""

    boxes: dict[int, list[Box]] = field(default_factory=lambda: defaultdict(list))   # page -> boxes found in the text layer
    values: set[str] = field(default_factory=set)                                    # squeezed text of the certain (not label-guessed) findings


class PdfRedactor:
    suffixes = frozenset({".pdf"})

    def __init__(self, toolkit: Toolkit):
        self._kit = toolkit

    def redact(self, source: Path, destination: Path) -> RedactedFile:
        try:
            document = pymupdf.open(source)
        except Exception as error:
            raise CannotRedact(f"not a readable PDF ({error})") from error
        with document:
            if not document.is_pdf:
                raise CannotRedact("not a PDF document")
            if document.needs_pass:
                raise CannotRedact("password-protected PDF")
            if document.is_form_pdf:
                document.bake(annots=False, widgets=True)   # a filled-in form keeps its answers in form fields: put them on the page so they can be found and removed
            counts: Counter = Counter()
            expected = Expectations()
            for index in range(document.page_count):
                self._kit.check_cancelled()
                with self._whole_page_visible(document, index) as (page, visible):
                    counts += self._redact_page(page, visible, index, expected)
            self._strip_hidden_content(document)
            destination.parent.mkdir(parents=True, exist_ok=True)
            document.save(destination, garbage=4, deflate=True, clean=True, no_new_id=True)
        self._verify(destination, expected)
        return RedactedFile(destination, counts)

    # ------------------------------------------------------------------ one page
    @staticmethod
    @contextmanager
    def _whole_page_visible(document: pymupdf.Document, index: int):
        """PDF text can sit outside the visible page (a classic hiding place) and MuPDF then ignores it. While we
        work, the page boxes are enlarged so that such text is seen, found and removed; the originals are restored after.
        Yields the page and the rectangle (in the enlarged page's coordinates) that is the real, visible page."""
        page = document[index]
        xref, visible = page.xref, pymupdf.Rect(page.rect)
        original = {key: document.xref_get_key(xref, key) for key in ("MediaBox", "CropBox")}
        for key, (kind, value) in original.items():
            if kind == "array":
                x0, y0, x1, y1 = (float(n) for n in value.strip("[]").split())
                document.xref_set_key(xref, key, f"[{x0 - OFF_PAGE_PADDING} {y0 - OFF_PAGE_PADDING} {x1 + OFF_PAGE_PADDING} {y1 + OFF_PAGE_PADDING}]")
        page = document.reload_page(page)
        try:
            yield page, pymupdf.Rect(OFF_PAGE_PADDING, OFF_PAGE_PADDING, OFF_PAGE_PADDING + visible.width, OFF_PAGE_PADDING + visible.height)
        finally:
            for key, (kind, value) in original.items():
                document.xref_set_key(xref, key, value if kind != "null" else "null")
            document.reload_page(page)

    def _redact_page(self, page: pymupdf.Page, visible: pymupdf.Rect, index: int, expected: Expectations) -> Counter:
        layer = self._text_layer(page)
        text_plan = self._kit.planner.plan_text(layer)
        has_text_layer = len(layer.words) >= MIN_WORDS_FOR_TEXT_PAGE
        all_planned = list(text_plan)
        for clip in self._picture_regions(page, visible, has_text_layer):
            all_planned += self._plan_from_picture(page, clip, text_plan, must_be_clear=not has_text_layer)
        for planned in text_plan:
            expected.boxes[index] += [m.box for m in planned.marks]
        # Text-layer findings are checked by position (exact). Only what was read from pixels is also checked by value, because a
        # picture has no positions to check; a text value that happens to equal some other number on the page must not cause a refusal.
        expected.values |= {p.matched for p in all_planned[len(text_plan):] if p.matched and not p.guessed and len(p.matched) >= MIN_VALUE_LENGTH}
        marks = [mark for planned in all_planned for mark in planned.marks]
        for mark in marks:
            page.add_redact_annot(pymupdf.Rect(mark.box.x0, mark.box.y0, mark.box.x1, mark.box.y1), fill=(0, 0, 0))
        if marks:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            self._write_labels(page, marks)
        return tally(all_planned)

    @staticmethod
    def _text_layer(page: pymupdf.Page) -> PageText:
        """The words of the page with their positions and font. The font tells a label ("Last name", small) from the value
        typed beside it (a different font and size)."""
        rows: dict[int, list[tuple[pymupdf.Rect, tuple]]] = defaultdict(list)
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["text"].strip():
                        rect = pymupdf.Rect(span["bbox"])
                        for row in range(int(rect.y0), int(rect.y1) + 1):
                            rows[row].append((rect, (span["font"], round(span["size"]))))

        def style_of(box: Box):
            centre = pymupdf.Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
            return next((style for rect, style in rows.get(int(centre.y), ()) if centre in rect), None)

        words = []
        for w in page.get_text("words", sort=True):
            box = Box(w[0], w[1], w[2], w[3])
            words.append(Word(w[4], box, (w[5], w[6]), style_of(box)))
        return PageText(merge_comb_digits(words))

    # ------------------------------------------------------------------ pictures
    @staticmethod
    def _picture_regions(page: pymupdf.Page, visible: pymupdf.Rect, has_text_layer: bool) -> list[pymupdf.Rect]:
        """Where to read pixels. A page with no text layer is a scan: read all of it. A page with a text layer is read
        as text, and only the pictures on it (a pasted ID card, a logo) are read as pixels, which is far quicker than the whole page."""
        if not has_text_layer:
            return [visible]
        regions = []
        for info in page.get_image_info():
            rect = pymupdf.Rect(info["bbox"]) & page.rect
            if not rect.is_empty and rect.width >= MIN_PICTURE_POINTS and rect.height >= MIN_PICTURE_POINTS and rect not in regions:
                regions.append(rect)
        return regions

    def _plan_from_picture(self, page: pymupdf.Page, clip: pymupdf.Rect, text_plan: list[Planned], must_be_clear: bool) -> list[Planned]:
        image, scale = self._render(page, clip)
        ocr = self._kit.ocr.read(image)
        if must_be_clear and ocr.too_unclear:
            raise CannotRedact(f"page {page.number + 1} is a scan that could not be read reliably (OCR confidence too low)")
        found = self._kit.planner.plan_text(ocr.page_text) + self._kit.planner.plan_barcodes(image)
        in_page_space = [self._to_page_space(p, page, scale, clip) for p in found]
        return count_new(in_page_space, text_plan)

    @staticmethod
    def _render(page: pymupdf.Page, clip: pymupdf.Rect) -> tuple[Image.Image, float]:
        """The region as a picture, and how many picture pixels make one point. Small pictures are enlarged: OCR reads them better."""
        pixmap = page.get_pixmap(dpi=OCR_DPI, alpha=False, clip=clip)
        image, scale = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples), OCR_DPI / 72
        if image.height < 150:
            image = image.resize((image.width * 2, image.height * 2), Image.LANCZOS)
            scale *= 2
        return image, scale

    @staticmethod
    def _to_page_space(planned: Planned, page: pymupdf.Page, scale: float, clip: pymupdf.Rect) -> Planned:
        """Pixels of the rendered region -> PDF points in the page's own (unrotated) coordinates."""
        marks = []
        for mark in planned.marks:
            box = mark.box.scaled(1 / scale).padded(1)
            box = Box(box.x0 + clip.x0, box.y0 + clip.y0, box.x1 + clip.x0, box.y1 + clip.y0)
            rect = pymupdf.Rect(box.x0, box.y0, box.x1, box.y1) * page.derotation_matrix
            marks.append(Mark(Box(rect.x0, rect.y0, rect.x1, rect.y1), mark.token))
        return Planned(planned.category, tuple(marks), planned.matched, planned.guessed)

    @staticmethod
    def _write_labels(page: pymupdf.Page, marks: list[Mark]) -> None:
        """Write each token in white on its black box (shrinking the text to fit; skipped if it cannot fit legibly)."""
        if page.rotation:
            return
        for mark in marks:
            size = min(mark.box.height * 0.7, 9.0)
            while size >= 3.5 and pymupdf.get_text_length(mark.token, fontname="helv", fontsize=size) > mark.box.width - 1:
                size -= 0.25
            if size >= 3.5:
                baseline = mark.box.y0 + (mark.box.height + size * 0.7) / 2
                page.insert_text((mark.box.x0 + 0.5, baseline), mark.token, fontname="helv", fontsize=size, color=(1, 1, 1))

    # ------------------------------------------------------------------ whole document
    @staticmethod
    def _strip_hidden_content(document: pymupdf.Document) -> None:
        document.set_metadata({})
        document.del_xml_metadata()
        document.set_toc([])
        for name in list(document.embfile_names()):
            document.embfile_del(name)
        for page in document:
            for annotation in list(page.annots() or []):
                page.delete_annot(annotation)
            for widget in list(page.widgets() or []):
                page.delete_widget(widget)
            for link in page.get_links():
                page.delete_link(link)

    def _verify(self, path: Path, expected: Expectations) -> None:
        """Check the finished file against what the redaction promised: nothing is left in the places we blacked out, nothing
        we are certain about can still be read, and the values we removed are gone. It does NOT run the label-guessing rules
        again: on a re-read, a wrong guess about a form label must not be able to reject good output."""
        corpus_words: set[str] = set()
        corpus = []
        with pymupdf.open(path) as document:
            if any(document.metadata.get(k) for k in ("title", "author", "subject", "keywords", "creator", "producer")) or document.embfile_names():
                raise CannotRedact("verification failed: document properties or attachments remain")
            for index in range(document.page_count):
                self._kit.check_cancelled()
                with self._whole_page_visible(document, index) as (page, visible):
                    layer = self._text_layer(page)
                    left = [p for piece in layer.split_where(lambda w: bool(TOKEN_WORD.match(w.text))) for p in self._kit.planner.plan_text_strict(piece)]
                    if left:   # (cut at our own tokens, so a token can never act as a label for the text beside it)
                        raise CannotRedact(f"verification failed: personal data still readable in the text of page {index + 1} ({describe(left)})")
                    for word in layer.words:
                        if not TOKEN_WORD.match(word.text) and self._inside_any(word.box, expected.boxes.get(index, ())):
                            raise CannotRedact(f"verification failed: text is still present where data was redacted, page {index + 1}")
                        corpus_words.add(squeeze(word.text))
                    corpus.append(squeeze(layer.text))
                    is_scan = len(layer.words) < MIN_WORDS_FOR_TEXT_PAGE
                    for clip in self._picture_regions(page, visible, not is_scan):
                        image, _ = self._render(page, clip)
                        if self._kit.planner.plan_barcodes(image):
                            raise CannotRedact(f"verification failed: a barcode is still visible on page {index + 1}")
                        read = self._kit.ocr.read(image).page_text
                        if is_scan:
                            # A scan is only as good as OCR, so it gets the full second look (the label-based rules too);
                            # words inside our own black boxes (our tokens, read back by OCR) are cut out and ignored.
                            left = [p for piece in read.split_where(dark_word_predicate(image)) for p in outside_black_boxes(self._kit.planner.plan_text(piece), image)]
                            if left:
                                raise CannotRedact(f"verification failed: personal data still visible on scanned page {index + 1} ({describe(left)})")
                        corpus_words.update(squeeze(w.text) for w in read.words)
                        corpus.append(squeeze(read.text))
        whole = "".join(corpus)
        for value in expected.values:
            if (value in corpus_words) if len(value) < 6 else (value in whole):
                raise CannotRedact("verification failed: a value that was redacted can still be read in the file")

    @staticmethod
    def _inside_any(box: Box, boxes) -> bool:
        area = max(box.width * box.height, 0.01)
        for other in boxes:
            if intersects(box, other):
                overlap = (min(box.x1, other.x1) - max(box.x0, other.x0)) * (min(box.y1, other.y1) - max(box.y0, other.y0))
                if overlap / area > 0.5:
                    return True
        return False
