"""Unit tests for app.pdfimport.

Per plan decision D4, the pure transforms (``rows_from_tables`` / ``rows_from_words``)
are tested on synthetic pdfplumber-shaped inputs so NO real statement file -- which
carries real account data and a real password -- ever enters the repo. The decrypt
wrapper is tested against a pypdf-generated BLANK encrypted PDF, never a real statement.
Real Federal/Gramin files are validated manually and recorded in the sprint test report.
"""

import io

from app import pdfimport as p
from app import services as svc

# ---------------------------------------------------------------- ruled-table (Federal)


def _federal_tables() -> list[list[list[str | None]]]:
    """One page in Federal's 10-column shape: header, opening-balance (no date), a debit,
    a credit, and a GRAND TOTAL (no date)."""
    return [
        [
            [
                "Date",
                "Value Date",
                "Particulars",
                "Tran Type",
                "Tran ID",
                "Chq",
                "Withdrawals",
                "Deposits",
                "Balance",
                "DR/CR",
            ],
            ["", "", "Opening Balance", "", "", "", "", "", "10000.00", "Cr"],
            [
                "16-JAN-2026",
                "16-JAN-2026",
                "UPI/SWIGGY\nORDER 9921",
                "MB",
                "S123",
                "",
                "486.00",
                "",
                "9514.00",
                "Cr",
            ],
            [
                "17-JAN-2026",
                "17-JAN-2026",
                "NEFT SALARY ACME",
                "FT",
                "FB99",
                "",
                "",
                "188158.00",
                "197672.00",
                "Cr",
            ],
            ["", "", "GRAND TOTAL", "", "", "", "486.00", "188158.00", "", ""],
        ]
    ]


def test_rows_from_tables_splits_direction_by_column() -> None:
    rows = p.rows_from_tables(_federal_tables(), p.PROFILES[p.BANK_FEDERAL])
    assert len(rows) == 2  # the two summary rows (empty date) are dropped
    debit, credit = rows
    assert (debit["direction"], debit["amount"]) == ("debit", 486.0)
    assert (credit["direction"], credit["amount"]) == ("credit", 188158.0)


def test_rows_from_tables_collapses_multiline_particulars() -> None:
    rows = p.rows_from_tables(_federal_tables(), p.PROFILES[p.BANK_FEDERAL])
    # The embedded newline in "UPI/SWIGGY\nORDER 9921" is collapsed to a single space.
    assert rows[0]["description"] == "UPI/SWIGGY ORDER 9921"
    assert "\n" not in rows[0]["description"]


def test_rows_from_tables_normalises_uppercase_month_date() -> None:
    # Federal dates are DD-MON-YYYY with an uppercase month (S05 findings section 4).
    rows = p.rows_from_tables(_federal_tables(), p.PROFILES[p.BANK_FEDERAL])
    assert rows[0]["date"] == "2026-01-16"


def test_rows_from_mapped_marks_every_row_debit() -> None:
    table: list[list[str | None]] = [["16-01-2026", "SOME SHOP", "250.00"], ["bad", "x", "y"]]
    rows = p.rows_from_mapped(table, date_idx=0, desc_idx=1, amount_idx=2)
    assert len(rows) == 1  # the unparseable row is skipped
    assert rows[0]["direction"] == "debit" and rows[0]["amount"] == 250.0


# ---------------------------------------------------------------- borderless (Gramin)


def _w(text: str, x0: float, x1: float, top: float) -> dict[str, object]:
    return {"text": text, "x0": x0, "x1": x1, "top": top}


def _gramin_words() -> list[dict[str, object]]:
    """A deduped Gramin page: header, an Opening Balance summary line, a debit txn, a
    wrapped description line, a credit txn, and a Closing Balance summary line. Amount
    x-position (Debit vs Credit band) encodes direction; summary lines must be skipped
    and never merged into a transaction's description."""
    return [
        _w("Date", 10, 40, 10),
        _w("Particulars", 60, 140, 10),
        _w("Instrument", 150, 210, 10),
        _w("No", 212, 230, 10),
        _w("Debit", 300, 340, 10),
        _w("Credit", 360, 400, 10),
        _w("Balance", 420, 470, 10),
        # summary line before any transaction: no date, skipped as junk
        _w("Opening", 60, 110, 20),
        _w("Balance", 112, 160, 20),
        _w("9000.00", 420, 470, 20),
        # debit transaction (amount under Debit band)
        _w("16-01-2026", 8, 42, 30),
        _w("UPI/abc123/Dr/JOHN", 55, 180, 30),
        _w("500.00", 305, 340, 30),
        _w("9500.00", 420, 470, 30),
        _w("CR", 475, 490, 30),
        # continuation line: no date, description only -> merges into the debit row.
        # Both words sit under the Particulars band (x-center nearer desc than instrument).
        _w("GROCERY", 55, 100, 42),
        _w("STORE", 104, 135, 42),
        # credit transaction (amount under Credit band)
        _w("17-01-2026", 8, 42, 60),
        _w("UPI/xyz789/Cr/ACME", 55, 180, 60),
        _w("2000.00", 362, 400, 60),
        _w("11500.00", 420, 470, 60),
        _w("CR", 475, 490, 60),
        # summary line after the transactions: must NOT merge into the credit row
        _w("Closing", 60, 110, 72),
        _w("Balance", 112, 160, 72),
        _w("11500.00", 420, 470, 72),
    ]


def test_rows_from_words_direction_by_band() -> None:
    words = _gramin_words()
    rows = p.rows_from_words(words, p.header_columns(words))
    assert len(rows) == 2
    assert (rows[0]["direction"], rows[0]["amount"]) == ("debit", 500.0)
    assert (rows[1]["direction"], rows[1]["amount"]) == ("credit", 2000.0)


def test_rows_from_words_merges_continuation_line() -> None:
    words = _gramin_words()
    rows = p.rows_from_words(words, p.header_columns(words))
    # The wrapped "GROCERY STORE" line (no leading date) is appended to the debit row.
    assert "GROCERY STORE" in rows[0]["description"]
    # And it is NOT emitted as its own row.
    assert len(rows) == 2


def test_rows_from_words_skips_summary_lines() -> None:
    # The Opening/Closing Balance lines (no date) are neither emitted as rows nor merged
    # into a transaction's description.
    words = _gramin_words()
    rows = p.rows_from_words(words, p.header_columns(words))
    assert len(rows) == 2
    assert all("Balance" not in r["description"] for r in rows)
    assert all("Closing" not in r["description"] for r in rows)


def test_rows_from_words_ignores_balance_column() -> None:
    # The right-hand Balance figure must not be read as a credit amount.
    words = _gramin_words()
    rows = p.rows_from_words(words, p.header_columns(words))
    assert rows[0]["amount"] == 500.0  # not 9500.00 (the balance)


# ---------------------------------------------------------------- auto-categorise


def test_suggest_category_matches_keywords() -> None:
    assert p.suggest_category("UPI/SWIGGY ORDER 9921") == "Dining"
    assert p.suggest_category("AMAZON PAY INDIA") == "Shopping"
    assert p.suggest_category("HPCL PETROL PUMP") == "Fuel"
    assert p.suggest_category("SOMETHING UNKNOWN") == "Other"


def test_suggest_source_matches_keywords() -> None:
    assert p.suggest_source("NEFT SALARY ACME") == "Salary"
    assert p.suggest_source("INTEREST CREDIT") == "Interest"
    assert p.suggest_source("mystery credit") == "Other"


def test_guess_method_defaults_to_bank() -> None:
    assert p.guess_method("UPI/abc/Dr/x") == "UPI"
    assert p.guess_method("ATM CASH WDL") == "Cash"
    assert p.guess_method("NEFT TRANSFER") == "Bank"


def test_apply_suggestions_fills_by_direction() -> None:
    rows = [
        p.make_row("2026-01-16", "UPI/SWIGGY", 486.0, "debit"),
        p.make_row("2026-01-17", "NEFT SALARY", 188158.0, "credit"),
    ]
    p.apply_suggestions(rows, categories=["Dining", "Other"], sources=["Salary", "Other"])
    assert rows[0]["category"] == "Dining" and rows[0]["source"] == "" and rows[0]["method"]
    assert rows[1]["source"] == "Salary" and rows[1]["category"] == ""


def test_apply_suggestions_falls_back_when_category_deleted() -> None:
    rows = [p.make_row("2026-01-16", "UPI/SWIGGY", 486.0, "debit")]
    # User has removed "Dining" from their categories -> fall back to "Other".
    p.apply_suggestions(rows, categories=["Groceries", "Other"], sources=["Other"])
    assert rows[0]["category"] == "Other"


# ---------------------------------------------------------------- income dedupe key


def test_income_dedupe_key_matches_on_date_amount_text() -> None:
    a = {"date": "2026-01-17", "amount": 188158.0, "notes": "NEFT SALARY", "source": "Salary"}
    b = {"date": "2026-01-17", "amount": 188158.00, "notes": "neft salary", "source": "Salary"}
    c = {"date": "2026-01-18", "amount": 188158.0, "notes": "NEFT SALARY", "source": "Salary"}
    diff_amt = {"date": "2026-01-17", "amount": 999.0, "notes": "NEFT SALARY", "source": "Salary"}
    diff_txt = {"date": "2026-01-17", "amount": 188158.0, "notes": "RENT RECD", "source": "Salary"}
    assert svc.income_dedupe_key(a) == svc.income_dedupe_key(b)  # case-insensitive, same day
    assert svc.income_dedupe_key(a) != svc.income_dedupe_key(c)  # different date
    assert svc.income_dedupe_key(a) != svc.income_dedupe_key(diff_amt)  # different amount
    assert svc.income_dedupe_key(a) != svc.income_dedupe_key(diff_txt)  # different text


# ---------------------------------------------------------------- decrypt / open (blank PDFs)


def _blank_pdf(password: str | None = None) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_open_document_opens_unencrypted() -> None:
    doc = p.open_document(_blank_pdf(), password="")
    try:
        assert len(doc.pages) == 1
    finally:
        doc.close()


def test_open_document_decrypts_with_correct_password() -> None:
    doc = p.open_document(_blank_pdf("s3cret"), password="s3cret")
    try:
        assert len(doc.pages) == 1
    finally:
        doc.close()


def test_open_document_rejects_wrong_password() -> None:
    try:
        p.open_document(_blank_pdf("s3cret"), password="nope")
        raise AssertionError("expected PdfImportError")
    except p.PdfImportError as exc:
        assert "password" in str(exc).lower()


def test_open_document_requires_password_when_encrypted() -> None:
    try:
        p.open_document(_blank_pdf("s3cret"), password="")
        raise AssertionError("expected PdfImportError")
    except p.PdfImportError as exc:
        assert "password-protected" in str(exc).lower()


def test_looks_scanned_flags_empty_text() -> None:
    assert p.looks_scanned("   \n  ") is True
    assert p.looks_scanned("Date Particulars Debit Credit Balance 16-01-2026 500.00") is False
