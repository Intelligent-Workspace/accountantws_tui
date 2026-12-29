"""Finding clients."""
from __future__ import annotations

from .errors import ServerError
from .models import Business, Client
from .session import ApiSession

# The portal's client list is split by status. We search all of them.
CLIENT_LIST_SECTIONS = ("active", "inactive", "archive")


class ClientsApi:
    def __init__(self, session: ApiSession):
        self._session = session

    def find_by_email(self, email: str) -> Client | None:
        """Return the client with this email, or None. The server has no email search,
        so we read each client list and compare emails ignoring case and spaces."""
        wanted = email.strip().lower()
        for section in CLIENT_LIST_SECTIONS:
            for client in self._list(section):
                if client.email.strip().lower() == wanted:
                    return client
        return None

    def list_active(self) -> list[Client]:
        return self._list("active")

    def list_businesses(self) -> list[Business]:
        """The active businesses of the clients we can see (same endpoint as the client lists, section `bns_active`)."""
        payload = self._session.get_json("api/userlist/", {"section": "bns_active"})
        try:
            return [Business(id=int(row["id"]), client_id=int(row["bns_user_id"]), name=row.get("bns_name") or "", type_name=row.get("bns_type_name") or "")
                    for row in payload["data"]]
        except (KeyError, TypeError, ValueError) as error:
            raise ServerError("Unexpected business list shape") from error

    def _list(self, section: str) -> list[Client]:
        payload = self._session.get_json("api/userlist/", {"section": section})
        try:
            return [Client(id=int(row["id"]), full_name=row["user_full_name"], email=row["user_email"], first_name=row.get("user_first_name") or "", last_name=row.get("user_last_name") or "") for row in payload["data"]]
        except (KeyError, TypeError, ValueError) as error:
            raise ServerError(f"Unexpected client list shape for section {section}") from error
