from __future__ import annotations

from collections import Counter
from pathlib import Path

import pillow_heif
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

from ..marks import Planned, dark_word_predicate, describe, outside_black_boxes, squeeze, tally
from .base import CannotRedact, RedactedFile
from .toolkit import Toolkit

pillow_heif.register_heif_opener()

# suffix -> (Pillow save format, save options). Anything else is written as PNG.
_WRITERS = {
    ".jpg": ("JPEG", {"quality": 92}), ".jpeg": ("JPEG", {"quality": 92}), ".png": ("PNG", {}), ".tif": ("TIFF", {"compression": "tiff_lzw"}),
    ".tiff": ("TIFF", {"compression": "tiff_lzw"}), ".gif": ("GIF", {}), ".bmp": ("BMP", {}), ".webp": ("WEBP", {"lossless": True}),
}
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".heic", ".heif", ".jp2", ".ppm", ".pgm", ".tga", ".ico", ".avif"})


class ImageRedactor:
    suffixes = IMAGE_SUFFIXES

    def __init__(self, toolkit: Toolkit):
        self._kit = toolkit

    def redact(self, source: Path, destination: Path) -> RedactedFile:
        try:
            with Image.open(source) as opened:
                frames = [ImageOps.exif_transpose(frame.copy()).convert("RGB") for frame in ImageSequence.Iterator(opened)]
        except Exception as error:
            raise CannotRedact(f"not a readable image ({error})") from error
        counts: Counter = Counter()
        redacted = []
        expected: set[str] = set()
        for number, frame in enumerate(frames, start=1):
            planned = self._plan(frame, number)
            counts += tally(planned)
            expected |= {p.matched for p in planned if p.matched and not p.guessed and len(p.matched) >= 3}
            redacted.append(self._black_out(frame, planned))
        final = self._write(redacted, destination)
        self._verify(final, expected)
        return RedactedFile(final, counts)

    def redact_embedded(self, image: Image.Image) -> tuple[Image.Image, Counter]:
        """Redact a picture that lives inside another document (a logo, a pasted screenshot). A picture with no
        readable text at all (typically a logo) is allowed through; badly read text is still refused."""
        rgb = image.convert("RGB")
        planned = self._plan(rgb, 1, strict=False)
        return self._black_out(rgb, planned), tally(planned)

    # ------------------------------------------------------------------
    def _plan(self, image: Image.Image, number: int, strict: bool = True) -> list[Planned]:
        ocr = self._kit.ocr.read(image)
        if ocr.too_unclear if strict else ocr.poorly_read:
            raise CannotRedact(f"image (frame {number}) could not be read reliably (OCR confidence too low)")
        return self._kit.planner.plan_text(ocr.page_text) + self._kit.planner.plan_barcodes(image)

    @staticmethod
    def _black_out(image: Image.Image, planned: list[Planned]) -> Image.Image:
        canvas = image.copy()
        draw = ImageDraw.Draw(canvas)
        for mark in (m for p in planned for m in p.marks):
            box = mark.box.padded(2)
            draw.rectangle([box.x0, box.y0, box.x1, box.y1], fill=(0, 0, 0))
            size = int(min(box.height * 0.6, 28))
            if size >= 9:
                font = ImageFont.load_default(size=size)
                while size > 9 and draw.textlength(mark.token, font=font) > box.width - 2:
                    size -= 1
                    font = ImageFont.load_default(size=size)
                if draw.textlength(mark.token, font=font) <= box.width - 2:
                    draw.text((box.x0 + 1, box.y0 + (box.height - size) / 2), mark.token, fill=(255, 255, 255), font=font)
        return canvas

    @staticmethod
    def _write(frames: list[Image.Image], destination: Path) -> Path:
        fmt, options = _WRITERS.get(destination.suffix.lower(), ("PNG", {}))
        if fmt == "PNG" and destination.suffix.lower() != ".png":
            destination = destination.with_suffix(".png")  # a format we cannot write (e.g. HEIC) is saved as PNG
        destination.parent.mkdir(parents=True, exist_ok=True)
        extra = {"save_all": True, "append_images": frames[1:]} if len(frames) > 1 and fmt in ("TIFF", "GIF", "WEBP") else {}
        frames[0].save(destination, format=fmt, **options, **extra)   # no exif/icc/xmp is passed, so none is written
        return destination

    def _verify(self, path: Path, expected: set[str]) -> None:
        """Re-read the result with the full rules (a picture is only as good as OCR, so it gets a full second look; anything inside
        our own black boxes is ignored) and check that the values we removed are gone."""
        words: set[str] = set()
        corpus = []
        with Image.open(path) as image:
            for number, frame in enumerate(ImageSequence.Iterator(image), start=1):
                rgb = frame.convert("RGB")
                page_text = self._kit.ocr.read(rgb).page_text
                # an image is only as good as OCR: full second look, with our own black-box tokens cut out
                left = [p for piece in page_text.split_where(dark_word_predicate(rgb)) for p in outside_black_boxes(self._kit.planner.plan_text(piece), rgb)]
                left += self._kit.planner.plan_barcodes(rgb)
                if left:
                    raise CannotRedact(f"verification failed: personal data still visible in the image (frame {number}; {describe(left)})")
                words.update(squeeze(w.text) for w in page_text.words)
                corpus.append(squeeze(page_text.text))
        whole = "".join(corpus)
        for value in expected:
            if (value in words) if len(value) < 6 else (value in whole):
                raise CannotRedact("verification failed: a value that was redacted can still be read in the image")
