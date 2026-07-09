"""Recurring rules (CRUD routes) and the catch-up engine that auto-logs what was missed
while the app was closed. "Today" is pinned so the missed-month math is exact.
"""

from datetime import date

from fastapi.testclient import TestClient

from app import services as svc
from app import storage

# ------------------------------------------------------------------ recurring CRUD


def test_recurring_add_defaults(client: TestClient) -> None:
    r = client.post(
        "/recurring/add",
        data={
            "description": "Rent",
            "amount": "22000",
            "category": "Housing",
            "method": "Bank",
            "day_of_month": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    rec = storage.load("recurring")
    assert len(rec) == 1
    x = rec[0]
    assert x["active"] is True
    assert x["day_of_month"] == 1
    assert x["last_logged"] == "2026-07"  # pinned today's month -> no back-log on creation
    assert x["start_date"] == "2026-07-15"


def test_recurring_toggle_and_delete(client: TestClient) -> None:
    client.post(
        "/recurring/add",
        data={
            "description": "Gym",
            "amount": "1500",
            "category": "Health",
            "method": "Bank",
            "day_of_month": "5",
        },
        follow_redirects=False,
    )
    rid = storage.load("recurring")[0]["id"]
    client.post(f"/recurring/{rid}/toggle", follow_redirects=False)
    assert storage.load("recurring")[0]["active"] is False
    client.post(f"/recurring/{rid}/toggle", follow_redirects=False)
    assert storage.load("recurring")[0]["active"] is True
    client.post(f"/recurring/{rid}/delete", follow_redirects=False)
    assert storage.load("recurring") == []


# ------------------------------------------------------------------ catch-up engine


def _seed_catchup_scenario() -> None:
    storage.save("settings", {"name": "t", "last_open": "2026-05-01"}, backup=False)
    storage.save(
        "recurring",
        [
            {
                "id": "r_rent",
                "description": "Rent",
                "amount": 22000,
                "category": "Housing",
                "method": "Bank",
                "day_of_month": 5,
                "active": True,
                "start_date": "2026-04-01",
                "last_logged": "2026-04",
            },
            {
                "id": "r_off",
                "description": "Old EMI",
                "amount": 999,
                "category": "Other",
                "method": "Bank",
                "day_of_month": 5,
                "active": False,  # inactive -> skipped
                "start_date": "2026-04-01",
                "last_logged": "2026-04",
            },
        ],
        backup=False,
    )
    storage.save(
        "subscriptions",
        [
            {
                "id": "s_nflx",
                "name": "Netflix",
                "amount": 649,
                "renewal_day": 15,
                "method": "Card",
                "active": True,
                "auto_log": True,
                "start_date": "2026-04-01",
                "last_logged": "2026-05",
                "price_history": [{"date": "2026-04-01", "amount": 649}],
            },
            {
                "id": "s_spot",
                "name": "Spotify",
                "amount": 119,
                "renewal_day": 3,
                "method": "UPI",
                "active": True,
                "auto_log": False,  # auto_log off -> skipped
                "start_date": "2026-04-01",
                "last_logged": "2026-05",
                "price_history": [{"date": "2026-04-01", "amount": 119}],
            },
        ],
        backup=False,
    )
    storage.save("expenses", [], backup=False)


def test_catchup_logs_missed_recurring_and_subscriptions(
    temp_storage: str, fixed_today: object
) -> None:
    _seed_catchup_scenario()
    events = svc.run_catchup()
    exp = storage.load("expenses")

    rents = [e for e in exp if e["description"] == "Rent"]
    nflx = [e for e in exp if e["description"] == "Netflix"]
    assert len(rents) == 3  # May, Jun, Jul (last_logged was Apr)
    assert len(nflx) == 2  # Jun, Jul (last_logged was May)
    assert len(exp) == 5  # nothing else: inactive rule + auto_log-off sub produce nothing
    assert all(e["auto"] for e in exp)  # every catch-up row is marked auto

    # away_days is measured from last_open (May 1) to pinned today (Jul 15).
    assert events[0]["away_days"] == (date(2026, 7, 15) - date(2026, 5, 1)).days
    assert len(events) == 1 + 5  # header + one event per logged row


def test_catchup_dates_rows_to_due_month_not_today(temp_storage: str, fixed_today: object) -> None:
    _seed_catchup_scenario()
    svc.run_catchup()
    rents = [e for e in storage.load("expenses") if e["description"] == "Rent"]
    # Rent's due day is the 5th, so no rent row lands on today's date (the 15th).
    assert sorted(e["date"] for e in rents) == ["2026-05-05", "2026-06-05", "2026-07-05"]
    assert all(e["date"] != "2026-07-15" for e in rents)


def test_catchup_is_idempotent(temp_storage: str, fixed_today: object) -> None:
    _seed_catchup_scenario()
    svc.run_catchup()
    assert len(storage.load("expenses")) == 5
    second = svc.run_catchup()  # nothing new to log
    assert len(storage.load("expenses")) == 5
    assert all(ev.get("kind") not in {"recurring", "subscription"} for ev in second[1:])
    # last_logged advanced to the current month so future runs stay quiet
    assert storage.load("recurring")[0]["last_logged"] == "2026-07"
    assert storage.load("subscriptions")[0]["last_logged"] == "2026-07"
