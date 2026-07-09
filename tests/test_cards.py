"""Credit-card statement cycles, statement status, utilization edge cases, and routes.

Composed statuses are asserted against the shared dataset (pinned today = 2026-07-15):
  HDFC  -> partial-paid statement, bill still ahead (due in 7 days)
  ICICI -> unpaid statement, already past due (due 7 days ago)
  Axis  -> fully-paid statement, billing day 31 (clamps in short months)
"""

from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _card(cards: list, cid: str) -> dict:
    return next(c for c in cards if c["id"] == cid)


# ------------------------------------------------------------------ cycle math


def test_billing_day_31_clamps_in_short_months() -> None:
    # Axis bills on the 31st; June has 30 days, so the last close clamps to Jun 30.
    axis = _card_defaults(billing_day=31, due_day=20)
    cyc = svc.card_cycle(axis, ref=date(2026, 7, 15))
    assert cyc["stmt_end"] == date(2026, 6, 30)
    assert cyc["stmt_start"] == date(2026, 5, 31)
    assert cyc["stmt_due"] == date(2026, 7, 20)
    assert cyc["stmt_key"] == "2026-06-30"


def test_due_day_before_billing_day_rolls_to_next_month() -> None:
    # Bill closes on the 18th, payment due on the 8th -> due date is the NEXT month's 8th.
    icici = _card_defaults(billing_day=18, due_day=8)
    cyc = svc.card_cycle(icici, ref=date(2026, 7, 15))
    assert cyc["stmt_end"] == date(2026, 6, 18)
    assert cyc["stmt_due"] == date(2026, 7, 8)


def _card_defaults(billing_day: int, due_day: int, limit: float = 100000) -> dict:
    return {
        "id": "c",
        "billing_day": billing_day,
        "due_day": due_day,
        "limit": limit,
        "payments": [],
    }


# ------------------------------------------------------------------ composed status


def test_hdfc_partial_paid_statement(seeded: SimpleNamespace) -> None:
    st = svc.card_status(_card(storage.load("cards"), "cd_hdfc"), storage.load("expenses"))
    assert st["stmt_amount"] == 25849.0
    assert st["stmt_paid"] == 10000
    assert st["stmt_due_amount"] == 15849.0
    assert st["open_spend"] == 4949.0
    assert st["utilization"] == 7
    assert st["days_to_due"] == 7  # bill still ahead
    assert st["stmt_due"] == date(2026, 7, 22)


def test_icici_statement_is_past_due(seeded: SimpleNamespace) -> None:
    st = svc.card_status(_card(storage.load("cards"), "cd_icici"), storage.load("expenses"))
    assert st["stmt_amount"] == 35189.0
    assert st["stmt_paid"] == 0
    assert st["stmt_due_amount"] == 35189.0
    assert st["utilization"] == 30
    assert st["days_to_due"] == -7  # due date already passed


def test_axis_statement_fully_paid(seeded: SimpleNamespace) -> None:
    st = svc.card_status(_card(storage.load("cards"), "cd_axis"), storage.load("expenses"))
    assert st["stmt_amount"] == 16000.0
    assert st["stmt_due_amount"] == 0.0  # fully paid
    assert st["open_spend"] == 11400.0
    assert st["days_to_due"] == 5


# ------------------------------------------------------------------ utilization edges


def test_zero_limit_gives_zero_utilization_no_crash(fixed_today: object) -> None:
    st = svc.card_status(_card_defaults(5, 22, limit=0), [])
    assert st["utilization"] == 0  # guarded division, not an error


def test_utilization_can_exceed_100(fixed_today: object) -> None:
    card = _card_defaults(billing_day=5, due_day=22, limit=10000)
    # A 20,000 charge inside the current statement window against a 10,000 limit.
    exps = [
        {
            "id": "e",
            "date": "2026-06-10",
            "amount": 20000,
            "card_id": "c",
            "description": "big",
            "category": "Shopping",
            "method": "Card",
        }
    ]
    st = svc.card_status(card, exps)
    assert st["stmt_amount"] == 20000.0
    assert st["utilization"] == 200


# ------------------------------------------------------------------ routes


def test_pay_bill_records_payment_and_reduces_due(seeded: SimpleNamespace) -> None:
    r = seeded.client.post(
        "/cards/cd_hdfc/paybill", data={"amount": "5000"}, follow_redirects=False
    )
    assert r.status_code == 303
    card = _card(storage.load("cards"), "cd_hdfc")
    # a second payment was appended against the current statement key
    assert any(p["amount"] == 5000 and p["statement"] == "2026-07-05" for p in card["payments"])
    st = svc.card_status(card, storage.load("expenses"))
    assert st["stmt_due_amount"] == 10849.0  # 25849 - (10000 + 5000)


def test_add_card_route_creates_card(client: TestClient) -> None:
    r = client.post(
        "/cards/add",
        data={
            "name": "SBI Cashback",
            "bank": "SBI",
            "limit": "200000",
            "billing_day": "12",
            "due_day": "2",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    cards = storage.load("cards")
    assert len(cards) == 1
    assert cards[0]["name"] == "SBI Cashback" and cards[0]["payments"] == []


def test_delete_card_route(seeded: SimpleNamespace) -> None:
    seeded.client.post("/cards/cd_axis/delete", follow_redirects=False)
    assert all(c["id"] != "cd_axis" for c in storage.load("cards"))


def test_cards_page_lists_all_cards(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/cards")
    assert r.status_code == 200
    for name in ("HDFC Regalia", "ICICI Amazon Pay", "Axis Ace"):
        assert name in r.text
