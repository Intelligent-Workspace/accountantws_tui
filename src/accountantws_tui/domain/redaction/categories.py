"""The kinds of personal data we can redact."""
from __future__ import annotations

from enum import Enum


class Category(str, Enum):
    NAME = "name"
    SSN = "ssn"                    # SSN and ITIN
    ADDRESS = "address"
    BANK = "bank"                  # routing, account, card and IBAN numbers
    DOB = "dob"
    PHONE = "phone"
    EMAIL = "email"
    GOVERNMENT_ID = "government_id"  # driver's licence, state ID, passport
    PIN = "pin"                    # IRS identity protection / e-file PINs
    HEALTH_ID = "health_id"
    BARCODE = "barcode"            # barcodes and QR codes
    EIN = "ein"                    # employer ID; OFF by default


# Short code shown inside a redaction token, e.g. [SSN-KTBHRQZD].
TOKEN_PREFIX = {
    Category.NAME: "NAME", Category.SSN: "SSN", Category.ADDRESS: "ADDR", Category.BANK: "BANK", Category.DOB: "DOB",
    Category.PHONE: "PHONE", Category.EMAIL: "EMAIL", Category.GOVERNMENT_ID: "GOVID", Category.PIN: "PIN",
    Category.HEALTH_ID: "HEALTH", Category.BARCODE: "CODE", Category.EIN: "EIN",
}

DEFAULT_CATEGORIES = frozenset(c for c in Category if c is not Category.EIN)


def categories_for(redact_ein: bool) -> frozenset[Category]:
    return DEFAULT_CATEGORIES | ({Category.EIN} if redact_ein else set())
