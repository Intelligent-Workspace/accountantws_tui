"""The objects pages and commands need, built once after login and handed to every front end."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .api import ApiSession, ClientsApi, DocumentsApi
from .config import Settings
from .domain import BulkDownloader, ClientFilesExporter
from .domain.export import ClientFinder
from .domain.redaction import KeyStore, RedactionService


@dataclass(frozen=True)
class Services:
    settings: Settings
    exporter: ClientFilesExporter
    clients: ClientFinder
    bulk: BulkDownloader | None = None

    @classmethod
    def build(cls, session: ApiSession, settings: Settings, config_dir: Path, env: Mapping[str, str] | None = None) -> "Services":
        clients = ClientsApi(session)
        redaction = RedactionService(KeyStore(config_dir / "redaction.key", env))
        exporter = ClientFilesExporter(clients, DocumentsApi(session), redaction)
        return cls(settings=settings, exporter=exporter, clients=clients, bulk=BulkDownloader(clients, exporter))
