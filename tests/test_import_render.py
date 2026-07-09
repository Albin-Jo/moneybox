"""Import-screen render test (the one path tests/test_render.py does not exercise).

test_render.py already renders every page through the real routes, so the broad
template smoke test from the legacy test_templates.py script is not duplicated here.
What it cannot easily reach is the import wizard's stages (upload / map / review grid /
done), which depend on transient state. We render import.html directly for each stage to
guard those branches. The PDF preview -> grid -> commit *flow* is exercised end-to-end
through the real routes in tests/test_import_pdf_routes.py.
"""

from typing import Any

from jinja2 import Environment, FileSystemLoader

from app import pdfimport
from app import services as svc


class _FakeURL:
    path = "/import"


class _FakeRequest:
    url = _FakeURL()


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader("app/templates"))
    env.filters["inr"] = svc.inr
    env.filters["inr_short"] = svc.inr_short
    return env


def _base_ctx() -> dict[str, Any]:
    return {
        "request": _FakeRequest(),
        "settings": {"name": "Albin"},
        "categories": ["Housing", "Dining", "Subscriptions"],
        "income_sources": ["Salary", "Interest", "Other"],
        "methods": ["UPI", "Cash", "Card", "Bank", "Wallet"],
        "cards_list": [{"id": "c1", "name": "Regalia"}],
        "today": "2026-07-07",
        "active": "import",
        "error": None,
    }


def _render(stage: str, **extra: Any) -> str:
    ctx = {
        **_base_ctx(),
        "stage": stage,
        "headers": ["Date", "Narration", "Amount"],
        "preview": [["01/07/2026", "SWIGGY", "486"]],
        "count": 42,
        **extra,
    }
    return _env().get_template("import.html").render(**ctx)


def test_import_upload_stage_renders() -> None:
    html = _render("upload", banks=pdfimport.BANKS)
    assert len(html) > 500
    assert "Step 1" in html
    assert "Kerala Gramin Bank" in html  # the PDF bank dropdown is present
    assert 'action="/import/pdf/preview"' in html


def test_import_map_stage_renders() -> None:
    html = _render("map")
    assert len(html) > 500
    assert "42 rows found" in html
    assert "SWIGGY" in html  # preview row present


def test_import_grid_stage_renders_rows() -> None:
    rows = [
        {
            "date": "2026-01-16",
            "description": "UPI/SWIGGY ORDER 9921",
            "amount": 486.0,
            "direction": "debit",
            "category": "Dining",
            "source": "",
            "method": "UPI",
            "exclude": False,
        },
        {
            "date": "2026-01-17",
            "description": "NEFT SALARY CREDIT ACME",
            "amount": 188158.0,
            "direction": "credit",
            "category": "",
            "source": "Salary",
            "method": "",
            "exclude": False,
        },
    ]
    html = _render("grid", rows=rows, count=2, raw_text="RAW-DUMP-TOKEN", warnings=[])
    # Assert on text that ONLY appears inside a rendered grid row (L9): the row
    # descriptions and the commit form, not form scaffolding shared by empty states.
    assert 'action="/import/pdf/commit"' in html
    assert "UPI/SWIGGY ORDER 9921" in html
    assert "NEFT SALARY CREDIT ACME" in html
    assert "RAW-DUMP-TOKEN" in html  # raw-text fallback rendered


def test_import_grid_empty_state_renders() -> None:
    html = _render("grid", rows=[], count=0, raw_text="", warnings=["No transactions."])
    assert "No transactions were read" in html
    assert 'action="/import/pdf/commit"' not in html  # no commit form when nothing to import


def test_import_done_stage_renders() -> None:
    html = _render("done", added=40, added_income=0, skipped_dup=2, skipped_bad=0)
    assert len(html) > 500
    assert "Added 40 expenses" in html


def test_import_done_stage_reports_income() -> None:
    html = _render("done", added=40, added_income=3, skipped_dup=2, skipped_bad=1)
    assert "40 expenses and 3 income rows" in html
    assert "Review imported income" in html
