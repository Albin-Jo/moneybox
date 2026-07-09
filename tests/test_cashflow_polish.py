"""Sprint 08 — cashflow polish + nav.

Covers the payday-marker read model (`calendar_paydays`) and its separation from the
outflow calendar, the 12-month savings-rate trend on Reports, and the grouped top nav.
"Today" is pinned to FIXED_TODAY (2026-07-15) via the shared fixtures, so the seeded
salary rule lands a predictable July payday.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import services as svc
from app import storage

# ------------------------------------------------------------------ calendar_paydays


def _save_rule(**overrides: object) -> None:
    rule = {
        "id": "r1",
        "source": "Salary",
        "amount": 120000,
        "day_of_month": 1,
        "active": True,
        "start_date": "2025-08-01",
    }
    rule.update(overrides)
    storage.save("recurring_income", [rule], backup=False)


def test_calendar_paydays_marks_active_rule(temp_storage: str) -> None:
    _save_rule(day_of_month=1)
    pd = svc.calendar_paydays(2026, 7)
    assert 1 in pd
    marker = pd[1][0]
    assert marker["name"] == "Salary"
    assert marker["amount"] == 120000
    assert marker["kind"] == "income"


def test_calendar_paydays_nothing_before_start_month(temp_storage: str) -> None:
    _save_rule(start_date="2026-08-01")  # rule starts the month AFTER the one viewed
    assert svc.calendar_paydays(2026, 7) == {}


def test_calendar_paydays_skips_inactive_rule(temp_storage: str) -> None:
    _save_rule(active=False)
    assert svc.calendar_paydays(2026, 7) == {}


def test_calendar_paydays_clamps_day31_in_short_month(temp_storage: str) -> None:
    _save_rule(day_of_month=31, start_date="2025-01-01")
    pd = svc.calendar_paydays(2026, 2)  # February 2026 has 28 days
    assert 28 in pd
    assert 31 not in pd


# ----------------------------------------------- outflow total must exclude inflows (R-C)


def test_calendar_events_excludes_income(seeded: SimpleNamespace) -> None:
    """Adding paydays must not leak into calendar_events or its 'scheduled out' total
    (producer/consumer discipline — L3/L15). Paydays live only in calendar_paydays."""
    cal = svc.calendar_events(2026, 7)
    kinds = {e["kind"] for evs in cal.values() for e in evs}
    assert "income" not in kinds

    pd = svc.calendar_paydays(2026, 7)
    assert any(e["kind"] == "income" for evs in pd.values() for e in evs)

    # R-C: the outflow total must be independent of recurring_income. Removing every
    # income rule must not move calendar_events' total by a single rupee.
    out_total = round(sum(e["amount"] for evs in cal.values() for e in evs), 2)
    assert round(sum(e["amount"] for evs in pd.values() for e in evs), 2) > 0  # paydays exist
    storage.save("recurring_income", [], backup=False)
    after = svc.calendar_events(2026, 7)
    assert round(sum(e["amount"] for evs in after.values() for e in evs), 2) == out_total


# ------------------------------------------------------------------ savings_rate_trend(12)


def test_savings_rate_trend_12_window(seeded: SimpleNamespace) -> None:
    trend = svc.savings_rate_trend(12)
    assert len(trend) == 12
    assert (trend[-1]["year"], trend[-1]["month"]) == (2026, 7)

    # months before the first salary (Feb 2026) have no income -> rate is None (a gap),
    # never a 0 that would read as "saved nothing".
    early = [t for t in trend if (t["year"], t["month"]) < (2026, 2)]
    assert early and all(t["rate"] is None for t in early)

    # a month with income yields a numeric rate
    jul = next(t for t in trend if (t["year"], t["month"]) == (2026, 7))
    assert isinstance(jul["rate"], int)


def test_savings_rate_trend_overspend_month_is_negative(
    temp_storage: str, fixed_today: object
) -> None:
    """A month that spends more than it earned yields a NEGATIVE rate — the third arm of
    the pos/neg/none split (R-A / L11). Seed one overspend month inside the 12mo window."""
    storage.save(
        "income", [{"date": "2026-06-05", "amount": 50000, "source": "Salary"}], backup=False
    )
    storage.save(
        "expenses", [{"date": "2026-06-20", "amount": 80000, "category": "Rent"}], backup=False
    )
    trend = svc.savings_rate_trend(12)
    jun = next(t for t in trend if (t["year"], t["month"]) == (2026, 6))
    assert jun["rate"] == -60  # (50000-80000)/50000 = -60%
    assert jun["rate"] < 0


# ------------------------------------------------------------------ render (L9)


def test_calendar_page_shows_payday_marker(seeded: SimpleNamespace) -> None:
    html = seeded.client.get("/calendar").text
    # text that only appears when a payday marker actually renders
    assert "Salary payday" in html  # marker title
    assert "+₹1.2L" in html  # marker pill amount (+₹1.2L)
    assert "1,20,000 in" in html  # header scheduled-in figure


def test_reports_shows_savings_rate_trend(seeded: SimpleNamespace) -> None:
    html = seeded.client.get("/reports").text
    assert "Savings-rate trend" in html
    # a no-income month renders its OWN muted branch, NOT the red/negative class (L11)
    assert "srval num muted" in html
    # a month with income renders a signed value
    assert ("srval num pos" in html) or ("srval num neg" in html)


def test_reports_renders_all_three_rate_branches(client: TestClient) -> None:
    """The pos / neg / none arms of the L11 split must ALL be reachable in the template,
    especially the negative arm (red below baseline) — the one the seeded data never hits.
    Seed a saved month, an overspend month, and leave the rest income-free."""
    storage.save(
        "income",
        [
            {"date": "2026-05-05", "amount": 100000, "source": "Salary"},  # saved -> pos
            {"date": "2026-06-05", "amount": 50000, "source": "Salary"},  # overspend -> neg
        ],
        backup=False,
    )
    storage.save(
        "expenses",
        [
            {"date": "2026-05-20", "amount": 40000, "category": "Rent"},
            {"date": "2026-06-20", "amount": 80000, "category": "Rent"},
        ],
        backup=False,
    )
    html = client.get("/reports").text
    assert "srval num pos" in html  # May: saved -> green above baseline
    assert "srval num neg" in html  # Jun: overspent -> red below baseline
    assert "srval num muted" in html  # the other 10 months: no income -> muted, not red


# ------------------------------------------------------------------ grouped nav


def test_nav_groups_render(seeded: SimpleNamespace) -> None:
    html = seeded.client.get("/").text
    assert 'class="navtop' in html  # group buttons exist
    assert "Spending" in html and "Tools" in html
    # child links still present and unchanged
    assert 'href="/expenses"' in html
    assert 'href="/import"' in html


def test_nav_group_highlights_on_child_page(seeded: SimpleNamespace) -> None:
    # a Spending child (Cards) marks the Spending group active...
    assert "navtop active" in seeded.client.get("/cards").text
    # ...but no group is active on the dashboard (Overview is an inline link)
    assert "navtop active" not in seeded.client.get("/").text


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/income",
        "/expenses",
        "/loans",
        "/cards",
        "/subscriptions",
        "/budgets",
        "/wealth",
        "/lending",
        "/chits",
        "/calendar",
        "/reports",
        "/import",
        "/settings",
    ],
)
def test_all_nav_routes_reachable(seeded: SimpleNamespace, path: str) -> None:
    assert seeded.client.get(path).status_code == 200
