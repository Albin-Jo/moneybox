"""Sprint 04 — savings accounts.

Covers the parametrised value reader (`asset_value_at(..., "balance")`), account balances
in `net_worth()` and `net_worth_trend()`, the emergency-fund gauge maths (cover, the None
guards, and the ok/warn/bad thresholds), the account CRUD routes, and the rendered
Accounts panel + gauge on the Wealth page.
"""

from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _acct(
    aid: str,
    balance: float,
    *,
    name: str = "Acct",
    atype: str = "Savings",
    institution: str = "Bank",
    updated: str = "2026-07-15",
    history: list | None = None,
) -> dict:
    return {
        "id": aid,
        "name": name,
        "type": atype,
        "institution": institution,
        "balance": float(balance),
        "updated": updated,
        "value_history": history
        if history is not None
        else [{"date": updated, "balance": float(balance)}],
    }


def _exp(eid: str, d: str, amount: float) -> dict:
    return {
        "id": eid,
        "date": d,
        "amount": float(amount),
        "description": "x",
        "category": "Other",
        "method": "UPI",
        "card_id": None,
        "notes": "",
        "auto": False,
    }


def _seed_three_completed_months(each: float) -> None:
    # Apr/May/Jun 2026 are the three COMPLETED months before FIXED_TODAY (2026-07-15).
    # July's row must be excluded from the average (current partial month).
    storage.save(
        "expenses",
        [
            _exp("e_apr", "2026-04-10", each),
            _exp("e_may", "2026-05-10", each),
            _exp("e_jun", "2026-06-10", each),
            _exp("e_jul", "2026-07-10", 99999),  # current month -> MUST be excluded
        ],
        backup=False,
    )


# ------------------------------------------------------------------ value reader (D-1)


def test_asset_value_at_reads_balance_key() -> None:
    acc = _acct(
        "a1",
        200000,
        updated="2026-06-15",
        history=[
            {"date": "2026-02-15", "balance": 100000},
            {"date": "2026-06-15", "balance": 200000},
        ],
    )
    assert svc.asset_value_at(acc, date(2026, 2, 28), "balance") == 100000.0
    assert svc.asset_value_at(acc, date(2026, 6, 30), "balance") == 200000.0
    # ref before the first recorded point flat-backs to the earliest balance
    assert svc.asset_value_at(acc, date(2026, 1, 1), "balance") == 100000.0


def test_asset_value_at_balance_fallback_without_history() -> None:
    acc = {"id": "a2", "balance": 55000}  # no value_history -> falls back to current balance
    assert svc.asset_value_at(acc, date(2026, 7, 1), "balance") == 55000.0


def test_asset_value_at_default_value_key_unchanged() -> None:
    # The default value_key="value" keeps assets working exactly as before.
    asset = {
        "value": 300000,
        "value_history": [
            {"date": "2026-01-01", "value": 250000},
            {"date": "2026-05-01", "value": 300000},
        ],
    }
    assert svc.asset_value_at(asset, date(2026, 3, 1)) == 250000.0
    assert svc.asset_value_at(asset, date(2026, 6, 1)) == 300000.0


# ------------------------------------------------------------------ net worth


def test_net_worth_includes_accounts(temp_storage: str) -> None:
    storage.save("accounts", [_acct("a1", 100000), _acct("a2", 50000)], backup=False)
    nw = svc.net_worth()
    assert nw["accounts"] == 150000.0
    # assets/loans/lending are all empty here, so net is exactly the account total
    assert nw["net"] == 150000.0


def test_net_worth_accounts_and_assets_are_separate_terms(temp_storage: str) -> None:
    # Guards the anti-double-count boundary: assets and accounts are summed as two
    # distinct terms, not one bucket shadowing the other (with both non-empty here, a
    # bug that read accounts from the assets list — or vice versa — would change net).
    storage.save("assets", [{"id": "as1", "value": 300000, "value_history": []}], backup=False)
    storage.save("accounts", [_acct("a1", 120000)], backup=False)
    nw = svc.net_worth()
    assert nw["assets"] == 300000.0
    assert nw["accounts"] == 120000.0
    assert nw["net"] == 420000.0  # 300000 asset + 120000 account, kept separate


def test_net_worth_trend_includes_account_balances(temp_storage: str, fixed_today: object) -> None:
    storage.save(
        "accounts",
        [
            _acct(
                "a1",
                200000,
                updated="2026-06-15",
                history=[
                    {"date": "2026-02-15", "balance": 100000},
                    {"date": "2026-06-15", "balance": 200000},
                ],
            )
        ],
        backup=False,
    )
    out = svc.net_worth_trend(6)
    assert len(out) == 6
    # earliest month (Feb) sees the first recorded balance; current month sees the latest
    assert out[0]["net"] == 100000.0
    assert out[-1]["net"] == 200000.0
    # current-month trend point matches the net_worth() headline (same accounts term)
    assert out[-1]["net"] == svc.net_worth()["net"]


# ------------------------------------------------------------------ emergency fund


def test_emergency_fund_cover_math_and_excludes_current_month(
    temp_storage: str, fixed_today: object
) -> None:
    _seed_three_completed_months(10000)
    storage.save("accounts", [_acct("a1", 60000)], backup=False)
    ef = svc.emergency_fund_status()
    assert ef["avg_spend"] == 10000.0  # July's 99999 excluded
    assert ef["savings"] == 60000.0
    assert ef["months_cover"] == 6.0
    assert ef["pct"] == 100
    assert ef["state"] == "ok"
    assert ef["target_months"] == 6


def test_emergency_fund_state_thresholds(temp_storage: str, fixed_today: object) -> None:
    _seed_three_completed_months(10000)  # avg_spend == 10000
    for balance, cover, state in [(60000, 6.0, "ok"), (30000, 3.0, "warn"), (25000, 2.5, "bad")]:
        storage.save("accounts", [_acct("a1", balance)], backup=False)
        ef = svc.emergency_fund_status()
        assert ef["months_cover"] == cover
        assert ef["state"] == state


def test_emergency_fund_none_without_spend(temp_storage: str, fixed_today: object) -> None:
    storage.save("accounts", [_acct("a1", 60000)], backup=False)  # accounts but no expenses
    ef = svc.emergency_fund_status()
    assert ef["avg_spend"] == 0.0
    assert ef["months_cover"] is None
    assert ef["pct"] == 0
    assert ef["state"] == ""


def test_emergency_fund_none_without_accounts(temp_storage: str, fixed_today: object) -> None:
    _seed_three_completed_months(10000)  # spend but no accounts
    ef = svc.emergency_fund_status()
    assert ef["savings"] == 0.0
    assert ef["months_cover"] is None
    assert ef["state"] == ""


# ------------------------------------------------------------------ routes


def test_account_add_seeds_history_and_fields(client: TestClient) -> None:
    client.post(
        "/accounts/add",
        data={
            "name": "HDFC Savings",
            "type": "Savings",
            "institution": "HDFC Bank",
            "balance": "150000",
        },
        follow_redirects=False,
    )
    a = storage.load("accounts")[0]
    assert a["name"] == "HDFC Savings"
    assert a["type"] == "Savings"
    assert a["institution"] == "HDFC Bank"
    assert a["balance"] == 150000.0
    assert a["updated"] == "2026-07-15"
    assert a["value_history"] == [{"date": "2026-07-15", "balance": 150000.0}]


def test_account_add_rejects_unknown_type(client: TestClient) -> None:
    client.post(
        "/accounts/add",
        data={"name": "Odd", "type": "Crypto", "institution": "", "balance": "1000"},
        follow_redirects=False,
    )
    assert storage.load("accounts")[0]["type"] == "Savings"  # unknown type falls back


def test_account_update_appends_history_point(client: TestClient) -> None:
    # Prior-dated account (updated on a different day) so today's update APPENDS a point.
    storage.save(
        "accounts",
        [
            {
                "id": "ac1",
                "name": "SBI",
                "type": "Savings",
                "institution": "SBI",
                "balance": 100000,
                "updated": "2026-06-01",
                "value_history": [{"date": "2026-06-01", "balance": 100000}],
            }
        ],
        backup=False,
    )
    client.post("/accounts/ac1/update", data={"balance": "120000"}, follow_redirects=False)
    a = storage.load("accounts")[0]
    assert a["balance"] == 120000.0
    assert a["updated"] == "2026-07-15"
    assert a["value_history"] == [
        {"date": "2026-06-01", "balance": 100000},
        {"date": "2026-07-15", "balance": 120000.0},  # appended
    ]


def test_account_same_day_update_overwrites_point(client: TestClient) -> None:
    client.post(
        "/accounts/add",
        data={"name": "SBI", "type": "Savings", "institution": "SBI", "balance": "100000"},
        follow_redirects=False,
    )
    aid = storage.load("accounts")[0]["id"]
    client.post(f"/accounts/{aid}/update", data={"balance": "110000"}, follow_redirects=False)
    a = storage.load("accounts")[0]
    assert a["balance"] == 110000.0
    assert a["value_history"] == [{"date": "2026-07-15", "balance": 110000.0}]  # overwritten


def test_account_update_seeds_history_for_legacy_account(client: TestClient) -> None:
    # A legacy account saved without value_history (defensive: mirrors the asset path).
    storage.save(
        "accounts",
        [
            {
                "id": "ac_legacy",
                "name": "Old",
                "type": "Savings",
                "institution": "X",
                "balance": 50000,
                "updated": "2026-05-01",
            }
        ],
        backup=False,
    )
    client.post("/accounts/ac_legacy/update", data={"balance": "70000"}, follow_redirects=False)
    a = storage.load("accounts")[0]
    assert a["value_history"] == [
        {"date": "2026-05-01", "balance": 50000},  # prior value seeded at its own date
        {"date": "2026-07-15", "balance": 70000.0},  # new point appended
    ]


def test_account_delete_route(client: TestClient) -> None:
    client.post(
        "/accounts/add",
        data={"name": "X", "type": "Wallet", "institution": "", "balance": "1"},
        follow_redirects=False,
    )
    aid = storage.load("accounts")[0]["id"]
    client.post(f"/accounts/{aid}/delete", follow_redirects=False)
    assert storage.load("accounts") == []


# ------------------------------------------------------------------ render (L9)


def test_wealth_page_renders_account_row_and_gauge(seeded: SimpleNamespace) -> None:
    # The shared dataset has spending (so avg spend > 0) but no accounts; add one, then both
    # the account row and the emergency-fund gauge label render.
    seeded.client.post(
        "/accounts/add",
        data={
            "name": "Kotak Savings",
            "type": "Savings",
            "institution": "Zeta Union Bank",
            "balance": "480000",
        },
        follow_redirects=False,
    )
    html = seeded.client.get("/wealth").text
    # Institution text appears ONLY inside a rendered account row (not an option/placeholder).
    assert "Zeta Union Bank" in html
    # The gauge label is gated on months_cover being computed (needs an account + spend history).
    assert "months of average spending" in html
