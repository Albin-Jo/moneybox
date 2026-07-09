"""PDF-import routes: upload -> preview -> review grid -> commit.

The extractor is stubbed for the preview test (driving a real statement would require a
real, un-committable PDF and password). The commit route needs no PDF at all -- it reads
the edited grid straight from the submitted form arrays -- so those tests post the grid
directly. Uses the auth-bypassed ``client`` fixture on clean temp storage.
"""

import pytest
from fastapi.testclient import TestClient

from app import pdfimport, storage


def _grid_form(rows: list[dict[str, str]]) -> dict[str, list[str]]:
    """Build the index-aligned parallel form arrays the grid submits, as a dict of list
    values (httpx encodes each list as a repeated form field). Each row must supply every
    field so the arrays line up (a select always submits, even 'Skip')."""
    fields = ("date", "description", "amount", "direction", "category", "source", "exclude")
    return {field: [row.get(field, "") for row in rows] for field in fields}


# ------------------------------------------------------------------ commit


def test_commit_writes_both_ledgers(client: TestClient) -> None:
    # One debit -> expense and one credit -> income in a single commit (L12: assert both
    # buckets get their row, so neither path can shadow the other).
    rows = [
        {
            "date": "2026-01-16",
            "description": "UPI SWIGGY",
            "amount": "486.00",
            "direction": "debit",
            "category": "Dining",
            "source": "",
            "exclude": "0",
        },
        {
            "date": "2026-01-17",
            "description": "NEFT SALARY ACME",
            "amount": "188158.00",
            "direction": "credit",
            "category": "",
            "source": "Salary",
            "exclude": "0",
        },
    ]
    r = client.post("/import/pdf/commit", data=_grid_form(rows))
    assert r.status_code == 200
    assert "1 expense and 1 income row" in r.text

    expenses = storage.load("expenses")
    income = storage.load("income")
    assert len(expenses) == 1 and len(income) == 1
    assert expenses[0]["description"] == "UPI SWIGGY"
    assert expenses[0]["category"] == "Dining"
    assert expenses[0]["method"] == "UPI"  # guessed from the description
    assert expenses[0]["notes"] == "imported"
    assert income[0]["amount"] == 188158.0
    assert income[0]["source"] == "Salary"
    assert income[0]["notes"] == "NEFT SALARY ACME"


def test_commit_skips_excluded_rows(client: TestClient) -> None:
    rows = [
        {
            "date": "2026-01-16",
            "description": "keep me",
            "amount": "100.00",
            "direction": "debit",
            "category": "Other",
            "source": "",
            "exclude": "0",
        },
        {
            "date": "2026-01-17",
            "description": "drop me",
            "amount": "200.00",
            "direction": "debit",
            "category": "Other",
            "source": "",
            "exclude": "1",
        },
    ]
    client.post("/import/pdf/commit", data=_grid_form(rows))
    expenses = storage.load("expenses")
    assert len(expenses) == 1
    assert expenses[0]["description"] == "keep me"


def test_commit_dedupes_on_reimport(client: TestClient) -> None:
    rows = [
        {
            "date": "2026-01-16",
            "description": "UPI SWIGGY",
            "amount": "486.00",
            "direction": "debit",
            "category": "Dining",
            "source": "",
            "exclude": "0",
        },
        {
            "date": "2026-01-17",
            "description": "NEFT SALARY",
            "amount": "188158.00",
            "direction": "credit",
            "category": "",
            "source": "Salary",
            "exclude": "0",
        },
    ]
    client.post("/import/pdf/commit", data=_grid_form(rows))
    r2 = client.post("/import/pdf/commit", data=_grid_form(rows))
    # A second identical commit adds nothing to either ledger.
    assert "Added 0 expenses" in r2.text
    assert "skipped 2 duplicates" in r2.text
    assert len(storage.load("expenses")) == 1
    assert len(storage.load("income")) == 1


def test_commit_reports_unreadable_rows(client: TestClient) -> None:
    rows = [
        {
            "date": "not-a-date",
            "description": "bad row",
            "amount": "x",
            "direction": "debit",
            "category": "Other",
            "source": "",
            "exclude": "0",
        },
    ]
    r = client.post("/import/pdf/commit", data=_grid_form(rows))
    assert "1 unreadable row" in r.text
    assert storage.load("expenses") == []


# ------------------------------------------------------------------ preview -> grid


def test_preview_renders_grid_from_stubbed_extract(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_extract(data: bytes, bank: str, password: str = "") -> pdfimport.ExtractResult:
        return pdfimport.ExtractResult(
            rows=[
                pdfimport.make_row("2026-01-16", "UPI/SWIGGY ORDER 9921", 486.0, "debit"),
                pdfimport.make_row("2026-01-17", "NEFT SALARY ACME", 188158.0, "credit"),
            ],
            raw_text="RAW-TEXT-FALLBACK-TOKEN",
        )

    monkeypatch.setattr(pdfimport, "extract", fake_extract)
    r = client.post(
        "/import/pdf/preview",
        data={"bank": "federal", "password": ""},
        files={"file": ("stmt.pdf", b"%PDF-1.4 not-a-real-pdf", "application/pdf")},
    )
    assert r.status_code == 200
    # Row-only text: the descriptions and the commit form appear only when rows render.
    assert 'action="/import/pdf/commit"' in r.text
    assert "UPI/SWIGGY ORDER 9921" in r.text
    assert "NEFT SALARY ACME" in r.text
    assert "RAW-TEXT-FALLBACK-TOKEN" in r.text


def test_preview_shows_password_error(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(data: bytes, bank: str, password: str = "") -> pdfimport.ExtractResult:
        raise pdfimport.PdfImportError("Wrong password for this statement. Check it and try again.")

    monkeypatch.setattr(pdfimport, "extract", boom)
    r = client.post(
        "/import/pdf/preview",
        data={"bank": "federal", "password": "nope"},
        files={"file": ("stmt.pdf", b"%PDF-1.4 x", "application/pdf")},
    )
    assert r.status_code == 200
    assert "Wrong password" in r.text
    # Back on the upload step, not the grid.
    assert 'action="/import/pdf/commit"' not in r.text


def test_preview_reports_scanned_pdf(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def scanned(data: bytes, bank: str, password: str = "") -> pdfimport.ExtractResult:
        raise pdfimport.PdfImportError(
            "This looks like a scanned or photographed statement (no selectable text). "
            "OCR is not supported -- please use a digital PDF downloaded from net-banking."
        )

    monkeypatch.setattr(pdfimport, "extract", scanned)
    r = client.post(
        "/import/pdf/preview",
        data={"bank": "gramin", "password": ""},
        files={"file": ("stmt.pdf", b"%PDF-1.4 img", "application/pdf")},
    )
    assert r.status_code == 200
    assert "scanned" in r.text.lower()
    assert 'action="/import/pdf/commit"' not in r.text


def test_generic_map_flow_renders_grid(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # The Generic bank (SBI/HDFC/IndusInd fallback) has no fixed layout: preview flattens
    # the tables and asks the user to map columns, then the map step renders the grid.
    def fake_tables(data: bytes, password: str = "") -> tuple[list[str], list[list[str]]]:
        return (
            ["Txn Date", "Narration", "Amount"],
            [["16-01-2026", "SOME SHOP", "250.00"], ["17-01-2026", "ANOTHER STORE", "99.00"]],
        )

    monkeypatch.setattr(pdfimport, "generic_table_rows", fake_tables)
    preview = client.post(
        "/import/pdf/preview",
        data={"bank": "generic", "password": ""},
        files={"file": ("stmt.pdf", b"%PDF-1.4 x", "application/pdf")},
    )
    assert preview.status_code == 200
    assert 'action="/import/pdf/map"' in preview.text  # column-map step, not the grid yet
    assert "SOME SHOP" in preview.text  # preview row shown

    grid = client.post(
        "/import/pdf/map",
        data={"col_date": "0", "col_desc": "1", "col_amount": "2"},
    )
    assert grid.status_code == 200
    assert 'action="/import/pdf/commit"' in grid.text  # now the review grid
    assert "SOME SHOP" in grid.text and "ANOTHER STORE" in grid.text


def test_commit_rejects_misaligned_arrays(client: TestClient) -> None:
    # Two dates but one amount: the arrays do not line up, so the whole submit is rejected
    # (redirect to /import) and nothing is written.
    form = {
        "date": ["2026-01-16", "2026-01-17"],
        "description": ["a", "b"],
        "amount": ["10.00"],  # only one amount -> length mismatch
        "direction": ["debit", "debit"],
        "category": ["Other", "Other"],
        "source": ["", ""],
        "exclude": ["0", "0"],
    }
    r = client.post("/import/pdf/commit", data=form, follow_redirects=False)
    assert r.status_code == 303
    assert storage.load("expenses") == []
    assert storage.load("income") == []
