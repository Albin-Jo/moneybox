"""PDF bank-statement extraction for the import wizard (sprint 06).

Two parser families, per the S05 spike (docs/sprints/sprint-05/findings.md):

  * ruled-table (Federal, and the Generic profile for SBI/HDFC/IndusInd): pdfplumber's
    default table extraction, concatenate the per-page tables, carry the page-1 header,
    date-gate junk rows. Debit vs credit is by column.
  * borderless-text (Kerala Gramin): ``page.dedupe_chars`` to remove the doubled
    (overprinted) glyphs, then rebuild rows from word x/y positions. Debit vs credit is
    by which x-band the single amount sits in.

pdfplumber/pypdf are imported lazily inside the I/O functions so the rest of the app --
and every test that never touches a PDF -- does not depend on them at import time.

Design note (testability, plan decision D4): the PDF *I/O* (open/decrypt, pull tables,
pull words) is kept separate from the *pure* row-assembly transforms
``rows_from_tables`` / ``rows_from_words``. The transforms take already-extracted
pdfplumber-shaped data, so they are unit-tested on synthetic inputs -- no real statement
file (which carries real account data and a real password) ever enters the repo. Real
Federal/Gramin files are validated manually and recorded in the sprint test report.

Spike limitations carried forward (S05 findings section 7): one statement per bank was
sampled, over one 6-month period; layouts can vary by period/branch/account type. Only
Federal and Kerala Gramin are validated -- SBI/HDFC/IndusInd go through the Generic
ruled-table + user column-map path, not a bespoke, tested parser.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any, TypedDict

from . import services as svc

# ---------------------------------------------------------------- bank profiles

# Stable keys used in the upload form and PROFILES; labels are shown in the dropdown.
BANK_FEDERAL = "federal"
BANK_GRAMIN = "gramin"
BANK_GENERIC = "generic"

BANKS: list[tuple[str, str]] = [
    (BANK_FEDERAL, "Federal Bank"),
    (BANK_GRAMIN, "Kerala Gramin Bank"),
    (BANK_GENERIC, "Generic ruled table (SBI / HDFC / IndusInd / other)"),
]


class ColumnMap(TypedDict):
    """Zero-based column indices into a ruled-table row. ``debit`` and ``credit`` are
    separate columns (exactly one is filled per transaction row -- the cleanest signal
    for direction). A profile with ``debit == credit`` means a single signed-amount
    column, handled by the user-driven Generic path only."""

    date: int
    description: int
    debit: int
    credit: int


# Federal Bank, validated in the S05 spike (findings section 4). Ten columns; the
# transaction date is col 0, Particulars col 2 (multi-line, one cell), Withdrawals
# (debit) col 6, Deposits (credit) col 7.
PROFILES: dict[str, ColumnMap] = {
    BANK_FEDERAL: {"date": 0, "description": 2, "debit": 6, "credit": 7},
}


# ---------------------------------------------------------------- draft-row model


class DraftRow(TypedDict):
    """One reviewable transaction produced by an extractor. ``category`` (debits) and
    ``source`` (credits) are filled by the categorise step; ``exclude`` defaults False
    and is flipped in the review grid. ``date`` is normalised to ``YYYY-MM-DD``."""

    date: str
    description: str
    amount: float
    direction: str  # "debit" -> expense, "credit" -> income
    category: str
    source: str
    method: str
    exclude: bool


def make_row(date: str, description: str, amount: float, direction: str) -> DraftRow:
    """Build a DraftRow with the categorise/exclude fields at their defaults."""
    return {
        "date": date,
        "description": " ".join((description or "").split()),
        "amount": round(float(amount), 2),
        "direction": "credit" if direction == "credit" else "debit",
        "category": "",
        "source": "",
        "method": "",
        "exclude": False,
    }


# ---------------------------------------------------------------- results / errors


class PdfImportError(Exception):
    """An extraction failure whose message is safe to show the user verbatim."""


@dataclass
class ExtractResult:
    """What the route needs: the reviewable rows, the raw text (shown as a fallback so a
    bad parse never silently drops transactions), and any non-fatal warnings."""

    rows: list[DraftRow]
    raw_text: str = ""
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- lazy imports


def _pypdf() -> Any:
    import pypdf

    return pypdf


def _pdfplumber() -> Any:
    import pdfplumber

    return pdfplumber


# ---------------------------------------------------------------- I/O: open + decrypt

# Below this many extractable characters across the whole document, we treat the PDF as
# scanned/image-only rather than returning an empty grid (S05 findings section 3).
_SCANNED_CHAR_THRESHOLD = 40


def open_document(data: bytes, password: str = "") -> Any:
    """Open (and if needed decrypt) a statement PDF, returning an open pdfplumber PDF.

    Raises PdfImportError with a distinct, user-facing message for: unreadable file,
    password required, wrong password, and an unsupported cipher (the documented,
    uninstalled ``pikepdf`` fallback branch). Caller is responsible for closing / using
    the returned object as a context manager.
    """
    pypdf = _pypdf()
    pdfplumber = _pdfplumber()

    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - any pypdf read failure is "not a real PDF"
        raise PdfImportError(
            "Could not read that file. Make sure it is a real PDF statement."
        ) from exc

    if reader.is_encrypted:
        if not password:
            raise PdfImportError(
                "This statement is password-protected. Enter its password and try again."
            )
        try:
            decrypted = reader.decrypt(password)
        except pypdf.errors.DependencyError as exc:
            # pypdf could not handle this cipher. This is the R6/spike fallback point:
            # keep it a clear instruction, not a stack trace.
            raise PdfImportError(
                "This statement uses an encryption this app cannot open yet. Install the "
                "optional fallback with 'uv add pikepdf' and try again."
            ) from exc
        # decrypt() returns PasswordType (NOT_DECRYPTED == 0 is the only falsy value).
        if not decrypted:
            raise PdfImportError("Wrong password for this statement. Check it and try again.")

    try:
        return pdfplumber.open(io.BytesIO(data), password=password or "")
    except Exception as exc:  # noqa: BLE001 - surface a clean message, not pdfminer internals
        raise PdfImportError("Could not open that PDF for extraction.") from exc


def raw_text(doc: Any) -> str:
    """Concatenate extractable text across pages (used for scan-detection and the
    review-screen raw-text fallback). Never raises on a page that yields nothing."""
    parts: list[str] = []
    for page in doc.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - a single bad page must not sink the whole import
            parts.append("")
    return "\n".join(parts)


def looks_scanned(text: str) -> bool:
    """True when the document has almost no extractable text -- i.e. an image-only PDF
    that would need OCR (out of scope). Reported clearly rather than shown as an empty
    grid."""
    return len(text.strip()) < _SCANNED_CHAR_THRESHOLD


# ---------------------------------------------------------- ruled-table family (pure)


def _tables_from_doc(doc: Any) -> list[list[list[str | None]]]:
    """Pull every ruled table from every page, in reading order. pdfplumber returns one
    table per page for these statements and the header row only on page 1 (S05 findings
    section 4); ``rows_from_tables`` concatenates them and date-gates the header away."""
    tables: list[list[list[str | None]]] = []
    for page in doc.pages:
        for table in page.extract_tables() or []:
            tables.append(table)
    return tables


def rows_from_tables(tables: list[list[list[str | None]]], profile: ColumnMap) -> list[DraftRow]:
    """Pure transform: per-page ruled tables -> draft rows, driven by a column map.

    Concatenates the tables, then keeps only rows whose *date column* parses as a date --
    which drops the header, ``Opening Balance`` and ``GRAND TOTAL`` rows automatically,
    since those have an empty date cell (S05 findings section 4). Direction is by column:
    a parseable amount in the withdrawals/debit column makes an expense, in the
    deposits/credit column an income. The multi-line Particulars cell (one cell with
    embedded newlines) is collapsed to spaces by ``make_row``.

    Limitation (S05 findings section 7): validated against a single Federal statement over
    one period; other periods/branches/account types may shift columns -- the review grid
    and raw-text fallback are the backstop.
    """
    di, ci = profile["date"], profile["description"]
    wi, cri = profile["debit"], profile["credit"]
    need = max(di, ci, wi, cri)
    rows: list[DraftRow] = []
    for table in tables:
        for cells in table:
            if cells is None or len(cells) <= need:
                continue
            d = svc.parse_any_date((cells[di] or "").strip())
            if d is None:
                continue  # header / summary rows have no date -> skip
            debit = svc.parse_amount(cells[wi] or "")
            credit = svc.parse_amount(cells[cri] or "")
            desc = cells[ci] or ""
            if debit:
                rows.append(make_row(d.strftime("%Y-%m-%d"), desc, debit, "debit"))
            elif credit:
                rows.append(make_row(d.strftime("%Y-%m-%d"), desc, credit, "credit"))
            # a dated row with no amount in either column is not a transaction -> skip
    return rows


def rows_from_mapped(
    rows: list[list[str | None]], date_idx: int, desc_idx: int, amount_idx: int
) -> list[DraftRow]:
    """Generic-profile transform for the unsampled banks (SBI/HDFC/IndusInd).

    We do not know their layouts, so the user maps a single Date/Description/Amount set
    (same as the CSV wizard) and every row becomes a *debit* draft; the human flips the
    credits in the review grid. This deliberately leans on the review step as the
    accuracy backstop rather than guessing a debit/credit column split we cannot test.
    """
    need = max(date_idx, desc_idx, amount_idx)
    out: list[DraftRow] = []
    for cells in rows:
        if cells is None or len(cells) <= need:
            continue
        d = svc.parse_any_date((cells[date_idx] or "").strip())
        amt = svc.parse_amount(cells[amount_idx] or "")
        if d is None or not amt:
            continue
        out.append(make_row(d.strftime("%Y-%m-%d"), cells[desc_idx] or "", amt, "debit"))
    return out


# --------------------------------------------------- borderless-text family (Gramin)

# Lines whose text contains any of these are summary/header/footer, never transactions,
# and must not be merged into a previous row's description either (S05 findings 5b).
_GRAMIN_JUNK = (
    "opening balance",
    "closing balance",
    "particulars",  # the (possibly repeated) column header line
    "brought forward",
    "carried forward",
    "grand total",
    "statement of account",
    "this is a computer",
    "page ",
)

# Header tokens -> the logical column we care about. "Instrument No" and "Balance" are
# detected only so their words are pulled away from the Debit/Credit bands (and then
# ignored); without them a right-hand balance figure would be misread as a credit.
_GRAMIN_HEADERS: dict[str, str] = {
    "date": "date",
    "particulars": "desc",
    "instrument": "instrument",
    "debit": "debit",
    "credit": "credit",
    "balance": "balance",
}


def _word_center(w: dict[str, Any]) -> float:
    return (float(w["x0"]) + float(w["x1"])) / 2.0


def _cluster_lines(words: list[dict[str, Any]], tol: float = 3.0) -> list[list[dict[str, Any]]]:
    """Group a single page's words into visual lines by their ``top`` (y) coordinate,
    each line sorted left-to-right. Assumes one page's words (tops do not repeat)."""
    ordered = sorted(words, key=lambda w: (float(w["top"]), float(w["x0"])))
    lines: list[list[dict[str, Any]]] = []
    anchor: float | None = None
    for w in ordered:
        top = float(w["top"])
        if anchor is None or abs(top - anchor) > tol:
            lines.append([w])
            anchor = top
        else:
            lines[-1].append(w)
    for line in lines:
        line.sort(key=lambda w: float(w["x0"]))
    return lines


def header_columns(words: list[dict[str, Any]]) -> dict[str, float]:
    """Locate the Gramin header words and return each logical column's x-center. Data
    words are later assigned to the nearest of these centers."""
    cols: dict[str, float] = {}
    for w in words:
        token = w["text"].strip().lower()
        for prefix, name in _GRAMIN_HEADERS.items():
            if name not in cols and token.startswith(prefix):
                cols[name] = _word_center(w)
    return cols


def _first_amount(tokens: list[str]) -> float | None:
    for t in tokens:
        amt = svc.parse_amount(t)
        if amt:
            return amt
    return None


def rows_from_words(words: list[dict[str, Any]], columns: dict[str, float]) -> list[DraftRow]:
    """Pure transform: one deduped Gramin page's words + header column centers -> rows.

    Clusters words into lines, assigns each word to the nearest header column, and:
      * a line whose date-column word parses as a date is a transaction; its amount comes
        from whichever of the Debit/Credit bands holds a number (direction by band), with
        the UPI ``/Cr/`` vs ``/Dr/`` token as a tie-breaker;
      * a line with no date but with description text (and not a summary/header line) is a
        wrapped description -> merged into the previous row;
      * summary/header/footer lines are skipped.

    Callers must first run ``page.dedupe_chars(tolerance=1)`` to remove the overprinted
    doubled glyphs (S05 findings 5a); this function assumes clean, de-duplicated text.

    Limitation (S05 findings 5b, 7): validated against one Gramin statement; a description
    that wraps across a *page* boundary is not merged. The review grid is the backstop.
    """
    if "date" not in columns or "desc" not in columns:
        return []
    rows: list[DraftRow] = []
    for line in _cluster_lines(words):
        buckets: dict[str, list[str]] = {"date": [], "desc": [], "debit": [], "credit": []}
        for w in line:
            col = min(columns.items(), key=lambda kv: abs(kv[1] - _word_center(w)))[0]
            if col in buckets:
                buckets[col].append(w["text"])
        low = " ".join(w["text"] for w in line).strip().lower()
        date_tokens = buckets["date"]
        d = svc.parse_any_date(date_tokens[0].strip()) if date_tokens else None

        if d is None:
            is_junk = any(k in low for k in _GRAMIN_JUNK)
            if rows and buckets["desc"] and not is_junk:
                merged = f"{rows[-1]['description']} {' '.join(buckets['desc'])}"
                rows[-1]["description"] = " ".join(merged.split())
            continue

        debit = _first_amount(buckets["debit"])
        credit = _first_amount(buckets["credit"])
        desc = " ".join(buckets["desc"])
        desc_low = desc.lower()
        if "/dr/" in desc_low:
            direction, amount = "debit", (debit or credit)
        elif "/cr/" in desc_low:
            direction, amount = "credit", (credit or debit)
        elif debit and not credit:
            direction, amount = "debit", debit
        elif credit and not debit:
            direction, amount = "credit", credit
        elif debit and credit:
            direction, amount = "debit", debit  # both bands numeric (rare) -> default debit
        else:
            continue  # a dated line with no amount is not a transaction
        if not amount:
            continue
        rows.append(make_row(d.strftime("%Y-%m-%d"), desc, amount, direction))
    return rows


def _rows_gramin(doc: Any) -> list[DraftRow]:
    """I/O wrapper: dedupe each page's chars, extract words, and assemble rows. Column
    centers are taken from the page-1 header and reused for later pages."""
    columns: dict[str, float] = {}
    rows: list[DraftRow] = []
    for page in doc.pages:
        deduped = page.dedupe_chars(tolerance=1)
        words = deduped.extract_words()
        if not columns:
            columns = header_columns(words)
        rows.extend(rows_from_words(words, columns))
    return rows


# ---------------------------------------------------------------- orchestrator


def extract(data: bytes, bank: str, password: str = "") -> ExtractResult:
    """Open, decrypt if needed, and extract reviewable draft rows for a *validated* bank
    (Federal ruled-table or Kerala Gramin borderless).

    The Generic bank does NOT come through here: it has no fixed layout, so the route
    flattens its tables (``generic_table_rows``), lets the user map columns, and builds
    rows with ``rows_from_mapped``. Raises PdfImportError with a user-facing message on
    decrypt/scan/unknown-bank failures.
    """
    doc = open_document(data, password)
    try:
        text = raw_text(doc)
        if looks_scanned(text):
            raise PdfImportError(
                "This looks like a scanned or photographed statement (no selectable text). "
                "OCR is not supported -- please use a digital PDF downloaded from net-banking."
            )
        if bank == BANK_GRAMIN:
            rows = _rows_gramin(doc)
        elif bank == BANK_FEDERAL:
            rows = rows_from_tables(_tables_from_doc(doc), PROFILES[BANK_FEDERAL])
        else:
            raise PdfImportError("Unknown bank profile.")
    finally:
        doc.close()

    warnings: list[str] = []
    if not rows:
        warnings.append(
            "No transactions were detected. Check the raw text below, or try a different "
            "bank profile."
        )
    return ExtractResult(rows=rows, raw_text=text, warnings=warnings)


def generic_table_rows(data: bytes, password: str = "") -> tuple[list[str], list[list[str]]]:
    """For the Generic column-map screen: flatten every ruled table into a header row +
    data rows (the same (headers, rows) shape the CSV wizard maps). The first table row
    is treated as the header. Returns ([], []) when no table is found."""
    doc = open_document(data, password)
    try:
        flat: list[list[str]] = []
        for table in _tables_from_doc(doc):
            for cells in table:
                flat.append([(c or "").replace("\n", " ").strip() for c in cells])
    finally:
        doc.close()
    if not flat:
        return [], []
    return flat[0], flat[1:]


# ---------------------------------------------------------------- auto-categorise

# Ordered keyword -> category rules; first match wins, so put specific before generic.
# Every category here must exist in main.DEFAULT_CATEGORIES; unknowns fall to "Other".
_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Dining", ("swiggy", "zomato", "restaurant", "cafe", "dominos", "mcdonald", "kfc")),
    ("Groceries", ("bigbasket", "blinkit", "zepto", "dmart", "d-mart", "grocery", "supermarket")),
    ("Fuel", ("petrol", "fuel", "hpcl", "iocl", "bpcl", "indian oil", "bharat petroleum", "shell")),
    (
        "Transport",
        ("uber", "ola ", "rapido", "irctc", "redbus", "metro", "toll", "fastag", "parking"),
    ),
    ("Health", ("pharmacy", "medical", "hospital", "clinic", "apollo", "medplus", "pharmeasy")),
    (
        "Subscriptions",
        ("netflix", "spotify", "hotstar", "prime video", "youtube", "adobe", "icloud"),
    ),
    ("Shopping", ("amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa", "lifestyle", "mall")),
    (
        "Utilities",
        (
            "electricity",
            "bescom",
            "kseb",
            "bsnl",
            "jio",
            "airtel",
            "broadband",
            "recharge",
            "dth",
            "gas",
            "water bill",
        ),
    ),
    (
        "Travel",
        ("makemytrip", "goibibo", "airbnb", "oyo", "indigo", "air india", "vistara", "flight"),
    ),
    ("Entertainment", ("bookmyshow", "pvr", "inox", "cinema", "movie")),
    ("Investments", ("mutual fund", "sip", "zerodha", "groww", "upstox", "demat", "nps", "ppf")),
    ("Education", ("school", "college", "tuition", "udemy", "coursera", "byju", "tuition fee")),
    ("Housing", ("rent", "maintenance", "society charge", "landlord")),
]

# Keyword -> income source (credit rows). Must exist in main.DEFAULT_SOURCES.
_SOURCE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Salary", ("salary", "payroll", "wages", "sal cr")),
    ("Interest", ("interest", "int.pd", "int pd", "intt", "int cr")),
    ("Refund", ("refund", "rvsl", "reversal", "cashback")),
    ("Rent", ("rent recd", "rent received", "rental")),
    ("Bonus", ("bonus", "incentive")),
    ("Freelance", ("freelance", "invoice", "consult")),
]

# Keyword -> payment method for imported expenses (best-effort; user can fix later).
_METHOD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("UPI", ("upi", "vpa", "@")),
    ("Cash", ("atm", "cash wdl", "cash withdrawal", "cwdr", "self")),
    ("Card", ("pos ", "card ", "debit card", "credit card", "ecom")),
]


def _match(description: str, rules: list[tuple[str, tuple[str, ...]]], default: str) -> str:
    low = (description or "").lower()
    for label, keywords in rules:
        if any(k in low for k in keywords):
            return label
    return default


def suggest_category(description: str) -> str:
    """Best-effort spending category for a debit row; "Other" when nothing matches."""
    return _match(description, _CATEGORY_RULES, "Other")


def suggest_source(description: str) -> str:
    """Best-effort income source for a credit row; "Other" when nothing matches."""
    return _match(description, _SOURCE_RULES, "Other")


def guess_method(description: str) -> str:
    """Best-effort payment method for an imported expense; "Bank" (the statement itself)
    when no UPI/ATM/card marker is present."""
    return _match(description, _METHOD_RULES, "Bank")


def apply_suggestions(
    rows: list[DraftRow], categories: list[str], sources: list[str]
) -> list[DraftRow]:
    """Fill each draft row's category (debits) / source (credits) / method in place. A
    suggestion the user has since deleted from their lists falls back to "Other"."""
    for row in rows:
        if row["direction"] == "credit":
            source = suggest_source(row["description"])
            row["source"] = source if source in sources else "Other"
            row["category"] = ""
            row["method"] = ""
        else:
            category = suggest_category(row["description"])
            row["category"] = category if category in categories else "Other"
            row["source"] = ""
            row["method"] = guess_method(row["description"])
    return rows
