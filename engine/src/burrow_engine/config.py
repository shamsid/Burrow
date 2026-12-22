"""Engine configuration: where data lives and how the engine is reached."""

from __future__ import annotations

import os
import platform
import secrets
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "Burrow"


def default_data_dir() -> Path:
    """The OS app-data folder, as the database design asks."""
    override = os.environ.get("BURROW_DATA_DIR")
    if override:
        return Path(override).expanduser()
    home = Path.home()
    system = platform.system()
    if system == "Darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if system == "Windows":
        base = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(home / ".local" / "share")
    return Path(base) / APP_NAME.lower()


@dataclass
class Settings:
    """Everything the engine needs at start-up."""

    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "127.0.0.1"
    port: int = 0  # 0 picks a free port
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    def ensure_folders(self) -> None:
        """Create the data folder layout from docs/database.md."""
        for sub in (
            "lance",
            "files/previews",
            "files/parsed",
            "files/originals",
            "models",
            "logs",
            "backups",
        ):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)
