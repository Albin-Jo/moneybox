"""End-to-end render smoke test: every page renders with representative data.

Points storage at a throwaway temp dir BEFORE importing the app, so the real
data/ dir is never touched. Also covers net_worth_trend against seeded data.
"""

import os
import tempfile
from collections.abc import Iterator
from datetime import date, timedelta

import pytest

from app import storage

# Redirect storage to a temp dir before importing the app (which calls storage.init()).
_TMP = tempfile.mkdtemp(prefix="mb_test_")
storage.DATA_DIR = _TMP
storage.BACKUP_DIR = os.path.join(_TMP, "backups")
storage.init()

from fastapi.testclient import TestClient  # noqa: E402

from app import main as appmain  # noqa: E402
from app import services as svc  # noqa: E402


def _seed() -> None:
    today = date.today()

    def d(days: int) -> str:
        return (today - timedelta(days=days)).strftime("%Y-%m-%d")

    storage.save(
        "settings",
        {
            "name": "Rohan",
            "pin_hash": "x",
            "pin_salt": "y",
            "categories": ["Groceries", "Dining", "Fuel", "Subscriptions"],
            "last_open": today.strftime("%Y-%m-%d"),
        },
        backup=False,
    )
    emi, sched = svc.build_schedule(1800000, 8.5, 240, today - timedelta(days=400))
    sched[0]["paid"] = True
    storage.save(
        "loans",
        [
            {
                "id": "ln1",
                "name": "SBI home loan",
                "lender": "SBI",
                "principal": 1800000,
                "annual_rate": 8.5,
                "tenure_months": 240,
                "emi": emi,
                "start_date": d(400),
                "schedule": sched,
            }
        ],
        backup=False,
    )
    storage.save(
        "cards",
        [
            {
                "id": "cd1",
                "name": "HDFC Millennia",
                "bank": "HDFC",
                "limit": 200000,
                "billing_day": 5,
                "due_day": 22,
                "payments": [],
            }
        ],
        backup=False,
    )
    exps = []
    for i in range(6):
        m = svc.add_months(today.replace(day=2), -i).strftime("%Y-%m-%d")
        exps.append(
            {
                "id": f"e{i}a",
                "date": m,
                "amount": 1200 + i * 100,
                "description": "Blinkit groceries",
                "category": "Groceries",
                "method": "UPI",
                "card_id": None,
                "notes": "",
                "auto": False,
            }
        )
        exps.append(
            {
                "id": f"e{i}b",
                "date": m,
                "amount": 649,
                "description": "Netflix",
                "category": "Subscriptions",
                "method": "Card",
                "card_id": "cd1",
                "notes": "",
                "auto": True,
                "subscription_id": "sb1",
            }
        )
    storage.save("expenses", exps, backup=False)
    storage.save(
        "subscriptions",
        [
            {
                "id": "sb1",
                "name": "Netflix",
                "amount": 649,
                "renewal_day": 15,
                "method": "Card",
                "card_id": "cd1",
                "active": True,
                "auto_log": True,
                "start_date": d(300),
                "last_logged": None,
                "price_history": [
                    {"date": "2025-01-01", "amount": 499},
                    {"date": "2026-01-01", "amount": 649},
                ],
            }
        ],
        backup=False,
    )
    storage.save(
        "budgets",
        [
            {"category": "Dining", "monthly_limit": 6000},
            {"category": "Groceries", "monthly_limit": 12000},
        ],
        backup=False,
    )
    storage.save(
        "goals",
        [
            {
                "id": "g1",
                "name": "Emergency fund",
                "target": 500000,
                "saved": 220000,
                "deadline": "2027-01-01",
            }
        ],
        backup=False,
    )
    storage.save(
        "assets",
        [
            {
                "id": "a1",
                "name": "SBI savings",
                "value": 340000,
                "updated": today.strftime("%Y-%m-%d"),
                "value_history": [
                    {"date": d(120), "value": 300000},
                    {"date": d(0), "value": 340000},
                ],
            }
        ],
        backup=False,
    )
    storage.save(
        "lending",
        [
            {
                "id": "l1",
                "person": "Karthik",
                "direction": "lent",
                "amount": 4500,
                "date": d(20),
                "note": "Goa trip",
                "settled": False,
                "settled_date": None,
            }
        ],
        backup=False,
    )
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
                "card_id": None,
                "active": True,
                "start_date": d(300),
                "last_logged": None,
            }
        ],
        backup=False,
    )


_seed()
_orig_authed = appmain.authed
client = TestClient(appmain.app)


@pytest.fixture(scope="module", autouse=True)
def _bypass_auth() -> Iterator[None]:
    # Patch only for THIS module's tests and restore after, so the bypass does not
    # leak into other modules (it previously did, which hid the guard-redirect test).
    appmain.authed = lambda request: True
    yield
    appmain.authed = _orig_authed


PAGES = [
    "/",
    "/expenses",
    "/loans",
    "/loans/ln1",
    "/cards",
    "/subscriptions",
    "/budgets",
    "/wealth",
    "/lending",
    "/calendar",
    "/reports",
    "/import",
    "/settings",
    "/export/expenses.csv",
]


@pytest.mark.parametrize("url", PAGES)
def test_page_renders(url: str) -> None:
    r = client.get(url, follow_redirects=False)
    assert r.status_code == 200, f"{url} -> {r.status_code}\n{r.text[:500]}"


def test_net_worth_trend_shape_and_values() -> None:
    out = svc.net_worth_trend(6)
    assert len(out) == 6
    assert all("net" in b and "label" in b for b in out)

    # Current month (last bucket) must equal the composed live components:
    # assets + lent - loans - borrowed, using the exact reconstruction helpers.
    today = date.today()
    assets = storage.load("assets")
    loans = storage.load("loans")
    exp_assets = round(sum(svc.asset_value_at(a, today) for a in assets), 2)
    exp_loans = round(sum(svc.loan_balance_at(ln, today) for ln in loans), 2)
    # seed has one unsettled 'lent' of 4500 and no 'borrowed'.
    expected_net = round(exp_assets + 4500 - exp_loans, 2)
    assert out[-1]["net"] == expected_net

    # Earliest bucket precedes the first asset-history point (asset flat-backs to
    # its smaller past value) and the loan was less repaid, so past net < current net.
    assert out[0]["net"] < out[-1]["net"]
