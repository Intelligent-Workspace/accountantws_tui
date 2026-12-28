"""Finding barcodes and QR codes in an image."""
from __future__ import annotations

import zxingcpp
from PIL import Image

from .layout import Box


class BarcodeFinder:
    def find(self, image: Image.Image) -> list[tuple[Box, str]]:
        found = []
        for code in zxingcpp.read_barcodes(image.convert("RGB")):
            points = [code.position.top_left, code.position.top_right, code.position.bottom_right, code.position.bottom_left]
            xs, ys = [p.x for p in points], [p.y for p in points]
            found.append((Box(min(xs), min(ys), max(xs), max(ys)), code.text))
        return sorted(found, key=lambda item: (item[0].y0, item[0].x0))
