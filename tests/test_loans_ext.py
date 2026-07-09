"""Loan read-model and route coverage on the shared dataset (schedule math itself is
covered by test_services.py / test_loans_sprint02.py). Focus: loan_summary numbers,
closed-loan exclusion from live aggregates, and the delete / detail routes.
"""

from datetime import date
from types import SimpleNamespace

from app import services as svc
from app import storage


def _loan(loans: list, lid: str) -> dict:
    return next(ln for ln in loans if ln["id"] == lid)


def test_home_loan_summary_has_two_overdue_emis(seeded: SimpleNamespace) -> None:
    ln = _loan(storage.load("loans"), "ln_home")
    s = svc.loan_summary(ln)
    assert s["paid_count"] == 24
    assert s["total_count"] == 240
    assert s["outstanding"] == 1725185.16
    assert s["overdue"] == 2  # June + July EMIs both due before today
    assert s["next_due"]["due_date"] == "2026-06-05"
    assert s["progress_pct"] == 10


def test_car_loan_is_caught_up(seeded: SimpleNamespace) -> None:
    s = svc.loan_summary(_loan(storage.load("loans"), "ln_car"))
    assert s["overdue"] == 0
    assert s["progress_pct"] == 50
    assert s["next_due"]["due_date"] == "2026-08-10"


def test_zero_rate_loan_summary(seeded: SimpleNamespace) -> None:
    ln = _loan(storage.load("loans"), "ln_zero")
    s = svc.loan_summary(ln)
    assert ln["emi"] == 5000.0
    assert s["outstanding"] == 25000.0  # 60000 - 7 paid * 5000
    assert s["overdue"] == 1
    assert s["total_interest"] == 0.0  # 0% loan accrues no interest


def test_closed_loan_is_fully_paid_history(seeded: SimpleNamespace) -> None:
    ln = _loan(storage.load("loans"), "ln_personal")
    s = svc.loan_summary(ln)
    assert ln["closed"] is True
    assert s["progress_pct"] == 100
    assert s["outstanding"] == 0.0
    assert all(p["paid"] and p["paid_date"] == p["due_date"] for p in ln["schedule"])


def test_net_worth_loans_exclude_closed(seeded: SimpleNamespace) -> None:
    loans = storage.load("loans")
    active_out = sum(
        svc.loan_summary(_loan(loans, lid))["outstanding"]
        for lid in ("ln_home", "ln_car", "ln_zero")
    )
    assert svc.net_worth()["loans"] == round(active_out, 2) == 2085505.23


def test_closed_loan_absent_from_dues_and_calendar(seeded: SimpleNamespace) -> None:
    due_names = {d["name"] for d in svc.upcoming_dues(365)}
    assert "Personal Loan EMI" not in due_names
    cal = svc.calendar_events(2026, 7)
    assert all(ev["name"] != "Personal Loan EMI" for evs in cal.values() for ev in evs)


def test_delete_loan_route_removes_it(seeded: SimpleNamespace) -> None:
    r = seeded.client.post("/loans/ln_zero/delete", follow_redirects=False)
    assert r.status_code == 303
    assert all(ln["id"] != "ln_zero" for ln in storage.load("loans"))


def test_loan_detail_unknown_id_redirects(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/loans/nope", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/loans"


def test_loans_page_lists_active_and_closed(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/loans")
    assert r.status_code == 200
    # both an active loan and the closed historical one are listed
    assert "SBI Home Loan" in r.text and "Personal Loan" in r.text


def test_overdue_flag_matches_pinned_today(seeded: SimpleNamespace) -> None:
    ln = _loan(storage.load("loans"), "ln_home")
    unpaid = [p for p in ln["schedule"] if not p["paid"]]
    overdue = [p for p in unpaid if svc.parse_date(p["due_date"]) < date(2026, 7, 15)]
    assert len(overdue) == svc.loan_summary(ln)["overdue"]
