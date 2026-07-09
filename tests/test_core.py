"""Core-logic tests (ported from the legacy hand-rolled test_core.py script).

Every assertion from the original script is preserved. Pure-function checks are
grouped by domain into independent tests; the checks that share storage state
(catch-up produces expenses that the budget/calendar checks then read back) stay
in one test that mirrors the original's linear flow.

Storage is redirected to a fresh temp dir per test by the autouse fixture, so the
real data/ dir is never touched. Several date-dependent assertions (catch-up month
counts, "Jul" trend label) assume the current month is July 2026, exactly as the
original script did.
"""

import os
import tempfile
from collections.abc import Iterator
from datetime import date

import pytest

from app import auth, storage
from app import services as svc


@pytest.fixture(autouse=True)
def temp_data(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    tmp = tempfile.mkdtemp(prefix="mb_core_")
    monkeypatch.setattr(storage, "DATA_DIR", tmp)
    monkeypatch.setattr(storage, "BACKUP_DIR", os.path.join(tmp, "backups"))
    storage.init()
    yield


# ------------------------------------------------------------------ INR formatting


def test_inr_formatting() -> None:
    assert svc.inr(1234567) == "12,34,567"
    assert svc.inr(999) == "999"
    assert svc.inr(4500) == "4,500"
    assert svc.inr(12345678) == "1,23,45,678"
    assert svc.inr(649.5) == "649.50"
    assert svc.inr(-4500) == "-4,500"
    assert svc.inr_short(1840000) == "18.4L"
    assert svc.inr_short(45500) == "45.5k"


# ------------------------------------------------------------------ auth


def test_pin_and_sessions() -> None:
    salt, h = auth.hash_pin("1234")
    assert auth.verify_pin("1234", salt, h)
    assert not auth.verify_pin("9999", salt, h)
    t = auth.new_session()
    assert auth.session_valid(t)
    auth.drop_session(t)
    assert not auth.session_valid(t)


# ------------------------------------------------------------------ amortization


def test_build_schedule_standard_and_zero_rate() -> None:
    emi, sched = svc.build_schedule(1000000, 9.0, 120, date(2026, 1, 5))
    assert abs(emi - 12667.58) < 1  # standard 10L @9% 10yr ~= 12,668
    assert len(sched) == 120
    assert sched[-1]["balance"] == 0.0
    assert sched[1]["due_date"] == "2026-02-05"
    assert svc.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)  # month clamp

    emi0, _s0 = svc.build_schedule(12000, 0, 12, date(2026, 1, 1))
    assert emi0 == 1000.0


def test_loan_summary_outstanding() -> None:
    _emi, sched = svc.build_schedule(1000000, 9.0, 120, date(2026, 1, 5))
    loan = {"principal": 1000000, "schedule": sched}
    s = svc.loan_summary(loan)
    assert s["outstanding"] == 1000000
    sched[0]["paid"] = True
    s = svc.loan_summary(loan)
    assert s["outstanding"] == sched[0]["balance"]
    assert s["overdue"] >= 0


# ------------------------------------------------------------------ card cycle / status


def test_card_cycle() -> None:
    # billing day 20, due day 8 -> due next month
    card = {"id": "c1", "billing_day": 20, "due_day": 8, "limit": 100000, "payments": []}
    cyc = svc.card_cycle(card, ref=date(2026, 7, 7))
    assert cyc["stmt_end"] == date(2026, 6, 20)
    assert cyc["stmt_start"] == date(2026, 5, 21)
    assert cyc["stmt_due"] == date(2026, 7, 8)

    cyc2 = svc.card_cycle(
        {"id": "x", "billing_day": 5, "due_day": 25, "limit": 0, "payments": []},
        ref=date(2026, 7, 7),
    )
    assert cyc2["stmt_due"] == date(2026, 7, 25)
    assert cyc2["stmt_end"] == date(2026, 7, 5)


def test_card_status() -> None:
    card = {"id": "c1", "billing_day": 20, "due_day": 8, "limit": 100000, "payments": []}
    expenses = [
        {
            "id": "e1",
            "date": "2026-06-10",
            "amount": 5000,
            "card_id": "c1",
            "description": "x",
            "category": "Shopping",
            "method": "Card",
        },
        {
            "id": "e2",
            "date": "2026-07-01",
            "amount": 2000,
            "card_id": "c1",
            "description": "y",
            "category": "Dining",
            "method": "Card",
        },
    ]
    st = svc.card_status(card, expenses)
    assert st["stmt_amount"] == 5000
    assert st["open_spend"] == 2000
    assert st["utilization"] == 7


# ------------------------------------------------------------------ subscriptions


def test_subscription_hike_and_renewal() -> None:
    sub = {
        "renewal_day": 6,
        "price_history": [
            {"date": "2026-01-01", "amount": 599},
            {"date": "2026-06-01", "amount": 649},
        ],
        "amount": 649,
    }
    hike = svc.sub_price_hike(sub)
    assert hike and hike["pct"] == 8
    assert svc.sub_next_renewal({"renewal_day": 6}, date(2026, 7, 7)) == date(2026, 8, 6)
    assert svc.sub_next_renewal({"renewal_day": 7}, date(2026, 7, 7)) == date(2026, 7, 7)


# ------------------------------------------------------------------ catch-up + downstream
# These share storage state exactly as the original linear script did: run_catchup
# writes expenses, then the aggregation / budget / calendar checks read them back.


def test_catchup_and_downstream(monkeypatch: pytest.MonkeyPatch) -> None:
    # Pin "today" so the catch-up month counts and the "Jul" trend label are stable
    # regardless of the real calendar (otherwise this test spontaneously fails after
    # July 2026 as run_catchup() produces an extra month).
    monkeypatch.setattr(svc, "today", lambda: date(2026, 7, 15))
    storage.save("settings", {"name": "t", "last_open": "2026-05-01"}, backup=False)
    storage.save(
        "recurring",
        [
            {
                "id": "r1",
                "description": "Rent",
                "amount": 18000,
                "category": "Housing",
                "method": "Bank",
                "day_of_month": 5,
                "active": True,
                "start_date": "2026-04-01",
                "last_logged": "2026-04",
            }
        ],
        backup=False,
    )
    storage.save(
        "subscriptions",
        [
            {
                "id": "s1",
                "name": "Netflix",
                "amount": 649,
                "renewal_day": 6,
                "method": "Card",
                "active": True,
                "auto_log": True,
                "start_date": "2026-04-01",
                "last_logged": "2026-05",
                "price_history": [{"date": "2026-04-01", "amount": 649}],
            }
        ],
        backup=False,
    )
    storage.save("expenses", [], backup=False)

    svc.run_catchup()
    exp = storage.load("expenses")
    rents = [e for e in exp if e["description"] == "Rent"]
    nflx = [e for e in exp if e["description"] == "Netflix"]
    assert len(rents) == 3  # May, Jun, Jul
    assert len(nflx) == 2  # Jun, Jul
    assert len(svc.run_catchup()) <= 1 and len(storage.load("expenses")) == 5  # idempotent
    assert all(e["auto"] for e in exp)  # marked auto

    # aggregations over the produced expenses
    rows = svc.expenses_in_month(exp, 2026, 7)
    assert all(e["date"].startswith("2026-07") for e in rows)
    cats = svc.by_key(exp, "category")
    assert cats[0][1] >= cats[-1][1]  # sorted descending
    trend = svc.monthly_trend(exp, 12)
    assert len(trend) == 12 and trend[-1]["label"].startswith("Jul")

    # budgets read expenses from storage
    storage.save("budgets", [{"category": "Housing", "monthly_limit": 20000}], backup=False)
    bs = svc.budget_status(2026, 7)
    assert bs[0]["spent"] == 18000
    assert bs[0]["state"] == "warn"

    # calendar reads recurring + subscriptions from storage
    storage.save("cards", [], backup=False)
    ev = svc.calendar_events(2026, 7)
    assert any(e["name"] == "Rent" for e in ev.get(5, []))
    assert any(e["name"] == "Netflix" for e in ev.get(6, []))


# ------------------------------------------------------------------ net worth


def test_net_worth() -> None:
    storage.save("assets", [{"id": "a1", "name": "SBI", "value": 500000}], backup=False)
    storage.save(
        "lending",
        [
            {
                "id": "l1",
                "person": "X",
                "direction": "lent",
                "amount": 10000,
                "settled": False,
                "date": "2026-01-01",
            }
        ],
        backup=False,
    )
    storage.save("loans", [], backup=False)
    nw = svc.net_worth()
    assert nw["net"] == 510000


# ------------------------------------------------------------------ CSV


def test_csv_parse_dedupe_export() -> None:
    hdr, rows = svc.read_csv_bytes(
        b"Date,Narration,Amount\n01/07/2026,SWIGGY,486.00\n02-07-2026,UBER,, \n"
    )
    assert hdr == ["Date", "Narration", "Amount"]
    assert len(rows) == 2
    assert svc.parse_any_date("01/07/2026") == date(2026, 7, 1)
    assert svc.parse_any_date("2026-07-01") == date(2026, 7, 1)
    assert svc.parse_any_date("garbage") is None
    assert svc.parse_amount("₹1,234.50") == 1234.5
    assert svc.parse_amount("-500") == 500.0
    e = {"date": "2026-07-01", "amount": 486.0, "description": " Swiggy "}
    assert svc.dedupe_key(e) == ("2026-07-01", 486.0, "swiggy")
    # expenses_to_csv needs a full expense record (it reads category etc.)
    full = {"date": "2026-07-01", "amount": 486.0, "description": "Swiggy", "category": "Dining"}
    csv_out = svc.expenses_to_csv([full])
    assert csv_out.startswith("date,description")


# ------------------------------------------------------------------ storage atomicity + backup


def test_storage_backup() -> None:
    exp = [
        {
            "id": "e1",
            "date": "2026-07-01",
            "amount": 486.0,
            "description": "Swiggy",
            "category": "Dining",
            "method": "UPI",
        }
    ]
    # init() already wrote a default expenses.json, so this backup=True save snapshots it.
    storage.save("expenses", exp)
    assert len(os.listdir(storage.BACKUP_DIR)) >= 1
    assert storage.backup_all() == len(storage.DEFAULTS)
