"""Sprint-02 route & behaviour tests: EMI expense dating, closed loans, mark-paid-through.

Each test runs against a fresh throwaway data dir (never the real data/), with PIN auth
bypassed. The app reads storage.DATA_DIR dynamically, so per-test redirection is safe.
"""

import os
import tempfile
from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main as appmain
from app import services as svc
from app import storage

client = TestClient(appmain.app)


@pytest.fixture(autouse=True)
def temp_data(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    tmp = tempfile.mkdtemp(prefix="mb_s02_")
    monkeypatch.setattr(storage, "DATA_DIR", tmp)
    monkeypatch.setattr(storage, "BACKUP_DIR", os.path.join(tmp, "backups"))
    storage.init()
    storage.save("settings", {"name": "T", "pin_hash": "x", "pin_salt": "y"}, backup=False)
    monkeypatch.setattr(appmain, "authed", lambda request: True)  # bypass PIN
    yield tmp


def _iso(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def _seed_loan(
    lid: str = "ln1",
    closed: bool = False,
    start_days_ago: int = 400,
    principal: int = 120000,
    rate: int = 10,
    tenure: int = 12,
    emi_override: float | None = None,
) -> dict:
    emi, sched = svc.build_schedule(
        principal, rate, tenure, svc.parse_date(_iso(start_days_ago)), emi_override
    )
    loan = {
        "id": lid,
        "name": f"Loan {lid}",
        "lender": "Bank",
        "principal": principal,
        "annual_rate": rate,
        "tenure_months": tenure,
        "emi": emi,
        "start_date": _iso(start_days_ago),
        "schedule": sched,
        "closed": closed,
    }
    loans = storage.load("loans")
    loans.append(loan)
    storage.save("loans", loans)
    return loan


# ---------------------------------------------------------------- expense dating


def test_loan_pay_logs_expense_at_due_date_not_today() -> None:
    _seed_loan()
    r = client.post("/loans/ln1/pay/1", data={"log_expense": "1"}, follow_redirects=False)
    assert r.status_code == 303
    loan = storage.load("loans")[0]
    row = loan["schedule"][0]
    exps = storage.load("expenses")
    assert len(exps) == 1
    assert exps[0]["date"] == row["due_date"]  # dated to the EMI's month
    assert exps[0]["date"] != date.today().strftime("%Y-%m-%d")  # not today
    assert row["paid_date"] == date.today().strftime("%Y-%m-%d")  # action date recorded on the row
    assert exps[0]["amount"] == svc.row_payment(row)  # true outflow, not nominal emi


def test_loan_pay_without_log_expense_creates_none() -> None:
    _seed_loan()
    client.post("/loans/ln1/pay/1", data={}, follow_redirects=False)
    assert storage.load("expenses") == []


# ---------------------------------------------------------------- closed loan add


def test_add_closed_loan_marks_all_paid_and_logs_no_expenses() -> None:
    r = client.post(
        "/loans/add",
        follow_redirects=False,
        data={
            "name": "Old car loan",
            "lender": "ICICI",
            "principal": "300000",
            "annual_rate": "9",
            "tenure_months": "24",
            "start_date": _iso(1000),
            "emi": "",
            "closed": "1",
        },
    )
    assert r.status_code == 303
    loans = storage.load("loans")
    assert len(loans) == 1
    loan = loans[0]
    assert loan["closed"] is True
    assert all(p["paid"] for p in loan["schedule"])
    assert all(
        p["paid_date"] == p["due_date"] for p in loan["schedule"]
    )  # own due date, never today
    assert storage.load("expenses") == []


def test_add_loan_with_too_low_emi_is_rejected() -> None:
    r = client.post(
        "/loans/add",
        follow_redirects=False,
        data={
            "name": "Bad loan",
            "lender": "X",
            "principal": "100000",
            "annual_rate": "12",
            "tenure_months": "12",
            "start_date": _iso(0),
            "emi": "100",
            "closed": "",
        },
    )  # 100 < first month interest (1000)
    assert r.status_code == 200  # re-rendered form, not a redirect
    assert "does not cover" in r.text
    assert storage.load("loans") == []  # nothing created


def test_add_loan_with_emi_override_is_honoured() -> None:
    f_emi = svc.formula_emi(120000, 10, 12)
    r = client.post(
        "/loans/add",
        follow_redirects=False,
        data={
            "name": "Custom",
            "lender": "Y",
            "principal": "120000",
            "annual_rate": "10",
            "tenure_months": "12",
            "start_date": _iso(0),
            "emi": str(round(f_emi + 200, 2)),
            "closed": "",
        },
    )
    assert r.status_code == 303
    loan = storage.load("loans")[0]
    assert loan["emi"] == round(f_emi + 200, 2)


# ---------------------------------------------------------------- mark paid through / close


def test_mark_paid_through_only_pays_rows_up_to_cutoff_no_expenses() -> None:
    _seed_loan()
    cutoff = _iso(150)
    r = client.post(
        "/loans/ln1/mark_paid_through", data={"through_date": cutoff}, follow_redirects=False
    )
    assert r.status_code == 303
    loan = storage.load("loans")[0]
    for p in loan["schedule"]:
        if svc.parse_date(p["due_date"]) <= svc.parse_date(cutoff):
            assert p["paid"] and p["paid_date"] == p["due_date"]
        else:
            assert not p["paid"]
    assert storage.load("expenses") == []  # back-fill logs nothing


def test_close_route_toggles_flag() -> None:
    _seed_loan()
    client.post("/loans/ln1/close", follow_redirects=False)
    assert storage.load("loans")[0]["closed"] is True
    client.post("/loans/ln1/close", follow_redirects=False)
    assert storage.load("loans")[0]["closed"] is False


# ---------------------------------------------------------------- closed exclusion


def test_closed_loan_excluded_from_current_aggregates_but_still_listed() -> None:
    active = _seed_loan(lid="active", closed=False)
    _seed_loan(lid="closed", closed=True)

    # net worth counts only the active loan's outstanding
    expected = svc.loan_summary(active)["outstanding"]
    assert svc.net_worth()["loans"] == round(expected, 2)

    # no dues or calendar entries from the closed loan
    due_names = {d["name"] for d in svc.upcoming_dues(365)}
    assert "Loan closed EMI" not in due_names
    cal = svc.calendar_events(date.today().year, date.today().month)
    assert all(ev["name"] != "Loan closed EMI" for evs in cal.values() for ev in evs)

    # but it still appears on the loans page and its own detail page
    assert client.get("/loans").status_code == 200
    assert client.get("/loans/closed").status_code == 200
