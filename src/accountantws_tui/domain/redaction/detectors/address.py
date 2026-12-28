"""US street addresses, PO boxes and city/state/ZIP lines."""
from __future__ import annotations

import re

from ..categories import Category
from ..findings import Finding

_STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AS MP").split()
_SUFFIX = (r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|Way|Place|Pl|Terrace|Ter|Circle|Cir|Highway|Hwy|"
           r"Parkway|Pkwy|Trail|Trl|Square|Sq|Alley|Aly|Loop|Run|Pike|Path|Crossing|Xing)")
_UNIT = r"(?:,?[ \t]+(?:Apt|Apartment|Suite|Ste|Unit|Bldg|Building|Floor|Fl|Room|Rm|#)\.?[ \t]*[\w-]+)?"
_STREET = re.compile(rf"(?<![\w#.,-])\d{{1,6}}(?:-\d{{1,6}})?[ \t]+(?:[NSEW]\.?[ \t]+|(?:North|South|East|West)[ \t]+)?(?:[A-Za-z0-9.'’#-]+[ \t]+){{0,4}}?{_SUFFIX}\b\.?{_UNIT}", re.I)
_PO_BOX = re.compile(r"\bP\.?\s?O\.?\s+Box\s+\d+\b", re.I)
_CITY_STATE_ZIP = re.compile(rf"\b(?:[A-Z][A-Za-z.'’-]+\s+){{0,3}}[A-Z][A-Za-z.'’-]+,?\s+(?:{'|'.join(_STATES)})\s+\d{{5}}(?:-\d{{4}})?\b")
_STATE_ZIP = re.compile(rf"\b(?:{'|'.join(_STATES)})\s+\d{{5}}(?:-\d{{4}})?\b")


class AddressDetector:
    category = Category.ADDRESS

    def detect(self, text: str) -> list[Finding]:
        found = []
        for pattern in (_STREET, _PO_BOX, _CITY_STATE_ZIP, _STATE_ZIP):
            for match in pattern.finditer(text):
                value = match.group()
                found.append(Finding(self.category, match.start(), match.end(), value, re.sub(r"[^0-9A-Za-z]", "", value).casefold()))
        return found
