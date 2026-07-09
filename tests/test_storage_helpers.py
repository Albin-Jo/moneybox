"""Storage durability (roundtrip, fallbacks, backups) and the date / number helpers."""

import json
import os
from datetime import date

from app import services as svc
from app import storage

# ------------------------------------------------------------------ storage


def test_init_creates_every_default_file(temp_storage: str) -> None:
    for name in storage.DEFAULTS:
        assert os.path.exists(os.path.join(temp_storage, f"{name}.json"))


def test_save_load_roundtrip(temp_storage: str) -> None:
    payload = [{"id": "e1", "amount": 42.0, "date": "2026-07-01"}]
    storage.save("expenses", payload, backup=False)
    assert storage.load("expenses") == payload


def test_load_missing_file_returns_default(temp_storage: str) -> None:
    os.remove(os.path.join(temp_storage, "loans.json"))
    assert storage.load("loans") == []  # DEFAULTS["loans"]


def test_load_corrupt_json_returns_default(temp_storage: str) -> None:
    with open(os.path.join(temp_storage, "expenses.json"), "w", encoding="utf-8") as f:
        f.write("{ this is not valid json ]")
    assert storage.load("expenses") == []  # falls back instead of raising


def test_default_is_a_fresh_copy_not_shared(temp_storage: str) -> None:
    os.remove(os.path.join(temp_storage, "expenses.json"))
    a = storage.load("expenses")
    a.append({"x": 1})
    assert storage.load("expenses") == []  # mutating one load must not taint the default


def test_save_with_backup_snapshots_existing_file(temp_storage: str) -> None:
    # init() already wrote a default expenses.json, so a backup=True save snapshots it.
    storage.save("expenses", [{"id": "e1"}])
    assert len(os.listdir(storage.BACKUP_DIR)) >= 1


def test_backup_all_copies_every_collection(temp_storage: str) -> None:
    assert storage.backup_all() == len(storage.DEFAULTS)


def test_saved_json_is_human_readable(temp_storage: str) -> None:
    storage.save("goals", [{"name": "Fund", "target": 1000}], backup=False)
    with open(os.path.join(temp_storage, "goals.json"), encoding="utf-8") as f:
        text = f.read()
    assert "\n" in text and json.loads(text) == [{"name": "Fund", "target": 1000}]


# ------------------------------------------------------------------ date helpers


def test_clamp_day_short_month_and_leap_year() -> None:
    assert svc.clamp_day(2026, 2, 31) == date(2026, 2, 28)  # non-leap February
    assert svc.clamp_day(2028, 2, 31) == date(2028, 2, 29)  # leap February
    assert svc.clamp_day(2026, 7, 15) == date(2026, 7, 15)  # no clamp needed


def test_add_months_clamp_and_cross_year() -> None:
    assert svc.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)  # clamps to month end
    assert svc.add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)  # forward across year
    assert svc.add_months(date(2026, 3, 15), -4) == date(2025, 11, 15)  # backward across year
    assert svc.add_months(date(2026, 1, 31), 13) == date(2027, 2, 28)  # multi-year + clamp


def test_month_iter_is_inclusive_across_year_boundary() -> None:
    got = list(svc.month_iter(date(2026, 11, 1), date(2027, 2, 20)))
    assert got == [(2026, 11), (2026, 12), (2027, 1), (2027, 2)]
    assert list(svc.month_iter(date(2026, 7, 5), date(2026, 7, 28))) == [(2026, 7)]


# ------------------------------------------------------------------ number formatting


def test_inr_grouping_edges() -> None:
    assert svc.inr(0) == "0"
    assert svc.inr(50) == "50"
    assert svc.inr(100000) == "1,00,000"
    assert svc.inr(-1234567) == "-12,34,567"
    assert svc.inr(1000.5) == "1,000.50"


def test_inr_short_magnitude_suffixes() -> None:
    assert svc.inr_short(0) == "0"
    assert svc.inr_short(999) == "999"
    assert svc.inr_short(-45500) == "-45.5k"
    assert svc.inr_short(150000) == "1.5L"
    assert svc.inr_short(25000000) == "2.50Cr"
