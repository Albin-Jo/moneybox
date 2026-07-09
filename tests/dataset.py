"""Shared, realistic 6-month test dataset for moneybox.

One coherent persona ("Aarav Mehta") with a full financial life, anchored to a
PINNED reference date so every derived value (card statements, EMI overdue counts,
budget percentages, net-worth trend) is deterministic and stays correct as the real
calendar advances. Tests that use this dataset must also pin ``svc.today`` to
``FIXED_TODAY`` (the ``fixed_today`` / ``seeded`` fixtures in conftest.py do that).

Window: February 2026 -> July 2026. "Today" is 2026-07-15 (mid-month, so cards and
subscriptions have both settled statements/renewals in the past and open ones ahead).

Scenarios deliberately baked in so the suite exercises real branches:
  * Cards: partial-paid statement (HDFC), unpaid + already past-due (ICICI),
    fully-paid statement (Axis), and a billing day of 31 that clamps in short months.
  * Loans: a long home loan mid-schedule with 2 overdue EMIs, a car loan fully caught
    up (0 overdue), a CLOSED personal loan (history, excluded from live totals), and a
    0%-interest consumer-durable loan with 1 overdue EMI.
  * Budgets (current month): Groceries over limit, Dining in the warn band, Fuel ok.
  * Subscriptions: a price hike (Netflix 499 -> 649) and an inactive one (iCloud).
  * Goals: an in-progress goal, a fully-funded goal (percentage capped at 100), and an
    untouched goal.
  * Assets: three with value history (for the net-worth trend) and one with none
    (flat-back fallback).
  * Lending: an unsettled loan out, an unsettled borrow, and a settled loan out.
  * Income: an auto-logged monthly salary (Feb->Jul, steady state) plus a one-off
    freelance payment and a gift, and one active recurring-salary rule.

Lending, CSV import, and auth are intentionally NOT the focus of dedicated tests, but a
little lending data lives here so net-worth math is realistic.
"""

from datetime import date

from app import services as svc

# The single anchor for the whole dataset. Pin svc.today to this in tests.
FIXED_TODAY = date(2026, 7, 15)

DEFAULT_CATEGORIES = [
    "Housing",
    "Groceries",
    "Dining",
    "Fuel",
    "Transport",
    "Shopping",
    "Health",
    "Subscriptions",
    "Utilities",
    "Education",
    "Travel",
    "Entertainment",
    "Family",
    "Investments",
    "Other",
]


# ----------------------------------------------------------------- expenses helper


def _e(
    eid: str,
    d: str,
    amount: float,
    description: str,
    category: str,
    method: str,
    card: str | None = None,
    auto: bool = False,
    sub: str | None = None,
    rec: str | None = None,
) -> dict:
    row = {
        "id": eid,
        "date": d,
        "amount": float(amount),
        "description": description,
        "category": category,
        "method": method,
        "card_id": card,
        "notes": "",
        "auto": auto,
    }
    if sub:
        row["subscription_id"] = sub
    if rec:
        row["recurring_id"] = rec
    return row


def _recurring_and_sub_expenses() -> list[dict]:
    """Auto-logged rent/gym/broadband + subscription charges for every month in range.

    Mirrors what the catch-up engine would have produced, so the dataset is in a
    steady state (all recurring/subs' ``last_logged`` == current month -> a dashboard
    render triggers no new catch-up writes)."""
    months = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
    out: list[dict] = []
    for mo in months:
        out.append(
            _e(
                f"e_rent_{mo}",
                f"{mo}-01",
                22000,
                "Rent",
                "Housing",
                "Bank",
                auto=True,
                rec="r_rent",
            )
        )
        out.append(
            _e(
                f"e_gym_{mo}",
                f"{mo}-05",
                1500,
                "Gold's Gym",
                "Health",
                "Bank",
                auto=True,
                rec="r_gym",
            )
        )
        out.append(
            _e(
                f"e_bb_{mo}",
                f"{mo}-10",
                999,
                "Airtel Broadband",
                "Utilities",
                "Bank",
                auto=True,
                rec="r_broadband",
            )
        )
        # Netflix renews on the 15th, charged to the HDFC card.
        out.append(
            _e(
                f"e_nflx_{mo}",
                f"{mo}-15",
                649,
                "Netflix",
                "Subscriptions",
                "Card",
                card="cd_hdfc",
                auto=True,
                sub="sb_netflix",
            )
        )
    # YouTube Premium renews on the 20th, on the ICICI card. July's renewal (Jul 20) is
    # still in the future relative to today (Jul 15), so it has NOT been logged yet.
    for mo in months[:-1]:
        out.append(
            _e(
                f"e_yt_{mo}",
                f"{mo}-20",
                189,
                "YouTube Premium",
                "Subscriptions",
                "Card",
                card="cd_icici",
                auto=True,
                sub="sb_yt",
            )
        )
    return out


def _variable_expenses() -> list[dict]:
    """Hand-placed spending. The current-statement-window and current-month rows are
    tuned for exact card-status and budget assertions; earlier rows add trend realism."""
    return [
        # ---- HDFC current statement window (Jun 6 -> Jul 5) ----
        _e("e_v001", "2026-06-10", 12000, "Croma TV", "Shopping", "Card", card="cd_hdfc"),
        _e("e_v002", "2026-06-28", 8000, "MakeMyTrip", "Travel", "Card", card="cd_hdfc"),
        _e("e_v003", "2026-07-02", 5200, "Blinkit", "Groceries", "Card", card="cd_hdfc"),
        # ---- HDFC open window (Jul 6 -> today) ----
        _e("e_v004", "2026-07-10", 1800, "Zomato", "Dining", "Card", card="cd_hdfc"),
        _e("e_v005", "2026-07-14", 2500, "Myntra", "Shopping", "Card", card="cd_hdfc"),
        # ---- ICICI current statement window (May 19 -> Jun 18) ----
        _e("e_v010", "2026-05-25", 20000, "Pepperfry sofa", "Shopping", "Card", card="cd_icici"),
        _e("e_v011", "2026-06-15", 15000, "BigBasket bulk", "Groceries", "Card", card="cd_icici"),
        # ---- ICICI open window (Jun 19 -> Jul 18) ----
        _e("e_v012", "2026-06-25", 6000, "Amazon", "Shopping", "Card", card="cd_icici"),
        _e("e_v013", "2026-07-12", 4000, "Amazon", "Shopping", "Card", card="cd_icici"),
        # ---- Axis current statement window (May 31 -> Jun 30) ----
        _e("e_v020", "2026-06-05", 9000, "IndianOil", "Fuel", "Card", card="cd_axis"),
        _e("e_v021", "2026-06-20", 7000, "Barbeque Nation", "Dining", "Card", card="cd_axis"),
        # ---- Axis open window (Jul 1 -> Jul 31) ----
        _e("e_v022", "2026-07-03", 2400, "HP Petrol", "Fuel", "Card", card="cd_axis"),
        _e("e_v023", "2026-07-11", 5500, "DMart", "Groceries", "Card", card="cd_axis"),
        _e("e_v024", "2026-07-13", 3500, "Truffles", "Dining", "Card", card="cd_axis"),
        # ---- current month (July) non-card spending: tunes budget states ----
        _e("e_v030", "2026-07-06", 600, "Uber", "Transport", "UPI"),
        _e("e_v031", "2026-07-08", 5000, "DMart", "Groceries", "UPI"),
        _e("e_v032", "2026-07-08", 2200, "Swiggy", "Dining", "UPI"),
        _e("e_v033", "2026-07-09", 900, "Apollo Pharmacy", "Health", "UPI"),
        # ---- earlier-month variety (Feb -> May) for trend / reports realism ----
        _e("e_v100", "2026-02-08", 4800, "More Supermarket", "Groceries", "UPI"),
        _e("e_v101", "2026-02-14", 3200, "Cinepolis", "Entertainment", "Card", card="cd_hdfc"),
        _e("e_v102", "2026-02-22", 2600, "Shell", "Fuel", "UPI"),
        _e("e_v103", "2026-03-06", 5100, "Reliance Fresh", "Groceries", "UPI"),
        _e("e_v104", "2026-03-18", 4300, "Lenskart", "Health", "Card", card="cd_icici"),
        _e("e_v105", "2026-03-27", 1500, "Uber", "Transport", "Cash"),
        _e("e_v106", "2026-04-05", 5400, "Nature's Basket", "Groceries", "UPI"),
        _e("e_v107", "2026-04-16", 9500, "Titan", "Shopping", "Card", card="cd_axis"),
        _e("e_v108", "2026-04-24", 2100, "BPCL", "Fuel", "UPI"),
        _e("e_v109", "2026-05-04", 4700, "Spencer's", "Groceries", "UPI"),
        _e("e_v110", "2026-05-12", 1900, "Dominos", "Dining", "UPI"),
        _e("e_v111", "2026-05-19", 3000, "Croma accessories", "Shopping", "Card", card="cd_hdfc"),
    ]


# ----------------------------------------------------------------- loans helper


def _loan(
    lid: str,
    name: str,
    lender: str,
    principal: float,
    rate: float,
    tenure: int,
    start: str,
    paid_through: str | None = None,
    closed: bool = False,
    emi_override: float | None = None,
) -> dict:
    emi, sched = svc.build_schedule(principal, rate, tenure, svc.parse_date(start), emi_override)
    if closed:
        for p in sched:
            p["paid"] = True
            p["paid_date"] = p["due_date"]
    elif paid_through:
        cutoff = svc.parse_date(paid_through)
        for p in sched:
            if svc.parse_date(p["due_date"]) <= cutoff:
                p["paid"] = True
                p["paid_date"] = p["due_date"]
    return {
        "id": lid,
        "name": name,
        "lender": lender,
        "principal": float(principal),
        "annual_rate": float(rate),
        "tenure_months": tenure,
        "emi": emi,
        "start_date": start,
        "schedule": sched,
        "closed": closed,
    }


# ----------------------------------------------------------------- the dataset


def build_dataset() -> dict:
    """Return every storage collection as an in-memory dict. Pure data; no I/O."""
    settings = {
        "name": "Aarav Mehta",
        "pin_salt": "seed_salt",
        "pin_hash": "seed_hash",
        "categories": list(DEFAULT_CATEGORIES),
        # Mirrors main.DEFAULT_SOURCES so the seed reflects the canonical default set.
        "income_sources": [
            "Salary",
            "Freelance",
            "Interest",
            "Rent",
            "Gift",
            "Refund",
            "Bonus",
            "Other",
        ],
        "last_open": "2026-07-14",  # 1 day before FIXED_TODAY -> away_days == 1
    }

    cards = [
        # Partial-paid current statement.
        {
            "id": "cd_hdfc",
            "name": "HDFC Regalia",
            "bank": "HDFC",
            "limit": 300000,
            "billing_day": 5,
            "due_day": 22,
            "payments": [{"statement": "2026-07-05", "amount": 10000, "date": "2026-07-12"}],
        },
        # Unpaid statement whose due date (Jul 8) is already in the past at today (Jul 15).
        {
            "id": "cd_icici",
            "name": "ICICI Amazon Pay",
            "bank": "ICICI",
            "limit": 150000,
            "billing_day": 18,
            "due_day": 8,
            "payments": [],
        },
        # Fully-paid statement; billing day 31 exercises the short-month clamp.
        {
            "id": "cd_axis",
            "name": "Axis Ace",
            "bank": "Axis",
            "limit": 100000,
            "billing_day": 31,
            "due_day": 20,
            "payments": [{"statement": "2026-06-30", "amount": 16000, "date": "2026-07-05"}],
        },
    ]

    loans = [
        # Long home loan, mid-schedule; paid through May 2026 leaves Jun+Jul EMIs overdue.
        _loan(
            "ln_home",
            "SBI Home Loan",
            "SBI",
            1800000,
            8.5,
            240,
            "2024-06-05",
            paid_through="2026-05-05",
        ),
        # Car loan, fully caught up (paid through this month) -> 0 overdue.
        _loan(
            "ln_car",
            "HDFC Car Loan",
            "HDFC",
            600000,
            9.5,
            60,
            "2024-02-10",
            paid_through="2026-07-10",
        ),
        # Closed / historical personal loan (all EMIs paid at their due dates).
        _loan("ln_personal", "Personal Loan", "Bajaj", 200000, 12.0, 24, "2023-01-15", closed=True),
        # 0%-interest consumer durable loan; paid through Jun -> Jul EMI overdue.
        _loan(
            "ln_zero",
            "iPhone No-Cost EMI",
            "OneCard",
            60000,
            0.0,
            12,
            "2025-12-01",
            paid_through="2026-06-01",
        ),
    ]

    recurring = [
        {
            "id": "r_rent",
            "description": "Rent",
            "amount": 22000,
            "category": "Housing",
            "method": "Bank",
            "day_of_month": 1,
            "card_id": None,
            "active": True,
            "start_date": "2025-08-01",
            "last_logged": "2026-07",
        },
        {
            "id": "r_gym",
            "description": "Gold's Gym",
            "amount": 1500,
            "category": "Health",
            "method": "Bank",
            "day_of_month": 5,
            "card_id": None,
            "active": True,
            "start_date": "2025-08-05",
            "last_logged": "2026-07",
        },
        {
            "id": "r_broadband",
            "description": "Airtel Broadband",
            "amount": 999,
            "category": "Utilities",
            "method": "Bank",
            "day_of_month": 10,
            "card_id": None,
            "active": True,
            "start_date": "2025-08-10",
            "last_logged": "2026-07",
        },
    ]

    subscriptions = [
        {
            "id": "sb_netflix",
            "name": "Netflix",
            "amount": 649,
            "renewal_day": 15,
            "method": "Card",
            "card_id": "cd_hdfc",
            "active": True,
            "auto_log": True,
            "start_date": "2025-08-15",
            "last_logged": "2026-07",
            "price_history": [
                {"date": "2025-01-01", "amount": 499},
                {"date": "2026-01-15", "amount": 649},
            ],
        },
        {
            "id": "sb_spotify",
            "name": "Spotify",
            "amount": 119,
            "renewal_day": 3,
            "method": "UPI",
            "card_id": None,
            "active": True,
            "auto_log": False,
            "start_date": "2025-09-03",
            "last_logged": "2026-07",
            "price_history": [{"date": "2025-09-03", "amount": 119}],
        },
        {
            "id": "sb_yt",
            "name": "YouTube Premium",
            "amount": 189,
            "renewal_day": 20,
            "method": "Card",
            "card_id": "cd_icici",
            "active": True,
            "auto_log": True,
            "start_date": "2025-10-20",
            "last_logged": "2026-06",
            "price_history": [{"date": "2025-10-20", "amount": 189}],
        },
        {
            "id": "sb_icloud",
            "name": "iCloud+",
            "amount": 75,
            "renewal_day": 8,
            "method": "Card",
            "card_id": "cd_hdfc",
            "active": False,
            "auto_log": True,
            "start_date": "2025-11-08",
            "last_logged": "2026-05",
            "price_history": [{"date": "2025-11-08", "amount": 75}],
        },
    ]

    budgets = [
        {"category": "Groceries", "monthly_limit": 15000},  # July spend exceeds -> over
        {"category": "Dining", "monthly_limit": 8000},  # July spend ~94% -> warn
        {"category": "Fuel", "monthly_limit": 6000},  # July spend ~40% -> ok
        {"category": "Shopping", "monthly_limit": 12000},
    ]

    goals = [
        {
            "id": "g_emergency",
            "name": "Emergency Fund",
            "target": 500000,
            "saved": 320000,
            "deadline": "2027-03-31",
        },
        {
            "id": "g_japan",
            "name": "Japan Trip",
            "target": 250000,
            "saved": 260000,
            "deadline": "2026-12-01",
        },  # over-funded -> percentage capped at 100
        {"id": "g_bike", "name": "New Bike", "target": 150000, "saved": 0, "deadline": ""},
    ]

    assets = [
        {
            "id": "a_sbi",
            "name": "SBI Savings",
            "value": 340000,
            "updated": "2026-07-10",
            "value_history": [
                {"date": "2026-02-15", "value": 280000},
                {"date": "2026-04-15", "value": 310000},
                {"date": "2026-07-10", "value": 340000},
            ],
        },
        {
            "id": "a_stocks",
            "name": "Zerodha Stocks",
            "value": 720000,
            "updated": "2026-07-10",
            "value_history": [
                {"date": "2026-02-15", "value": 600000},
                {"date": "2026-05-15", "value": 680000},
                {"date": "2026-07-10", "value": 720000},
            ],
        },
        {
            "id": "a_epf",
            "name": "EPF",
            "value": 450000,
            "updated": "2026-07-10",
            "value_history": [
                {"date": "2026-02-15", "value": 420000},
                {"date": "2026-07-10", "value": 450000},
            ],
        },
        # No value_history -> asset_value_at flat-lines at current value.
        {"id": "a_gold", "name": "Sovereign Gold Bonds", "value": 180000, "updated": "2026-01-01"},
    ]

    lending = [
        {
            "id": "le_karthik",
            "person": "Karthik",
            "direction": "lent",
            "amount": 15000,
            "date": "2026-05-20",
            "note": "Goa trip",
            "settled": False,
            "settled_date": None,
        },
        {
            "id": "le_dad",
            "person": "Dad",
            "direction": "borrowed",
            "amount": 50000,
            "date": "2026-03-10",
            "note": "Bridge",
            "settled": False,
            "settled_date": None,
        },
        {
            "id": "le_priya",
            "person": "Priya",
            "direction": "lent",
            "amount": 8000,
            "date": "2026-02-01",
            "note": "Concert",
            "settled": True,
            "settled_date": "2026-06-01",
        },
    ]

    # Auto-logged monthly salary in steady state (last_logged == current month, so a
    # dashboard render triggers no fresh catch-up write), plus two one-off inflows.
    salary_months = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
    income = [
        {
            "id": f"i_sal_{mo}",
            "date": f"{mo}-01",
            "amount": 120000,
            "source": "Salary",
            "notes": "",
            "auto": True,
            "recurring_income_id": "ri_salary",
        }
        for mo in salary_months
    ] + [
        {
            "id": "i_free",
            "date": "2026-07-05",
            "amount": 25000,
            "source": "Freelance",
            "notes": "Logo project",
            "auto": False,
        },
        {
            "id": "i_gift",
            "date": "2026-06-20",
            "amount": 5000,
            "source": "Gift",
            "notes": "Birthday",
            "auto": False,
        },
    ]

    recurring_income = [
        {
            "id": "ri_salary",
            "source": "Salary",
            "amount": 120000,
            "day_of_month": 1,
            "note": "Acme Corp",
            "active": True,
            "start_date": "2025-08-01",
            "last_logged": "2026-07",
        }
    ]

    expenses = _recurring_and_sub_expenses() + _variable_expenses()

    return {
        "settings": settings,
        "cards": cards,
        "loans": loans,
        "recurring": recurring,
        "recurring_income": recurring_income,
        "subscriptions": subscriptions,
        "budgets": budgets,
        "goals": goals,
        "assets": assets,
        "lending": lending,
        "expenses": expenses,
        "income": income,
    }


def seed_all(storage_mod: object) -> dict:
    """Save the whole dataset into the given storage module (already pointed at a temp
    dir). Returns the in-memory dataset for convenience."""
    data = build_dataset()
    for name, value in data.items():
        storage_mod.save(name, value, backup=False)  # type: ignore[attr-defined]
    return data
