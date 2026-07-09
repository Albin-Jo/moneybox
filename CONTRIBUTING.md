# Contributing to Money Box

Thanks for your interest in improving Money Box. This is a small, single-user,
**offline-first** personal finance manager, and contributions are welcome.

Please read the one hard constraint below before you start — it is what makes
this project what it is.

## The one rule: stay offline and private

Money Box runs entirely on the user's own machine. A contribution will not be
accepted if it breaks that promise. Specifically, **do not** add:

- cloud services, hosted backends, or "sync" that leaves the device;
- third-party or external HTTP APIs (payment, banking aggregators, analytics);
- LLM / AI calls of any kind;
- telemetry, crash reporting, or usage tracking;
- online authentication (OAuth, accounts, SSO);
- any new runtime dependency that phones home or requires a network connection.

The app must keep working with the network cable unplugged. Fonts are bundled
locally in `app/static/fonts/` for exactly this reason — there are no CDN calls.
If you think a change genuinely needs an exception, open an issue first and we
will discuss it before you write code.

## Getting set up

You need **Python 3.10+** and [uv](https://docs.astral.sh/uv/) (the only
supported package manager — please do not use pip/poetry/conda).

```bash
git clone https://github.com/<your-fork>/moneybox.git
cd moneybox
uv sync                    # creates .venv and installs everything
uv run python run.py       # opens http://127.0.0.1:8477
```

Your data lives in `data/*.json`, which is **git-ignored** and created empty on
first run. Never commit anything from `data/`.

## Quality gate

Every change must pass the same four checks that CI runs. Run them locally with:

```bash
uv run python -m ruff format --check .
uv run python -m ruff check .
uv run python -m mypy .
uv run python -m pytest
```

`uv run python -m ruff format .` (without `--check`) auto-formats your code.

> Note: on some Windows setups the console-script shims fail under `uv run`, so
> always invoke tools as `uv run python -m <tool>` rather than `uv run <tool>`.

### Optional: install the pre-commit hook

To run the gate automatically before each commit:

```bash
git config core.hooksPath scripts/hooks
```

(or copy `scripts/hooks/pre-commit` to `.git/hooks/pre-commit` and
`chmod +x` it). Bypass in an emergency with `git commit --no-verify`.

## Code style

- Line length 100; formatting and imports are handled by `ruff`.
- Types: `mypy` runs with `disallow_untyped_defs` — add type hints to new
  functions.
- **No emojis** anywhere in code, comments, docs, or commit messages.
- Keep the app dependency-light. Prefer the standard library.

## How the code is laid out

| Path | What it does |
|------|--------------|
| `run.py` | Local launcher — starts Uvicorn bound to `127.0.0.1:8477` and opens the browser. |
| `app/main.py` | The FastAPI app and every route. Server-rendered, no JS framework. |
| `app/services.py` | Read-model helpers and money math (formatting, net worth, cashflow, savings rate, amortization, calendar). Pure functions — the easiest place to add features and tests. |
| `app/storage.py` | Plain-JSON storage with atomic writes and daily backups. No database. |
| `app/auth.py` | Single-user PIN auth (PBKDF2-SHA256) with in-memory sessions. |
| `app/pdfimport.py` | Bank-statement PDF parsing (ruled-table and borderless layouts). |
| `app/templates/` | Jinja2 templates; `base.html` is the shared shell. |
| `app/static/` | `style.css`, `fonts.css`, and the bundled `fonts/`. |
| `tests/` | The pytest suite. |

## Adding a new bank statement layout

Bank profiles live in `app/pdfimport.py`. New banks currently fall back to a
generic table reader plus a column-map step. If you add a tuned profile:

- work only from a **synthetic** sample layout in your tests — never commit a
  real statement (all `*.pdf` files are git-ignored on purpose);
- add tests under `tests/` covering the new parser;
- keep the raw-text fallback working so nothing is silently dropped.

## Submitting changes

1. Fork and create a feature branch.
2. Make your change, add/adjust tests, and run the full quality gate.
3. Update `README.md` / `CHANGELOG.md` if behavior changed.
4. Open a pull request describing **what** changed and **why**. Confirm in the PR
   that the offline/no-external-service rule still holds.

By contributing, you agree that your contributions are licensed under the
project's [MIT License](LICENSE).
