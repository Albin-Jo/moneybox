"""moneybox — local personal finance manager. All routes."""

import calendar as pycal
import contextlib
import json
import os
from datetime import date
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import auth, pdfimport, storage
from . import services as svc

BASE = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="moneybox")
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE, "templates"))
templates.env.filters["inr"] = svc.inr
templates.env.filters["inr_short"] = svc.inr_short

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
    "Chitty",
    "Other",
]
METHODS = ["UPI", "Cash", "Card", "Bank", "Wallet"]
DEFAULT_SOURCES = [
    "Salary",
    "Freelance",
    "Interest",
    "Rent",
    "Gift",
    "Refund",
    "Bonus",
    "Chit payout",
    "Other",
]
# Fixed list (like METHODS), not a Settings-managed list, to keep this sprint tight.
ACCOUNT_TYPES = ["Savings", "Current", "Wallet", "FD", "RD"]

storage.init()


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> HTMLResponse:
    # Backstop so an unexpected error (e.g. a malformed hand-typed date that slips
    # past the form) shows a friendly page instead of a raw stack trace / 500.
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>Something went wrong</title>"
        '<div style="font-family:system-ui,sans-serif;max-width:34rem;margin:4rem auto;'
        'padding:0 1rem;line-height:1.5">'
        '<h1 style="font-size:1.3rem">Something went wrong</h1>'
        "<p>That action hit an unexpected error and was not completed. "
        'Go <a href="/">back to the dashboard</a> and try again.</p></div>',
        status_code=500,
    )


# ------------------------------------------------------------------ helpers


def authed(request: Request) -> bool:
    return auth.session_valid(request.cookies.get("session"))


def guard(request: Request) -> RedirectResponse | None:
    settings = storage.load("settings")
    if not settings.get("pin_hash"):
        return RedirectResponse("/setup", status_code=303)
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    return None


def render(request: Request, name: str, **ctx: Any) -> HTMLResponse:
    settings = storage.load("settings")
    base_ctx = {
        "request": request,
        "settings": settings,
        "categories": settings.get("categories", DEFAULT_CATEGORIES),
        "income_sources": settings.get("income_sources", DEFAULT_SOURCES),
        "methods": METHODS,
        "cards_list": storage.load("cards"),
        "today": svc.today().strftime("%Y-%m-%d"),
        "today_h": svc.today().strftime("%A, %d %B %Y"),
        "active": name.split(".")[0],
    }
    base_ctx.update(ctx)
    return templates.TemplateResponse(request, name, base_ctx)


def back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# ------------------------------------------------------------------ auth


@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request) -> Response:
    if storage.load("settings").get("pin_hash"):
        return back("/login")
    return templates.TemplateResponse(request, "setup.html", {"request": request, "error": None})


@app.post("/setup")
def setup_submit(
    request: Request, name: str = Form(...), pin: str = Form(...), pin2: str = Form(...)
) -> Response:
    settings = storage.load("settings")
    if settings.get("pin_hash"):
        return back("/login")
    if len(pin) < 4 or pin != pin2:
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"request": request, "error": "PINs must match and be at least 4 characters."},
        )
    salt, digest = auth.hash_pin(pin)
    settings.update(
        {
            "name": name.strip() or "there",
            "pin_salt": salt,
            "pin_hash": digest,
            "categories": DEFAULT_CATEGORIES,
            "income_sources": DEFAULT_SOURCES,
            "last_open": svc.today().strftime("%Y-%m-%d"),
        }
    )
    storage.save("settings", settings)
    resp = back("/")
    resp.set_cookie("session", auth.new_session(), httponly=True, samesite="lax")
    return resp


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> Response:
    if not storage.load("settings").get("pin_hash"):
        return back("/setup")
    if authed(request):
        return back("/")
    return templates.TemplateResponse(request, "login.html", {"request": request, "error": None})


@app.post("/login")
def login_submit(request: Request, pin: str = Form(...)) -> Response:
    settings = storage.load("settings")
    if auth.verify_pin(pin, settings.get("pin_salt", ""), settings.get("pin_hash", "")):
        resp = back("/")
        resp.set_cookie("session", auth.new_session(), httponly=True, samesite="lax")
        return resp
    return templates.TemplateResponse(
        request, "login.html", {"request": request, "error": "Incorrect PIN."}
    )


@app.post("/logout")
def logout(request: Request) -> Response:
    # POST (not GET) so a cross-site GET (e.g. <img src="/logout">) cannot log the
    # user out; combined with the samesite=lax session cookie this covers CSRF for
    # this local single-user app without a per-form token.
    auth.drop_session(request.cookies.get("session"))
    resp = back("/login")
    resp.delete_cookie("session")
    return resp


# ------------------------------------------------------------------ dashboard


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, month: str = "") -> Response:
    if r := guard(request):
        return r
    events = svc.run_catchup()
    away_days = events[0]["away_days"] if events else 0
    away_items = [e["text"] for e in events[1:]] if events else []

    expenses = storage.load("expenses")
    now = svc.today()
    # The selected month drives the month-specific panels (spent, cashflow, spend by
    # category, budgets, recent). Current-state panels below (dues, loans, net worth,
    # subscriptions, lending) always reflect "now". Fall back to the current month on a
    # mistyped/bookmarked ?month=, exactly like the reports page.
    month = month or now.strftime("%Y-%m")
    try:
        y, m = int(month[:4]), int(month[5:7])
        sel = date(y, m, 1)
    except (ValueError, IndexError):
        sel = date(now.year, now.month, 1)
        month = now.strftime("%Y-%m")
    is_current = (sel.year, sel.month) == (now.year, now.month)

    this_month = svc.expenses_in_month(expenses, sel.year, sel.month)
    prev = svc.add_months(sel, -1)
    prev_month = svc.expenses_in_month(expenses, prev.year, prev.month)
    spent = svc.total(this_month)
    prev_spent = svc.total(prev_month)
    delta_pct = round(100 * (spent - prev_spent) / prev_spent) if prev_spent else None

    dues = svc.upcoming_dues(14)
    dues_total = round(sum(d["amount"] for d in dues), 2)
    loans = [ln for ln in storage.load("loans") if not ln.get("closed")]  # closed loans are history
    loan_out = round(sum(svc.loan_summary(ln)["outstanding"] for ln in loans), 2)
    loan_principal = round(sum(ln["principal"] for ln in loans), 2)
    loan_repaid_pct = (
        round(100 * (loan_principal - loan_out) / loan_principal) if loan_principal else 0
    )
    nw = svc.net_worth()
    lending = sorted(
        [rec for rec in storage.load("lending") if not rec.get("settled")],
        key=lambda x: x["date"],
        reverse=True,
    )[:5]

    cats = svc.by_key(this_month, "category")[:6]
    cat_max = cats[0][1] if cats else 1
    # Recent expenses are scoped to the selected month so "overview for each month" shows
    # that month's activity (identical to the global recent list when the month is current).
    recent = sorted(this_month, key=lambda e: e["date"], reverse=True)[:8]
    subs = [s for s in storage.load("subscriptions") if s.get("active", True)]
    subs_total = round(sum(svc.sub_monthly_cost(s) for s in subs), 2)
    subs_next = min((svc.sub_next_renewal(s) for s in subs), default=None)
    budgets = svc.budget_status(sel.year, sel.month)
    spend_trend = svc.monthly_trend(expenses, 6, ref=sel)
    nw_trend = svc.net_worth_trend(6)

    cashflow = svc.cashflow_summary(sel.year, sel.month)
    sr_trend = svc.savings_rate_trend(6, ref=sel)

    return render(
        request,
        "dashboard.html",
        month=month,
        is_current=is_current,
        cashflow=cashflow,
        sr_trend=sr_trend,
        away_days=away_days,
        away_items=away_items,
        spent=spent,
        delta_pct=delta_pct,
        dues=dues[:6],
        dues_total=dues_total,
        loan_out=loan_out,
        loans_count=len(loans),
        loan_repaid_pct=loan_repaid_pct,
        nw=nw,
        cats=cats,
        cat_max=cat_max,
        recent=recent,
        subs=subs,
        subs_total=subs_total,
        subs_next=subs_next,
        budgets=budgets,
        spend_trend=spend_trend,
        nw_trend=nw_trend,
        lending=lending,
        dues_today=[d for d in dues if (d["date"] - now).days <= 3],
    )


# ------------------------------------------------------------------ expenses


@app.get("/expenses", response_class=HTMLResponse)
def expenses_page(
    request: Request, month: str = "", category: str = "", method: str = "", q: str = ""
) -> Response:
    if r := guard(request):
        return r
    expenses = storage.load("expenses")
    month = month or svc.today().strftime("%Y-%m")
    rows = [e for e in expenses if e["date"].startswith(month)]
    if category:
        rows = [e for e in rows if e.get("category") == category]
    if method:
        rows = [e for e in rows if e.get("method") == method]
    if q:
        ql = q.lower()
        rows = [e for e in rows if ql in (e.get("description", "") + e.get("notes", "")).lower()]
    rows.sort(key=lambda e: e["date"], reverse=True)
    cards = {c["id"]: c["name"] for c in storage.load("cards")}
    return render(
        request,
        "expenses.html",
        rows=rows,
        total=svc.total(rows),
        month=month,
        f_category=category,
        f_method=method,
        f_q=q,
        card_names=cards,
        recurring=storage.load("recurring"),
    )


@app.post("/expenses/add")
def expense_add(
    request: Request,
    date_: str = Form(..., alias="date"),
    amount: float = Form(...),
    description: str = Form(...),
    category: str = Form(...),
    method: str = Form(...),
    card_id: str = Form(""),
    notes: str = Form(""),
    next_url: str = Form("/expenses"),
) -> Response:
    if r := guard(request):
        return r
    expenses = storage.load("expenses")
    expenses.append(
        {
            "id": svc.uid(),
            "date": date_,
            "amount": round(float(amount), 2),
            "description": description.strip(),
            "category": category,
            "method": method,
            "card_id": card_id or None,
            "notes": notes.strip(),
            "auto": False,
        }
    )
    storage.save("expenses", expenses)
    return back(next_url)


@app.post("/expenses/{eid}/update")
def expense_update(
    request: Request,
    eid: str,
    date_: str = Form(..., alias="date"),
    amount: float = Form(...),
    description: str = Form(...),
    category: str = Form(...),
    method: str = Form(...),
    card_id: str = Form(""),
    notes: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    expenses = storage.load("expenses")
    for e in expenses:
        if e["id"] == eid:
            e.update(
                {
                    "date": date_,
                    "amount": round(float(amount), 2),
                    "description": description.strip(),
                    "category": category,
                    "method": method,
                    "card_id": card_id or None,
                    "notes": notes.strip(),
                    "auto": False,
                }
            )
    storage.save("expenses", expenses)
    return back(f"/expenses?month={date_[:7]}")


@app.post("/expenses/{eid}/delete")
def expense_delete(request: Request, eid: str) -> Response:
    if r := guard(request):
        return r
    expenses = [e for e in storage.load("expenses") if e["id"] != eid]
    storage.save("expenses", expenses)
    return back("/expenses")


@app.post("/recurring/add")
def recurring_add(
    request: Request,
    description: str = Form(...),
    amount: float = Form(...),
    category: str = Form(...),
    method: str = Form(...),
    day_of_month: int = Form(...),
    card_id: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    rec = storage.load("recurring")
    rec.append(
        {
            "id": svc.uid(),
            "description": description.strip(),
            "amount": round(float(amount), 2),
            "category": category,
            "method": method,
            "day_of_month": int(day_of_month),
            "card_id": card_id or None,
            "active": True,
            "start_date": svc.today().strftime("%Y-%m-%d"),
            "last_logged": svc.today().strftime("%Y-%m"),
        }
    )
    storage.save("recurring", rec)
    return back("/expenses")


@app.post("/recurring/{rid}/toggle")
def recurring_toggle(request: Request, rid: str) -> Response:
    if r := guard(request):
        return r
    rec = storage.load("recurring")
    for x in rec:
        if x["id"] == rid:
            x["active"] = not x.get("active", True)
    storage.save("recurring", rec)
    return back("/expenses")


@app.post("/recurring/{rid}/delete")
def recurring_delete(request: Request, rid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("recurring", [x for x in storage.load("recurring") if x["id"] != rid])
    return back("/expenses")


# ------------------------------------------------------------------ income


@app.get("/income", response_class=HTMLResponse)
def income_page(request: Request, month: str = "", source: str = "", q: str = "") -> Response:
    if r := guard(request):
        return r
    income = storage.load("income")
    month = month or svc.today().strftime("%Y-%m")
    rows = [i for i in income if i["date"].startswith(month)]
    if source:
        rows = [i for i in rows if i.get("source") == source]
    if q:
        ql = q.lower()
        rows = [i for i in rows if ql in (i.get("source", "") + i.get("notes", "")).lower()]
    rows.sort(key=lambda i: i["date"], reverse=True)
    return render(
        request,
        "income.html",
        rows=rows,
        total=svc.total(rows),
        month=month,
        f_source=source,
        f_q=q,
        recurring_income=storage.load("recurring_income"),
    )


@app.post("/income/add")
def income_add(
    request: Request,
    date_: str = Form(..., alias="date"),
    amount: float = Form(...),
    source: str = Form(...),
    notes: str = Form(""),
    next_url: str = Form("/income"),
) -> Response:
    if r := guard(request):
        return r
    income = storage.load("income")
    income.append(
        {
            "id": svc.uid(),
            "date": date_,
            "amount": round(float(amount), 2),
            "source": source,
            "notes": notes.strip(),
            "auto": False,
        }
    )
    storage.save("income", income)
    return back(next_url)


@app.post("/income/{iid}/update")
def income_update(
    request: Request,
    iid: str,
    date_: str = Form(..., alias="date"),
    amount: float = Form(...),
    source: str = Form(...),
    notes: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    income = storage.load("income")
    for i in income:
        if i["id"] == iid:
            i.update(
                {
                    "date": date_,
                    "amount": round(float(amount), 2),
                    "source": source,
                    "notes": notes.strip(),
                    "auto": False,
                }
            )
    storage.save("income", income)
    return back(f"/income?month={date_[:7]}")


@app.post("/income/{iid}/delete")
def income_delete(request: Request, iid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("income", [i for i in storage.load("income") if i["id"] != iid])
    return back("/income")


@app.post("/recurring_income/add")
def recurring_income_add(
    request: Request,
    source: str = Form(...),
    amount: float = Form(...),
    day_of_month: int = Form(...),
    note: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    rec = storage.load("recurring_income")
    rec.append(
        {
            "id": svc.uid(),
            "source": source,
            "amount": round(float(amount), 2),
            "day_of_month": int(day_of_month),
            "note": note.strip(),
            "active": True,
            "start_date": svc.today().strftime("%Y-%m-%d"),
            # start from this month so adding a rule does not retroactively back-log
            # already-passed paydays (same behaviour as recurring expenses).
            "last_logged": svc.today().strftime("%Y-%m"),
        }
    )
    storage.save("recurring_income", rec)
    return back("/income")


@app.post("/recurring_income/{rid}/toggle")
def recurring_income_toggle(request: Request, rid: str) -> Response:
    if r := guard(request):
        return r
    rec = storage.load("recurring_income")
    for x in rec:
        if x["id"] == rid:
            x["active"] = not x.get("active", True)
    storage.save("recurring_income", rec)
    return back("/income")


@app.post("/recurring_income/{rid}/delete")
def recurring_income_delete(request: Request, rid: str) -> Response:
    if r := guard(request):
        return r
    storage.save(
        "recurring_income", [x for x in storage.load("recurring_income") if x["id"] != rid]
    )
    return back("/income")


# ------------------------------------------------------------------ loans


def _loans_render(request: Request, error: str | None = None) -> HTMLResponse:
    """Render the loans list. Closed loans still appear but are excluded from the
    outstanding total (they are history, not current debt)."""
    loans = storage.load("loans")
    items = [{"loan": ln, "s": svc.loan_summary(ln)} for ln in loans]
    total_out = round(sum(i["s"]["outstanding"] for i in items if not i["loan"].get("closed")), 2)
    return render(request, "loans.html", items=items, total_out=total_out, error=error)


@app.get("/loans", response_class=HTMLResponse)
def loans_page(request: Request) -> Response:
    if r := guard(request):
        return r
    return _loans_render(request)


@app.post("/loans/add")
def loan_add(
    request: Request,
    name: str = Form(...),
    lender: str = Form(""),
    principal: float = Form(...),
    annual_rate: float = Form(...),
    tenure_months: int = Form(...),
    start_date: str = Form(...),
    emi: str = Form(""),
    closed: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    if int(tenure_months) < 1 or float(principal) <= 0 or float(annual_rate) < 0:
        return _loans_render(
            request,
            error="Check the loan terms: principal and tenure must be positive and "
            "the interest rate cannot be negative.",
        )
    emi_override = None
    if (emi or "").strip():
        if emi.strip().startswith("-"):
            return _loans_render(request, error="EMI cannot be negative.")
        emi_override = svc.parse_amount(emi)
        if not emi_override:
            return _loans_render(
                request, error="Enter a valid EMI amount, or leave it blank to compute it."
            )
        if not svc.emi_covers_interest(float(principal), float(annual_rate), emi_override):
            return _loans_render(
                request,
                error="That EMI is too low to ever pay off this loan — "
                "it does not cover the first month's interest.",
            )
    emi_val, schedule = svc.build_schedule(
        float(principal),
        float(annual_rate),
        int(tenure_months),
        svc.parse_date(start_date),
        emi_override,
    )
    is_closed = bool(closed)
    if is_closed:  # historical loan — mark every EMI paid at its own due date, log no expenses
        for p in schedule:
            p["paid"] = True
            p["paid_date"] = p["due_date"]
    loans = storage.load("loans")
    loans.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "lender": lender.strip(),
            "principal": round(float(principal), 2),
            "annual_rate": float(annual_rate),
            "tenure_months": int(tenure_months),
            "emi": emi_val,
            "start_date": start_date,
            "schedule": schedule,
            "closed": is_closed,
        }
    )
    storage.save("loans", loans)
    return back("/loans")


@app.get("/loans/{lid}", response_class=HTMLResponse)
def loan_detail(request: Request, lid: str) -> Response:
    if r := guard(request):
        return r
    loan = next((ln for ln in storage.load("loans") if ln["id"] == lid), None)
    if not loan:
        return back("/loans")
    return render(request, "loan_detail.html", loan=loan, s=svc.loan_summary(loan))


@app.post("/loans/{lid}/pay/{n}")
def loan_pay(request: Request, lid: str, n: int, log_expense: str = Form("")) -> Response:
    if r := guard(request):
        return r
    loans = storage.load("loans")
    for ln in loans:
        if ln["id"] == lid:
            for p in ln["schedule"]:
                if p["n"] == n and not p["paid"]:
                    p["paid"] = True
                    p["paid_date"] = svc.today().strftime("%Y-%m-%d")
                    if log_expense:
                        expenses = storage.load("expenses")
                        # the expense belongs to the EMI's due month, not the day it was
                        # marked paid — otherwise catching up old EMIs floods this month.
                        # amount is interest+principal (row_payment) so a balloon/early-clear
                        # last row logs its true outflow, not the nominal fixed EMI
                        amt = svc.row_payment(p)
                        expenses.append(
                            {
                                "id": svc.uid(),
                                "date": p["due_date"],
                                "amount": amt,
                                "description": f"{ln['name']} EMI #{n}",
                                "category": "Housing" if "home" in ln["name"].lower() else "Other",
                                "method": "Bank",
                                "card_id": None,
                                "notes": "",
                                "auto": True,
                            }
                        )
                        storage.save("expenses", expenses)
    storage.save("loans", loans)
    return back(f"/loans/{lid}")


@app.post("/loans/{lid}/unpay/{n}")
def loan_unpay(request: Request, lid: str, n: int) -> Response:
    if r := guard(request):
        return r
    loans = storage.load("loans")
    for ln in loans:
        if ln["id"] == lid:
            for p in ln["schedule"]:
                if p["n"] == n:
                    p["paid"] = False
                    p["paid_date"] = None
    storage.save("loans", loans)
    return back(f"/loans/{lid}")


@app.post("/loans/{lid}/mark_paid_through")
def loan_mark_paid_through(request: Request, lid: str, through_date: str = Form(...)) -> Response:
    """Back-fill an old loan: mark every EMI due on or before `through_date` as paid,
    dated at its own due date, logging NO expenses (so history does not hit this month)."""
    if r := guard(request):
        return r
    cutoff = svc.parse_date(through_date)
    loans = storage.load("loans")
    for ln in loans:
        if ln["id"] == lid:
            for p in ln["schedule"]:
                if not p["paid"] and svc.parse_date(p["due_date"]) <= cutoff:
                    p["paid"] = True
                    p["paid_date"] = p["due_date"]
    storage.save("loans", loans)
    return back(f"/loans/{lid}")


@app.post("/loans/{lid}/close")
def loan_close(request: Request, lid: str) -> Response:
    """Toggle a loan's closed/historical flag."""
    if r := guard(request):
        return r
    loans = storage.load("loans")
    for ln in loans:
        if ln["id"] == lid:
            ln["closed"] = not ln.get("closed", False)
    storage.save("loans", loans)
    return back(f"/loans/{lid}")


@app.post("/loans/{lid}/delete")
def loan_delete(request: Request, lid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("loans", [ln for ln in storage.load("loans") if ln["id"] != lid])
    return back("/loans")


# ------------------------------------------------------------------ credit cards


@app.get("/cards", response_class=HTMLResponse)
def cards_page(request: Request) -> Response:
    if r := guard(request):
        return r
    expenses = storage.load("expenses")
    items = [
        {
            "card": c,
            "st": svc.card_status(c, expenses),
            "spark": [t["total"] for t in svc.monthly_trend_by(expenses, 6, "card_id", c["id"])],
        }
        for c in storage.load("cards")
    ]
    return render(request, "cards.html", items=items)


@app.post("/cards/add")
def card_add(
    request: Request,
    name: str = Form(...),
    bank: str = Form(""),
    limit: float = Form(...),
    billing_day: int = Form(...),
    due_day: int = Form(...),
) -> Response:
    if r := guard(request):
        return r
    cards = storage.load("cards")
    cards.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "bank": bank.strip(),
            "limit": round(float(limit), 2),
            "billing_day": int(billing_day),
            "due_day": int(due_day),
            "payments": [],
        }
    )
    storage.save("cards", cards)
    return back("/cards")


@app.post("/cards/{cid}/paybill")
def card_pay(
    request: Request, cid: str, amount: float = Form(...), log_expense: str = Form("")
) -> Response:
    if r := guard(request):
        return r
    amt = round(float(amount), 2)
    today_s = svc.today().strftime("%Y-%m-%d")
    cards = storage.load("cards")
    for c in cards:
        if c["id"] == cid:
            st = svc.card_status(c, storage.load("expenses"))
            c.setdefault("payments", []).append(
                {
                    "statement": st["stmt_key"],
                    "amount": amt,
                    "date": today_s,
                }
            )
            if log_expense and amt > 0:
                # A bill payment is a bank outflow that SETTLES the card, not a card
                # purchase — so it is logged with card_id=None. Tagging it to the card
                # would roll it into the next statement (card_status sums card_id rows)
                # and double-count. Dated to the payment day so it lands in the current
                # month's spending, which is what "log expense" is for.
                expenses = storage.load("expenses")
                expenses.append(
                    {
                        "id": svc.uid(),
                        "date": today_s,
                        "amount": amt,
                        "description": f"{c['name']} bill payment",
                        "category": "Other",
                        "method": "Bank",
                        "card_id": None,
                        "notes": "card bill payment",
                        "auto": True,
                        "card_payment_id": c["id"],
                    }
                )
                storage.save("expenses", expenses)
    storage.save("cards", cards)
    return back("/cards")


@app.post("/cards/{cid}/delete")
def card_delete(request: Request, cid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("cards", [c for c in storage.load("cards") if c["id"] != cid])
    return back("/cards")


# ------------------------------------------------------------------ subscriptions


@app.get("/subscriptions", response_class=HTMLResponse)
def subs_page(request: Request) -> Response:
    if r := guard(request):
        return r
    subs = storage.load("subscriptions")
    expenses = storage.load("expenses")
    items = []
    for s in subs:
        items.append(
            {
                "sub": s,
                "next": svc.sub_next_renewal(s) if s.get("active", True) else None,
                "hike": svc.sub_price_hike(s),
                "annual": svc.sub_annual_cost(s),
                "monthly": svc.sub_monthly_cost(s),
                "yearly": svc.sub_is_yearly(s),
                "spark": [
                    t["total"]
                    for t in svc.monthly_trend_by(expenses, 6, "subscription_id", s["id"])
                ],
            }
        )
    active = [s for s in subs if s.get("active", True)]
    # Totals mix monthly and yearly plans, so sum each plan's monthly-equivalent and its
    # true annual cost rather than assuming annual = monthly * 12.
    monthly = round(sum(svc.sub_monthly_cost(s) for s in active), 2)
    annual = round(sum(svc.sub_annual_cost(s) for s in active), 2)
    return render(
        request,
        "subscriptions.html",
        items=items,
        monthly=monthly,
        annual=annual,
        active_count=len(active),
    )


@app.post("/subscriptions/add")
def sub_add(
    request: Request,
    name: str = Form(...),
    amount: float = Form(...),
    renewal_day: int = Form(...),
    cycle: str = Form("monthly"),
    renewal_month: int = Form(0),
    method: str = Form("Card"),
    card_id: str = Form(""),
    auto_log: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    subs = storage.load("subscriptions")
    today_s = svc.today().strftime("%Y-%m-%d")
    # Yearly plans bill once a year in `renewal_month`; monthly plans ignore it. An
    # out-of-range month (e.g. a blank field) falls back to the month it is added in.
    is_yearly = cycle == "yearly"
    rmonth = int(renewal_month) if is_yearly else 0
    if is_yearly and not (1 <= rmonth <= 12):
        rmonth = svc.today().month
    subs.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "amount": round(float(amount), 2),
            "renewal_day": int(renewal_day),
            "cycle": "yearly" if is_yearly else "monthly",
            "renewal_month": rmonth,
            "method": method,
            "card_id": card_id or None,
            "active": True,
            "auto_log": bool(auto_log),
            "start_date": today_s,
            "last_logged": svc.today().strftime("%Y-%m"),
            "price_history": [{"date": today_s, "amount": round(float(amount), 2)}],
        }
    )
    storage.save("subscriptions", subs)
    return back("/subscriptions")


@app.post("/subscriptions/{sid}/price")
def sub_price(request: Request, sid: str, amount: float = Form(...)) -> Response:
    if r := guard(request):
        return r
    subs = storage.load("subscriptions")
    for s in subs:
        if s["id"] == sid and round(float(amount), 2) != s["amount"]:
            s["amount"] = round(float(amount), 2)
            s.setdefault("price_history", []).append(
                {"date": svc.today().strftime("%Y-%m-%d"), "amount": s["amount"]}
            )
    storage.save("subscriptions", subs)
    return back("/subscriptions")


@app.post("/subscriptions/{sid}/toggle")
def sub_toggle(request: Request, sid: str) -> Response:
    if r := guard(request):
        return r
    subs = storage.load("subscriptions")
    for s in subs:
        if s["id"] == sid:
            s["active"] = not s.get("active", True)
    storage.save("subscriptions", subs)
    return back("/subscriptions")


@app.post("/subscriptions/{sid}/delete")
def sub_delete(request: Request, sid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("subscriptions", [s for s in storage.load("subscriptions") if s["id"] != sid])
    return back("/subscriptions")


# ------------------------------------------------------------------ budgets


@app.get("/budgets", response_class=HTMLResponse)
def budgets_page(request: Request) -> Response:
    if r := guard(request):
        return r
    now = svc.today()
    return render(
        request,
        "budgets.html",
        statuses=svc.budget_status(now.year, now.month),
        budgets=storage.load("budgets"),
        month_h=now.strftime("%B %Y"),
    )


@app.post("/budgets/set")
def budget_set(
    request: Request, category: str = Form(...), monthly_limit: float = Form(...)
) -> Response:
    if r := guard(request):
        return r
    budgets = storage.load("budgets")
    for b in budgets:
        if b["category"] == category:
            b["monthly_limit"] = round(float(monthly_limit), 2)
            break
    else:
        budgets.append({"category": category, "monthly_limit": round(float(monthly_limit), 2)})
    storage.save("budgets", budgets)
    return back("/budgets")


@app.post("/budgets/delete")
def budget_delete(request: Request, category: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    storage.save("budgets", [b for b in storage.load("budgets") if b["category"] != category])
    return back("/budgets")


# -------------------------------------------------------- wealth (goals + assets + net worth)


@app.get("/wealth", response_class=HTMLResponse)
def wealth_page(request: Request) -> Response:
    if r := guard(request):
        return r
    goals = storage.load("goals")
    for g in goals:
        g["pct"] = min(round(100 * g["saved"] / g["target"]) if g["target"] else 0, 100)
    return render(
        request,
        "wealth.html",
        goals=goals,
        assets=storage.load("assets"),
        accounts=storage.load("accounts"),
        account_types=ACCOUNT_TYPES,
        ef=svc.emergency_fund_status(),
        nw=svc.net_worth(),
        nw_trend=svc.net_worth_trend(6),
    )


@app.post("/goals/add")
def goal_add(
    request: Request, name: str = Form(...), target: float = Form(...), deadline: str = Form("")
) -> Response:
    if r := guard(request):
        return r
    goals = storage.load("goals")
    goals.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "target": round(float(target), 2),
            "saved": 0.0,
            "deadline": deadline,
        }
    )
    storage.save("goals", goals)
    return back("/wealth")


@app.post("/goals/{gid}/contribute")
def goal_contribute(request: Request, gid: str, amount: float = Form(...)) -> Response:
    if r := guard(request):
        return r
    goals = storage.load("goals")
    for g in goals:
        if g["id"] == gid:
            g["saved"] = round(g["saved"] + float(amount), 2)
    storage.save("goals", goals)
    return back("/wealth")


@app.post("/goals/{gid}/delete")
def goal_delete(request: Request, gid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("goals", [g for g in storage.load("goals") if g["id"] != gid])
    return back("/wealth")


@app.post("/assets/add")
def asset_add(request: Request, name: str = Form(...), value: float = Form(...)) -> Response:
    if r := guard(request):
        return r
    assets = storage.load("assets")
    stamp = svc.today().strftime("%Y-%m-%d")
    val = round(float(value), 2)
    assets.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "value": val,
            "updated": stamp,
            "value_history": [{"date": stamp, "value": val}],
        }
    )
    storage.save("assets", assets)
    return back("/wealth")


@app.post("/assets/{aid}/update")
def asset_update(request: Request, aid: str, value: float = Form(...)) -> Response:
    if r := guard(request):
        return r
    assets = storage.load("assets")
    stamp = svc.today().strftime("%Y-%m-%d")
    val = round(float(value), 2)
    for a in assets:
        if a["id"] == aid:
            # lazily seed history with the prior value so the trend keeps a point for it
            hist = a.get("value_history")
            if hist is None:
                hist = [{"date": a.get("updated", stamp), "value": a.get("value", val)}]
            if hist and hist[-1]["date"] == stamp:
                hist[-1]["value"] = val  # same-day edit: overwrite today's point
            else:
                hist.append({"date": stamp, "value": val})
            a["value"] = val
            a["updated"] = stamp
            a["value_history"] = hist
    storage.save("assets", assets)
    return back("/wealth")


@app.post("/assets/{aid}/delete")
def asset_delete(request: Request, aid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("assets", [a for a in storage.load("assets") if a["id"] != aid])
    return back("/wealth")


# ------------------------------------------------------------------ accounts
# Manually-maintained balances (hard boundary R4: expenses never auto-debit an account).
# Mirrors the asset routes but keyed on `balance`, with a dated value_history so balances
# feed net_worth_trend via svc.asset_value_at(record, ref, "balance").


@app.post("/accounts/add")
def account_add(
    request: Request,
    name: str = Form(...),
    type: str = Form("Savings"),
    institution: str = Form(""),
    balance: float = Form(...),
) -> Response:
    if r := guard(request):
        return r
    accounts = storage.load("accounts")
    stamp = svc.today().strftime("%Y-%m-%d")
    bal = round(float(balance), 2)
    accounts.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "type": type if type in ACCOUNT_TYPES else "Savings",
            "institution": institution.strip(),
            "balance": bal,
            "updated": stamp,
            "value_history": [{"date": stamp, "balance": bal}],
        }
    )
    storage.save("accounts", accounts)
    return back("/wealth")


@app.post("/accounts/{aid}/update")
def account_update(request: Request, aid: str, balance: float = Form(...)) -> Response:
    if r := guard(request):
        return r
    accounts = storage.load("accounts")
    stamp = svc.today().strftime("%Y-%m-%d")
    bal = round(float(balance), 2)
    for a in accounts:
        if a["id"] == aid:
            # lazily seed history with the prior balance so the trend keeps a point for it
            hist = a.get("value_history")
            if hist is None:
                hist = [{"date": a.get("updated", stamp), "balance": a.get("balance", bal)}]
            if hist and hist[-1]["date"] == stamp:
                hist[-1]["balance"] = bal  # same-day edit: overwrite today's point
            else:
                hist.append({"date": stamp, "balance": bal})
            a["balance"] = bal
            a["updated"] = stamp
            a["value_history"] = hist
    storage.save("accounts", accounts)
    return back("/wealth")


@app.post("/accounts/{aid}/delete")
def account_delete(request: Request, aid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("accounts", [a for a in storage.load("accounts") if a["id"] != aid])
    return back("/wealth")


# ------------------------------------------------------------------ lending


@app.get("/lending", response_class=HTMLResponse)
def lending_page(request: Request) -> Response:
    if r := guard(request):
        return r
    rows = storage.load("lending")
    lent = round(
        sum(x["amount"] for x in rows if x["direction"] == "lent" and not x.get("settled")), 2
    )
    borrowed = round(
        sum(x["amount"] for x in rows if x["direction"] == "borrowed" and not x.get("settled")), 2
    )
    rows.sort(key=lambda x: (x.get("settled", False), x["date"]), reverse=False)
    return render(request, "lending.html", rows=rows, lent=lent, borrowed=borrowed)


@app.post("/lending/add")
def lending_add(
    request: Request,
    person: str = Form(...),
    direction: str = Form(...),
    amount: float = Form(...),
    date_: str = Form(..., alias="date"),
    note: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    rows = storage.load("lending")
    rows.append(
        {
            "id": svc.uid(),
            "person": person.strip(),
            "direction": direction,
            "amount": round(float(amount), 2),
            "date": date_,
            "note": note.strip(),
            "settled": False,
            "settled_date": None,
        }
    )
    storage.save("lending", rows)
    return back("/lending")


@app.post("/lending/{lid}/settle")
def lending_settle(request: Request, lid: str) -> Response:
    if r := guard(request):
        return r
    rows = storage.load("lending")
    for x in rows:
        if x["id"] == lid:
            x["settled"] = not x.get("settled", False)
            x["settled_date"] = svc.today().strftime("%Y-%m-%d") if x["settled"] else None
    storage.save("lending", rows)
    return back("/lending")


@app.post("/lending/{lid}/delete")
def lending_delete(request: Request, lid: str) -> Response:
    if r := guard(request):
        return r
    storage.save("lending", [x for x in storage.load("lending") if x["id"] != lid])
    return back("/lending")


# ------------------------------------------------------------------ chits


def _upsert_by_id(rows: list[dict], rec: dict) -> None:
    for idx, r in enumerate(rows):
        if r.get("id") == rec["id"]:
            rows[idx] = rec
            return
    rows.append(rec)


def _remove_by_id(rows: list[dict], rid: str) -> None:
    rows[:] = [r for r in rows if r.get("id") != rid]


def _apply_chit_mirror(chit: dict, entry: dict, expenses: list[dict], income: list[dict]) -> None:
    """Single owner of the chit<->ledger link (lesson L3). Every record/edit/clear path
    runs through here, so a chit entry and its mirrored expense/income never drift: a
    payment (paid > 0) upserts one tagged expense, a payout (payout > 0) upserts one
    tagged income, and clearing either to 0 removes the mirrored row."""
    eid = entry.get("expense_id")
    if entry.get("paid", 0) > 0:
        rec = svc.build_chit_expense(chit, entry, eid or svc.uid())
        entry["expense_id"] = rec["id"]
        _upsert_by_id(expenses, rec)
    elif eid:
        _remove_by_id(expenses, eid)
        entry["expense_id"] = None

    iid = entry.get("income_id")
    if entry.get("payout", 0) > 0:
        rec = svc.build_chit_income(chit, entry, iid or svc.uid())
        entry["income_id"] = rec["id"]
        _upsert_by_id(income, rec)
    elif iid:
        _remove_by_id(income, iid)
        entry["income_id"] = None


@app.get("/chits", response_class=HTMLResponse)
def chits_page(request: Request) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    summaries = [{"chit": c, "s": svc.chit_summary(c)} for c in chits]
    active = [x for x in summaries if not x["s"]["completed"]]
    return render(
        request,
        "chits.html",
        summaries=summaries,
        contributed=round(sum(x["s"]["contributed"] for x in summaries), 2),
        received=round(sum(x["s"]["received"] for x in summaries), 2),
        net=round(sum(x["s"]["net"] for x in active), 2),
        active_count=len(active),
    )


@app.post("/chits/add")
def chit_add(
    request: Request,
    name: str = Form(...),
    organizer: str = Form(""),
    total_value: float = Form(...),
    months: int = Form(...),
    installment: float = Form(...),
    start_month: str = Form(...),
) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    chits.append(
        {
            "id": svc.uid(),
            "name": name.strip(),
            "organizer": organizer.strip(),
            "total_value": round(float(total_value), 2),
            "months": int(months),
            "installment": round(float(installment), 2),
            "start_month": start_month[:7],
            "completed": False,
            "entries": [],
        }
    )
    storage.save("chits", chits)
    return back("/chits")


@app.get("/chits/{cid}", response_class=HTMLResponse)
def chit_detail(request: Request, cid: str) -> Response:
    if r := guard(request):
        return r
    chit = next((c for c in storage.load("chits") if c["id"] == cid), None)
    if not chit:
        return back("/chits")
    by_month = {e.get("month"): e for e in chit.get("entries", [])}
    schedule = [
        {"n": idx, "month": mth, "entry": by_month.get(mth)}
        for idx, mth in enumerate(svc.chit_schedule_months(chit), start=1)
    ]
    return render(
        request, "chit_detail.html", chit=chit, s=svc.chit_summary(chit), schedule=schedule
    )


@app.post("/chits/{cid}/entry")
def chit_entry(
    request: Request,
    cid: str,
    month: str = Form(...),
    paid: float = Form(0.0),
    payout: float = Form(0.0),
    date_: str = Form("", alias="date"),
    notes: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    expenses = storage.load("expenses")
    income = storage.load("income")
    mth = month[:7]
    for chit in chits:
        if chit["id"] != cid:
            continue
        entries = chit.setdefault("entries", [])
        entry = next((e for e in entries if e.get("month") == mth), None)
        if entry is None:
            entry = {"id": svc.uid(), "month": mth, "expense_id": None, "income_id": None}
            entries.append(entry)
        entry["paid"] = round(float(paid), 2)
        entry["payout"] = round(float(payout), 2)
        entry["date"] = date_[:10] or f"{mth}-01"
        entry["notes"] = notes.strip()
        _apply_chit_mirror(chit, entry, expenses, income)
        # an entry with no money recorded (e.g. cleared to zero) is not a "recorded month":
        # drop it so progress and the next-month suggestion stay accurate. Its mirrored
        # expense/income was already removed by _apply_chit_mirror above.
        chit["entries"] = [e for e in entries if e.get("paid") or e.get("payout")]
    storage.save("chits", chits)
    storage.save("expenses", expenses)
    storage.save("income", income)
    return back(f"/chits/{cid}")


@app.post("/chits/{cid}/entry/{month}/delete")
def chit_entry_delete(request: Request, cid: str, month: str) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    expenses = storage.load("expenses")
    income = storage.load("income")
    mth = month[:7]
    for chit in chits:
        if chit["id"] != cid:
            continue
        remaining = []
        for e in chit.get("entries", []):
            if e.get("month") == mth:
                if e.get("expense_id"):
                    _remove_by_id(expenses, e["expense_id"])
                if e.get("income_id"):
                    _remove_by_id(income, e["income_id"])
            else:
                remaining.append(e)
        chit["entries"] = remaining
    storage.save("chits", chits)
    storage.save("expenses", expenses)
    storage.save("income", income)
    return back(f"/chits/{cid}")


@app.post("/chits/{cid}/complete")
def chit_complete(request: Request, cid: str) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    for chit in chits:
        if chit["id"] == cid:
            chit["completed"] = not chit.get("completed", False)
    storage.save("chits", chits)
    return back(f"/chits/{cid}")


@app.post("/chits/{cid}/delete")
def chit_delete(request: Request, cid: str) -> Response:
    if r := guard(request):
        return r
    chits = storage.load("chits")
    chit = next((c for c in chits if c["id"] == cid), None)
    if chit:
        eids = {e.get("expense_id") for e in chit.get("entries", []) if e.get("expense_id")}
        iids = {e.get("income_id") for e in chit.get("entries", []) if e.get("income_id")}
        if eids:
            storage.save(
                "expenses", [e for e in storage.load("expenses") if e.get("id") not in eids]
            )
        if iids:
            storage.save("income", [i for i in storage.load("income") if i.get("id") not in iids])
    storage.save("chits", [c for c in chits if c["id"] != cid])
    return back("/chits")


# ------------------------------------------------------------------ calendar


@app.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, year: int = 0, month: int = 0) -> Response:
    if r := guard(request):
        return r
    now = svc.today()
    year = year or now.year
    month = month or now.month
    try:  # tolerate an out-of-range ?year=/?month= — fall back to the current month
        date(year, month, 1)
    except (ValueError, OverflowError):
        year, month = now.year, now.month
    events = svc.calendar_events(year, month)
    paydays = svc.calendar_paydays(year, month)
    weeks = pycal.Calendar(firstweekday=0).monthdayscalendar(year, month)
    month_total = round(sum(e["amount"] for evs in events.values() for e in evs), 2)
    paydays_total = round(sum(e["amount"] for evs in paydays.values() for e in evs), 2)
    prev = svc.add_months(date(year, month, 1), -1)
    nxt = svc.add_months(date(year, month, 1), 1)
    return render(
        request,
        "calendar.html",
        year=year,
        month=month,
        weeks=weeks,
        events=events,
        paydays=paydays,
        month_h=date(year, month, 1).strftime("%B %Y"),
        month_total=month_total,
        paydays_total=paydays_total,
        net_total=round(paydays_total - month_total, 2),
        prev=prev,
        nxt=nxt,
        now=now,
    )


# ------------------------------------------------------------------ reports


@app.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request, month: str = "") -> Response:
    if r := guard(request):
        return r
    expenses = storage.load("expenses")
    now = svc.today()
    month = month or now.strftime("%Y-%m")
    try:  # tolerate a bookmarked/mistyped ?month= — fall back to the current month
        y, m = int(month[:4]), int(month[5:7])
        date(y, m, 1)
    except (ValueError, IndexError):
        y, m = now.year, now.month
        month = now.strftime("%Y-%m")
    rows = svc.expenses_in_month(expenses, y, m)

    trend = svc.monthly_trend(expenses, 12)
    trend_max = max((t["total"] for t in trend), default=1) or 1
    cats = svc.by_key(rows, "category")
    cat_max = cats[0][1] if cats else 1
    cat_spark = {
        c[0]: [t["total"] for t in svc.monthly_trend_by(expenses, 6, "category", c[0])]
        for c in cats
    }
    methods = svc.by_key(rows, "method")
    by_card = svc.expenses_by_card(rows, storage.load("cards"))

    year_rows = [e for e in expenses if e["date"].startswith(str(y))]
    year_total = svc.total(year_rows)
    year_cats = svc.by_key(year_rows, "category")
    subs = [s for s in storage.load("subscriptions") if s.get("active", True)]
    subs_annual = round(sum(svc.sub_annual_cost(s) for s in subs), 2)
    loans = [{"loan": ln, "s": svc.loan_summary(ln)} for ln in storage.load("loans")]
    avg_6 = round(sum(t["total"] for t in trend[-6:]) / 6, 2) if trend else 0

    # savings-rate trend: signed, may have None months (no income) -> gaps, not zeros.
    sr_trend = svc.savings_rate_trend(12)
    sr_rates = [t["rate"] for t in sr_trend if t["rate"] is not None]
    sr_avg = round(sum(sr_rates) / len(sr_rates)) if sr_rates else None
    # symmetric axis, floored at 20 so a single small rate still draws a visible bar
    sr_scale = max([20, *(abs(r) for r in sr_rates)])

    return render(
        request,
        "reports.html",
        month=month,
        month_h=date(y, m, 1).strftime("%B %Y"),
        rows_total=svc.total(rows),
        count=len(rows),
        trend=trend,
        trend_max=trend_max,
        cats=cats,
        cat_max=cat_max,
        cat_spark=cat_spark,
        methods=methods,
        by_card=by_card,
        year=y,
        year_total=year_total,
        year_cats=year_cats[:10],
        subs_annual=subs_annual,
        loans=loans,
        avg_6=avg_6,
        sr_trend=sr_trend,
        sr_avg=sr_avg,
        sr_scale=sr_scale,
        trend_json=json.dumps(trend),
    )


@app.get("/export/expenses.csv")
def export_expenses(request: Request, month: str = "") -> Response:
    if r := guard(request):
        return r
    rows = storage.load("expenses")
    if month:
        rows = [e for e in rows if e["date"].startswith(month)]
    filename = f"expenses{('-' + month) if month else ''}.csv"
    return PlainTextResponse(
        svc.expenses_to_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ------------------------------------------------------------------ CSV import


MAX_IMPORT_BYTES = 5 * 1024 * 1024  # a bank CSV is tiny; cap to avoid a local memory DoS


def _import_tmp_path(request: Request) -> str:
    # Per-session staging file so two tabs (or a re-submit) never overwrite each
    # other's parsed rows. The session token is URL-safe base64, safe as a filename.
    token = request.cookies.get("session") or "anon"
    safe = "".join(c for c in token if c.isalnum() or c in "-_")[:64] or "anon"
    return os.path.join(storage.DATA_DIR, f"tmp_import_{safe}.json")


@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request) -> Response:
    if r := guard(request):
        return r
    return render(
        request,
        "import.html",
        stage="upload",
        headers=[],
        preview=[],
        count=0,
        banks=pdfimport.BANKS,
    )


@app.post("/import/preview", response_class=HTMLResponse)
async def import_preview(request: Request, file: UploadFile = File(...)) -> Response:
    if r := guard(request):
        return r
    data = await file.read()
    if len(data) > MAX_IMPORT_BYTES:
        return render(
            request,
            "import.html",
            stage="upload",
            headers=[],
            preview=[],
            count=0,
            error="That file is too large (max 5 MB). Export a single statement and try again.",
        )
    headers, rows = svc.read_csv_bytes(data)
    if not headers:
        return render(
            request,
            "import.html",
            stage="upload",
            headers=[],
            preview=[],
            count=0,
            error="Could not read that file. Export a CSV from your bank and try again.",
        )
    with open(_import_tmp_path(request), "w", encoding="utf-8") as f:
        json.dump({"headers": headers, "rows": rows}, f)
    return render(
        request, "import.html", stage="map", headers=headers, preview=rows[:5], count=len(rows)
    )


@app.post("/import/commit", response_class=HTMLResponse)
def import_commit(
    request: Request,
    col_date: int = Form(...),
    col_desc: int = Form(...),
    col_amount: int = Form(...),
    default_category: str = Form("Other"),
    default_method: str = Form("UPI"),
) -> Response:
    if r := guard(request):
        return r
    tmp_path = _import_tmp_path(request)
    try:
        with open(tmp_path, encoding="utf-8") as f:
            payload = json.load(f)
    except FileNotFoundError:
        return back("/import")
    width = len(payload.get("headers", []))
    if not all(0 <= c < width for c in (col_date, col_desc, col_amount)):
        # a negative index is a valid Python index that would silently map the wrong
        # column; reject rather than import garbage.
        return render(
            request,
            "import.html",
            stage="map",
            headers=payload.get("headers", []),
            preview=payload.get("rows", [])[:5],
            count=len(payload.get("rows", [])),
            error="Pick a valid column for date, description, and amount.",
        )
    expenses = storage.load("expenses")
    existing = {svc.dedupe_key(e) for e in expenses}
    added, skipped_dup, skipped_bad = 0, 0, 0
    for row in payload["rows"]:
        try:
            d = svc.parse_any_date(row[col_date])
            amt = svc.parse_amount(row[col_amount])
            desc = row[col_desc].strip()
        except IndexError:
            skipped_bad += 1
            continue
        if not d or amt is None or not desc:
            skipped_bad += 1
            continue
        e = {
            "id": svc.uid(),
            "date": d.strftime("%Y-%m-%d"),
            "amount": amt,
            "description": desc,
            "category": default_category,
            "method": default_method,
            "card_id": None,
            "notes": "imported",
            "auto": False,
        }
        if svc.dedupe_key(e) in existing:
            skipped_dup += 1
            continue
        existing.add(svc.dedupe_key(e))
        expenses.append(e)
        added += 1
    storage.save("expenses", expenses)
    os.remove(tmp_path)
    return render(
        request,
        "import.html",
        stage="done",
        headers=[],
        preview=[],
        count=0,
        added=added,
        added_income=0,
        skipped_dup=skipped_dup,
        skipped_bad=skipped_bad,
    )


# ------------------------------------------------------------- PDF statement import


def _pdf_upload_error(request: Request, msg: str) -> HTMLResponse:
    return render(
        request,
        "import.html",
        stage="upload",
        headers=[],
        preview=[],
        count=0,
        banks=pdfimport.BANKS,
        error=msg,
    )


@app.post("/import/pdf/preview", response_class=HTMLResponse)
async def import_pdf_preview(
    request: Request,
    file: UploadFile = File(...),
    bank: str = Form(...),
    password: str = Form(""),
) -> Response:
    if r := guard(request):
        return r
    data = await file.read()
    if len(data) > MAX_IMPORT_BYTES:
        return _pdf_upload_error(
            request, "That PDF is too large (max 5 MB). Export a single statement and try again."
        )
    settings = storage.load("settings")
    categories = settings.get("categories", DEFAULT_CATEGORIES)
    sources = settings.get("income_sources", DEFAULT_SOURCES)
    try:
        if bank == pdfimport.BANK_GENERIC:
            # No validated profile: fall back to the CSV-style column-map step, then the
            # same review grid. The password is used only here and never written to tmp.
            headers, table_rows = pdfimport.generic_table_rows(data, password)
            if not headers:
                return _pdf_upload_error(
                    request,
                    "No table was found in that PDF. If it is a scanned image it cannot be "
                    "imported; otherwise try a specific bank profile.",
                )
            with open(_import_tmp_path(request), "w", encoding="utf-8") as f:
                json.dump({"kind": "pdf_generic", "headers": headers, "rows": table_rows}, f)
            return render(
                request,
                "import.html",
                stage="map",
                headers=headers,
                preview=table_rows[:5],
                count=len(table_rows),
                pdf=True,
                map_action="/import/pdf/map",
            )
        result = pdfimport.extract(data, bank, password)
    except pdfimport.PdfImportError as exc:
        return _pdf_upload_error(request, str(exc))

    rows = pdfimport.apply_suggestions(result.rows, categories, sources)
    # The password is deliberately NOT part of what we persist (plan D3 / lesson L10).
    with open(_import_tmp_path(request), "w", encoding="utf-8") as f:
        json.dump({"kind": "pdf", "rows": rows, "raw_text": result.raw_text}, f)
    return render(
        request,
        "import.html",
        stage="grid",
        rows=rows,
        count=len(rows),
        raw_text=result.raw_text,
        warnings=result.warnings,
    )


@app.post("/import/pdf/map", response_class=HTMLResponse)
def import_pdf_map(
    request: Request,
    col_date: int = Form(...),
    col_desc: int = Form(...),
    col_amount: int = Form(...),
) -> Response:
    if r := guard(request):
        return r
    tmp_path = _import_tmp_path(request)
    try:
        with open(tmp_path, encoding="utf-8") as f:
            payload = json.load(f)
    except FileNotFoundError:
        return back("/import")
    if payload.get("kind") != "pdf_generic":
        return back("/import")
    headers = payload.get("headers", [])
    rows = payload.get("rows", [])
    if not all(0 <= c < len(headers) for c in (col_date, col_desc, col_amount)):
        return render(
            request,
            "import.html",
            stage="map",
            headers=headers,
            preview=rows[:5],
            count=len(rows),
            pdf=True,
            map_action="/import/pdf/map",
            error="Pick a valid column for date, description, and amount.",
        )
    settings = storage.load("settings")
    categories = settings.get("categories", DEFAULT_CATEGORIES)
    sources = settings.get("income_sources", DEFAULT_SOURCES)
    draft = pdfimport.rows_from_mapped(rows, col_date, col_desc, col_amount)
    draft = pdfimport.apply_suggestions(draft, categories, sources)
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"kind": "pdf", "rows": draft, "raw_text": ""}, f)
    return render(
        request,
        "import.html",
        stage="grid",
        rows=draft,
        count=len(draft),
        raw_text="",
        warnings=[] if draft else ["No rows could be read from the columns you picked."],
    )


@app.post("/import/pdf/commit", response_class=HTMLResponse)
def import_pdf_commit(
    request: Request,
    dates: list[str] = Form([], alias="date"),
    descriptions: list[str] = Form([], alias="description"),
    amounts: list[str] = Form([], alias="amount"),
    directions: list[str] = Form([], alias="direction"),
    categories: list[str] = Form([], alias="category"),
    sources: list[str] = Form([], alias="source"),
    excludes: list[str] = Form([], alias="exclude"),
) -> Response:
    if r := guard(request):
        return r
    n = len(dates)
    # Every per-row array must line up; a mismatch means a malformed submit, not data.
    if not (
        len(descriptions)
        == len(amounts)
        == len(directions)
        == len(categories)
        == len(sources)
        == len(excludes)
        == n
    ):
        return back("/import")
    expenses = storage.load("expenses")
    income = storage.load("income")
    exp_keys = {svc.dedupe_key(e) for e in expenses}
    inc_keys = {svc.income_dedupe_key(i) for i in income}
    added_exp = added_inc = skipped_dup = skipped_bad = 0
    for idx in range(n):
        if excludes[idx] == "1":
            continue
        d = svc.parse_any_date(dates[idx])
        amt = svc.parse_amount(amounts[idx])
        desc = descriptions[idx].strip()
        # `not amt` also rejects a zero/blank amount (parse_amount returns None or 0.0),
        # so a 0.00 row is counted unreadable rather than saved as a zero transaction.
        if not d or not amt or not desc:
            skipped_bad += 1
            continue
        ds = d.strftime("%Y-%m-%d")
        if directions[idx] == "credit":
            rec = {
                "id": svc.uid(),
                "date": ds,
                "amount": amt,
                "source": sources[idx] or "Other",
                "notes": desc,
                "auto": False,
            }
            key = svc.income_dedupe_key(rec)
            if key in inc_keys:
                skipped_dup += 1
                continue
            inc_keys.add(key)
            income.append(rec)
            added_inc += 1
        else:
            rec = {
                "id": svc.uid(),
                "date": ds,
                "amount": amt,
                "description": desc,
                "category": categories[idx] or "Other",
                "method": pdfimport.guess_method(desc),
                "card_id": None,
                "notes": "imported",
                "auto": False,
            }
            key = svc.dedupe_key(rec)
            if key in exp_keys:
                skipped_dup += 1
                continue
            exp_keys.add(key)
            expenses.append(rec)
            added_exp += 1
    storage.save("expenses", expenses)
    storage.save("income", income)
    with contextlib.suppress(FileNotFoundError):
        os.remove(_import_tmp_path(request))
    return render(
        request,
        "import.html",
        stage="done",
        headers=[],
        preview=[],
        count=0,
        added=added_exp,
        added_income=added_inc,
        skipped_dup=skipped_dup,
        skipped_bad=skipped_bad,
    )


# ------------------------------------------------------------------ settings


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, msg: str = "") -> Response:
    if r := guard(request):
        return r
    return render(request, "settings_page.html", msg=msg, data_dir=storage.DATA_DIR)


@app.post("/settings/name")
def settings_name(request: Request, name: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    s["name"] = name.strip()
    storage.save("settings", s)
    return back("/settings?msg=Name+updated")


@app.post("/settings/pin")
def settings_pin(
    request: Request, current: str = Form(...), pin: str = Form(...), pin2: str = Form(...)
) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    if not auth.verify_pin(current, s["pin_salt"], s["pin_hash"]):
        return back("/settings?msg=Current+PIN+is+incorrect")
    if len(pin) < 4 or pin != pin2:
        return back("/settings?msg=New+PINs+must+match+(min+4+chars)")
    s["pin_salt"], s["pin_hash"] = auth.hash_pin(pin)
    storage.save("settings", s)
    return back("/settings?msg=PIN+changed")


@app.post("/settings/category/add")
def category_add(request: Request, name: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    cats = s.get("categories", DEFAULT_CATEGORIES)
    if name.strip() and name.strip() not in cats:
        cats.append(name.strip())
    s["categories"] = cats
    storage.save("settings", s)
    return back("/settings")


@app.post("/settings/category/delete")
def category_delete(request: Request, name: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    s["categories"] = [c for c in s.get("categories", DEFAULT_CATEGORIES) if c != name]
    storage.save("settings", s)
    return back("/settings")


@app.post("/settings/source/add")
def source_add(request: Request, name: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    sources = s.get("income_sources", DEFAULT_SOURCES)
    if name.strip() and name.strip() not in sources:
        sources.append(name.strip())
    s["income_sources"] = sources
    storage.save("settings", s)
    return back("/settings")


@app.post("/settings/source/delete")
def source_delete(request: Request, name: str = Form(...)) -> Response:
    if r := guard(request):
        return r
    s = storage.load("settings")
    s["income_sources"] = [c for c in s.get("income_sources", DEFAULT_SOURCES) if c != name]
    storage.save("settings", s)
    return back("/settings")


@app.post("/settings/backup")
def settings_backup(request: Request) -> Response:
    if r := guard(request):
        return r
    n = storage.backup_all()
    return back(f"/settings?msg=Backed+up+{n}+files")
