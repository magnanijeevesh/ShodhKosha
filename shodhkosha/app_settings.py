"""Per-user settings kept outside the library.

The library folder may be shared with other people (for example through
OneDrive), so anything personal -- which library to open, the user's display
name, light or dark theme -- lives in a small JSON file in the user's own
profile instead of in the library database.

Location of the settings file:

* Windows: ``%APPDATA%\\ShodhKosha\\settings.json``
* macOS:   ``~/Library/Application Support/ShodhKosha/settings.json``
* other:   ``$XDG_CONFIG_HOME/shodhkosha/settings.json`` (``~/.config`` by default)
"""

from __future__ import annotations

import getpass
import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Optional, Union

_SETTINGS_FILE_NAME = "settings.json"


def default_settings_path() -> Path:
    """Where this user's settings file lives on the current operating system."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        directory = Path(base) / "ShodhKosha" if base else Path.home() / "AppData" / "Roaming" / "ShodhKosha"
    elif sys.platform == "darwin":
        directory = Path.home() / "Library" / "Application Support" / "ShodhKosha"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        directory = (Path(base) if base else Path.home() / ".config") / "shodhkosha"
    return directory / _SETTINGS_FILE_NAME


def default_display_name() -> str:
    """The operating-system user name, used until the user picks a display name."""
    try:
        name = getpass.getuser()
    except Exception:  # no user name available (unusual service accounts)
        name = ""
    return " ".join(name.split()) or "ShodhKosha user"


def normalize_display_name(name: str) -> str:
    """Trim and collapse whitespace. Raises ValueError for an empty name."""
    normalized = " ".join(str(name).split())
    if not normalized:
        raise ValueError("Display name must not be empty.")
    return normalized


@dataclass
class AppSettings:
    """Settings for one user on one computer.

    ``library_directory`` and ``display_name`` are empty until the user has
    been through the first-run questions.
    """

    library_directory: str = ""
    display_name: str = ""
    theme: str = ""
    citation_style: str = ""  # last style used for formatted citations
    cite_command: str = ""  # how a key is written for an editor; empty: \\cite{...}
    bib_links: str = ""  # .bib files kept up to date on this computer, as JSON
    chat_model: str = ""  # model or assistant used in the Chat tab; empty: automatic
    summary_language: str = ""  # key in SUMMARY_LANGUAGES; empty: Hinglish

    @property
    def has_library_directory(self) -> bool:
        return bool(self.library_directory.strip())

    @property
    def has_display_name(self) -> bool:
        return bool(self.display_name.strip())


class AppSettingsStore:
    """Reads and writes :class:`AppSettings` as JSON at a fixed path."""

    def __init__(self, settings_path: Optional[Union[str, Path]] = None) -> None:
        self.settings_path = Path(settings_path) if settings_path else default_settings_path()

    def load(self) -> AppSettings:
        """The saved settings, or defaults if the file is missing or unreadable."""
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return AppSettings()
        if not isinstance(raw, dict):
            return AppSettings()
        known_names = {field.name for field in fields(AppSettings)}
        values = {
            name: value
            for name, value in raw.items()
            if name in known_names and isinstance(value, str)
        }
        return AppSettings(**values)

    def save(self, settings: AppSettings) -> None:
        """Write the settings atomically, so a crash never leaves half a file."""
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.settings_path.with_name(self.settings_path.name + ".tmp")
        temporary_path.write_text(
            json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary_path, self.settings_path)
