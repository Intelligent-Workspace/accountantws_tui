import io
import zipfile

import docx
import openpyxl
import pptx
import pytest
from PIL import Image
from pptx.util import Inches

from accountantws_tui.domain.redaction.categories import Category
from accountantws_tui.domain.redaction.files.base import CannotRedact
from redaction_fixtures import KEEP, render_lines, pipeline


def all_xml_text(path) -> str:
    with zipfile.ZipFile(path) as archive:
        return "\n".join(archive.read(n).decode("utf8", "ignore") for n in archive.namelist() if n.endswith((".xml", ".rels")))


def assert_clean(path, secrets=("Ann Lee", "123-45-6789", "123456789", "Maple Street", "415-555-0132", "ann@example.com", "4400123456", "04/12/1985")):
    blob = all_xml_text(path)
    for secret in secrets:
        assert secret not in blob, secret


# ------------------------------------------------------------------ Word
def make_docx(path, with_comment=True):
    document = docx.Document()
    document.core_properties.author = "Ann Lee"
    document.core_properties.title = "Ann Lee 2024 return"
    document.add_paragraph("Taxpayer name: Ann Lee   SSN: 123-45-6789")
    paragraph = document.add_paragraph()
    for piece in ("Ann", " ", "Lee", " lives at 1234 Maple", " Street, Springfield IL 62704"):   # one name split over several runs
        paragraph.add_run(piece)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Date of Birth", "04/12/1985"
    table.cell(1, 0).text, table.cell(1, 1).text = "Wages", KEEP
    document.sections[0].header.paragraphs[0].text = "Call 415-555-0132 or ann@example.com"
    document.save(path)
    return path


def test_docx_text_runs_tables_headers_and_properties(tmp_path):
    source = make_docx(tmp_path / "in.docx")
    result = pipeline(tmp_path).redact(source, tmp_path / "out.docx")
    assert_clean(result.path)
    redacted = docx.Document(str(result.path))
    assert KEEP in "\n".join(c.text for t in redacted.tables for r in t.rows for c in r.cells)
    assert "[SSN-" in redacted.paragraphs[0].text and not redacted.core_properties.author and not redacted.core_properties.title
    assert result.counts[Category.SSN] == 1 and result.counts[Category.DOB] == 1 and result.counts[Category.EMAIL] == 1


def test_docx_comments_tracked_changes_and_template_path_are_removed(tmp_path):
    source = make_docx(tmp_path / "in.docx")
    with zipfile.ZipFile(source) as archive:
        parts = {n: archive.read(n) for n in archive.namelist()}
    document = parts["word/document.xml"].decode()
    document = document.replace("<w:body>", '<w:body><w:p><w:commentRangeStart w:id="0"/><w:del w:id="9" w:author="Ann Lee" w:date="2024-01-01T00:00:00Z"><w:r><w:delText>old SSN 987-65-4321</w:delText></w:r></w:del><w:commentRangeEnd w:id="0"/><w:r><w:commentReference w:id="0"/></w:r></w:p>', 1)
    parts["word/document.xml"] = document.encode()
    parts["word/comments.xml"] = b'<?xml version="1.0" encoding="UTF-8"?><w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:comment w:id="0" w:author="Ann Lee"><w:p><w:r><w:t>Ann Lee check this</w:t></w:r></w:p></w:comment></w:comments>'
    rels = parts["word/_rels/document.xml.rels"].decode().replace("</Relationships>", '<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/></Relationships>')
    parts["word/_rels/document.xml.rels"] = rels.encode()
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].decode().replace("</Types>", '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/></Types>').encode()
    with zipfile.ZipFile(tmp_path / "in2.docx", "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    result = pipeline(tmp_path).redact(tmp_path / "in2.docx", tmp_path / "out.docx")
    blob = all_xml_text(result.path)
    assert "987-65-4321" not in blob and "comments.xml" not in blob and 'w:author="Ann Lee"' not in blob
    docx.Document(str(result.path))   # still opens


def test_docx_embedded_picture_is_redacted(tmp_path):
    render_lines(qr_text=None).save(tmp_path / "pic.png")
    document = docx.Document(make_docx(tmp_path / "base.docx"))
    document.add_picture(str(tmp_path / "pic.png"))
    document.save(tmp_path / "in.docx")
    result = pipeline(tmp_path).redact(tmp_path / "in.docx", tmp_path / "out.docx")
    with zipfile.ZipFile(result.path) as archive:
        media = [n for n in archive.namelist() if "/media/" in n]
        assert media
        from accountantws_tui.domain.redaction.ocr import OcrEngine
        text = OcrEngine().read(Image.open(io.BytesIO(archive.read(media[0]))).convert("RGB")).page_text.text
    assert "123-45-6789" not in text and "Maple" not in text


def test_docx_is_deterministic(tmp_path):
    source = make_docx(tmp_path / "in.docx")
    one = pipeline(tmp_path).redact(source, tmp_path / "a.docx").path.read_bytes()
    two = pipeline(tmp_path).redact(source, tmp_path / "b.docx").path.read_bytes()
    assert one == two


# ------------------------------------------------------------------ Excel
def make_xlsx(path):
    book = openpyxl.Workbook()
    book.properties.creator = "Ann Lee"
    sheet = book.active
    sheet.title = "Clients"
    sheet.append(["Taxpayer name", "SSN", "Routing number", "Account number", "Date of Birth", "Wages"])
    sheet.append(["Ann Lee", 123456789, 21000021, "4400123456", "04/12/1985", 52000])
    sheet.append(["Note", "Call 415-555-0132", None, None, None, None])
    book.create_sheet("Second").append(["Email", "ann@example.com"])
    from openpyxl.comments import Comment
    sheet["A2"].comment = Comment("Ann Lee: check", "Ann Lee")
    book.save(path)
    return path


def test_xlsx_numbers_use_the_column_header_as_label(tmp_path):
    source = make_xlsx(tmp_path / "in.xlsx")
    result = pipeline(tmp_path).redact(source, tmp_path / "out.xlsx")
    assert_clean(result.path)
    cells = {c.coordinate: c.value for row in openpyxl.load_workbook(result.path).active.iter_rows() for c in row}
    assert str(cells["B2"]).startswith("[SSN-") and cells["F2"] == 52000   # wages (a plain number) untouched
    assert cells["A1"] == "Taxpayer name" and "[NAME-" in cells["A2"]
    assert result.counts[Category.SSN] >= 1 and result.counts[Category.PHONE] == 1 and result.counts[Category.EMAIL] == 1
    assert openpyxl.load_workbook(result.path).properties.creator != "Ann Lee"


def test_xlsx_comments_are_removed(tmp_path):
    result = pipeline(tmp_path).redact(make_xlsx(tmp_path / "in.xlsx"), tmp_path / "out.xlsx")
    with zipfile.ZipFile(result.path) as archive:
        assert not [n for n in archive.namelist() if "comments" in n.lower()]
    assert all(cell.comment is None for row in openpyxl.load_workbook(result.path).active.iter_rows() for cell in row)
    assert "legacyDrawing" not in all_xml_text(result.path)   # no reference left pointing at the removed comments drawing


def test_xlsx_sheet_name_with_personal_data_is_refused(tmp_path):
    book = openpyxl.Workbook()
    book.active.title = "Ann Lee 2024"
    book.save(tmp_path / "in.xlsx")
    with pytest.raises(CannotRedact, match="sheet name"):
        pipeline(tmp_path).redact(tmp_path / "in.xlsx", tmp_path / "out.xlsx")
    assert not (tmp_path / "out.xlsx").exists()


# ------------------------------------------------------------------ PowerPoint
def test_pptx_slides_notes_and_properties(tmp_path):
    deck = pptx.Presentation()
    deck.core_properties.author = "Ann Lee"
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Return for Ann Lee"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    box.text_frame.text = "SSN 123-45-6789, DOB 04/12/1985"
    slide.notes_slide.notes_text_frame.text = "Call ann@example.com"
    deck.save(tmp_path / "in.pptx")
    result = pipeline(tmp_path).redact(tmp_path / "in.pptx", tmp_path / "out.pptx")
    assert_clean(result.path)
    out = pptx.Presentation(str(result.path))
    assert not out.core_properties.author and "[NAME-" in out.slides[0].shapes.title.text


# ------------------------------------------------------------------ refusals
def test_macro_enabled_and_corrupt_office_files_are_refused(tmp_path):
    (tmp_path / "m.docm").write_bytes(b"x")
    with pytest.raises(CannotRedact, match="macro"):
        pipeline(tmp_path).redact(tmp_path / "m.docm", tmp_path / "o.docm")
    (tmp_path / "bad.docx").write_bytes(b"not a zip")
    with pytest.raises(CannotRedact, match="not a valid Office file"):
        pipeline(tmp_path).redact(tmp_path / "bad.docx", tmp_path / "o.docx")


def test_unreadable_embedded_picture_format_is_refused(tmp_path):
    source = make_docx(tmp_path / "in.docx")
    with zipfile.ZipFile(source) as archive:
        parts = {n: archive.read(n) for n in archive.namelist()}
    parts["word/media/logo.emf"] = b"\x01\x00\x00\x00"
    with zipfile.ZipFile(tmp_path / "in2.docx", "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    with pytest.raises(CannotRedact, match="embedded picture format .emf"):
        pipeline(tmp_path).redact(tmp_path / "in2.docx", tmp_path / "out.docx")
