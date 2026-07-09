"""Budget status states (ok / warn / over), the 80% and 100% boundaries, the percentage
cap, and the set/delete routes. Current month is pinned to July 2026.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _status(cat: str, statuses: list) -> dict:
    return next(s for s in statuses if s["category"] == cat)


# ------------------------------------------------------------------ dataset states


def test_dataset_budget_states(seeded: SimpleNamespace) -> None:
    st = svc.budget_status(2026, 7)
    groceries = _status("Groceries", st)
    assert groceries["spent"] == 15700.0
    assert groceries["raw_pct"] == 105  # actually over
    assert groceries["pct"] == 100  # bar is capped at 100
    assert groceries["state"] == "over"

    assert _status("Dining", st)["state"] == "warn"  # ~94%
    assert _status("Fuel", st)["state"] == "ok"  # 40%


# ------------------------------------------------------------------ boundaries


def _single_status(spent: float, limit: float, temp_storage: str) -> dict:
    storage.save("budgets", [{"category": "X", "monthly_limit": limit}], backup=False)
    storage.save(
        "expenses",
        [{"date": "2026-07-10", "amount": spent, "category": "X"}],
        backup=False,
    )
    return svc.budget_status(2026, 7)[0]


def test_79_percent_is_ok(temp_storage: str) -> None:
    assert _single_status(790, 1000, temp_storage)["state"] == "ok"


def test_80_percent_is_warn(temp_storage: str) -> None:
    assert _single_status(800, 1000, temp_storage)["state"] == "warn"


def test_100_percent_is_over(temp_storage: str) -> None:
    assert _single_status(1000, 1000, temp_storage)["state"] == "over"


def test_over_limit_caps_bar_but_keeps_raw(temp_storage: str) -> None:
    s = _single_status(1500, 1000, temp_storage)
    assert s["state"] == "over"
    assert s["pct"] == 100  # capped
    assert s["raw_pct"] == 150  # true overshoot preserved


# ------------------------------------------------------------------ routes


def test_set_route_creates_then_updates_without_duplicating(client: TestClient) -> None:
    client.post(
        "/budgets/set", data={"category": "Dining", "monthly_limit": "6000"}, follow_redirects=False
    )
    client.post(
        "/budgets/set", data={"category": "Dining", "monthly_limit": "7500"}, follow_redirects=False
    )
    budgets = storage.load("budgets")
    dining = [b for b in budgets if b["category"] == "Dining"]
    assert len(dining) == 1  # updated in place, not duplicated
    assert dining[0]["monthly_limit"] == 7500.0


def test_delete_budget_route(client: TestClient) -> None:
    client.post(
        "/budgets/set", data={"category": "Fuel", "monthly_limit": "5000"}, follow_redirects=False
    )
    client.post("/budgets/delete", data={"category": "Fuel"}, follow_redirects=False)
    assert storage.load("budgets") == []
