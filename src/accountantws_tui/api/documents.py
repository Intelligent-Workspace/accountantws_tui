"""A client's documents: listing and downloading."""
from __future__ import annotations

from pathlib import Path

from .errors import ServerError
from .models import Category, Client, ClientFile, UploadType
from .session import ApiSession


class DocumentsApi:
    def __init__(self, session: ApiSession):
        self._session = session

    def list_files(self, client: Client, category: Category, upload_type: UploadType) -> list[ClientFile]:
        payload = self._session.get_json(
            "api/clientdashboard/",
            {"section": "documents", "user_id": client.id, "cat": category.value, "upload_type": upload_type.value},
        )
        try:
            return [self._to_file(row, client, category, upload_type) for row in payload["data"]]
        except (KeyError, TypeError, ValueError) as error:
            raise ServerError("Unexpected document list shape") from error

    def download(self, file: ClientFile, destination: Path) -> None:
        self._session.download(f"file_download/{file.client_id}/{file.id}/", destination)

    @staticmethod
    def _to_file(row: dict, client: Client, category: Category, upload_type: UploadType) -> ClientFile:
        year = row.get("f_year")
        return ClientFile(
            id=int(row["id"]),
            client_id=client.id,
            name=DocumentsApi._file_name(row["f_file_name"]),
            year=int(year) if year not in (None, "") else None,
            category=category,
            upload_type=upload_type,
            document_type=row.get("f_file_cat_name") or "",
            business_name=row.get("f_bns_name") or "",
            version=int(row.get("f_version") or 1),
            uploaded_at=row.get("f_upload_time") or "",
        )

    @staticmethod
    def _file_name(cell: list[dict]) -> str:
        """The name cell is a list of display parts; the first text part is the file name
        (later parts are badges such as 'Admin Only')."""
        for part in cell:
            if part.get("type") == "text":
                return part["value"]
        raise ValueError("file has no name")
