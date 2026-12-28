"""The objects pages and commands need, built once after login and handed to every front end."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .api import ApiSession, ClientsApi, DocumentsApi
from .config import Settings
from .domain import ClientFilesExporter
from .domain.export import ClientFinder
from .domain.redaction import KeyStore, RedactionService


@dataclass(frozen=True)
class Services:
    settings: Settings
    exporter: ClientFilesExporter
    clients: ClientFinder

    @classmethod
    def build(cls, session: ApiSession, settings: Settings, config_dir: Path, env: Mapping[str, str] | None = None) -> "Services":
        clients = ClientsApi(session)
        redaction = RedactionService(KeyStore(config_dir / "redaction.key", env))
        return cls(settings=settings, exporter=ClientFilesExporter(clients, DocumentsApi(session), redaction), clients=clients)
