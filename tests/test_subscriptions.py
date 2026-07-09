"""Subscriptions: renewal-date math, price-hike detection, annual rollup, and CRUD routes.
Dataset (pinned today = 2026-07-15) has an active price-hiked Netflix and an inactive iCloud.
"""

from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _sub(subs: list, sid: str) -> dict:
    return next(s for s in subs if s["id"] == sid)


# ------------------------------------------------------------------ renewal math


def test_next_renewal_today_when_day_equals_today(seeded: SimpleNamespace) -> None:
    # Netflix renews on the 15th; today is the 15th -> next renewal is today.
    assert svc.sub_next_renewal(_sub(seeded.data["subscriptions"], "sb_netflix")) == date(
        2026, 7, 15
    )


def test_next_renewal_rolls_to_next_month_when_day_passed(seeded: SimpleNamespace) -> None:
    # Spotify renews on the 3rd; the 3rd is past -> next is next month's 3rd.
    assert svc.sub_next_renewal(_sub(seeded.data["subscriptions"], "sb_spotify")) == date(
        2026, 8, 3
    )


def test_next_renewal_clamps_short_month() -> None:
    assert svc.sub_next_renewal({"renewal_day": 31}, date(2026, 2, 15)) == date(2026, 2, 28)


# ------------------------------------------------------------------ price hike


def test_price_hike_detected_for_netflix(seeded: SimpleNamespace) -> None:
    hike = svc.sub_price_hike(_sub(seeded.data["subscriptions"], "sb_netflix"))
    assert hike == {"from": 499, "to": 649, "pct": 30}


def test_no_price_hike_when_history_flat(seeded: SimpleNamespace) -> None:
    assert svc.sub_price_hike(_sub(seeded.data["subscriptions"], "sb_spotify")) is None


# ------------------------------------------------------------------ annual rollup


def test_active_monthly_and_annual_totals(seeded: SimpleNamespace) -> None:
    active = [s for s in storage.load("subscriptions") if s.get("active", True)]
    monthly = round(sum(s["amount"] for s in active), 2)
    assert monthly == 957  # Netflix 649 + Spotify 119 + YouTube 189 (iCloud inactive)
    assert round(monthly * 12, 2) == 11484


def test_subscriptions_page_lists_inactive_too(seeded: SimpleNamespace) -> None:
    r = seeded.client.get("/subscriptions")
    assert r.status_code == 200
    assert "iCloud+" in r.text  # inactive subs remain visible


# ------------------------------------------------------------------ routes


def test_add_subscription_seeds_price_history(client: TestClient) -> None:
    r = client.post(
        "/subscriptions/add",
        data={
            "name": "Prime",
            "amount": "179",
            "renewal_day": "9",
            "method": "Card",
            "card_id": "",
            "auto_log": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    s = storage.load("subscriptions")[0]
    assert s["active"] is True and s["auto_log"] is True
    assert s["last_logged"] == "2026-07"
    assert s["price_history"] == [{"date": "2026-07-15", "amount": 179.0}]


def test_toggle_reactivates_subscription(seeded: SimpleNamespace) -> None:
    seeded.client.post("/subscriptions/sb_icloud/toggle", follow_redirects=False)
    assert _sub(storage.load("subscriptions"), "sb_icloud")["active"] is True


def test_price_change_appends_history_only_on_change(seeded: SimpleNamespace) -> None:
    before = len(_sub(storage.load("subscriptions"), "sb_spotify")["price_history"])
    seeded.client.post(
        "/subscriptions/sb_spotify/price", data={"amount": "149"}, follow_redirects=False
    )
    s = _sub(storage.load("subscriptions"), "sb_spotify")
    assert s["amount"] == 149.0
    assert len(s["price_history"]) == before + 1
    assert s["price_history"][-1] == {"date": "2026-07-15", "amount": 149.0}
    # posting the same amount again does not add a duplicate history point
    seeded.client.post(
        "/subscriptions/sb_spotify/price", data={"amount": "149"}, follow_redirects=False
    )
    assert len(_sub(storage.load("subscriptions"), "sb_spotify")["price_history"]) == before + 1


def test_delete_subscription_route(seeded: SimpleNamespace) -> None:
    seeded.client.post("/subscriptions/sb_yt/delete", follow_redirects=False)
    assert all(s["id"] != "sb_yt" for s in storage.load("subscriptions"))
