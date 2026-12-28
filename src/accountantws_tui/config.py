"""Non-secret settings remembered between runs (never the password)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_PATH = Path.home() / ".config" / "accountantws_tui" / "settings.json"


@dataclass
class Settings:
    base_url: str = "http://localhost:8000"
    admin_code: str = ""
    email: str = ""
    download_dir: str = str(Path.home() / "Downloads" / "accountantws")

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH) -> "Settings":
        try:
            known = {k: v for k, v in json.loads(path.read_text()).items() if k in cls.__dataclass_fields__}
            return cls(**known)
        except (OSError, ValueError):
            return cls()

    def save(self, path: Path = DEFAULT_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2))
