"""Income ledger: CRUD routes, recurring-income rules, the catch-up engine's new
salary auto-log, and the cashflow / savings-rate read model. "Today" is pinned
(FIXED_TODAY = 2026-07-15) so the missed-month and month-window maths are exact.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage

# ------------------------------------------------------------------ income CRUD


def test_income_add(client: TestClient) -> None:
    r = client.post(
        "/income/add",
        data={"date": "2026-07-10", "amount": "120000.50", "source": "Salary", "notes": " July "},
        follow_redirects=False,
    )
    assert r.status_code == 303
    inc = storage.load("income")
    assert len(inc) == 1
    x = inc[0]
    assert x["amount"] == 120000.5
    assert x["source"] == "Salary"
    assert x["notes"] == "July"  # stripped
    assert x["auto"] is False
    assert x["date"] == "2026-07-10"
    assert "id" in x


def test_income_update(client: TestClient) -> None:
    client.post(
        "/income/add",
        data={"date": "2026-07-10", "amount": "1000", "source": "Gift", "notes": ""},
        follow_redirects=False,
    )
    iid = storage.load("income")[0]["id"]
    client.post(
        f"/income/{iid}/update",
        data={"date": "2026-07-11", "amount": "2000", "source": "Refund", "notes": "x"},
        follow_redirects=False,
    )
    x = storage.load("income")[0]
    assert x["amount"] == 2000
    assert x["source"] == "Refund"
    assert x["date"] == "2026-07-11"
    assert x["notes"] == "x"


def test_income_delete(client: TestClient) -> None:
    client.post(
        "/income/add",
        data={"date": "2026-07-10", "amount": "1000", "source": "Gift", "notes": ""},
        follow_redirects=False,
    )
    iid = storage.load("income")[0]["id"]
    client.post(f"/income/{iid}/delete", follow_redirects=False)
    assert storage.load("income") == []


# ------------------------------------------------------------------ recurring income CRUD


def test_recurring_income_add_defaults(client: TestClient) -> None:
    r = client.post(
        "/recurring_income/add",
        data={"source": "Salary", "amount": "120000", "day_of_month": "1", "note": "Acme"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    rec = storage.load("recurring_income")
    assert len(rec) == 1
    x = rec[0]
    assert x["active"] is True
    assert x["day_of_month"] == 1
    assert x["note"] == "Acme"
    assert x["last_logged"] == "2026-07"  # no retroactive back-log on creation
    assert x["start_date"] == "2026-07-15"


def test_recurring_income_toggle_and_delete(client: TestClient) -> None:
    client.post(
        "/recurring_income/add",
        data={"source": "Salary", "amount": "5000", "day_of_month": "5"},
        follow_redirects=False,
    )
    rid = storage.load("recurring_income")[0]["id"]
    client.post(f"/recurring_income/{rid}/toggle", follow_redirects=False)
    assert storage.load("recurring_income")[0]["active"] is False
    client.post(f"/recurring_income/{rid}/toggle", follow_redirects=False)
    assert storage.load("recurring_income")[0]["active"] is True
    client.post(f"/recurring_income/{rid}/delete", follow_redirects=False)
    assert storage.load("recurring_income") == []


# ------------------------------------------------------------------ catch-up (income)


def _seed_income_catchup() -> None:
    storage.save("settings", {"name": "t", "last_open": "2026-05-01"}, backup=False)
    storage.save(
        "recurring_income",
        [
            {
                "id": "ri_sal",
                "source": "Salary",
                "amount": 120000,
                "day_of_month": 1,
                "note": "Acme",
                "active": True,
                "start_date": "2026-04-01",
                "last_logged": "2026-04",
            },
            {
                "id": "ri_off",
                "source": "Freelance",
                "amount": 9999,
                "day_of_month": 1,
                "note": "",
                "active": False,  # inactive -> skipped
                "start_date": "2026-04-01",
                "last_logged": "2026-04",
            },
        ],
        backup=False,
    )
    storage.save("income", [], backup=False)


def test_income_catchup_logs_missed(temp_storage: str, fixed_today: object) -> None:
    _seed_income_catchup()
    events = svc.run_catchup()
    inc = storage.load("income")
    sal = [i for i in inc if i["source"] == "Salary"]
    assert len(sal) == 3  # May, Jun, Jul (last_logged was Apr)
    assert len(inc) == 3  # inactive rule produces nothing
    assert all(i["auto"] for i in inc)
    assert all(i["recurring_income_id"] == "ri_sal" for i in sal)
    income_events = [e for e in events[1:] if e.get("kind") == "income"]
    assert len(income_events) == 3


def test_income_catchup_dates_to_payday_not_today(temp_storage: str, fixed_today: object) -> None:
    _seed_income_catchup()
    svc.run_catchup()
    sal = [i for i in storage.load("income") if i["source"] == "Salary"]
    # pay-day is the 1st, so no row lands on today's date (the 15th).
    assert sorted(i["date"] for i in sal) == ["2026-05-01", "2026-06-01", "2026-07-01"]
    assert all(i["date"] != "2026-07-15" for i in sal)


def test_income_catchup_is_idempotent(temp_storage: str, fixed_today: object) -> None:
    _seed_income_catchup()
    svc.run_catchup()
    assert len(storage.load("income")) == 3
    second = svc.run_catchup()  # nothing new to log
    assert len(storage.load("income")) == 3
    assert all(ev.get("kind") != "income" for ev in second[1:])
    assert storage.load("recurring_income")[0]["last_logged"] == "2026-07"


def test_catchup_income_untouched_when_no_rules(temp_storage: str, fixed_today: object) -> None:
    """Regression: extending the shared catch-up engine must not disturb the expense
    path, and no recurring-income rules must leave the income ledger empty."""
    storage.save("settings", {"name": "t", "last_open": "2026-06-01"}, backup=False)
    storage.save(
        "recurring",
        [
            {
                "id": "r1",
                "description": "Rent",
                "amount": 22000,
                "category": "Housing",
                "method": "Bank",
                "day_of_month": 1,
                "active": True,
                "start_date": "2026-05-01",
                "last_logged": "2026-05",
            }
        ],
        backup=False,
    )
    svc.run_catchup()
    assert len(storage.load("expenses")) == 2  # Jun + Jul rent logged
    assert storage.load("income") == []  # income ledger untouched


# ------------------------------------------------------------------ cashflow summary


def _seed_month(income: list, expenses: list) -> None:
    storage.save("income", income, backup=False)
    storage.save("expenses", expenses, backup=False)


def _inc(iid: str, d: str, amt: float, source: str = "Salary") -> dict:
    return {"id": iid, "date": d, "amount": amt, "source": source, "notes": "", "auto": False}


def _exp(eid: str, d: str, amt: float) -> dict:
    return {
        "id": eid,
        "date": d,
        "amount": amt,
        "description": "x",
        "category": "Other",
        "method": "UPI",
        "auto": False,
    }


def test_cashflow_summary_normal(temp_storage: str, fixed_today: object) -> None:
    _seed_month(
        [
            _inc("i1", "2026-07-01", 100000),
            _inc("i2", "2026-07-10", 20000, "Freelance"),
            _inc("i3", "2026-06-01", 50000),  # other month -> excluded
        ],
        [_exp("e1", "2026-07-05", 30000), _exp("e2", "2026-07-06", 30000)],
    )
    c = svc.cashflow_summary(2026, 7)
    assert c["earned"] == 120000
    assert c["spent"] == 60000
    assert c["left"] == 60000
    assert c["pct_spent"] == 50
    assert c["savings_rate"] == 50


def test_cashflow_summary_zero_income(temp_storage: str, fixed_today: object) -> None:
    _seed_month([], [_exp("e1", "2026-07-05", 30000)])
    c = svc.cashflow_summary(2026, 7)
    assert c["earned"] == 0
    assert c["spent"] == 30000
    assert c["left"] == -30000
    assert c["pct_spent"] is None  # no divide-by-zero
    assert c["savings_rate"] is None


def test_cashflow_summary_overspend_negative_rate(temp_storage: str, fixed_today: object) -> None:
    _seed_month([_inc("i1", "2026-07-01", 10000)], [_exp("e1", "2026-07-05", 15000)])
    c = svc.cashflow_summary(2026, 7)
    assert c["left"] == -5000
    assert c["pct_spent"] == 150
    assert c["savings_rate"] == -50


def test_savings_rate_trend(temp_storage: str, fixed_today: object) -> None:
    _seed_month(
        [_inc("i1", "2026-07-01", 100000), _inc("i2", "2026-06-01", 100000)],
        [_exp("e1", "2026-07-01", 25000)],
    )
    trend = svc.savings_rate_trend(6)
    assert len(trend) == 6
    assert trend[-1]["label"] == "Jul 26"
    assert trend[-1]["rate"] == 75  # July: (100000-25000)/100000
    assert trend[-2]["rate"] == 100  # June: (100000-0)/100000
    assert trend[0]["rate"] is None  # Feb: no income -> gap


# ------------------------------------------------------------------ views / render


def test_income_page_renders(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/income")
    assert r.status_code == 200
    assert "Income" in r.text
    # A data row actually reached the income table: "Logo project" is the July
    # freelance row's note, rendered only inside a <tr> (not in any dropdown or
    # placeholder), so this fails if the table renders empty.
    assert "Logo project" in r.text
    # The recurring-income panel rendered its table: the "Day of month" column
    # header lives inside `{% if recurring_income %}`, so it only appears when at
    # least one recurring rule reached the row loop.
    assert "Recurring income" in r.text
    assert "Day of month" in r.text


def test_dashboard_shows_cashflow(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/")
    assert r.status_code == 200
    assert "Cashflow" in r.text
    assert "Savings rate" in r.text
    # July earned = 120000 salary + 25000 freelance = 145000 (the June gift is excluded)
    assert "1,45,000" in r.text
    # The "Left" figure and the "% of income spent" line render only in the
    # populated cashflow branch, so these prove the left/pct_spent wiring reached
    # the template (not just earned) rather than falling through to the empty state.
    assert "Left" in r.text
    assert "% of income spent" in r.text


def test_dashboard_cashflow_empty_state(client: TestClient) -> None:
    """Empty slate (no income) shows the calm empty state, not a divide-by-zero."""
    r = client.get("/")
    assert r.status_code == 200
    assert "No income logged this month" in r.text


# ------------------------------------------------------------------ storage


def test_storage_defaults_include_income(temp_storage: str) -> None:
    assert "income" in storage.DEFAULTS
    assert "recurring_income" in storage.DEFAULTS
    assert storage.load("income") == []
    assert storage.load("recurring_income") == []


def test_backup_all_includes_new_files(temp_storage: str) -> None:
    # temp_storage runs init(), creating every DEFAULTS file, so all are backed up.
    assert storage.backup_all() == len(storage.DEFAULTS)
