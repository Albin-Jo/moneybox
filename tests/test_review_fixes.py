"""Regression tests for the whole-system senior review fixes (2026-07-08).

Covers the Critical findings:
  C1 - loan outstanding is order-independent (out-of-order EMI payment).
  C2 - loan_add rejects zero/negative terms and a negative EMI.
  C3 - a day-of-month of 0 / out of range no longer 500s the pages that read it.
  C4 - a malformed ?month=/?year= falls back to the current month instead of 500.
  C5 - the global error backstop returns a friendly page, not a raw stack trace.
Plus the previously-untested auth session lifecycle and guard redirect (W14/W15).
"""

import os
import tempfile
import time
from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import auth, storage
from app import main as appmain
from app import services as svc


@pytest.fixture(autouse=True)
def temp_data(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    tmp = tempfile.mkdtemp(prefix="mb_review_")
    monkeypatch.setattr(storage, "DATA_DIR", tmp)
    monkeypatch.setattr(storage, "BACKUP_DIR", os.path.join(tmp, "backups"))
    storage.init()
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
    yield


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(appmain, "authed", lambda request: True)
    return TestClient(appmain.app)


# ---------------------------------------------------------------- C1: outstanding


def test_loan_outstanding_is_order_independent() -> None:
    _, sched = svc.build_schedule(120000, 12, 12, date(2026, 1, 1))
    loan = {"id": "l1", "principal": 120000, "schedule": sched}
    sched[2]["paid"] = True  # pay ONLY the 3rd EMI, rows 1 and 2 still unpaid
    s = svc.loan_summary(loan)
    # must reflect only the one principal chunk actually repaid, NOT the schedule
    # balance after three payments (the old, order-dependent bug).
    assert s["outstanding"] == round(120000 - sched[2]["principal"], 2)
    assert s["paid_count"] == 1


def test_loan_outstanding_zero_when_fully_paid() -> None:
    _, sched = svc.build_schedule(120000, 12, 12, date(2026, 1, 1))
    for p in sched:
        p["paid"] = True
    assert (
        svc.loan_summary({"id": "l1", "principal": 120000, "schedule": sched})["outstanding"] == 0.0
    )


# ---------------------------------------------------------------- C2: loan terms


@pytest.mark.parametrize(
    "field,val",
    [("tenure_months", "0"), ("principal", "0"), ("principal", "-5000"), ("annual_rate", "-3")],
)
def test_loan_add_rejects_bad_terms(client: TestClient, field: str, val: str) -> None:
    form = {
        "name": "L",
        "lender": "B",
        "principal": "100000",
        "annual_rate": "10",
        "tenure_months": "12",
        "start_date": "2026-01-01",
    }
    form[field] = val
    r = client.post("/loans/add", data=form)
    assert r.status_code == 200  # re-rendered with an inline error
    assert storage.load("loans") == []  # loan NOT created


def test_loan_add_rejects_negative_emi(client: TestClient) -> None:
    r = client.post(
        "/loans/add",
        data={
            "name": "L",
            "lender": "B",
            "principal": "100000",
            "annual_rate": "10",
            "tenure_months": "12",
            "start_date": "2026-01-01",
            "emi": "-500",
        },
    )
    assert r.status_code == 200
    assert storage.load("loans") == []


# ---------------------------------------------------------------- C3: day range


def test_clamp_day_handles_zero_and_overflow() -> None:
    assert svc.clamp_day(2026, 2, 0) == date(2026, 2, 1)
    assert svc.clamp_day(2026, 2, -5) == date(2026, 2, 1)
    assert svc.clamp_day(2026, 2, 50) == date(2026, 2, 28)
    assert svc.clamp_day(2026, 1, 15) == date(2026, 1, 15)


def test_bad_billing_day_does_not_500_cards(client: TestClient) -> None:
    client.post(
        "/cards/add",
        data={
            "name": "HDFC",
            "bank": "HDFC",
            "limit": "100000",
            "billing_day": "0",
            "due_day": "20",
        },
    )
    assert client.get("/cards").status_code == 200  # used to 500 on every load


# ---------------------------------------------------------------- C4: bad query


def test_reports_bad_month_falls_back(client: TestClient) -> None:
    for q in ("month=bad", "month=2026-13", "month=9999-99"):
        assert client.get(f"/reports?{q}").status_code == 200


def test_calendar_bad_params_fall_back(client: TestClient) -> None:
    for q in ("month=13", "year=99999", "year=0", "month=0"):
        assert client.get(f"/calendar?{q}").status_code == 200


# ---------------------------------------------------------------- C5: backstop


def test_global_error_backstop_returns_friendly_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(appmain, "authed", lambda request: True)
    c = TestClient(appmain.app, raise_server_exceptions=False)
    storage.save(
        "loans",
        [
            {
                "id": "l1",
                "name": "L",
                "principal": 100000,
                "schedule": [
                    {
                        "n": 1,
                        "due_date": "2026-01-01",
                        "emi": 1000,
                        "interest": 0,
                        "principal": 1000,
                        "balance": 0,
                        "paid": False,
                        "paid_date": None,
                    }
                ],
            }
        ],
        backup=False,
    )
    r = c.post("/loans/l1/mark_paid_through", data={"through_date": "not-a-date"})
    assert r.status_code == 500
    assert "Something went wrong" in r.text  # friendly page, not a raw traceback


# ---------------------------------------------------------------- W14: auth sessions


def test_session_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "SESSIONS", {})
    tok = auth.new_session()
    assert auth.session_valid(tok) is True
    assert auth.session_valid(None) is False
    assert auth.session_valid("not-a-real-token") is False

    auth.SESSIONS[tok] = time.time() - 1  # force-expire
    assert auth.session_valid(tok) is False
    assert tok not in auth.SESSIONS  # popped on expiry

    tok2 = auth.new_session()
    auth.drop_session(tok2)
    assert auth.session_valid(tok2) is False


def test_session_sliding_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "SESSIONS", {})
    clock = {"t": 1000.0}
    monkeypatch.setattr(auth.time, "time", lambda: clock["t"])
    tok = auth.new_session()
    assert auth.SESSIONS[tok] == 1000.0 + auth.TTL_SECONDS
    clock["t"] = 1000.0 + auth.TTL_SECONDS - 10  # still inside the window
    assert auth.session_valid(tok) is True
    assert auth.SESSIONS[tok] == clock["t"] + auth.TTL_SECONDS  # expiry slid forward


# ---------------------------------------------------------------- W15: guard redirect


def test_guard_redirects_unauthenticated() -> None:
    c = TestClient(appmain.app)  # authed NOT patched, no session cookie
    r = c.get("/expenses", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


# ---------------------------------------------------------------- W1: closed-loan trend


def test_trend_current_month_excludes_closed_loan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "today", lambda: date(2026, 7, 15))
    _, sched = svc.build_schedule(120000, 12, 12, date(2026, 1, 1))
    loan = {
        "id": "l1",
        "name": "L",
        "principal": 120000,
        "annual_rate": 12,
        "tenure_months": 12,
        "start_date": "2026-01-01",
        "schedule": sched,
        "closed": True,  # closed early while the schedule still shows a mid-year balance
    }
    storage.save("loans", [loan], backup=False)
    storage.save("assets", [], backup=False)
    storage.save("lending", [], backup=False)
    # the current-month trend point must agree with the net_worth() headline (both 0)
    assert svc.net_worth_trend(1)[-1]["net"] == svc.net_worth()["net"]


# ---------------------------------------------------------------- W2: catch-up dedup


def test_catchup_does_not_duplicate_existing_auto_expense(monkeypatch: pytest.MonkeyPatch) -> None:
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
                "start_date": "2026-05-01",
                "last_logged": "2026-04",  # cursor behind (simulates a prior partial write)
            }
        ],
        backup=False,
    )
    storage.save(
        "expenses",
        [
            {
                "id": "e0",
                "date": "2026-05-05",
                "amount": 18000,
                "description": "Rent",
                "category": "Housing",
                "method": "Bank",
                "card_id": None,
                "notes": "",
                "auto": True,
                "recurring_id": "r1",
            }
        ],
        backup=False,
    )
    storage.save("subscriptions", [], backup=False)
    svc.run_catchup()
    may = [
        e
        for e in storage.load("expenses")
        if e.get("recurring_id") == "r1" and e["date"].startswith("2026-05")
    ]
    assert len(may) == 1  # not duplicated despite the behind cursor


# ---------------------------------------------------------------- W5: session sweep


def test_new_session_sweeps_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "SESSIONS", {})
    auth.SESSIONS["stale"] = time.time() - 100  # already expired
    auth.new_session()
    assert "stale" not in auth.SESSIONS  # swept when a new session is created


# ---------------------------------------------------------------- W6: logout is POST-only


def test_logout_is_post_only(client: TestClient) -> None:
    assert client.post("/logout", follow_redirects=False).status_code in (302, 303)
    assert client.get("/logout").status_code == 405  # GET no longer CSRF-triggerable


# ---------------------------------------------------------------- W7/W8: import guards


def test_import_rejects_oversize_file(client: TestClient) -> None:
    big = b"x" * (5 * 1024 * 1024 + 1)
    r = client.post("/import/preview", files={"file": ("big.csv", big, "text/csv")})
    assert r.status_code == 200
    assert "too large" in r.text


def test_import_rejects_bad_column_index(client: TestClient) -> None:
    csv = b"Date,Desc,Amount\n2026-07-01,Swiggy,486\n"
    client.post("/import/preview", files={"file": ("a.csv", csv, "text/csv")})
    r = client.post(
        "/import/commit",
        data={
            "col_date": "0",
            "col_desc": "1",
            "col_amount": "-1",  # negative index would silently map the wrong column
            "default_category": "Other",
            "default_method": "UPI",
        },
    )
    assert r.status_code == 200
    assert "valid column" in r.text
    assert storage.load("expenses") == []  # nothing imported
