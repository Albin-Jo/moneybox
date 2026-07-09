"""Shared pytest fixtures for the moneybox suite.

These fixtures are OPT-IN: existing test modules that manage their own temp storage
and rely on the real calendar date are unaffected (they simply do not request them).
New tests request ``seeded`` (or the smaller ``temp_storage`` / ``fixed_today``) to get
an isolated temp data dir, a pinned "today", and the shared 6-month dataset.

Storage is redirected to a throwaway dir at import time, BEFORE the app is imported,
because importing app.main runs storage.init() at module load. The per-test fixtures
then point storage at a fresh temp dir for each test.
"""

import os
import sys
import tempfile
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

# Make tests/dataset.py importable as ``dataset`` regardless of collection order.
sys.path.insert(0, os.path.dirname(__file__))

from app import services as svc  # noqa: E402
from app import storage  # noqa: E402

# Redirect storage to a throwaway dir BEFORE importing the app (import runs init()).
_BOOT_TMP = tempfile.mkdtemp(prefix="mb_conftest_boot_")
storage.DATA_DIR = _BOOT_TMP
storage.BACKUP_DIR = os.path.join(_BOOT_TMP, "backups")
storage.init()

from dataset import FIXED_TODAY, seed_all  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main as appmain  # noqa: E402


@pytest.fixture
def temp_storage(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point storage at a fresh, empty temp data dir for one test."""
    tmp = tempfile.mkdtemp(prefix="mb_test_")
    monkeypatch.setattr(storage, "DATA_DIR", tmp)
    monkeypatch.setattr(storage, "BACKUP_DIR", os.path.join(tmp, "backups"))
    storage.init()
    yield tmp


@pytest.fixture
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """Pin svc.today() (and therefore every date computation in the app) to
    FIXED_TODAY, so assertions on statements, overdue counts, trends, etc. are stable."""
    monkeypatch.setattr(svc, "today", lambda: FIXED_TODAY)
    yield FIXED_TODAY


@pytest.fixture
def client(
    temp_storage: str, fixed_today: object, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """Auth-bypassed TestClient on a CLEAN temp data dir (only a settings PIN written, so
    the auth guard passes). Use for testing add/edit/delete routes from an empty slate."""
    storage.save(
        "settings",
        {
            "name": "T",
            "pin_hash": "x",
            "pin_salt": "y",
            "categories": list(appmain.DEFAULT_CATEGORIES),
        },
        backup=False,
    )
    monkeypatch.setattr(appmain, "authed", lambda request: True)
    yield TestClient(appmain.app)


@pytest.fixture
def seeded(
    temp_storage: str, fixed_today: object, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """Temp storage + pinned today + the shared dataset + an auth-bypassed TestClient.

    Yields a namespace: ``.client`` (TestClient), ``.today`` (FIXED_TODAY),
    ``.data`` (the in-memory dataset), ``.data_dir`` (temp path)."""
    data = seed_all(storage)
    monkeypatch.setattr(appmain, "authed", lambda request: True)  # bypass PIN
    client = TestClient(appmain.app)
    yield SimpleNamespace(client=client, today=FIXED_TODAY, data=data, data_dir=temp_storage)
