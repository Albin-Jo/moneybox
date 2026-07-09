"""Expense routes: add / edit / delete, the list-page filters, and CSV export.

Clean-slate CRUD uses the ``client`` fixture (empty temp storage). Filter and export
checks run against the shared 6-month ``seeded`` dataset with a pinned "today".
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import storage

# ------------------------------------------------------------------ add / edit / delete


def test_add_expense_creates_rounded_record(client: TestClient) -> None:
    r = client.post(
        "/expenses/add",
        data={
            "date": "2026-07-08",
            "amount": "1234.567",
            "description": "  Swiggy dinner  ",
            "category": "Dining",
            "method": "UPI",
            "card_id": "",
            "notes": "  with friends ",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    exps = storage.load("expenses")
    assert len(exps) == 1
    e = exps[0]
    assert e["amount"] == 1234.57  # rounded to 2 dp
    assert e["description"] == "Swiggy dinner"  # stripped
    assert e["notes"] == "with friends"
    assert e["card_id"] is None  # blank card -> None, not ""
    assert e["auto"] is False
    assert "id" in e and e["date"] == "2026-07-08"


def test_add_expense_keeps_card_id_when_present(client: TestClient) -> None:
    client.post(
        "/expenses/add",
        data={
            "date": "2026-07-08",
            "amount": "500",
            "description": "Fuel",
            "category": "Fuel",
            "method": "Card",
            "card_id": "cd_x",
        },
        follow_redirects=False,
    )
    assert storage.load("expenses")[0]["card_id"] == "cd_x"


def test_update_expense_overwrites_fields(client: TestClient) -> None:
    client.post(
        "/expenses/add",
        data={
            "date": "2026-07-01",
            "amount": "100",
            "description": "old",
            "category": "Other",
            "method": "Cash",
        },
        follow_redirects=False,
    )
    eid = storage.load("expenses")[0]["id"]
    r = client.post(
        f"/expenses/{eid}/update",
        data={
            "date": "2026-07-05",
            "amount": "250.5",
            "description": "new",
            "category": "Health",
            "method": "UPI",
            "card_id": "",
            "notes": "fixed",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    e = storage.load("expenses")[0]
    assert (e["amount"], e["description"], e["category"], e["method"], e["notes"]) == (
        250.5,
        "new",
        "Health",
        "UPI",
        "fixed",
    )
    assert e["date"] == "2026-07-05"


def test_update_missing_id_is_a_noop(client: TestClient) -> None:
    client.post(
        "/expenses/add",
        data={
            "date": "2026-07-01",
            "amount": "100",
            "description": "keep",
            "category": "Other",
            "method": "Cash",
        },
        follow_redirects=False,
    )
    client.post(
        "/expenses/does-not-exist/update",
        data={
            "date": "2026-07-05",
            "amount": "1",
            "description": "x",
            "category": "Other",
            "method": "Cash",
        },
        follow_redirects=False,
    )
    exps = storage.load("expenses")
    assert len(exps) == 1 and exps[0]["description"] == "keep"


def test_delete_expense_removes_only_that_row(client: TestClient) -> None:
    for i in range(3):
        client.post(
            "/expenses/add",
            data={
                "date": "2026-07-01",
                "amount": str(10 + i),
                "description": f"e{i}",
                "category": "Other",
                "method": "Cash",
            },
            follow_redirects=False,
        )
    exps = storage.load("expenses")
    target = exps[1]["id"]
    client.post(f"/expenses/{target}/delete", follow_redirects=False)
    remaining = {e["id"] for e in storage.load("expenses")}
    assert target not in remaining and len(remaining) == 2


# ------------------------------------------------------------------ list-page filters


def test_month_filter_shows_only_that_month(seeded: SimpleNamespace) -> None:
    jul = seeded.client.get("/expenses?month=2026-07")
    feb = seeded.client.get("/expenses?month=2026-02")
    assert jul.status_code == feb.status_code == 200
    assert "Blinkit" in jul.text and "Blinkit" not in feb.text  # Jul-only vendor
    assert "More Supermarket" in feb.text  # Feb-only vendor
    assert "More Supermarket" not in jul.text


def test_category_filter_narrows_rows(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/expenses?month=2026-07&category=Fuel")
    assert r.status_code == 200
    assert "HP Petrol" in r.text  # the only July Fuel row
    assert "Blinkit" not in r.text  # a Groceries row is filtered out


def test_method_filter_narrows_rows(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/expenses?month=2026-07&method=UPI")
    assert r.status_code == 200
    assert "Swiggy" in r.text  # July UPI row
    assert "Zomato" not in r.text  # Zomato was on the HDFC card, not UPI


def test_text_search_matches_description(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/expenses?month=2026-07&q=blinkit")
    assert r.status_code == 200
    assert "Blinkit" in r.text
    assert "Uber" not in r.text


# ------------------------------------------------------------------ CSV export


def test_export_csv_for_month(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/export/expenses.csv?month=2026-07")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=expenses-2026-07.csv" in r.headers["content-disposition"]
    body = r.text
    assert body.splitlines()[0] == "date,description,category,method,amount,notes,auto"
    assert "Blinkit" in body
    assert "More Supermarket" not in body  # February row excluded by the month filter


def test_export_csv_all_months(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/export/expenses.csv")
    assert r.status_code == 200
    assert "filename=expenses.csv" in r.headers["content-disposition"]
    assert "More Supermarket" in r.text and "Blinkit" in r.text  # every month present
