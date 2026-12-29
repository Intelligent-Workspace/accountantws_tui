"""Plain data objects returned by the API layer.

They hide the portal's response shapes (nested button/badge objects and so on),
so the rest of the app never needs to know what the raw JSON looks like.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Category(str, Enum):
    PERSONAL = "personal"
    BUSINESS = "business"


class UploadType(str, Enum):
    """Who put the file there. The value is what the API expects."""

    FROM_CLIENT = "fromclient"
    TO_CLIENT = "toclient"
    INTERNAL = "internal"


@dataclass(frozen=True)
class Client:
    id: int
    full_name: str
    email: str
    first_name: str = ""
    last_name: str = ""


@dataclass(frozen=True)
class Business:
    """A business a client owns. The type (S Corp, LLC...) belongs to the business, not to the client."""

    id: int
    client_id: int
    name: str
    type_name: str


@dataclass(frozen=True)
class ClientFile:
    id: int
    client_id: int
    name: str
    year: int | None
    category: Category
    upload_type: UploadType
    document_type: str
    business_name: str
    version: int
    uploaded_at: str
