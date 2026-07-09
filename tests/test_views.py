"""Rollup views: dashboard (spend delta, away panel, upcoming dues), the cash-flow
calendar (events + navigation), and reports (category/method/card/year aggregations).
All against the shared dataset with a pinned today of 2026-07-15.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage

# ============================================================ dashboard


def test_dashboard_renders(seeded: SimpleNamespace) -> None:
    assert seeded.client.get("/").status_code == 200


def test_spend_delta_vs_previous_month(seeded: SimpleNamespace) -> None:
    exps = storage.load("expenses")
    this_m = svc.total(svc.expenses_in_month(exps, 2026, 7))
    prev_m = svc.total(svc.expenses_in_month(exps, 2026, 6))
    assert this_m == 58748.0
    assert prev_m == 82337.0
    assert round(100 * (this_m - prev_m) / prev_m) == -29  # spending fell 29% vs June


def test_dashboard_zero_previous_month_does_not_crash(client: TestClient) -> None:
    # Only a current-month expense exists; the previous month is empty -> delta is None.
    client.post(
        "/expenses/add",
        data={
            "date": "2026-07-05",
            "amount": "1000",
            "description": "solo",
            "category": "Other",
            "method": "Cash",
        },
        follow_redirects=False,
    )
    assert client.get("/").status_code == 200  # guarded against divide-by-zero


def test_away_panel_days_and_overdue_events(seeded: SimpleNamespace) -> None:
    events = svc.run_catchup()
    assert events[0]["away_days"] == 1  # last_open was 2026-07-14, today 2026-07-15
    texts = " ".join(e.get("text", "") for e in events[1:])
    assert "overdue" in texts  # the two overdue loans surface here


def test_upcoming_dues_next_14_days(seeded: SimpleNamespace) -> None:
    dues = [
        (d["date"].isoformat(), d["name"], d["amount"], d["kind"]) for d in svc.upcoming_dues(14)
    ]
    assert dues == [
        ("2026-06-05", "SBI Home Loan EMI", 15620.82, "emi"),
        ("2026-07-01", "iPhone No-Cost EMI EMI", 5000.0, "emi"),
        ("2026-07-15", "Netflix", 649, "sub"),
        ("2026-07-20", "YouTube Premium", 189, "sub"),
        ("2026-07-22", "HDFC Regalia bill", 15849.0, "card"),
    ]
    # past-due ICICI bill and the closed personal loan are NOT in the horizon list
    names = {d[1] for d in dues}
    assert "ICICI Amazon Pay bill" not in names
    assert "Personal Loan EMI" not in names


# ============================================================ calendar


def test_calendar_page_and_navigation(seeded: SimpleNamespace) -> None:
    assert seeded.client.get("/calendar").status_code == 200  # defaults to July 2026
    assert seeded.client.get("/calendar?year=2026&month=1").status_code == 200  # Jan (prev=Dec)
    assert seeded.client.get("/calendar?year=2026&month=12").status_code == 200  # Dec (nxt=Jan)


def test_calendar_events_for_july(seeded: SimpleNamespace) -> None:
    cal = svc.calendar_events(2026, 7)

    def names_on(day: int) -> set:
        return {e["name"] for e in cal.get(day, [])}

    assert {"iPhone No-Cost EMI EMI", "Rent"} <= names_on(1)
    assert {"SBI Home Loan EMI", "Gold's Gym"} <= names_on(5)
    assert "ICICI Amazon Pay bill" in names_on(8)
    assert {"HDFC Car Loan EMI", "Airtel Broadband"} <= names_on(10)
    assert "Netflix" in names_on(15)
    assert "HDFC Regalia bill" in names_on(22)

    # closed loan and the fully-paid Axis bill never appear
    all_names = {e["name"] for evs in cal.values() for e in evs}
    assert "Personal Loan EMI" not in all_names
    assert "Axis Ace bill" not in all_names


def test_calendar_month_total_matches_events(seeded: SimpleNamespace) -> None:
    cal = svc.calendar_events(2026, 7)
    total = round(sum(e["amount"] for evs in cal.values() for e in evs), 2)
    assert total > 0
    # EMIs + bills + subs + recurring all contribute; sanity-check a couple of members
    assert any(e["kind"] == "emi" for evs in cal.values() for e in evs)
    assert any(e["kind"] == "card" for evs in cal.values() for e in evs)


# ============================================================ reports


def test_reports_page_renders(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/reports?month=2026-07")
    assert r.status_code == 200
    assert "HDFC Regalia" in r.text  # by-card section lists card names


def test_reports_category_and_method_breakdown(seeded: SimpleNamespace) -> None:
    rows = svc.expenses_in_month(storage.load("expenses"), 2026, 7)
    cats = dict(svc.by_key(rows, "category"))
    assert cats["Housing"] == 22000.0  # largest category (rent)
    assert cats["Groceries"] == 15700.0
    methods = dict(svc.by_key(rows, "method"))
    assert methods == {"Card": 25549.0, "Bank": 24499.0, "UPI": 8700.0}


def test_reports_by_card_breakdown(seeded: SimpleNamespace) -> None:
    rows = svc.expenses_in_month(storage.load("expenses"), 2026, 7)
    # assert the app's OWN rollup (used by the reports route), not a re-implementation
    by_card = svc.expenses_by_card(rows, storage.load("cards"))
    assert dict(by_card) == {
        "HDFC Regalia": 10149.0,
        "ICICI Amazon Pay": 4000.0,
        "Axis Ace": 11400.0,
    }
    # returned largest-first
    assert [amt for _, amt in by_card] == sorted((amt for _, amt in by_card), reverse=True)


def test_reports_year_total_and_six_month_average(seeded: SimpleNamespace) -> None:
    exps = storage.load("expenses")
    year_rows = [e for e in exps if e["date"].startswith("2026")]
    assert svc.total(year_rows) == 310533.0
    avg_6 = round(sum(t["total"] for t in svc.monthly_trend(exps, 6)) / 6, 2)
    assert avg_6 == 51755.5
