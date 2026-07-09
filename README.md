# Money Box

**A single-user personal finance manager that runs entirely on your own laptop.**

[![License: MIT](https://img.shields.io/badge/License-MIT-0e888e.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
![Offline-first](https://img.shields.io/badge/offline--first-no%20cloud%20%C2%B7%20no%20AI%20%C2%B7%20no%20telemetry-14b8a6.svg)

No cloud. No accounts. No telemetry. No third-party APIs. No AI. Fonts are bundled
locally, so the app makes **zero network connections** — it works exactly the same
with the network unplugged. Your data lives as human-readable JSON in `./data/`, and
nothing ever leaves your machine.

Dense "data cockpit" UI in dark **and** light — pick either with the theme toggle in
the header (it remembers your choice and follows your OS preference on first load). The
top nav groups sections into **Spending**, **Wealth** and **Tools** menus so the header
stays uncluttered.

Built with FastAPI + Uvicorn and server-rendered Jinja2 templates; no database, no
JavaScript framework.

## Contents

- [Run it](#run-it)
- [What it does](#what-it-does)
- [Data & backups](#data--backups)
- [Security notes](#security-notes)
- [Interface](#interface)
- [Roadmap](#roadmap)
- [Tests](#tests)
- [Contributing](#contributing)
- [License](#license)

## Run it

Requires **Python 3.10 or newer** (the code uses `str | None` and `dict[...]`
syntax that older versions reject on import). The project uses
[uv](https://docs.astral.sh/uv/) for dependency management.

```bash
uv sync              # creates .venv and installs everything from pyproject.toml
uv run python run.py
```

Your browser opens at **http://127.0.0.1:8477** (bound to localhost only — nothing
else on your network can reach it). First run asks you to set a PIN; after that the
app locks itself after 30 minutes of inactivity or when you click **lock**.

> Fonts (IBM Plex Sans for text, JetBrains Mono for all numbers) are bundled in
> `app/static/fonts/` and served locally — no CDN, no network call, no fallback needed.

## What it does

- **Income** — the "money in" ledger: log salary, freelance, interest, gifts and more,
  with edit/delete/search/month filters just like expenses. Sources (Salary, Freelance,
  Interest, Rent, Gift, Refund, Bonus, Other, plus your own) are editable in Settings.
  Set up a **recurring salary** rule and it auto-logs each month on your pay-day. The
  dashboard gains a **cashflow bar** — earned vs spent vs left this month, "% of income
  spent", and your **savings rate** with a 6-month sparkline. (Income is a flow, not a
  balance, so it deliberately does not change net worth; the money that lands in your
  account balances is what feeds net worth — see Wealth.)
- **Expenses** — UPI / Cash / Card / Bank / Wallet, categories, search & filters,
  edit/delete, quick-add button on every page, CSV export.
- **Catch-up on open** — the app isn't running 24/7, so every time you open it,
  missed recurring expenses, subscription renewals **and recurring income (salary)**
  since your last visit are auto-logged and summarized in a "since you were away" panel.
- **Recurring expenses** — rent, tuition, anything monthly; pause/resume anytime.
- **Loans & EMIs** — enter principal/rate/tenure, get the full reducing-balance
  amortization schedule, or type your bank's **actual EMI** to match it to the rupee
  (a higher EMI clears early; a lower one settles the remainder as a larger final
  payment). Mark EMIs paid (optionally logging them as expenses — dated to the EMI's
  own month, so catching up an old EMI never floods the current month); overdue
  detection; outstanding balance everywhere. Record **already-closed / historical
  loans**: they stay in your history but drop out of current outstanding, dues and the
  calendar. "Mark all paid through [date]" back-fills an old loan in one click without
  logging any expenses, and a Close/Reopen toggle moves a loan in and out of history.
- **Credit cards** — billing cycle + due day per card; card expenses roll into the
  statement automatically; utilization %, bill payment tracking.
- **Subscriptions** — Netflix, Hotstar, Spotify…; renewals auto-logged; price-hike
  detection with history; true annual cost.
- **Budgets** — monthly limits per category with over/warning states.
- **Wealth** — **accounts** (savings / current / wallet / FD / RD balances you keep
  updated — never auto-debited by expenses), assets, savings goals with contributions,
  and net worth (accounts + assets + chit position + money lent − loans − money
  borrowed). An **emergency-fund gauge** shows how many months of your average spending
  your savings would cover. Accounts and assets are separate buckets — cash/bank/FD go in
  Accounts, investments and valuables (mutual funds, gold, property) go in Assets — so the
  same money is never counted twice.
- **Chits (chit funds / chitty)** — track a monthly chit fund: enter the chit's value,
  months and instalment, then record what you **actually** paid each month (it changes
  with the auction dividend) and the month you win the **payout**. Each payment is logged
  as a "Chitty" expense and each payout as income, so they show up in your cash-flow;
  the chit's **net position** (paid in minus drawn out) counts toward net worth — as a
  receivable while you're paying in, and as what-you-owe once you've taken the payout.
  Mark a chit **completed** when it's over and it leaves current net worth (its cash
  outcome is already in your balances). Editing a chit month re-syncs its logged
  expense/income automatically.
- **Lending** — money lent/borrowed with settle-up tracking.
- **Cash-flow calendar** — month grid of every scheduled outflow (EMIs, bills,
  renewals, recurring) with **payday markers** for your recurring income sitting above
  each day's outflows, plus an out / in / net summary in the header — so pinch points
  are visible against salary day.
- **Reports** — 12-month spend trend, a **12-month savings-rate trend** (how much of
  each month's income you kept — green above the line, red below, a gap for months with
  no income), category/method/card breakdowns, yearly view, loan progress, subscription
  annual cost.
- **Statement import** — two ways to stop typing transactions by hand:
  - **PDF bank statement** — upload a statement PDF (password-protected is fine), pick
    the bank, and every transaction is extracted into an **editable review grid**: fix a
    date/amount, set each row as an expense or income, pick a category or source, skip
    junk rows, then commit. **Debits become expenses, credits become income**, duplicates
    are skipped, and categories are auto-suggested from the description. Federal Bank and
    Kerala Gramin Bank have tuned layouts; other banks (SBI / HDFC / IndusInd / …) use a
    generic table reader with a quick column-map step. A raw-text fallback is always shown
    so nothing is silently dropped. Scanned/image-only PDFs are detected and reported
    (they need OCR, which is not supported).
  - **CSV export** — upload a netbanking CSV, map date/description/amount columns,
    duplicates skipped automatically. CSV rows import as expenses.

## Data & backups

- Everything is in `data/*.json` — readable, greppable, yours.
- Every save writes atomically (temp file + rename), and the first save of each day
  snapshots the previous version to `data/backups/`.
- "Back up everything now" in Settings takes a full timestamped snapshot.
- To move machines: copy the folder. That's it.

## Security notes

- PIN is stored as PBKDF2-SHA256 (200k iterations, random salt) in `data/settings.json`.
- Server binds to `127.0.0.1` only. Sessions are in-memory and expire after 30 min idle.
- This protects against casual access, not a determined attacker with your laptop —
  use full-disk encryption (BitLocker) for that.

## Interface

Every page shares one design system: a sticky top nav with a dark/light toggle, a
KPI strip with inline sparklines, and full-bleed panes of hairline-divided rows
(monogram tiles, progress tracks, status chips) — no card boxes, one teal accent per
theme, all numbers in a tabular monospace. The overview also reconstructs a 6-month
net-worth trend: loan balances are exact (from each loan's amortization schedule),
while asset values before you first recorded them are estimated and labelled
"approx" in the UI.

## Roadmap

- **More bank layouts**: tuned profiles for SBI / HDFC / IndusInd (they currently work
  through the generic table reader + column-map step); auto-detecting the bank from the
  file; and optionally bumping an account balance to the statement's closing balance.
- **UPI screenshot to auto-expense**: upload a payment screenshot and have the
  amount/merchant/date extracted automatically. The expense model already carries
  everything needed; this lands once image extraction is wired in.
- Month-over-month anomaly insights.
- Optional **encrypted local backup** — a password-protected export to a file or
  removable drive. (Staying true to the no-cloud design; this is not cloud sync.)

## Tests

```bash
uv run python -m pytest
```

This runs the automated suite in `tests/` — unit tests for the read-model helpers
(spend/category/subscription sparklines, net-worth reconstruction, cashflow and
savings-rate summaries), amortization with custom-EMI overrides, route/behaviour tests
for loan payment dating, closed loans and back-filling, the income ledger (CRUD,
recurring-salary rules, and the catch-up engine's salary auto-log), savings accounts
(CRUD, balances into net worth + the 6-month trend, and the emergency-fund gauge math),
the **chitty tracker** (net-position maths, the signed net-worth term with completed
chits excluded, and the entry-mirroring routes that keep each month's payment/payout in
sync with its logged expense/income), **PDF statement import** (the ruled-table and borderless parsers on synthetic bank
layouts, decrypt/scanned-file handling, auto-categorise rules, and the full
preview -> review-grid -> commit route flow across both ledgers), a render smoke test
that loads every page with representative data, and core-logic tests (INR formatting,
PIN auth, card cycles, subscriptions, budgets, calendar, CSV parse/export) plus
import-wizard render checks.

The full quality gate — lint, format, type check, tests — runs the same way the
pre-commit hook does:

```bash
uv run python -m ruff check .
uv run python -m ruff format --check .
uv run python -m mypy .
uv run python -m pytest
```

All four are green, and the git pre-commit hook re-runs them and blocks any commit
that fails. To install the hook: `git config core.hooksPath scripts/hooks`.

## Contributing

Contributions are welcome — bug fixes, new bank-statement layouts, and UI polish
especially. Please read **[CONTRIBUTING.md](CONTRIBUTING.md)** first. The one hard
rule: the app must stay fully offline — no cloud, AI, telemetry, or external
services. By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

Found a security issue? Please report it privately — see [SECURITY.md](SECURITY.md).
Do not open a public issue for vulnerabilities.

## License

Money Box is released under the [MIT License](LICENSE) — free to use, modify, and
distribute.

The bundled fonts (IBM Plex Sans and JetBrains Mono) are licensed separately under
the [SIL Open Font License 1.1](app/static/fonts/OFL.txt).
