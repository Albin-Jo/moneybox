# Changelog

All notable changes to this project, one section per sprint (newest first). Maintained by /end-sprint.

## Sprint 08 — Cashflow polish + nav (2026-07-08)

Ties the income data into the calendar and reports, and tidies the crowded top nav. Payday
markers now show predicted salary days on the cash-flow calendar (alongside the existing
scheduled outflows), Reports gains a 12-month savings-rate trend, and the ~14 flat nav links
collapse into grouped dropdown menus. Read-model only where it counts: no changes to the
catch-up engine, net worth, or the import wizard.

### Added
- **`services.calendar_paydays(year, month)`** — predicted payday (inflow) markers from active
  `recurring_income` rules, one per rule on its expected day (`clamp_day` handles short months).
  Kept SEPARATE from `calendar_events` so the outflow "scheduled out" total is never inflated by
  inflows. One-off / non-recurring income is deliberately not marked (mirrors how one-off logged
  expenses are not plotted either).
- **Payday markers on the calendar** (`calendar.html`) — a distinct green `+₹amount source`
  marker at the top of each day cell, above that day's outflows, with a matching legend swatch.
  The calendar header now shows scheduled **out / in / net** for the month.
- **Savings-rate trend on Reports** — a 12-month signed zero-baseline bar chart (green above the
  line for months you saved, red below for overspend, an explicit muted gap for months with no
  income), driven by the existing `savings_rate_trend`, with the average of the months that have
  data in the section header.
- **Grouped top navigation** (`base.html`) — Overview and Income stay inline; the rest collapse
  into **Spending** (Expenses, Loans, Cards, Subscriptions, Budgets), **Wealth** (Net worth,
  Lending, Chits) and **Tools** (Calendar, Reports, Import) dropdown menus, with Settings inline.
  A small accessible vanilla-JS dropdown (one open at a time, closes on outside-click and Esc);
  a group highlights when the current page lives under it. All routes unchanged.

### Changed
- **Calendar route** (`main.py`) now computes and passes `paydays`, `paydays_total` and `net_total`
  alongside the unchanged outflow `month_total`.
- **Reports route** (`main.py`) computes `sr_trend` (12 months), the non-null `sr_avg`, and a
  symmetric `sr_scale` (floored at 20 so a lone small rate still draws a visible bar).
- **Nav CSS** — `nav a` scoped to `nav > a` so menu links style independently; `nav` overflow set
  to visible so dropdowns are not clipped (safe now that grouping cut the top-level item count).
- **Docs** — README calendar/reports/intro updated for payday markers, the savings-rate trend and
  the grouped nav. (The long-standing README "Flask" -> "FastAPI" correction was already made in
  Sprint 01 and verified in Sprint 00; the stale "pending" note in CLAUDE.md is marked resolved.)

## Sprint 07 — Chitty tracker (2026-07-08)

Adds a chit-fund ("chitty") tracker. A new `chits` data file holds each chit's meta plus a
per-month record of the actual amount paid and the payout won. Each month's payment is
mirrored into the expense ledger and each payout into the income ledger, so they appear in
the cash-flow views; the chit's net position (paid in minus drawn out) feeds net worth as a
single signed term. No data migration — the new file defaults to `[]` and every read is
`.get`-guarded, like every file added since Sprint 03.

### Added
- **`chits` data file** in `storage.DEFAULTS`; `"Chitty"` expense category and `"Chit
  payout"` income source added to the defaults for new installs.
- **Service helpers** (`services.py`): `chit_net_position` (paid − received, signed),
  `chit_position_at` (stake as of a date, from dated entries, for the trend),
  `chit_schedule_months`, `chit_next_month`, `chit_summary`, and the pure record builders
  `build_chit_expense` / `build_chit_income`.
- **Chit routes** (`main.py`): `/chits` (list), `/chits/add`, `/chits/{id}` (detail),
  `/chits/{id}/entry` (record/edit a month), `/chits/{id}/entry/{month}/delete`,
  `/chits/{id}/complete` (toggle), `/chits/{id}/delete` (cascades to mirrored records). A
  single helper `_apply_chit_mirror` owns the chit-to-ledger link so a month's payment/payout
  and its mirrored expense/income never drift (an edit updates the same record; clearing to
  zero removes the mirror and drops the empty month).
- **Pages** — `chits.html` (list with net-position KPIs and an add form) and
  `chit_detail.html` (month-by-month recorder), plus a **Chits** top-nav link.

### Changed
- **`net_worth()`** gains a `chits` term (sum of each non-completed chit's net position;
  positive while paying in, negative once the payout is drawn). **`net_worth_trend()`**
  reconstructs the chit stake per month from the dated entries, excluding completed chits
  from the current point only — the same rule closed loans use.
- **Wealth page** surfaces the chit net position in the net-worth breakdown, with a tooltip
  explaining that only this net position (not the mirrored expense/income flows) counts
  toward net worth, so nothing is double-counted.

## Sprint 06 — PDF statement import (2026-07-08)

Adds a PDF path to the import wizard: upload a bank statement (password-protected is
fine), review every extracted transaction in an editable grid, and commit debits as
expenses and credits as income through the existing dedupe, with auto-suggested
categories. Two bank layouts are validated (Federal, Kerala Gramin); the other target
banks use a generic table reader with a column-map step. (Sprint 05 was the de-risking
spike that proved decrypt + extraction; it shipped no product code, so has no entry here.)

### Added
- **`app/pdfimport.py`** — a new extraction module with two parser families and lazy
  `pdfplumber`/`pypdf` imports:
  - `open_document` decrypts with `pypdf` and returns distinct, user-facing messages for
    password-required / wrong-password / unsupported-cipher (the documented, uninstalled
    `pikepdf` fallback); `looks_scanned` flags image-only PDFs instead of an empty grid.
  - `rows_from_tables` (ruled-table, Federal profile): concatenates per-page tables,
    date-gates junk rows (Opening Balance / GRAND TOTAL), collapses the multi-line
    Particulars cell, and splits debit vs credit **by column**.
  - `rows_from_words` (borderless, Kerala Gramin): after `dedupe_chars`, clusters words
    into rows by y, assigns columns by nearest header x-center, merges wrapped description
    lines, and reads direction from the amount's **x-band** (with the `/Cr//Dr/` token as a
    tie-breaker); the Balance column is excluded so it is never read as a credit.
  - `rows_from_mapped` + `generic_table_rows` for the Generic bank (user column-map).
  - Auto-categorise: `suggest_category` (debits), `suggest_source` (credits),
    `guess_method`, and `apply_suggestions` (falls back to "Other" for a deleted category).
- **PDF import routes** — `POST /import/pdf/preview`, `POST /import/pdf/map` (generic
  column-map step), and `POST /import/pdf/commit`. The upload step gains a bank dropdown
  and password field; the password is used only in the preview request and is **never**
  written to the per-session tmp file.
- **Editable review grid** (`import.html`, new `grid` stage) — one row per draft
  transaction with inputs for date/description/amount, an expense/income toggle, a
  category (debits) / source (credits) select, and a skip control; a live totals footer
  and per-row show/hide via vanilla JS; a collapsible **raw-text fallback**; and an
  explicit empty state.
- **`income_dedupe_key`** in `services.py` — mirrors `dedupe_key` for income (which has no
  `description` field) on `(date, amount, notes-or-source)`.
- **Tests** — `tests/test_pdfimport.py` (pure parsers on synthetic data, decrypt on a
  generated blank encrypted PDF, categorise, `income_dedupe_key`), `tests/test_import_pdf_routes.py`
  (preview -> grid -> commit across both ledgers, exclude, dedupe, generic-map flow,
  scanned/wrong-password, misaligned-array guard), and extended `tests/test_import_render.py`.

### Changed
- **`pdfplumber` and `pypdf` moved from the dev group into `[project].dependencies`** —
  they are now runtime dependencies of the import feature. `pikepdf` remains an
  intentional, uninstalled fallback documented in `pyproject.toml`.
- The import wizard's upload screen now offers **PDF** and **CSV** paths side by side; the
  done screen reports imported-income counts alongside expenses. The CSV path is unchanged.

## Sprint 04 — Savings accounts (2026-07-08)

Adds a manually-maintained **accounts** bucket (savings / current / wallet / FD / RD
balances), folds those balances into net worth and its 6-month trend, and adds an
emergency-fund gauge on the Wealth page. Balances are never auto-debited by expenses
(hard boundary — this is not double-entry bookkeeping).

### Added
- **Accounts** — a new `accounts.json` store of `{id, name, type, institution, balance,
  updated, value_history}` records, plus `/accounts/add`, `/accounts/{id}/update`, and
  `/accounts/{id}/delete` routes (mirroring the asset routes). An update lazily seeds the
  history with the prior balance, appends a `{date, balance}` point, and overwrites the
  point on a same-day edit — so balances feed the net-worth trend just like assets.
  `type` is one of a fixed `ACCOUNT_TYPES` (Savings / Current / Wallet / FD / RD);
  an unknown type falls back to Savings.
- **Accounts panel on the Wealth page** — a table (Account / Type / Institution /
  Balance / Updated) with per-row update-balance and delete, plus an add form. A new
  **Savings** KPI (accounts total) joins the strip, now a 5-up.
- **Emergency-fund gauge** — `emergency_fund_status()` computes how many months of your
  average spending your savings would cover: savings ÷ mean total spend over the last 3
  **completed** calendar months (the current partial month is excluded). Shows a coloured
  track (ok ≥ 6 months, warn ≥ 3, bad < 3) or a calm empty state when there is no spend
  or no accounts yet (never a divide-by-zero).
- **Tests** — `tests/test_accounts.py`: the parametrised value reader, net-worth term +
  separate-bucket boundary, trend balance points, emergency-fund cover math / thresholds /
  both None guards, the CRUD routes (incl. same-day overwrite and legacy-account seeding),
  and a render check for the account row + gauge label.

### Changed
- **Net worth now includes account balances.** `net_worth()` gains an `accounts` term and
  `net = assets + accounts + lent − loans − borrowed`; `net_worth_trend()` adds each
  month's account balances (via the shared reader, flat-backing before the first recorded
  point like assets). The `net_worth` / `net_worth_trend` docstrings document the
  accounts-vs-assets no-double-count boundary and the manual-balances (no auto-debit)
  boundary.
- **`asset_value_at` is now parametrised** — `asset_value_at(record, ref, value_key="value")`.
  The default keeps every existing asset caller byte-identical; accounts call it with
  `value_key="balance"`, so one reader serves both (no duplicated time-series logic).
- **`storage.DEFAULTS` gains `accounts`**, so `init()` creates `accounts.json` and
  `backup_all()` includes it (existing data folders need no migration — reads are
  `.get`/DEFAULTS-guarded).
- **Wealth page wording** — the Assets panel is reworded to "investments & valuables"
  (mutual funds, gold, property, vehicles); its empty state and the add-form placeholder
  no longer suggest "savings accounts / SBI savings", steering cash to Accounts so the
  same money is not entered twice. The Net-worth KPI footnote notes account balances are
  reconstructed too.

## Sprint 05 — PDF import spike (2026-07-08)

A de-risking spike (no changes to the running app) that proves the approach for the
upcoming PDF bank-statement importer (Sprint 06). The deliverable is a throwaway probe
script + a redacted findings doc, not a user-facing feature. (Sprint 04 — savings
accounts — is still planned; sprint 05 ran first because it has no dependencies.)

### Added
- **Dev tooling** — `pdfplumber` and `pypdf` added to the **dev** dependency group
  (clean Windows-wheel install; the compiled `pikepdf` was NOT needed — pypdf +
  cryptography decrypted the protected statement directly).
- **Probe script** — `scripts/spikes/pdf_probe.py` (+ `README.md`): decrypts a statement,
  classifies text-vs-scanned, de-duplicates overprinted glyphs, extracts the transaction
  table, detects columns, prints a **redacted** summary, and writes the full raw
  extraction to a gitignored dump. Standalone — not wired into the app.
- **Findings** — `docs/sprints/sprint-05/findings.md` (redacted): per-bank column
  profiles for Federal (clean ruled table) and Kerala Gramin (borderless + doubled text,
  fixed with `dedupe_chars`), a **GO** recommendation, and refined S06 scope.
- **Privacy plumbing** — `.gitignore` now excludes `docs/scratch/`, `scratch/`, and
  `*.pdf`, so real statements and extraction dumps are never committed.

### Changed
- Nothing in the running app — the spike touches no `app/` code and adds no runtime
  dependency (PDF libs are dev-only until Sprint 06 imports them).

## Sprint 03 — Income foundation (2026-07-08)

Adds the "money in" half of moneybox: an income ledger, auto-logged recurring salary,
an Income page, and an earned-vs-spent + savings-rate view on the dashboard.

### Added
- **Income ledger** — `income.json` storage plus add/edit/delete/search/month-filter
  routes (`/income`, `/income/add`, `/income/{id}/update`, `/income/{id}/delete`),
  mirroring expenses. Manual entries are `auto: False`; amounts are rounded and text
  fields stripped. New `app/templates/income.html` under the locked cockpit design.
- **Recurring income** — `recurring_income.json` plus add/toggle/delete routes; a rule
  carries `{source, amount, day_of_month, note, active, start_date, last_logged}`.
  Adding a rule sets `last_logged` to the current month, so it does not retroactively
  back-log (same as recurring expenses — documented behaviour, decision D-5).
- **Salary auto-log in the catch-up engine** — `run_catchup` now also back-fills missed
  recurring-income months, each row dated to its pay-day (not today), idempotent via both
  the per-rule `last_logged` cursor and a `(recurring_income_id, "YYYY-MM")` key set, and
  surfaced as income events in the "since you were away" panel.
- **Editable income sources** — Salary / Freelance / Interest / Rent / Gift / Refund /
  Bonus / Other plus your own, stored in settings and managed on the Settings page
  (`/settings/source/add`, `/settings/source/delete`), mirroring expense categories.
- **Dashboard cashflow bar** — a full-width bar above the (untouched 5-up) KPI strip:
  earned vs spent vs left this month, "% of income spent", and the savings rate as a
  headline number with a 6-month sparkline. Zero-income months show a calm empty state
  instead of a divide-by-zero.
- **Service helpers** — `income_in_month`, `cashflow_summary` (ratios return `None` when
  earned is 0), and `savings_rate_trend` (per-month rate, `None` for months with no
  income).
- **Nav** — a single "Income" link in the top nav, immediately after Overview.
- **Tests** — `tests/test_income.py` (CRUD, recurring rules, catch-up dating/idempotency,
  cashflow/savings-rate math incl. zero-income and overspend edges, render + empty state,
  storage defaults/backup); income seeded into the shared test dataset.

### Changed
- `storage.DEFAULTS` gains `income` and `recurring_income`, so `init()` creates the files
  and `backup_all()` includes them (existing data folders need no migration — reads are
  `.get`/DEFAULTS-guarded).
- Net worth is deliberately unchanged: income is a flow, not a balance, and does not enter
  `net_worth()` / `net_worth_trend()` (the anti-double-count boundary; savings accounts
  are a later sprint).

## Sprint 00 — Cleanup / gate-green (2026-07-07)

Cleanup sprint (planned as "Sprint 0", completed after 01 and 02). No app behaviour
changes — annotations, renames, formatting, config, and test moves only.

### Changed
- **All quality gates are now green and enforced.** Fixed every ruff lint error (107:
  line-length, ambiguous `l` names, import order, import-not-at-top, closure-over-loop-var,
  a FastAPI `File()` default, an unused import) and formatted the repo; added the missing
  type annotations so `mypy .` passes across `app/`, `run.py`, and `tests/` (return types
  on every route handler via `-> Response`, `storage` `Any` types, `services` helper types).
- Renamed the ambiguous single-letter `l` loop variables in `main.py` to descriptive
  names (`ln` for a loan row, `entry`/`rec` for lending/list items) at every use site.
- Fixed the B023 late-binding warning in `net_worth_trend` by hoisting the `active_lending`
  helper out of the month loop and passing the reference date explicitly — computed values
  unchanged (guarded by `test_net_worth_trend_shape_and_values`).
- **Re-armed the blocking pre-commit hook.** Deleted `.precommit-mode` (was warn-only) and
  fixed both `scripts/hooks/pre-commit` and the installed `.git/hooks/pre-commit` to invoke
  the gates via `uv run python -m ruff|mypy|pytest` (bare shims fail here with a trampoline
  error — lessons L1/L5). Verified the hook exits 0 on a green tree.
- `pyproject.toml`: dropped the obsolete `test_core|test_templates` mypy excludes (so the
  new `tests/test_core.py` is actually under the type gate) and added
  `extend-immutable-calls` for the FastAPI DI callables.
- README: added a "Requires Python 3.10+" note and updated the Tests section to the current
  suite + full-gate commands.

### Added
- `tests/test_core.py` — the legacy root `test_core.py` ported to pytest, every original
  assertion preserved (INR formatting, PIN auth, amortization incl. zero-rate/month-clamp,
  card cycle/status, subscriptions, catch-up, budgets, net worth, calendar, CSV, storage
  backups), using a per-test temp `DATA_DIR` fixture.
- `tests/test_import_render.py` — import-wizard upload/map/done render stages (the only
  coverage the retired `test_templates.py` had that `tests/test_render.py` did not).

### Removed
- Root `test_core.py` and `test_templates.py` (hand-rolled scripts that ran at import time
  and `sys.exit()` on failure); replaced by the pytest files above.

## Sprint 02 — Loans & expenses correctness (2026-07-07)

### Added
- Optional **actual EMI** on a loan: leave it blank to use the reducing-balance formula, or enter your bank's exact EMI to match it. `build_schedule` gains an `emi_override` — a higher EMI clears the loan early (shorter schedule); a lower one runs the full tenure and settles the remainder as a larger final payment. New helpers `formula_emi`, `emi_covers_interest` (rejects an EMI at or below the first month's interest, which could never amortize), and `row_payment` (a row's true outflow = interest + principal).
- **Closed / historical loans**: a `closed` flag keeps a finished loan in your history but excludes it from current outstanding, upcoming dues, the cash-flow calendar and the overdue KPI. Add a loan as "already closed" (every EMI marked paid at its own due date, no expenses logged), or Close/Reopen an existing one. Closed loans show a chip on the loans list and detail page and render their outstanding as closed.
- **Mark all paid through [date]** on the loan detail page: back-fills an old loan by marking every EMI due on or before a chosen date as paid (dated to its own month), logging **no** expenses — the right tool for recording history.
- Tests: amortization override cases (equal/higher/lower EMI, zero-rate, balloon final row), and route/behaviour tests for payment dating, closed-loan add, mark-paid-through, close toggle, and closed-loan exclusion from aggregates.

### Fixed
- Auto-logged EMI expenses were dated **today** instead of the EMI's due date, so catching up an old EMI polluted the current month. They are now dated to the EMI's `due_date`; the schedule row still records `paid_date = today` (when you clicked). The logged amount is now the row's true payment (interest + principal), so a balloon/early-clear final payment is recorded accurately rather than as the nominal EMI.
- The add-expense modal (and other `showModal()` dialogs) opened in the top-left; the global `*{margin:0}` reset stripped the native centering. Restored with `margin:auto`.

### Notes
- **Forward-only, no data migration (by design).** Existing wrong expense rows already in `data/*.json` are not repaired — the fix only changes future behaviour. Clean up any old mis-dated EMI expenses manually.
- Historical net worth (`net_worth_trend`) still includes closed loans via their schedule, so past months stay accurate. Known limitation: a loan closed early by prepayment/foreclosure shows its scheduled (not actual) balance in past months.
- Quality gates remain warn-only; this sprint's own code is ruff/mypy-clean and the app baseline improved slightly. Clearing the whole baseline and re-arming the blocking hook is still Sprint 0. See `docs/sprints/sprint-02/test-report.md`.

## Sprint 01 — Cockpit redesign (full app) (2026-07-07)

### Added
- Dual-theme (dark + light) "data cockpit" design system in `app/static/style.css`, with a header theme toggle that persists to `localStorage`, respects OS preference on first load, and switches the whole UI with no flash.
- Shared Jinja component macros: `app/templates/_ui.html` (monogram tiles, KPIs, sparkline/sparkbars, progress tracks, category/budget bars, chips) and `app/templates/_icons.html` (inline SVG icons via an `icon(name)` macro).
- Net-worth history: assets now keep a `value_history` (a point is appended on every value update); `net_worth_trend()` reconstructs a 6-month trend using exact loan balances (from each loan's amortization schedule) and flat-back asset values, feeding the wealth and dashboard sparklines. Pre-capture months are labelled "approx" in the UI.
- Read-model helpers for sparklines: `monthly_trend_by` (category / card / subscription series), `asset_value_at`, `loan_balance_at`.
- Automated tests under `tests/` (pytest): unit tests for the new helpers and a render smoke test covering every page.

### Changed
- All 16 templates rebuilt to the cockpit vocabulary (base shell, dashboard, expenses, loans, loan detail, cards, subscriptions, budgets, wealth, lending, calendar, reports, import, settings, login, setup).
- Fonts switched to IBM Plex Sans (UI text) + JetBrains Mono (all numbers, tabular).
- README updated: uv run instructions, dual-theme UI description, pytest command.

### Removed
- All emoji from the templates (including the login lock, dashboard celebration, and the trash/edit/camera glyphs), replaced with accessible inline SVG icon-buttons that carry `aria-label`s. Also removed the leftover emoji from the README.

### Notes
- Business/finance logic is unchanged — this sprint adds only read-model helpers and the UI. Quality gates (ruff/mypy) remain warn-only; clearing them and re-arming the blocking hook is Sprint 0. See `docs/sprints/sprint-01/test-report.md`.
