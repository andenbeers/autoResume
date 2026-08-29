"""
Where files live.

Two kinds of file, and they must not be confused when the app is packaged:

  * Bundled assets (schemas, prompts) ship read-only with the executable and
    are found relative to the bundle, not the working directory.
  * User data (profile, resumes, keys, settings) belongs in the OS's per-user
    data directory, which stays put across reinstalls and is writable even
    when the app is installed under Program Files.

Running from source keeps working exactly as before, except that user data
moves to the same per-user location and is migrated there once.
"""

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "autoResume"

# Files that used to sit beside the source, and now live in the data dir.
_LEGACY_FILES = ["master_profile.json", "settings.json",
                 "key.pem", "google_key.pem"]
_LEGACY_DIRS = ["output"]


def is_frozen() -> bool:
    """True when running from a PyInstaller build."""
    return getattr(sys, "frozen", False)


def asset_dir() -> Path:
    """Read-only files that ship with the app."""
    if is_frozen():
        # onefile unpacks to _MEIPASS; onedir keeps them beside the executable
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).parent


def asset(name: str) -> Path:
    return asset_dir() / name


def data_dir() -> Path:
    """Per-user, writable, survives reinstalls."""
    override = os.environ.get("AUTORESUME_DATA_DIR")
    if override:
        return Path(override)

    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


DATA_DIR = data_dir()
OUTPUT_DIR = DATA_DIR / "output"


def ensure() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def migrate_legacy() -> list:
    """Move data left beside the source into the data dir, once.

    Anything already in the data dir wins; a legacy file is only moved into an
    empty slot, so this can never overwrite newer work.
    """
    source = Path(__file__).parent
    if source == DATA_DIR:
        return []

    ensure()
    moved = []
    for name in _LEGACY_FILES:
        old, new = source / name, DATA_DIR / name
        if old.exists() and not new.exists():
            shutil.move(str(old), str(new))
            moved.append(name)

    for name in _LEGACY_DIRS:
        old, new = source / name, DATA_DIR / name
        if not old.is_dir():
            continue
        new.mkdir(parents=True, exist_ok=True)
        for item in old.iterdir():
            target = new / item.name
            if not target.exists():
                shutil.move(str(item), str(target))
                moved.append(f"{name}/{item.name}")
        if not any(old.iterdir()):
            old.rmdir()
    return moved
