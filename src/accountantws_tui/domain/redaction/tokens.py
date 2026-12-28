"""Consistent redaction tokens: the same value always gets the same token, in every file,
but the token cannot be reversed or checked against a guessed value without the secret key."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path
from typing import Mapping

from ...platform_support import make_private
from .categories import TOKEN_PREFIX
from .findings import Finding

KEY_ENV = "ACCOUNTANTWS_REDACTION_KEY"


class KeyStore:
    """Where the secret key lives: an environment variable, else a private file created on first use."""

    def __init__(self, path: Path, env: Mapping[str, str] | None = None):
        self._path = path
        self._env = os.environ if env is None else env

    def load_or_create(self) -> bytes:
        if self._env.get(KEY_ENV):
            return self._env[KEY_ENV].encode()
        if self._path.exists():
            return bytes.fromhex(self._path.read_text().strip())
        self._path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(32)
        descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # owner-only from the first byte
        with os.fdopen(descriptor, "w") as handle:
            handle.write(key.hex())
        make_private(self._path, is_dir=False)   # Windows ignores the 0o600 above: restrict the file to this user explicitly
        return key


# Token bodies use consonants only: no digits (so a token can never look like an SSN, PIN or phone number to a detector or to
# OCR) and no vowels or look-alike letters (0/O, 1/I). 20 letters ** 8 places is about 2.6e10 possible tokens per category.
_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
_LENGTH = 8


class TokenFactory:
    def __init__(self, key: bytes):
        self._key = key

    def token(self, finding: Finding, *, bracketed: bool = True) -> str:
        return self.token_for(finding.category.value, finding.identity, bracketed=bracketed)

    def token_for(self, category_value: str, identity: str, *, bracketed: bool = True) -> str:
        from .categories import Category
        normalised = re.sub(r"[^0-9A-Za-z]", "", identity).casefold()
        digest = hmac.new(self._key, f"{category_value}:{normalised}".encode(), hashlib.sha256).digest()
        body = "".join(_ALPHABET[byte % len(_ALPHABET)] for byte in digest[:_LENGTH])
        text = f"{TOKEN_PREFIX[Category(category_value)]}-{body}"
        return f"[{text}]" if bracketed else text
