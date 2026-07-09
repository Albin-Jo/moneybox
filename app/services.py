"""Domain logic: amortization, card cycles, subscriptions, catch-up engine, reports."""

import calendar
import csv
import io
import secrets
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any

from . import storage

DATE_FMT = "%Y-%m-%d"


def uid() -> str:
    return secrets.token_hex(6)


def today() -> date:
    return date.today()


def parse_date(s: str) -> date:
    return datetime.strptime(s, DATE_FMT).date()


def inr(value: Any) -> str:
    """Indian number formatting: 1234567 -> 12,34,567."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    neg = n < 0
    n = abs(n)
    whole = int(n)
    frac = round(n - whole, 2)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    if frac:
        s += f"{frac:.2f}"[1:]
    return ("-" if neg else "") + s


def inr_short(value: Any) -> str:
    """Compact: 1840000 -> 18.4L, 45500 -> 45.5k."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    a = abs(n)
    sign = "-" if n < 0 else ""
    if a >= 1e7:
        return f"{sign}{a / 1e7:.2f}Cr"
    if a >= 1e5:
        return f"{sign}{a / 1e5:.1f}L"
    if a >= 1e3:
        return f"{sign}{a / 1e3:.1f}k"
    return f"{sign}{a:.0f}"


def clamp_day(year: int, month: int, day: int) -> date:
    # Clamp into [1, last day of month]. A day of 0 or negative (a bad stored
    # record, e.g. billing_day=0) would otherwise make date() raise and 500 every
    # page that reads that record; clamping heals it instead of crashing.
    last = calendar.monthrange(year, month)[1]
    return date(year, month, max(1, min(day, last)))


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return clamp_day(y, m, d.day)


def month_iter(start: date, end: date) -> Iterator[tuple[int, int]]:
    """Yield (year, month) pairs from start's month to end's month inclusive."""
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        m += 1
        if m > 12:
            m, y = 1, y + 1


# ---------------------------------------------------------------- loans


def formula_emi(principal: float, annual_rate: float, tenure_months: int) -> float:
    """The standard reducing-balance EMI for the given terms."""
    r = annual_rate / 1200.0
    if r > 0:
        emi = principal * r * (1 + r) ** tenure_months / ((1 + r) ** tenure_months - 1)
    else:
        emi = principal / tenure_months
    return round(emi, 2)


def emi_covers_interest(principal: float, annual_rate: float, emi: float) -> bool:
    """True if `emi` exceeds the first month's interest, i.e. the loan can amortize.
    A zero-rate loan always qualifies (any positive EMI reduces the balance)."""
    r = annual_rate / 1200.0
    return emi > round(principal * r, 2) if r > 0 else emi > 0


def build_schedule(
    principal: float,
    annual_rate: float,
    tenure_months: int,
    start: date,
    emi_override: float | None = None,
) -> tuple[float, list]:
    """Amortization schedule. With no override the EMI is the reducing-balance formula
    value over `tenure_months`. With an `emi_override` the given EMI is honoured: the
    schedule stops early on the row that clears the balance (a higher-than-formula EMI
    pays off sooner), and never exceeds `tenure_months` rows — if the balance is not
    cleared by then, the final row settles the remainder (a larger last payment)."""
    r = annual_rate / 1200.0
    if emi_override is not None:
        emi = round(float(emi_override), 2)
    else:
        emi = formula_emi(principal, annual_rate, tenure_months)
    balance = principal
    rows = []
    for n in range(1, tenure_months + 1):
        interest = round(balance * r, 2)
        principal_part = round(emi - interest, 2)
        # settle the remainder on the last scheduled month, or on any month that
        # would otherwise overpay (given EMI clears the balance early). Accepted
        # limitation (D-1): an override only just above month-1 interest leaves a
        # large balloon here; the amount is honest (row_payment) but unbounded — no
        # upper sanity check is enforced, only the emi_covers_interest lower bound.
        if n == tenure_months or principal_part >= balance:
            principal_part = round(balance, 2)
        balance = round(balance - principal_part, 2)
        rows.append(
            {
                "n": n,
                "due_date": add_months(start, n - 1).strftime(DATE_FMT),
                "emi": emi,
                "interest": interest,
                "principal": principal_part,
                "balance": max(balance, 0.0),
                "paid": False,
                "paid_date": None,
            }
        )
        if balance <= 0:  # loan cleared early — stop generating rows
            break
    return emi, rows


def row_payment(row: dict) -> float:
    """The actual cash outflow for one schedule row = interest + principal. Equals
    the row's stored `emi` on ordinary rows, but on a settling row (a balloon final
    payment, or a smaller early-clear last payment) it is the true amount. Derived
    from fields present on every existing row, so it needs no data migration."""
    return round(float(row["interest"]) + float(row["principal"]), 2)


def loan_summary(loan: dict) -> dict:
    sched = loan.get("schedule", [])
    paid = [p for p in sched if p["paid"]]
    unpaid = [p for p in sched if not p["paid"]]
    # Order-independent: sum the principal already repaid. Reading the last paid
    # row's stored `balance` would assume EMIs are paid strictly in order, but the
    # UI lets any row be marked paid, so out-of-order payment must not misreport.
    outstanding = (
        max(0.0, round(loan["principal"] - sum(p["principal"] for p in paid), 2))
        if paid
        else loan["principal"]
    )
    next_due = unpaid[0] if unpaid else None
    overdue = [p for p in unpaid if parse_date(p["due_date"]) < today()]
    return {
        "paid_count": len(paid),
        "total_count": len(sched),
        "outstanding": outstanding,
        "next_due": next_due,
        "overdue": len(overdue),
        "progress_pct": round(100 * len(paid) / len(sched)) if sched else 0,
        "total_interest": round(sum(p["interest"] for p in sched), 2),
    }


# ---------------------------------------------------------------- credit cards


def card_cycle(card: dict, ref: date | None = None) -> dict:
    """Compute last closed statement period, its due date, and the open period."""
    ref = ref or today()
    bday = int(card["billing_day"])
    dday = int(card["due_day"])
    close_this_month = clamp_day(ref.year, ref.month, bday)
    if ref >= close_this_month:
        last_close = close_this_month
    else:
        prev = add_months(close_this_month, -1)
        last_close = clamp_day(prev.year, prev.month, bday)
    prev_close = add_months(last_close, -1)
    stmt_start = prev_close + timedelta(days=1)
    # due date: dday-of-month strictly after the close
    due = clamp_day(last_close.year, last_close.month, dday)
    if due <= last_close:
        nxt = add_months(last_close, 1)
        due = clamp_day(nxt.year, nxt.month, dday)
    open_start = last_close + timedelta(days=1)
    open_end = add_months(last_close, 1)
    return {
        "stmt_start": stmt_start,
        "stmt_end": last_close,
        "stmt_due": due,
        "open_start": open_start,
        "open_end": open_end,
        "stmt_key": last_close.strftime(DATE_FMT),
    }


def card_status(card: dict, expenses: list) -> dict:
    # Known limitation: expense amounts are stored positive, so a refund/reversal
    # cannot be represented and card outstanding/utilization can only grow. Refunds
    # are out of scope for now; revisit if negative-amount card lines are added.
    cyc = card_cycle(card)
    mine = [e for e in expenses if e.get("card_id") == card["id"]]

    def total_between(a: date, b: date) -> float:
        return round(float(sum(e["amount"] for e in mine if a <= parse_date(e["date"]) <= b)), 2)

    stmt_amount = total_between(cyc["stmt_start"], cyc["stmt_end"])
    paid = round(
        sum(p["amount"] for p in card.get("payments", []) if p.get("statement") == cyc["stmt_key"]),
        2,
    )
    open_spend = total_between(cyc["open_start"], today())
    limit = float(card.get("limit") or 0)
    outstanding = max(stmt_amount - paid, 0) + open_spend
    return {
        **cyc,
        "stmt_amount": stmt_amount,
        "stmt_paid": paid,
        "stmt_due_amount": max(stmt_amount - paid, 0),
        "open_spend": open_spend,
        "utilization": round(100 * outstanding / limit) if limit else 0,
        "days_to_due": (cyc["stmt_due"] - today()).days,
    }


# ---------------------------------------------------------------- subscriptions


def sub_is_yearly(sub: dict) -> bool:
    """A subscription billed once a year. Anything without an explicit `cycle` (every
    subscription created before yearly support existed) is treated as monthly."""
    return sub.get("cycle") == "yearly"


def sub_monthly_cost(sub: dict) -> float:
    """The subscription's cost normalised to per-month, for monthly rollups: a yearly
    plan's `amount` is its whole-year price, so its monthly-equivalent is amount / 12."""
    amt = float(sub.get("amount", 0))
    return round(amt / 12, 2) if sub_is_yearly(sub) else round(amt, 2)


def sub_annual_cost(sub: dict) -> float:
    """The subscription's cost over a year: a monthly plan is amount * 12; a yearly plan's
    `amount` is already the annual price."""
    amt = float(sub.get("amount", 0))
    return round(amt, 2) if sub_is_yearly(sub) else round(amt * 12, 2)


def sub_next_renewal(sub: dict, ref: date | None = None) -> date:
    ref = ref or today()
    day = int(sub["renewal_day"])
    if sub_is_yearly(sub):
        # Yearly: the next occurrence of (renewal_month, renewal_day) on/after ref. Falls
        # back to ref's month if renewal_month is missing (a hand-edited record).
        month = int(sub.get("renewal_month") or ref.month)
        d = clamp_day(ref.year, month, day)
        if d < ref:
            d = clamp_day(ref.year + 1, month, day)
        return d
    d = clamp_day(ref.year, ref.month, day)
    if d < ref:
        nxt = add_months(d, 1)
        d = clamp_day(nxt.year, nxt.month, day)
    return d


def sub_price_hike(sub: dict) -> dict | None:
    hist = sub.get("price_history", [])
    if len(hist) >= 2 and hist[-1]["amount"] > hist[-2]["amount"]:
        return {
            "from": hist[-2]["amount"],
            "to": hist[-1]["amount"],
            "pct": round(100 * (hist[-1]["amount"] - hist[-2]["amount"]) / hist[-2]["amount"]),
        }
    return None


# ---------------------------------------------------------------- catch-up engine


def run_catchup() -> list[dict]:
    """On open: auto-log recurring expenses + subscriptions missed while closed.
    Returns list of event dicts for the 'since you were away' panel."""
    settings = storage.load("settings")
    events = []
    now = today()
    last_open = settings.get("last_open")
    last_open_d = parse_date(last_open) if last_open else now

    expenses = storage.load("expenses")
    changed_exp = False
    # Idempotency guard: never log a (source id, YYYY-MM) that already has an auto
    # expense, even if a prior run saved the expense list but crashed before saving
    # the recurring/subscription cursor (a partial write). Belt-and-braces with the
    # per-source `last_logged` cursor below.
    logged_keys = {
        (e.get("recurring_id") or e.get("subscription_id"), e["date"][:7])
        for e in expenses
        if e.get("recurring_id") or e.get("subscription_id")
    }

    # recurring expenses
    recurring = storage.load("recurring")
    changed_rec = False
    for r in recurring:
        if not r.get("active", True):
            continue
        start = parse_date(r.get("start_date") or now.strftime(DATE_FMT))
        last_logged = r.get("last_logged")  # "YYYY-MM"
        for y, m in month_iter(start, now):
            key = f"{y:04d}-{m:02d}"
            if last_logged and key <= last_logged:
                continue
            due = clamp_day(y, m, int(r["day_of_month"]))
            if due <= now and due >= start and (r["id"], key) not in logged_keys:
                expenses.append(
                    {
                        "id": uid(),
                        "date": due.strftime(DATE_FMT),
                        "amount": r["amount"],
                        "description": r["description"],
                        "category": r["category"],
                        "method": r.get("method", "Bank"),
                        "card_id": r.get("card_id"),
                        "notes": "",
                        "auto": True,
                        "recurring_id": r["id"],
                    }
                )
                logged_keys.add((r["id"], key))
                r["last_logged"] = key
                changed_exp = changed_rec = True
                events.append(
                    {
                        "kind": "recurring",
                        "text": (
                            f"{r['description']} ₹{inr(r['amount'])} "
                            f"auto-logged ({due.strftime('%d %b')})"
                        ),
                    }
                )

    # subscriptions with auto-log
    subs = storage.load("subscriptions")
    changed_sub = False
    for s in subs:
        if not s.get("active", True) or not s.get("auto_log", True):
            continue
        yearly = sub_is_yearly(s)
        renewal_month = int(s.get("renewal_month") or 0)
        start = parse_date(s.get("start_date") or now.strftime(DATE_FMT))
        last_logged = s.get("last_logged")
        for y, m in month_iter(start, now):
            # A yearly plan renews in one month per year: skip every other month so it is
            # logged (and charged) once, not twelve times.
            if yearly and renewal_month and m != renewal_month:
                continue
            key = f"{y:04d}-{m:02d}"
            if last_logged and key <= last_logged:
                continue
            due = clamp_day(y, m, int(s["renewal_day"]))
            if due <= now and due >= start and (s["id"], key) not in logged_keys:
                expenses.append(
                    {
                        "id": uid(),
                        "date": due.strftime(DATE_FMT),
                        "amount": s["amount"],
                        "description": s["name"],
                        "category": "Subscriptions",
                        "method": s.get("method", "Card"),
                        "card_id": s.get("card_id"),
                        "notes": "",
                        "auto": True,
                        "subscription_id": s["id"],
                    }
                )
                logged_keys.add((s["id"], key))
                s["last_logged"] = key
                changed_exp = changed_sub = True
                events.append(
                    {
                        "kind": "subscription",
                        "text": (
                            f"{s['name']} ₹{inr(s['amount'])} renewed ({due.strftime('%d %b')})"
                        ),
                    }
                )

    # recurring income (salary etc.) — same shape as the recurring-expense loop above,
    # but writes to its own `income` ledger. Idempotency uses BOTH the per-rule
    # `last_logged` cursor and a per-(rule, month) guard built from existing income rows,
    # matching the belt-and-braces used for expenses.
    income = storage.load("income")
    income_keys = {
        (i.get("recurring_income_id"), i["date"][:7])
        for i in income
        if i.get("recurring_income_id")
    }
    recurring_income = storage.load("recurring_income")
    changed_inc = changed_rinc = False
    for ri in recurring_income:
        if not ri.get("active", True):
            continue
        start = parse_date(ri.get("start_date") or now.strftime(DATE_FMT))
        last_logged = ri.get("last_logged")  # "YYYY-MM"
        for y, m in month_iter(start, now):
            key = f"{y:04d}-{m:02d}"
            if last_logged and key <= last_logged:
                continue
            due = clamp_day(y, m, int(ri["day_of_month"]))
            if due <= now and due >= start and (ri["id"], key) not in income_keys:
                income.append(
                    {
                        "id": uid(),
                        "date": due.strftime(DATE_FMT),
                        "amount": ri["amount"],
                        "source": ri["source"],
                        "notes": ri.get("note", ""),
                        "auto": True,
                        "recurring_income_id": ri["id"],
                    }
                )
                income_keys.add((ri["id"], key))
                ri["last_logged"] = key
                changed_inc = changed_rinc = True
                events.append(
                    {
                        "kind": "income",
                        "text": (
                            f"{ri['source']} ₹{inr(ri['amount'])} "
                            f"auto-logged ({due.strftime('%d %b')})"
                        ),
                    }
                )

    if changed_exp:
        storage.save("expenses", expenses)
    if changed_rec:
        storage.save("recurring", recurring)
    if changed_sub:
        storage.save("subscriptions", subs)
    if changed_inc:
        storage.save("income", income)
    if changed_rinc:
        storage.save("recurring_income", recurring_income)

    # informational events (not writes)
    for loan in storage.load("loans"):
        if loan.get("closed"):
            continue
        s = loan_summary(loan)
        if s["overdue"]:
            events.append(
                {
                    "kind": "loan",
                    "text": (
                        f"{loan['name']}: {s['overdue']} EMI(s) overdue — mark paid or catch up"
                    ),
                }
            )
        elif s["next_due"]:
            days = (parse_date(s["next_due"]["due_date"]) - now).days
            if 0 <= days <= 7:
                events.append(
                    {
                        "kind": "loan",
                        "text": (
                            f"{loan['name']} EMI ₹{inr(s['next_due']['emi'])} due in {days} day(s)"
                        ),
                    }
                )

    for card in storage.load("cards"):
        st = card_status(card, expenses)
        if st["stmt_due_amount"] > 0 and st["days_to_due"] >= 0:
            events.append(
                {
                    "kind": "card",
                    "text": (
                        f"{card['name']} bill ₹{inr(st['stmt_due_amount'])} "
                        f"due {st['stmt_due'].strftime('%d %b')}"
                    ),
                }
            )

    away_days = (now - last_open_d).days
    settings["last_open"] = now.strftime(DATE_FMT)
    storage.save("settings", settings, backup=False)
    return [{"away_days": away_days}] + events if events or away_days > 0 else []


# ---------------------------------------------------------------- aggregations


def expenses_in_month(expenses: list, year: int, month: int) -> list:
    key = f"{year:04d}-{month:02d}"
    return [e for e in expenses if e["date"].startswith(key)]


def total(rows: list) -> float:
    return round(float(sum(e["amount"] for e in rows)), 2)


def by_key(rows: list, key: str) -> list[tuple[str, float]]:
    agg: dict[str, float] = {}
    for e in rows:
        k = e.get(key) or "Other"
        agg[k] = agg.get(k, 0) + e["amount"]
    return sorted(((k, round(v, 2)) for k, v in agg.items()), key=lambda kv: -kv[1])


def expenses_by_card(rows: list, cards: list) -> list[tuple[str, float]]:
    """Total card-attributed expenses grouped by card name, largest first. Shared by
    the reports route and its test so the test asserts the real rollup, not a copy."""
    names = {c["id"]: c["name"] for c in cards}
    agg: dict[str, float] = {}
    for e in rows:
        if e.get("card_id"):
            n = names.get(e["card_id"], "Unknown card")
            agg[n] = round(agg.get(n, 0) + e["amount"], 2)
    return sorted(agg.items(), key=lambda kv: -kv[1])


def monthly_trend(expenses: list, months: int = 12, ref: date | None = None) -> list[dict]:
    out = []
    ref = ref or today()
    for i in range(months - 1, -1, -1):
        d = add_months(date(ref.year, ref.month, 1), -i)
        rows = expenses_in_month(expenses, d.year, d.month)
        out.append(
            {"label": d.strftime("%b %y"), "year": d.year, "month": d.month, "total": total(rows)}
        )
    return out


def monthly_trend_by(expenses: list, months: int, key: str, value: str) -> list[dict]:
    """monthly_trend restricted to expenses whose `key` field equals `value`
    (e.g. one category / card_id / subscription_id). Used for KPI sparklines."""
    return monthly_trend([e for e in expenses if e.get(key) == value], months)


# ---------------------------------------------------------------- income / cashflow

# Income rows share the {date, amount, ...} shape of expenses, so the generic
# aggregators above (total, by_key, monthly_trend) work on them unchanged; only these
# income-specific summaries live here. Income is a *flow*, not a balance — it feeds the
# earned-vs-spent read model and the savings rate, and deliberately does NOT enter
# net_worth(). Account *balances* (a stock, added in Sprint 04) DO enter net worth; income
# stays out so a salary is not double-counted once it lands in an account balance.


def income_in_month(income: list, year: int, month: int) -> list:
    key = f"{year:04d}-{month:02d}"
    return [i for i in income if i["date"].startswith(key)]


def cashflow_summary(year: int, month: int) -> dict:
    """Earned vs spent for one month. `pct_spent` and `savings_rate` are None when no
    income was recorded that month (no divide-by-zero — the UI shows an empty state).
    A month that spends more than it earns yields a negative savings_rate."""
    earned = total(income_in_month(storage.load("income"), year, month))
    spent = total(expenses_in_month(storage.load("expenses"), year, month))
    left = round(earned - spent, 2)
    pct_spent = round(100 * spent / earned) if earned else None
    savings_rate = round(100 * left / earned) if earned else None
    return {
        "earned": earned,
        "spent": spent,
        "left": left,
        "pct_spent": pct_spent,
        "savings_rate": savings_rate,
    }


def savings_rate_trend(months: int = 6, ref: date | None = None) -> list[dict]:
    """Per-month savings rate (% of income kept) over the last `months` months, ending at
    `ref`'s month (default: the current month). `rate` is None for a month with no
    recorded income, so a sparkline can treat it as a gap."""
    income = storage.load("income")
    expenses = storage.load("expenses")
    out = []
    ref = ref or today()
    for i in range(months - 1, -1, -1):
        d = add_months(date(ref.year, ref.month, 1), -i)
        earned = total(income_in_month(income, d.year, d.month))
        spent = total(expenses_in_month(expenses, d.year, d.month))
        rate = round(100 * (earned - spent) / earned) if earned else None
        out.append({"label": d.strftime("%b %y"), "year": d.year, "month": d.month, "rate": rate})
    return out


def upcoming_dues(days: int = 14) -> list[dict]:
    now = today()
    horizon = now + timedelta(days=days)
    dues = []
    expenses = storage.load("expenses")
    for loan in storage.load("loans"):
        if loan.get("closed"):
            continue
        s = loan_summary(loan)
        nd = s["next_due"]
        if nd:
            d = parse_date(nd["due_date"])
            if d <= horizon:
                dues.append(
                    {
                        "date": d,
                        "name": f"{loan['name']} EMI",
                        "detail": loan.get("lender", ""),
                        "amount": row_payment(nd),
                        "kind": "emi",
                    }
                )
    for card in storage.load("cards"):
        st = card_status(card, expenses)
        if st["stmt_due_amount"] > 0 and now <= st["stmt_due"] <= horizon:
            dues.append(
                {
                    "date": st["stmt_due"],
                    "name": f"{card['name']} bill",
                    "detail": f"statement {st['stmt_end'].strftime('%d %b')}",
                    "amount": st["stmt_due_amount"],
                    "kind": "card",
                }
            )
    for sub in storage.load("subscriptions"):
        if sub.get("active", True):
            d = sub_next_renewal(sub)
            if d <= horizon:
                dues.append(
                    {
                        "date": d,
                        "name": sub["name"],
                        "detail": "subscription renewal",
                        "amount": sub["amount"],
                        "kind": "sub",
                    }
                )
    for r in storage.load("recurring"):
        if r.get("active", True):
            d = clamp_day(now.year, now.month, int(r["day_of_month"]))
            if d < now:
                d = add_months(d, 1)
            if d <= horizon:
                dues.append(
                    {
                        "date": d,
                        "name": r["description"],
                        "detail": "recurring",
                        "amount": r["amount"],
                        "kind": "recurring",
                    }
                )
    dues.sort(key=lambda x: x["date"])
    return dues


def budget_status(year: int, month: int) -> list[dict]:
    budgets = storage.load("budgets")
    rows = expenses_in_month(storage.load("expenses"), year, month)
    cat_totals = dict(by_key(rows, "category"))
    out = []
    for b in budgets:
        spent = cat_totals.get(b["category"], 0)
        limit = float(b["monthly_limit"])
        pct = round(100 * spent / limit) if limit else 0
        out.append(
            {
                "category": b["category"],
                "limit": limit,
                "spent": spent,
                "pct": min(pct, 100),
                "raw_pct": pct,
                "state": "over" if pct >= 100 else "warn" if pct >= 80 else "ok",
            }
        )
    return out


# ---------------------------------------------------------------- chitty (chit fund)

# A chit fund is a monthly group-savings scheme: you pay a (varying) instalment each
# month and receive one lump-sum payout the month you win the auction. moneybox keeps a
# PERSONAL tracker, not an operator's audited ledger (feasibility R5): it stores the
# ACTUAL cash you enter each month, mirrors each payment into `expenses` and each payout
# into `income` (so they appear in the cashflow views), and exposes a single net-worth
# STOCK term (`chit_net_position`). The mirrored flows are NOT in net worth, so a chit is
# never double-counted -- the same flow-vs-stock boundary income and account balances use.


def chit_net_position(chit: dict) -> float:
    """Net cash tied up in a chit = total paid in - total received back. Positive while
    you are still paying in (a receivable); negative once you have drawn the payout but
    still owe the remaining instalments (a payable)."""
    entries = chit.get("entries") or []
    paid = sum(float(e.get("paid", 0)) for e in entries)
    received = sum(float(e.get("payout", 0)) for e in entries)
    return round(paid - received, 2)


def chit_position_at(chit: dict, ref: date) -> float:
    """`chit_net_position` restricted to entries dated on/before `ref` -- the chit's
    stake as of a past month, for the net-worth trend (deterministic, like
    `loan_balance_at`)."""
    paid = received = 0.0
    for e in chit.get("entries") or []:
        raw = e.get("date") or ((e.get("month") or "") + "-01")
        try:
            d = parse_date(raw)
        except ValueError:
            continue  # heal a malformed hand-edited entry rather than 500 net worth (cf. clamp_day)
        if d <= ref:
            paid += float(e.get("paid", 0))
            received += float(e.get("payout", 0))
    return round(paid - received, 2)


def chit_schedule_months(chit: dict) -> list[str]:
    """The chit's scheduled months as 'YYYY-MM', from `start_month` for `months` months."""
    start = chit.get("start_month")
    n = int(chit.get("months", 0) or 0)
    if not start or n <= 0:
        return []
    try:
        d = date(int(start[:4]), int(start[5:7]), 1)
    except (ValueError, IndexError):
        return []
    out = []
    for _ in range(n):
        out.append(d.strftime("%Y-%m"))
        d = add_months(d, 1)
    return out


def chit_next_month(chit: dict) -> str:
    """First scheduled month with no recorded entry (the one to record next), or ''."""
    recorded = {e.get("month") for e in (chit.get("entries") or [])}
    for mth in chit_schedule_months(chit):
        if mth not in recorded:
            return mth
    return ""


def chit_summary(chit: dict) -> dict:
    """View-model for the chit pages: totals, progress, and the next unrecorded month."""
    entries = chit.get("entries") or []
    contributed = round(sum(float(e.get("paid", 0)) for e in entries), 2)
    received = round(sum(float(e.get("payout", 0)) for e in entries), 2)
    months_total = int(chit.get("months", 0) or 0)
    months_recorded = len({e.get("month") for e in entries})
    installment = float(chit.get("installment", 0) or 0)
    return {
        "contributed": contributed,
        "received": received,
        "net": round(contributed - received, 2),
        "expected_total": round(installment * months_total, 2),
        "months_total": months_total,
        "months_recorded": months_recorded,
        "progress_pct": (
            min(100, round(100 * months_recorded / months_total)) if months_total else 0
        ),
        "next_month": chit_next_month(chit),
        "completed": bool(chit.get("completed")),
    }


def build_chit_expense(chit: dict, entry: dict, expense_id: str) -> dict:
    """The mirrored expense for a chit month's payment -- a real outflow in the cashflow
    views. Tagged `chit_id` so the chit routes own it and it is never orphaned (L3). The
    id is passed in so an edit updates the SAME expense rather than creating a duplicate."""
    return {
        "id": expense_id,
        "date": entry["date"],
        "amount": round(float(entry.get("paid", 0)), 2),
        "description": f"{chit.get('name', 'Chit')} chitty",
        "category": "Chitty",
        "method": "Bank",
        "card_id": None,
        "notes": entry.get("notes", ""),
        "auto": True,
        "chit_id": chit["id"],
    }


def build_chit_income(chit: dict, entry: dict, income_id: str) -> dict:
    """The mirrored income for a chit month's payout -- a real inflow in the cashflow
    views. Tagged `chit_id`; id passed in so an edit updates the same income record."""
    return {
        "id": income_id,
        "date": entry["date"],
        "amount": round(float(entry.get("payout", 0)), 2),
        "source": "Chit payout",
        "notes": entry.get("notes") or f"{chit.get('name', 'Chit')} payout",
        "auto": True,
        "chit_id": chit["id"],
    }


def net_worth() -> dict:
    """Current net worth = assets + account balances + chits + lent - loans - borrowed.

    Deliberate boundaries: account balances are *manually maintained* — logging an
    expense does NOT auto-debit an account (hard boundary R4; we are not building
    double-entry bookkeeping). Accounts and assets are SEPARATE buckets: the same rupee
    must not be entered in both (cash/bank/FD/RD go in accounts; investments and
    valuables go in assets). The app cannot detect an overlap, so the Accounts and
    Assets panels are worded to steer each kind of money to the right place.

    Chits add one signed STOCK term (`chit_net_position`, paid in - drawn out) for every
    chit not marked `completed`: positive while you are paying in, negative once you have
    taken the payout and still owe the rest. The per-month payment/payout are mirrored as
    expense/income *flows* for the cashflow views and are deliberately NOT counted here,
    so a chit is never double-counted (feasibility R9) — the same flow-vs-stock boundary
    income uses. A completed chit is dropped: its residual is already reflected in cash.

    Caveat: the mirrored expense/income are ordinary ledger rows. Editing or deleting one
    directly on the Expenses/Income page diverges it from the chit entry until that chit
    month is re-saved (which re-mirrors from the authoritative entry) — the same editable
    -mirror property loan-EMI expenses already have. The chit ENTRY is the source of truth
    for this net-worth term, so the headline stays correct even if a mirrored row is hand-edited."""
    assets = storage.load("assets")
    asset_total = round(sum(a["value"] for a in assets), 2)
    account_total = round(sum(ac["balance"] for ac in storage.load("accounts")), 2)
    chit_total = round(
        sum(chit_net_position(c) for c in storage.load("chits") if not c.get("completed")), 2
    )
    loan_total = round(
        sum(
            loan_summary(ln)["outstanding"] for ln in storage.load("loans") if not ln.get("closed")
        ),
        2,
    )
    lent = round(
        sum(
            x["amount"]
            for x in storage.load("lending")
            if x["direction"] == "lent" and not x.get("settled")
        ),
        2,
    )
    borrowed = round(
        sum(
            x["amount"]
            for x in storage.load("lending")
            if x["direction"] == "borrowed" and not x.get("settled")
        ),
        2,
    )
    return {
        "assets": asset_total,
        "accounts": account_total,
        "chits": chit_total,
        "loans": loan_total,
        "lent": lent,
        "borrowed": borrowed,
        "net": round(asset_total + account_total + chit_total + lent - loan_total - borrowed, 2),
    }


def asset_value_at(record: dict, ref: date, value_key: str = "value") -> float:
    """Amount of a value-carrying record as of `ref`, using its `value_history` if
    present. Flat-back to the earliest known value before the first recorded point, and
    fall back to the current amount when no history exists.

    `value_key` names the amount field on both the record and its history points, so the
    one reader serves assets (default `"value"`) and account balances (`"balance"`); the
    default keeps every existing asset caller and stored asset history unchanged."""
    hist = record.get("value_history") or []
    if not hist:
        return float(record.get(value_key, 0))
    val = None
    for h in hist:
        if parse_date(h["date"]) <= ref:
            val = h[value_key]
    if val is None:
        val = hist[0][value_key]  # ref precedes first recorded point -> flat-back
    return float(val)


def loan_balance_at(loan: dict, ref: date) -> float:
    """Planned outstanding balance of a loan as of `ref`, from its amortization
    schedule (deterministic, independent of paid flags). Zero before the loan starts."""
    start = loan.get("start_date")
    if start and ref < parse_date(start):
        return 0.0
    bal = float(loan.get("principal", 0))
    for p in loan.get("schedule", []):  # schedule is chronological
        if parse_date(p["due_date"]) <= ref:
            bal = p["balance"]
        else:
            break
    return round(bal, 2)


def net_worth_trend(months: int = 6) -> list[dict]:
    """Reconstruct net worth over the last `months` months. Loan balances are
    exact (from schedules); asset values and account balances use recorded history and
    flat-back before their first recorded point, so early months are approximate.

    Account balances feed in exactly like assets (via `asset_value_at`, keyed on
    `balance`); the accounts-vs-assets no-double-count boundary documented on
    `net_worth()` applies here too.

    Closed loans are intentionally kept in the trend's PAST months via their
    schedule (a loan that was active in the past genuinely reduced net worth then).
    The current-month point (i == 0) excludes closed loans so it matches the
    `net_worth()` headline / KPI shown on the same screen. Known limitation (D-3):
    a loan closed early by prepayment or foreclosure will show its scheduled — not
    its actual — balance in past months, so those months may be slightly understated.

    Chits feed in the same way: each month's stake is `chit_position_at` (paid in minus
    drawn out, from the dated entries). A `completed` chit is dropped from the current
    point (i == 0) to match `net_worth()`, but kept in past months where it was a real
    stake — exactly the closed-loan rule above."""
    assets = storage.load("assets")
    accounts = storage.load("accounts")
    loans = storage.load("loans")
    lending = storage.load("lending")
    chits = storage.load("chits")
    ref = today()

    # Defined once (not per loop iteration) and given the reference date explicitly,
    # so it binds no loop variable.
    def active_lending(direction: str, as_of: date) -> float:
        tot = 0.0
        for entry in lending:
            if entry.get("direction") != direction:
                continue
            if parse_date(entry["date"]) > as_of:
                continue
            sd = entry.get("settled_date")
            if entry.get("settled") and (not sd or parse_date(sd) <= as_of):
                continue
            tot += entry["amount"]
        return round(tot, 2)

    out = []
    for i in range(months - 1, -1, -1):
        d = add_months(date(ref.year, ref.month, 1), -i)
        last = calendar.monthrange(d.year, d.month)[1]
        me = ref if i == 0 else date(d.year, d.month, last)
        a = round(sum(asset_value_at(x, me) for x in assets), 2)
        ac = round(sum(asset_value_at(x, me, "balance") for x in accounts), 2)
        # current month excludes closed loans (matches net_worth()); past months keep
        # them so a historically-active loan still shows its real drag back then.
        lo = round(
            sum(loan_balance_at(ln, me) for ln in loans if not (i == 0 and ln.get("closed"))), 2
        )
        # chits: same current-vs-past rule as closed loans — completed chits drop out of
        # the current point (match net_worth()) but stay in past months.
        ch = round(
            sum(chit_position_at(c, me) for c in chits if not (i == 0 and c.get("completed"))), 2
        )
        lent_v = active_lending("lent", me)
        bor_v = active_lending("borrowed", me)
        out.append(
            {
                "label": d.strftime("%b %y"),
                "year": d.year,
                "month": d.month,
                "net": round(a + ac + ch + lent_v - lo - bor_v, 2),
            }
        )
    return out


def emergency_fund_status(target_months: int = 6, avg_over: int = 3) -> dict:
    """Emergency-fund gauge: how many months of average spending your account balances
    cover. `savings` is the sum of ALL account balances (incl. FD/RD — decision D-3: they
    are breakable, so counted, though slower to access). `avg_spend` is the mean total
    expense over the last `avg_over` COMPLETED calendar months — the current partial month
    is excluded so a mid-month reading is not divided into a near-empty month.

    `months_cover` is None when there is no spend to divide by or no accounts yet (no
    divide-by-zero; the UI shows an empty state, and `state` is "" / uncoloured). Otherwise
    `state` is "ok" at/above the target, "warn" from 3 months up, else "bad" — more is better."""
    accounts = storage.load("accounts")
    savings = round(sum(ac["balance"] for ac in accounts), 2)
    expenses = storage.load("expenses")
    ref = today()
    first_of_month = date(ref.year, ref.month, 1)
    totals = []
    for i in range(1, avg_over + 1):  # i>=1 -> last N COMPLETED months, current excluded
        d = add_months(first_of_month, -i)
        totals.append(total(expenses_in_month(expenses, d.year, d.month)))
    avg_spend = round(sum(totals) / len(totals), 2) if totals else 0.0
    if not accounts or avg_spend <= 0:
        return {
            "savings": savings,
            "avg_spend": avg_spend,
            "months_cover": None,
            "pct": 0,
            "state": "",
            "target_months": target_months,
        }
    months_cover = round(savings / avg_spend, 1)
    pct = min(100, round(100 * months_cover / target_months)) if target_months else 0
    state = "ok" if months_cover >= target_months else "warn" if months_cover >= 3 else "bad"
    return {
        "savings": savings,
        "avg_spend": avg_spend,
        "months_cover": months_cover,
        "pct": pct,
        "state": state,
        "target_months": target_months,
    }


def calendar_events(year: int, month: int) -> dict[int, list]:
    """Map day-of-month -> list of outflow events for the cash-flow calendar."""
    events: dict[int, list] = {}

    def put(day: int, name: str, amount: float, kind: str) -> None:
        events.setdefault(day, []).append({"name": name, "amount": amount, "kind": kind})

    last_day = calendar.monthrange(year, month)[1]
    for loan in storage.load("loans"):
        if loan.get("closed"):
            continue
        for p in loan.get("schedule", []):
            d = parse_date(p["due_date"])
            if d.year == year and d.month == month:
                put(d.day, f"{loan['name']} EMI", row_payment(p), "emi")
    expenses = storage.load("expenses")
    for card in storage.load("cards"):
        st = card_status(card, expenses)
        if (
            st["stmt_due"].year == year
            and st["stmt_due"].month == month
            and st["stmt_due_amount"] > 0
        ):
            put(st["stmt_due"].day, f"{card['name']} bill", st["stmt_due_amount"], "card")
    for sub in storage.load("subscriptions"):
        if sub.get("active", True):
            # A yearly plan only falls due in its renewal month; skip it in every other.
            if sub_is_yearly(sub) and int(sub.get("renewal_month") or 0) != month:
                continue
            put(min(int(sub["renewal_day"]), last_day), sub["name"], sub["amount"], "sub")
    for r in storage.load("recurring"):
        if r.get("active", True):
            put(min(int(r["day_of_month"]), last_day), r["description"], r["amount"], "recurring")
    return events


def calendar_paydays(year: int, month: int) -> dict[int, list]:
    """Map day-of-month -> list of predicted payday (inflow) markers.

    Mirrors the *scheduled* half of calendar_events: it plots each active recurring-income
    rule (salary etc.) on its expected day, exactly as the outflow side plots recurring
    expenses/subscriptions on theirs. One-off / non-recurring income (freelance, gifts) is
    deliberately NOT marked, just as one-off logged expenses are not plotted. Kept separate
    from calendar_events so the outflow "scheduled out" total is never inflated by inflows.
    """
    paydays: dict[int, list] = {}
    for ri in storage.load("recurring_income"):
        if not ri.get("active", True):
            continue
        start = parse_date(ri.get("start_date") or date(year, month, 1).strftime(DATE_FMT))
        if (year, month) < (start.year, start.month):
            continue  # rule had not started yet in the displayed month
        d = clamp_day(year, month, int(ri["day_of_month"]))
        paydays.setdefault(d.day, []).append(
            {"name": ri["source"], "amount": ri["amount"], "kind": "income"}
        )
    return paydays


# ---------------------------------------------------------------- CSV import/export

IMPORT_DATE_FORMATS = [
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%m/%d/%Y",
]


def parse_any_date(s: str) -> date | None:
    s = (s or "").strip()
    for fmt in IMPORT_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(s: str) -> float | None:
    s = (s or "").replace(",", "").replace("₹", "").replace("INR", "").strip()
    if not s:
        return None
    try:
        return abs(round(float(s), 2))
    except ValueError:
        return None


def dedupe_key(e: dict) -> tuple:
    return (e["date"], round(float(e["amount"]), 2), (e.get("description") or "").strip().lower())


def income_dedupe_key(i: dict) -> tuple:
    # Mirror dedupe_key for income, which has no `description` field: fall back to notes
    # (the imported statement text), then source. Keeps the PDF-import income path
    # de-duplicating on the same (date, amount, text) basis the expense path uses.
    text = (i.get("notes") or i.get("source") or "").strip().lower()
    return (i["date"], round(float(i["amount"]), 2), text)


def read_csv_bytes(data: bytes) -> tuple[list[str], list[list[str]]]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return [], []
    return rows[0], rows[1:]


def expenses_to_csv(rows: list) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "description", "category", "method", "amount", "notes", "auto"])
    for e in sorted(rows, key=lambda x: x["date"], reverse=True):
        w.writerow(
            [
                e["date"],
                e["description"],
                e["category"],
                e.get("method", ""),
                e["amount"],
                e.get("notes", ""),
                "yes" if e.get("auto") else "",
            ]
        )
    return buf.getvalue()
