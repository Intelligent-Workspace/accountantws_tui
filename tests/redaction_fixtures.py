"""Synthetic documents for redaction tests. Everything here is made up: no real person's data."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf
import zxingcpp
from PIL import Image, ImageDraw, ImageFont

from accountantws_tui.domain.redaction.categories import categories_for
from accountantws_tui.domain.redaction.detectors import KnownPerson
from accountantws_tui.domain.redaction.service import RedactionService
from accountantws_tui.domain.redaction.tokens import KeyStore

LINES = [
    "Form W-2 Wage and Tax Statement 2024",
    "Employee name: Ann Lee    SSN: 123-45-6789",
    "1234 Maple Street, Springfield IL 62704",
    "Routing number 021000021   Account number: 4400123456",
    "Date of Birth: 04/12/1985   Wages 52,000.00",
]
SECRETS = ["Ann Lee", "123-45-6789", "1234 Maple Street", "62704", "021000021", "4400123456", "04/12/1985"]
KEEP = "52,000.00"


def pipeline(tmp_path: Path, redact_ein: bool = False):
    service = RedactionService(KeyStore(tmp_path / "key", env={}))
    return service.for_client((KnownPerson("Ann", "Lee"),), categories_for(redact_ein))


def make_text_pdf(path: Path, lines=LINES, **meta) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((50, 80 + 25 * i), line, fontsize=11)
    if meta:
        doc.set_metadata(meta)
    doc.save(path)
    return path


def render_lines(lines=LINES, size=(1400, 700), qr_text: str | None = "SSN=123456789", blur: float = 0) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    for i, line in enumerate(lines):
        draw.text((40, 40 + 70 * i), line, fill="black", font=font)
    if qr_text:
        code = zxingcpp.write_barcode(zxingcpp.BarcodeFormat.QRCode, qr_text, width=200, height=200)
        image.paste(Image.fromarray(np.array(code)).convert("RGB"), (1100, 400))
    if blur:
        from PIL import ImageFilter
        image = image.filter(ImageFilter.GaussianBlur(blur))
    return image


def make_scanned_pdf(path: Path, **kw) -> Path:
    png = path.with_suffix(".src.png")
    render_lines(**kw).save(png)
    doc = pymupdf.open()
    page = doc.new_page(width=700, height=350)
    page.insert_image(page.rect, filename=str(png))
    doc.save(path)
    return path


def pdf_text(path: Path) -> str:
    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)
