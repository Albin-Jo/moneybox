"""JSON file storage with atomic writes and daily backups."""

import json
import os
import shutil
import tempfile
import threading
from datetime import datetime
from typing import Any

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
_lock = threading.Lock()

DEFAULTS: dict[str, Any] = {
    "settings": {},
    "expenses": [],
    "recurring": [],
    "income": [],
    "recurring_income": [],
    "accounts": [],
    "loans": [],
    "cards": [],
    "subscriptions": [],
    "budgets": [],
    "goals": [],
    "assets": [],
    "lending": [],
    "chits": [],
}


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, f"{name}.json")


def init() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    for name, default in DEFAULTS.items():
        if not os.path.exists(_path(name)):
            save(name, default, backup=False)


def load(name: str) -> Any:
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        d = DEFAULTS[name]
        return list(d) if isinstance(d, list) else dict(d)


def save(name: str, data: Any, backup: bool = True) -> None:
    with _lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            if backup and os.path.exists(_path(name)):
                stamp = datetime.now().strftime("%Y%m%d")
                shutil.copy2(_path(name), os.path.join(BACKUP_DIR, f"{name}-{stamp}.json"))
            os.replace(tmp, _path(name))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def backup_all() -> int:
    """Force a timestamped backup of every data file. Returns count."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    n = 0
    for name in DEFAULTS:
        p = _path(name)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(BACKUP_DIR, f"{name}-{stamp}.json"))
            n += 1
    return n
