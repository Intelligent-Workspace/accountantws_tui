import hashlib
import shutil

import pymupdf
import pytest
from PIL import Image

from accountantws_tui.domain.redaction.categories import Category
from accountantws_tui.domain.redaction.files.base import CannotRedact
from accountantws_tui.domain.redaction.ocr import OcrEngine
from redaction_fixtures import KEEP, LINES, SECRETS, make_scanned_pdf, make_text_pdf, pdf_text, pipeline, render_lines

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract not installed")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ text PDFs
def test_text_pdf_values_are_removed_from_the_file_and_amounts_are_kept(tmp_path):
    source = make_text_pdf(tmp_path / "in.pdf")
    result = pipeline(tmp_path).redact(source, tmp_path / "out.pdf")
    text = pdf_text(result.path)
    for secret in SECRETS:
        assert secret not in text
    assert KEEP in text and "[SSN-" in text and "[NAME-" in text
    raw = result.path.read_bytes()   # not even in the raw file bytes (e.g. an old revision or unused object)
    assert b"123-45-6789" not in raw and b"Maple" not in raw
    assert result.counts[Category.SSN] == 1 and result.counts[Category.NAME] == 1 and result.counts[Category.BANK] == 2


def test_pdf_metadata_attachments_annotations_and_links_are_removed(tmp_path):
    source = make_text_pdf(tmp_path / "in.pdf", author="Ann Lee", title="Return for Ann Lee")
    doc = pymupdf.open(source)
    page = doc[0]
    page.add_text_annot((300, 300), "Call Ann Lee at 415-555-0132")
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 50, 120, 70), "uri": "mailto:ann@example.com"})
    doc.embfile_add("ssn.txt", b"123-45-6789")
    doc.save(tmp_path / "in2.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "in2.pdf", tmp_path / "out.pdf")
    with pymupdf.open(result.path) as out:
        assert not out.metadata["author"] and not out.metadata["title"] and not out.embfile_names()
        assert not list(out[0].annots() or []) and not out[0].get_links()
    assert b"ann@example.com" not in result.path.read_bytes() and b"415-555-0132" not in result.path.read_bytes()


def test_hidden_white_text_is_removed_too(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Wages 52,000.00 and a few more words so the page counts as text text text", fontsize=11)
    page.insert_text((50, 120), "SSN 123-45-6789", fontsize=11, color=(1, 1, 1))   # invisible on white
    doc.save(tmp_path / "in.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "in.pdf", tmp_path / "out.pdf")
    assert "123-45-6789" not in pdf_text(result.path)


def test_rotated_page_is_redacted(tmp_path):
    source = make_text_pdf(tmp_path / "in.pdf")
    doc = pymupdf.open(source)
    doc[0].set_rotation(90)
    doc.save(tmp_path / "rot.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "rot.pdf", tmp_path / "out.pdf")
    text = pdf_text(result.path)
    assert all(secret not in text for secret in SECRETS) and KEEP in text


def test_multi_page_pdf_redacts_every_page(tmp_path):
    doc = pymupdf.open()
    for number in range(3):
        page = doc.new_page()
        for i, line in enumerate(LINES):
            page.insert_text((50, 80 + 25 * i), line, fontsize=11)
    doc.save(tmp_path / "in.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "in.pdf", tmp_path / "out.pdf")
    assert result.counts[Category.SSN] == 3 and "123-45-6789" not in pdf_text(result.path)


def test_output_is_byte_identical_on_repeat_and_tokens_match_across_files(tmp_path):
    source = make_text_pdf(tmp_path / "in.pdf")
    one = pipeline(tmp_path).redact(source, tmp_path / "a.pdf").path
    two = pipeline(tmp_path).redact(source, tmp_path / "b.pdf").path
    assert digest(one) == digest(two)
    other = make_text_pdf(tmp_path / "other.pdf", lines=["Form 1099 for Ann Lee", "Social Security Number: 123456789", "Interest 100.00 more words to fill the page up here"])
    third = pipeline(tmp_path).redact(other, tmp_path / "c.pdf").path
    token = [w for w in pdf_text(one).split() if w.startswith("[SSN-")][0]
    assert token in pdf_text(third)   # same SSN, written differently, in another file: same token


def test_broken_and_protected_pdfs_are_refused(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"this is not a pdf")
    with pytest.raises(CannotRedact, match="not a readable PDF|not a PDF"):
        pipeline(tmp_path).redact(tmp_path / "bad.pdf", tmp_path / "bad_out.pdf")
    source = make_text_pdf(tmp_path / "in.pdf")
    doc = pymupdf.open(source)
    doc.save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(CannotRedact, match="password"):
        pipeline(tmp_path).redact(tmp_path / "locked.pdf", tmp_path / "locked_out.pdf")
    assert not (tmp_path / "bad_out.pdf").exists() and not (tmp_path / "locked_out.pdf").exists()


# ------------------------------------------------------------------ scans and images
@needs_tesseract
def test_scanned_pdf_is_redacted_from_pixels_and_barcode_too(tmp_path):
    source = make_scanned_pdf(tmp_path / "scan.pdf")
    result = pipeline(tmp_path).redact(source, tmp_path / "out.pdf")
    assert result.counts[Category.SSN] == 1 and result.counts[Category.BARCODE] == 1 and result.counts[Category.NAME] == 1
    with pymupdf.open(result.path) as out:
        pix = out[0].get_pixmap(dpi=200)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    text = OcrEngine().read(image).page_text.text
    assert "123-45-6789" not in text and "Maple" not in text and "52,000.00" in text


@needs_tesseract
@pytest.mark.parametrize("suffix", [".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".gif"])
def test_image_formats_are_redacted_and_keep_their_format(tmp_path, suffix):
    source = tmp_path / f"in{suffix}"
    render_lines().save(source)
    result = pipeline(tmp_path).redact(source, tmp_path / f"out{suffix}")
    assert result.path.suffix == suffix and result.counts[Category.SSN] == 1
    text = OcrEngine().read(Image.open(result.path).convert("RGB")).page_text.text
    assert "123-45-6789" not in text and "Maple" not in text


@needs_tesseract
def test_image_exif_is_stripped(tmp_path):
    image = render_lines(qr_text=None)
    exif = image.getexif()
    exif[0x010E] = "Ann Lee passport scan"   # ImageDescription
    exif[0x013B] = "Ann Lee"                 # Artist
    image.save(tmp_path / "in.jpg", exif=exif)
    assert Image.open(tmp_path / "in.jpg").getexif().get(0x013B) == "Ann Lee"
    result = pipeline(tmp_path).redact(tmp_path / "in.jpg", tmp_path / "out.jpg")
    assert not dict(Image.open(result.path).getexif()) and b"Ann Lee" not in result.path.read_bytes()


@needs_tesseract
def test_multi_frame_tiff_redacts_every_frame(tmp_path):
    frames = [render_lines(qr_text=None), render_lines(qr_text=None)]
    frames[0].save(tmp_path / "in.tif", save_all=True, append_images=frames[1:])
    result = pipeline(tmp_path).redact(tmp_path / "in.tif", tmp_path / "out.tif")
    assert result.counts[Category.SSN] == 2
    with Image.open(result.path) as out:
        assert out.n_frames == 2


@needs_tesseract
def test_heic_is_written_as_png(tmp_path):
    import pillow_heif
    pillow_heif.register_heif_opener()
    render_lines(qr_text=None).save(tmp_path / "in.heic")
    result = pipeline(tmp_path).redact(tmp_path / "in.heic", tmp_path / "out.heic")
    assert result.path.suffix == ".png" and result.path.exists() and result.counts[Category.SSN] == 1


@needs_tesseract
def test_unreadable_scan_is_refused_not_saved(tmp_path):
    for blur in (3, 5, 9):   # 3: read with low confidence; 5 and 9: OCR finds no words at all although the page is full of text
        render_lines(qr_text=None, blur=blur).save(tmp_path / "blur.png")
        with pytest.raises(CannotRedact, match="could not be read reliably"):
            pipeline(tmp_path).redact(tmp_path / "blur.png", tmp_path / "out.png")
        assert not (tmp_path / "out.png").exists()


@needs_tesseract
def test_unreadable_scanned_pdf_page_is_refused(tmp_path):
    source = make_scanned_pdf(tmp_path / "scan.pdf", blur=7, qr_text=None)
    with pytest.raises(CannotRedact, match="page 1 is a scan"):
        pipeline(tmp_path).redact(source, tmp_path / "out.pdf")
    assert not (tmp_path / "out.pdf").exists()


@needs_tesseract
def test_picture_without_text_passes_through_clean(tmp_path):
    Image.new("RGB", (300, 200), "white").save(tmp_path / "blank.png")
    result = pipeline(tmp_path).redact(tmp_path / "blank.png", tmp_path / "out.png")
    assert sum(result.counts.values()) == 0


def test_text_pdf_with_barcode_picture_is_also_redacted(tmp_path):
    pytest.importorskip("zxingcpp")
    render_lines(lines=[], qr_text="SSN=123456789").crop((1040, 340, 1360, 660)).save(tmp_path / "code.png")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(["Wages 52,000.00 plus enough words to count as a text layer for this page ok"] * 2):
        page.insert_text((50, 80 + 25 * i), line, fontsize=11)
    page.insert_image(pymupdf.Rect(300, 300, 500, 500), filename=str(tmp_path / "code.png"))
    doc.save(tmp_path / "in.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "in.pdf", tmp_path / "out.pdf")
    assert result.counts[Category.BARCODE] >= 1


# ------------------------------------------------------------------ refusals
@pytest.mark.parametrize("name,expected", [("w2.doc", "old Office format"), ("sheet.xls", "old Office format"), ("deck.ppt", "old Office format"),
                                           ("notes.txt", "unsupported file type"), ("data.csv", "unsupported file type"), ("noext", "unsupported file type")])
def test_unsupported_and_legacy_formats_are_flagged(tmp_path, name, expected):
    (tmp_path / name).write_bytes(b"x")
    with pytest.raises(CannotRedact, match=expected):
        pipeline(tmp_path).redact(tmp_path / name, tmp_path / ("out_" + name))


def test_text_placed_outside_the_visible_page_is_removed_too(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Wages 52,000.00 with plenty of ordinary words so that this counts as a text page ok", fontsize=9)
    page.insert_text((590, 120), "SSN 123-45-6789 runs off the right edge", fontsize=9)
    page.insert_text((700, 160), "SSN 987-65-4321 entirely off the page", fontsize=9)
    page.insert_text((-200, 300), "Ann Lee left of the page", fontsize=9)
    page.insert_text((50, 900), "Routing number 021000021 below the page", fontsize=9)
    doc.save(tmp_path / "in.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "in.pdf", tmp_path / "out.pdf")
    with pymupdf.open(result.path) as out:
        assert out[0].rect == pymupdf.Rect(0, 0, 595, 842)   # the page size is unchanged
        stream = out[0].read_contents()
    for secret in (b"123-45-6789", b"987-65-4321", b"Ann Lee", b"021000021", b"6789", b"4321"):
        assert secret not in stream, secret
    assert result.counts[Category.SSN] == 2


def test_page_with_cropbox_keeps_its_cropbox(tmp_path):
    source = make_text_pdf(tmp_path / "in.pdf")
    doc = pymupdf.open(source)
    doc[0].set_cropbox(pymupdf.Rect(20, 20, 500, 700))
    doc.save(tmp_path / "crop.pdf")
    result = pipeline(tmp_path).redact(tmp_path / "crop.pdf", tmp_path / "out.pdf")
    with pymupdf.open(result.path) as out:
        assert out[0].cropbox == pymupdf.Rect(20, 20, 500, 700)
    assert "123-45-6789" not in pdf_text(result.path)


# ------------------------------------------------------------------ regressions: false refusals and slowness
def test_a_text_page_with_a_logo_reads_only_the_logo_with_ocr_not_the_whole_page(tmp_path, monkeypatch):
    from accountantws_tui.domain.redaction.ocr import OcrEngine
    Image.new("RGB", (300, 80), "navy").save(tmp_path / "logo.png")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(LINES):
        page.insert_text((50, 120 + 25 * i), line, fontsize=11)
    page.insert_image(pymupdf.Rect(400, 20, 550, 60), filename=str(tmp_path / "logo.png"))
    doc.save(tmp_path / "in.pdf")
    sizes = []
    real = OcrEngine.read
    monkeypatch.setattr(OcrEngine, "read", lambda self, image: (sizes.append(image.width * image.height), real(self, image))[1])
    result = pipeline(tmp_path).redact(tmp_path / "in.pdf", tmp_path / "out.pdf")
    assert sizes and max(sizes) < 0.1 * (595 / 72 * 200) * (842 / 72 * 200)   # only picture-sized crops were read, never the full page
    assert "123-45-6789" not in pdf_text(result.path) and result.counts[Category.SSN] == 1


def test_verification_catches_a_redaction_that_did_not_actually_remove_the_text(tmp_path, monkeypatch):
    monkeypatch.setattr(pymupdf.Page, "apply_redactions", lambda self, *a, **k: True)   # pretend the removal step silently did nothing
    with pytest.raises(CannotRedact, match="verification failed"):
        pipeline(tmp_path).redact(make_text_pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf")
    assert not (tmp_path / "out.pdf").exists()


def test_label_like_text_in_a_text_pdf_cannot_make_verification_reject_good_output(tmp_path):
    """A form label such as "Last name" followed by an unrelated capitalised word looks like a name to the label rules. That is a guess;
    re-reading the redacted file must not turn a guess into a refusal."""
    lines = ["Wages and tax statement with plenty of ordinary words to count as a text page", "Last name", "Schedule Under", "First name Statement",
             "Taxpayer name: Ann Lee   SSN: 123-45-6789", "Name of preparer", "Profit Margin", "Employee name", "Overview"]
    result = pipeline(tmp_path).redact(make_text_pdf(tmp_path / "in.pdf", lines=lines), tmp_path / "out.pdf")
    assert "123-45-6789" not in pdf_text(result.path) and result.counts[Category.SSN] == 1


def test_an_unexpected_failure_says_what_went_wrong(tmp_path, monkeypatch):
    from accountantws_tui.domain.redaction.files.pdf import PdfRedactor
    monkeypatch.setattr(PdfRedactor, "_text_layer", staticmethod(lambda page: (_ for _ in ()).throw(KeyError("font"))))
    with pytest.raises(CannotRedact, match=r"unexpectedly \(KeyError: 'font'\)"):
        pipeline(tmp_path).redact(make_text_pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf")


def test_our_own_tokens_are_never_read_as_labels_when_the_result_is_checked(tmp_path):
    """After redaction the page contains tokens such as [PIN-KTBHRQZD]. If the check read that as the label "PIN", an ordinary
    number after it (an amount, a ZIP code) would look like a PIN and good output would be refused."""
    lines = ["Wages and tax statement with plenty of ordinary words so this counts as a text page", "Identity Protection PIN 493817 Total tax 12345 paid",
             "Taxpayer SSN 123-45-6789 Refund 54321 due", "Account number 4400123456 Credit 98765 applied"]
    result = pipeline(tmp_path).redact(make_text_pdf(tmp_path / "in.pdf", lines=lines), tmp_path / "out.pdf")
    text = pdf_text(result.path)
    assert "493817" not in text and "123-45-6789" not in text and "4400123456" not in text
    assert "12345" in text and "54321" in text and "98765" in text   # the ordinary numbers are untouched


def test_a_removed_value_that_equals_an_unrelated_number_elsewhere_does_not_cause_a_refusal(tmp_path):
    lines = ["Wages and tax statement with plenty of ordinary words so this counts as a text page", "Identity Protection PIN 12345", "Total tax 12,345 paid and 12345 listed"]
    result = pipeline(tmp_path).redact(make_text_pdf(tmp_path / "in.pdf", lines=lines), tmp_path / "out.pdf")
    text = pdf_text(result.path)
    assert "PIN 12345" not in text and "12,345" in text and result.counts[Category.PIN] == 1
