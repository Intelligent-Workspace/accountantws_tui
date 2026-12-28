"""Form 1040 (the real blank IRS form, a public document) filled with made-up data, the way clients and tax software produce it.

Forms are hard for rules: values live in form fields, an SSN is printed one digit per box, and labels sit above (or beside)
their values with other labels in between. These tests exist because a real 1040 was once redacted with the SSN left in.
"""
import re
from pathlib import Path

import pymupdf
import pytest

from accountantws_tui.domain.redaction.categories import Category
from redaction_fixtures import pipeline

BLANK = Path(__file__).parent / "data" / "f1040.pdf"
VALUES = {  # field name -> made-up value
    "f1_14": "Ann M", "f1_15": "Lee", "f1_16": "483920517", "f1_17": "Robert", "f1_18": "Lee", "f1_19": "729104638",
    "f1_20": "1234 Maple Street", "f1_21": "5B", "f1_22": "Springfield", "f1_23": "IL", "f1_24": "62704", "f1_29": "Maria Lee", "f1_30": "Sam Lee",
    "f2_37": "021000021", "f2_38": "44001234567890123", "f2_46": "493817", "f2_48": "718264", "f2_51": "(415) 555-0132", "f2_52": "P01234567",
    "f2_55": "Fairview Tax, 500 Oak Hill Avenue, Salem OR 97301", "f2_56": "12-3456789",
}
SECRETS = ["Ann", "Lee", "Robert", "Maple", "Springfield", "62704", "483920517", "729104638", "021000021", "44001234567890123", "493817",
           "718264", "P01234567", "555-0132", "Oak Hill", "Salem", "Sam", "Maria", "97301"]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    folder = tmp_path_factory.mktemp("f1040")
    doc = pymupdf.open(BLANK)
    for page in doc:
        for widget in page.widgets():
            key = widget.field_name.split(".")[-1].split("[")[0]
            if key in VALUES:
                widget.field_value = VALUES[key]
                widget.update()
    doc.save(folder / "filled.pdf")
    doc.bake(annots=True, widgets=True)   # what tax software's "print to PDF" gives: the answers are ordinary page content
    doc.save(folder / "flattened.pdf")
    return folder


def leftovers(path: Path) -> list[str]:
    """Planted values still findable in the output: in the page text (digits compared within one printed line, because a
    form's own line numbers 1 2 3 ... would spell false matches), in form fields, or in the raw page content."""
    doc = pymupdf.open(path)
    text = " ".join(page.get_text() for page in doc)
    lines = [re.sub(r"\D", "", ln) for page in doc for ln in page.get_text("text", sort=True).splitlines()]
    fields = " ".join(str(w.field_value) for page in doc for w in page.widgets())
    stream = b"".join(page.read_contents() for page in doc).decode("latin-1")
    found = []
    for secret in SECRETS:
        digits = re.sub(r"\D", "", secret)
        if secret in text or secret in fields or secret in stream or (len(digits) >= 6 and any(digits in line for line in lines)):
            found.append(secret)
    return found


def test_the_fixture_really_contains_the_planted_values(filled):
    assert len(leftovers(filled / "filled.pdf")) >= 15 and len(leftovers(filled / "flattened.pdf")) >= 15


@pytest.mark.parametrize("version", ["filled", "flattened"])
def test_1040_is_redacted_completely(filled, tmp_path, version):
    result = pipeline(tmp_path).redact(filled / f"{version}.pdf", tmp_path / "out.pdf")
    assert leftovers(result.path) == []
    counts = result.counts
    assert counts[Category.SSN] >= 2 and counts[Category.BANK] >= 1 and counts[Category.PIN] >= 2
    assert counts[Category.PHONE] >= 1 and counts[Category.GOVERNMENT_ID] >= 1 and counts[Category.ADDRESS] >= 3 and counts[Category.NAME] >= 5
    with pymupdf.open(result.path) as out:
        assert sum(1 for page in out for _ in page.widgets()) == 0 and out.page_count == 2
        assert "Form 1040" in out[0].get_text() and "Routing number" in out[1].get_text()   # the form itself is still readable


def test_comb_digits_one_per_box_are_found_as_one_number(filled):
    from accountantws_tui.domain.redaction.layout import Box, Word, merge_comb_digits
    boxes = [Word(d, Box(100 + i * 12, 50, 106 + i * 12, 60), 1) for i, d in enumerate("483920517")]
    merged = merge_comb_digits(boxes)
    assert [w.text for w in merged] == ["483-92-0517"] and merged[0].box == Box(100, 50, 106 + 8 * 12, 60)
    apart = [Word("1", Box(0, 0, 6, 10), 1), Word("2", Box(200, 0, 206, 10), 1), Word("3", Box(400, 0, 406, 10), 1), Word("4", Box(600, 0, 606, 10), 1)]
    assert merge_comb_digits(apart) == apart   # digits that are far apart are not one number


def test_a_value_is_read_with_the_label_above_it():
    from accountantws_tui.domain.redaction.layout import Box, PageText, Word
    words = [Word("Spouse’s", Box(10, 10, 50, 20), 1), Word("first", Box(52, 10, 70, 20), 1), Word("name", Box(72, 10, 100, 20), 1),
             Word("Robert", Box(10, 30, 50, 42), 2, ("Helv", 10))]
    clusters = PageText(words).clusters()
    value = next(c for c in clusters if c.page_text.text == "Robert")
    assert "Spouse’s first name" in value.contexts[0]


def test_labels_are_not_mistaken_for_values():
    from accountantws_tui.domain.redaction.marks import looks_like_value
    assert not looks_like_value("Home address (number and street). If you have a P.O. box, see instructions.")
    assert not looks_like_value("Last name") and not looks_like_value("Your social security number")
    assert looks_like_value("Ann M") and looks_like_value("1234 Maple Street") and looks_like_value("Fairview Tax, 500 Oak Hill Avenue, Salem OR 97301") and looks_like_value("123-45-6789")


def test_blank_1040_is_left_alone_apart_from_nothing_personal(tmp_path):
    result = pipeline(tmp_path).redact(BLANK, tmp_path / "blank_out.pdf")
    assert sum(result.counts.values()) == 0   # a blank form holds no personal data, and no label was mistaken for one
    assert "Form 1040" in pymupdf.open(result.path)[0].get_text()


# ------------------------------------------------------------------ a scan or photo of a printed 1040
def _scan(flat_pdf: Path, target: Path, dpi: int, blur: float = 0) -> Path:
    from PIL import Image, ImageFilter
    source, scanned = pymupdf.open(flat_pdf), pymupdf.open()
    for page in source:
        pixmap = page.get_pixmap(dpi=dpi, alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples).convert("L")
        if blur:
            image = image.filter(ImageFilter.GaussianBlur(blur))
        picture = target.with_name(f"{target.stem}_{page.number}.png")
        image.convert("RGB").save(picture)
        new = scanned.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, filename=str(picture))
    scanned.save(target)
    return target


def _readable_after(path: Path) -> list[str]:
    """What a fresh OCR pass can still read of the planted values in the output (every name and number)."""
    from PIL import Image
    from accountantws_tui.domain.redaction.ocr import OcrEngine
    text = ""
    for page in pymupdf.open(path):
        pixmap = page.get_pixmap(dpi=200, alpha=False)
        text += " " + OcrEngine().read(Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)).page_text.text
    squeezed = re.sub(r"\D", "", text)
    return [s for s in SECRETS if s in text or (len(re.sub(r"\D", "", s)) >= 6 and re.sub(r"\D", "", s) in squeezed)]


def test_a_crisp_scan_of_a_1040_is_redacted_completely(filled, tmp_path):
    scan = _scan(filled / "flattened.pdf", tmp_path / "scan.pdf", dpi=200)
    result = pipeline(tmp_path).redact(scan, tmp_path / "out.pdf")
    assert _readable_after(result.path) == []
    assert result.counts[Category.SSN] == 2 and result.counts[Category.NAME] >= 4 and result.counts[Category.ADDRESS] >= 3


def test_a_poor_scan_is_either_refused_or_clean_never_half_redacted(filled, tmp_path):
    from accountantws_tui.domain.redaction.files.base import CannotRedact
    scan = _scan(filled / "flattened.pdf", tmp_path / "poor.pdf", dpi=150, blur=0.8)
    try:
        result = pipeline(tmp_path).redact(scan, tmp_path / "out.pdf")
    except CannotRedact:
        return   # refused: the file goes to the unredacted folder for a person to handle
    assert _readable_after(result.path) == []
