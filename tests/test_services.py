"""Unit tests for the sprint-01 read-model helpers (sparklines + net-worth history)."""

from datetime import date

from app import services as svc


def test_monthly_trend_by_filters_and_buckets() -> None:
    exps = [
        {
            "date": date.today().replace(day=2).strftime("%Y-%m-%d"),
            "amount": 100,
            "category": "Food",
        },
        {
            "date": date.today().replace(day=3).strftime("%Y-%m-%d"),
            "amount": 50,
            "category": "Fuel",
        },
    ]
    out = svc.monthly_trend_by(exps, 6, "category", "Food")
    assert len(out) == 6  # one bucket per month
    assert out[-1]["total"] == 100  # current month, Food only
    assert sum(b["total"] for b in out) == 100  # Fuel excluded


def test_monthly_trend_by_subscription_id() -> None:
    # the subscription-spend sparkline path: filter by subscription_id
    day = date.today().replace(day=5).strftime("%Y-%m-%d")
    exps = [
        {"date": day, "amount": 649, "subscription_id": "sb1"},
        {"date": day, "amount": 199, "subscription_id": "sb2"},
    ]
    out = svc.monthly_trend_by(exps, 3, "subscription_id", "sb1")
    assert len(out) == 3
    assert out[-1]["total"] == 649  # current month, sb1 only
    assert sum(b["total"] for b in out) == 649  # sb2 excluded


def test_monthly_trend_by_buckets_across_month_boundary() -> None:
    this_month = date.today().replace(day=10)
    last_month = svc.add_months(this_month, -1)
    exps = [
        {"date": this_month.strftime("%Y-%m-%d"), "amount": 100, "category": "Food"},
        {"date": last_month.strftime("%Y-%m-%d"), "amount": 70, "category": "Food"},
    ]
    out = svc.monthly_trend_by(exps, 3, "category", "Food")
    assert len(out) == 3
    assert out[-1]["total"] == 100  # current month
    assert out[-2]["total"] == 70  # previous month
    assert out[-3]["total"] == 0  # two months ago -> empty bucket


def test_asset_value_at_history_and_flatback() -> None:
    a = {
        "value": 999,
        "value_history": [
            {"date": "2026-01-01", "value": 300},
            {"date": "2026-06-01", "value": 500},
        ],
    }
    assert svc.asset_value_at(a, date(2026, 3, 1)) == 300  # last point at/before ref
    assert svc.asset_value_at(a, date(2026, 7, 1)) == 500  # latest point
    assert svc.asset_value_at(a, date(2025, 1, 1)) == 300  # ref precedes history -> flat-back
    assert svc.asset_value_at({"value": 42}, date(2026, 1, 1)) == 42  # no history -> current value


def test_loan_balance_at_is_zero_before_start_and_decreases() -> None:
    start = date(2026, 1, 1)
    _emi, sched = svc.build_schedule(120000, 10, 12, start)
    loan = {"principal": 120000, "start_date": "2026-01-01", "schedule": sched}
    assert svc.loan_balance_at(loan, date(2025, 12, 1)) == 0.0  # before the loan exists
    assert svc.loan_balance_at(loan, date(2026, 1, 1)) == sched[0]["balance"]  # after first EMI
    assert (
        svc.loan_balance_at(loan, date(2027, 6, 1)) <= sched[-1]["balance"] + 0.01
    )  # fully repaid


# ---------------------------------------------------------------- sprint 02: EMI override

START = date(2026, 1, 1)


def test_build_schedule_override_equal_to_formula_matches_tenure_and_clears() -> None:
    # An EMI equal to the formula value reproduces the default path: full tenure, ends at 0.
    f_emi = svc.formula_emi(120000, 10, 12)
    emi, sched = svc.build_schedule(120000, 10, 12, START, f_emi)
    assert emi == f_emi
    assert len(sched) == 12
    assert sched[-1]["balance"] == 0.0


def test_build_schedule_higher_override_clears_early_with_fewer_rows() -> None:
    # A much larger EMI pays the loan off before the stated tenure.
    big = svc.formula_emi(120000, 10, 12) * 1.5
    _emi, sched = svc.build_schedule(120000, 10, 12, START, big)
    assert len(sched) < 12
    assert sched[-1]["balance"] == 0.0


def test_build_schedule_low_override_balloons_last_row_true_payment() -> None:
    # An EMI a few hundred below the formula cannot clear in tenure; the final row
    # settles the remainder as a balloon whose true outflow exceeds the nominal EMI.
    low = svc.formula_emi(120000, 10, 12) - 500
    _emi, sched = svc.build_schedule(120000, 10, 12, START, low)
    assert len(sched) == 12  # capped at tenure
    assert sched[-1]["balance"] == 0.0  # remainder settled
    last = sched[-1]
    assert svc.row_payment(last) == round(last["interest"] + last["principal"], 2)
    assert svc.row_payment(last) > last["emi"] + 0.01  # balloon exceeds the fixed EMI


def test_row_payment_equals_emi_on_ordinary_rows() -> None:
    _emi, sched = svc.build_schedule(120000, 10, 12, START)
    assert svc.row_payment(sched[0]) == sched[0]["emi"]


def test_emi_covers_interest_boundary() -> None:
    month1_interest = round(120000 * (10 / 1200.0), 2)
    # exactly the first month's interest never amortizes; a rupee more does
    assert svc.emi_covers_interest(120000, 10, month1_interest) is False
    assert svc.emi_covers_interest(120000, 10, month1_interest + 1) is True


def test_build_schedule_zero_rate_override() -> None:
    # Zero-interest loan: every rupee of EMI reduces principal directly.
    emi, sched = svc.build_schedule(12000, 0, 12, START, 1000)
    assert emi == 1000
    assert len(sched) == 12
    assert sched[-1]["balance"] == 0.0
    assert all(p["interest"] == 0 for p in sched)
    assert svc.emi_covers_interest(12000, 0, 1000) is True
    assert svc.emi_covers_interest(12000, 0, 0) is False
