<!-- Thanks for contributing to Money Box! Please fill this in. -->

## What does this change?

<!-- A short description of what you changed and why. Link any related issue. -->

Closes #

## How was it tested?

<!-- Commands you ran, pages you checked, tests you added. -->

## Checklist

- [ ] The app still works fully offline — no cloud, AI, telemetry, or external
      API/service was added.
- [ ] No personal data, PIN, or real bank statement is included in the diff.
- [ ] The full quality gate passes locally:
      `uv run python -m ruff format --check . && uv run python -m ruff check . && uv run python -m mypy . && uv run python -m pytest`
- [ ] `README.md` / `CHANGELOG.md` updated if behavior changed.
- [ ] New/changed logic has tests where it makes sense.
