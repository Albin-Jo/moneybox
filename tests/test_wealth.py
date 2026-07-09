"""Wealth: goal progress (incl. the 100% cap and zero-target guard), asset value history
(same-day overwrite + legacy seeding), net worth, and the 6-month net-worth trend.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _goal_pct(g: dict) -> int:
    # Mirrors the computation in app.main.wealth_page.
    return min(round(100 * g["saved"] / g["target"]) if g["target"] else 0, 100)


# ------------------------------------------------------------------ goals


def test_goal_percentages_including_cap_and_zero(seeded: SimpleNamespace) -> None:
    goals = {g["id"]: g for g in storage.load("goals")}
    assert _goal_pct(goals["g_emergency"]) == 64  # 320k / 500k
    assert _goal_pct(goals["g_japan"]) == 100  # over-funded 260k / 250k -> capped
    assert _goal_pct(goals["g_bike"]) == 0  # nothing saved


def test_zero_target_goal_does_not_crash_wealth_page(client: TestClient) -> None:
    client.post(
        "/goals/add",
        data={"name": "Someday", "target": "0", "deadline": ""},
        follow_redirects=False,
    )
    assert client.get("/wealth").status_code == 200  # guarded division


def test_goal_add_contribute_delete(client: TestClient) -> None:
    client.post(
        "/goals/add",
        data={"name": "Laptop", "target": "120000", "deadline": ""},
        follow_redirects=False,
    )
    g = storage.load("goals")[0]
    assert g["saved"] == 0.0 and g["target"] == 120000.0
    client.post(f"/goals/{g['id']}/contribute", data={"amount": "20000"}, follow_redirects=False)
    client.post(f"/goals/{g['id']}/contribute", data={"amount": "5000"}, follow_redirects=False)
    assert storage.load("goals")[0]["saved"] == 25000.0
    client.post(f"/goals/{g['id']}/delete", follow_redirects=False)
    assert storage.load("goals") == []


# ------------------------------------------------------------------ assets


def test_asset_add_seeds_history(client: TestClient) -> None:
    client.post("/assets/add", data={"name": "PPF", "value": "500000"}, follow_redirects=False)
    a = storage.load("assets")[0]
    assert a["value"] == 500000.0
    assert a["updated"] == "2026-07-15"
    assert a["value_history"] == [{"date": "2026-07-15", "value": 500000.0}]


def test_asset_same_day_update_overwrites_history_point(client: TestClient) -> None:
    client.post("/assets/add", data={"name": "PPF", "value": "500000"}, follow_redirects=False)
    aid = storage.load("assets")[0]["id"]
    client.post(f"/assets/{aid}/update", data={"value": "550000"}, follow_redirects=False)
    a = storage.load("assets")[0]
    assert a["value"] == 550000.0
    assert a["value_history"] == [{"date": "2026-07-15", "value": 550000.0}]  # overwritten


def test_asset_update_seeds_history_for_legacy_asset(client: TestClient) -> None:
    # A legacy asset saved without value_history (e.g. from before the feature existed).
    storage.save(
        "assets",
        [{"id": "a_legacy", "name": "Old FD", "value": 100000, "updated": "2026-06-01"}],
        backup=False,
    )
    client.post("/assets/a_legacy/update", data={"value": "120000"}, follow_redirects=False)
    a = storage.load("assets")[0]
    assert a["value"] == 120000.0
    assert a["value_history"] == [
        {"date": "2026-06-01", "value": 100000},  # prior value seeded at its own date
        {"date": "2026-07-15", "value": 120000.0},  # new point appended
    ]


def test_asset_delete_route(client: TestClient) -> None:
    client.post("/assets/add", data={"name": "PPF", "value": "1"}, follow_redirects=False)
    aid = storage.load("assets")[0]["id"]
    client.post(f"/assets/{aid}/delete", follow_redirects=False)
    assert storage.load("assets") == []


# ------------------------------------------------------------------ net worth


def test_net_worth_components(seeded: SimpleNamespace) -> None:
    nw = svc.net_worth()
    assert nw["assets"] == 1690000
    assert nw["loans"] == 2085505.23  # active loans only (closed personal loan excluded)
    assert nw["lent"] == 15000  # unsettled loan out (settled Priya excluded)
    assert nw["borrowed"] == 50000  # unsettled borrow
    assert nw["net"] == -430505.23


def test_net_worth_trend_shape_and_current_bucket(seeded: SimpleNamespace) -> None:
    out = svc.net_worth_trend(6)
    assert len(out) == 6
    assert all({"net", "label", "year", "month"} <= b.keys() for b in out)

    today = seeded.today
    assets = storage.load("assets")
    loans = storage.load("loans")
    # The trend uses schedule-based loan balances (not paid-flag outstanding), and
    # active lending as of the date: Karthik (unsettled) counts, Priya (settled
    # 2026-06-01) does not.
    assets_now = round(sum(svc.asset_value_at(a, today) for a in assets), 2)
    loans_now = round(sum(svc.loan_balance_at(ln, today) for ln in loans), 2)
    expected = round(assets_now + 15000 - loans_now - 50000, 2)
    assert out[-1]["net"] == expected

    # Net worth improved across the window (assets grew, loans amortized).
    assert out[0]["net"] < out[-1]["net"]
