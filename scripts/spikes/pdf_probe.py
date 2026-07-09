"""Sprint-05 throwaway spike: probe a real bank-statement PDF.

Proves whether we can (a) decrypt a password-protected statement, (b) tell text PDFs
apart from scanned images, and (c) extract the transaction table with pdfplumber. It
does NOT touch the app -- it only informs the S06 import sprint. See README.md.

Run (project convention: direct file path, not a bare `uv run <tool>` trampoline):

    uv run python scripts/spikes/pdf_probe.py "docs/scratch/Federal bank.pdf" --password <PASSWORD>
    uv run python scripts/spikes/pdf_probe.py "docs/scratch/Kerala_gramin_bank.pdf"

Prints a REDACTED summary (digits masked) and writes the full raw extraction to a
gitignored dump next to the PDF (`<name>.probe.txt`).
"""

import argparse
import os
import re
import sys
from io import BytesIO
from pathlib import Path

import pdfplumber
from pypdf import PdfReader
from pypdf.errors import DependencyError, PdfReadError

# A page with fewer than this many extractable characters is treated as image-only.
SCANNED_CHAR_THRESHOLD = 20

# Header keywords used to guess which column is which. Order matters only for display.
COLUMN_KEYWORDS: dict[str, list[str]] = {
    "date": ["value date", "txn date", "tran date", "transaction date", "date", "posting date"],
    "description": ["narration", "particulars", "description", "remarks", "details", "transaction"],
    "debit": ["withdrawal", "debit", "paid out", "dr amount", "amount (dr)", "withdrawals"],
    "credit": ["deposit", "credit", "paid in", "cr amount", "amount (cr)", "deposits"],
    "balance": ["closing balance", "running balance", "balance"],
    "amount": ["amount"],
    "drcr": ["dr/cr", "cr/dr", "type", "indicator"],
}

DATE_RE = re.compile(
    r"^\s*\d{1,2}[-/.](?:\d{1,2}|[A-Za-z]{3})[-/.]\d{2,4}\s*$",
)


def mask_digits(text: str) -> str:
    """Replace every digit with '#' so amounts / account numbers never hit the screen."""
    return re.sub(r"\d", "#", text)


def looks_like_date(cell: str) -> bool:
    """True if the cell reads like a transaction date (dd/mm/yyyy, dd-Mon-yy, etc.)."""
    return bool(DATE_RE.match(cell.replace("\n", " ")))


def cell(row: list[str | None], index: int) -> str:
    """Safe cell access: None -> '' and stripped."""
    if 0 <= index < len(row):
        return (row[index] or "").strip()
    return ""


def detect_columns(header: list[str | None]) -> dict[str, int]:
    """Map each known field to the column index whose header text best matches it."""
    normalised = [cell(header, i).lower().replace("\n", " ") for i in range(len(header))]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for field, keywords in COLUMN_KEYWORDS.items():
        for kw in keywords:
            match = next((i for i, h in enumerate(normalised) if kw in h and i not in used), None)
            if match is not None:
                mapping[field] = match
                used.add(match)
                break
    return mapping


def find_header_row(table: list[list[str | None]]) -> int:
    """Return the index of the row that looks most like a column header, else -1."""
    best_idx, best_score = -1, 0
    all_kw = [kw for kws in COLUMN_KEYWORDS.values() for kw in kws]
    for i, row in enumerate(table[:6]):  # header is always near the top of a table
        text = " ".join((c or "").lower() for c in row)
        score = sum(1 for kw in all_kw if kw in text)
        if score > best_score:
            best_idx, best_score = i, score
    return best_idx if best_score >= 2 else -1


def open_with_pypdf(raw: bytes, password: str | None) -> tuple[bool, str]:
    """Report encryption + whether pypdf alone can open it. Returns (opened_ok, note)."""
    try:
        reader = PdfReader(BytesIO(raw))
    except PdfReadError as exc:
        return False, f"pypdf could not read the file: {exc}"

    if not reader.is_encrypted:
        return True, "not encrypted"

    if not password:
        return False, "ENCRYPTED but no password supplied (pass --password or MONEYBOX_PDF_PW)"

    try:
        result = reader.decrypt(password)
    except DependencyError as exc:
        # AES support needs `cryptography`; if that path ever fails, pikepdf is the fallback.
        return False, f"pypdf lacks a cipher dependency ({exc}); pikepdf fallback needed"
    except (PdfReadError, NotImplementedError) as exc:
        return False, f"pypdf cannot decrypt this cipher ({exc}); pikepdf fallback needed"

    # pypdf >= 3 returns a PasswordType enum: 0 = failed, 1 = user pw, 2 = owner pw.
    if int(result) == 0:
        return False, "wrong password (pypdf rejected it)"
    kind = "owner password" if int(result) == 2 else "user password"
    # Force a page access to confirm the decrypted content is actually usable.
    _ = len(reader.pages)
    return True, f"decrypted by pypdf ({kind})"


def build_report(path: Path, password: str | None) -> tuple[list[str], list[str]]:
    """Run the probe. Returns (redacted stdout lines, full unredacted dump lines).

    Redacted lines are safe to print; dump lines contain real PII and must only ever be
    written to the gitignored dump file, never to the screen.
    """
    raw = path.read_bytes()
    opened_ok, decrypt_note = open_with_pypdf(raw, password)

    lines: list[str] = []
    dump: list[str] = []
    lines.append(f"file            : {path.name}  ({len(raw) // 1024} KB)")
    lines.append(f"pypdf decrypt   : {decrypt_note}")

    if not opened_ok:
        lines.append("verdict         : could not open -- see note above. Nothing extracted.")
        return lines, dump

    # pdfplumber (via pdfminer) opens encrypted PDFs directly with the same password.
    try:
        pdf = pdfplumber.open(BytesIO(raw), password=password or "")
    except Exception as exc:  # noqa: BLE001 - spike: report any pdfminer failure, don't crash
        lines.append(f"pdfplumber      : failed to open ({type(exc).__name__}: {exc})")
        return lines, dump

    with pdf:
        pages = pdf.pages
        char_counts: list[int] = []
        all_tables: list[list[list[str | None]]] = []
        for page in pages:
            # dedupe_chars removes overprinted duplicate glyphs (some banks, e.g. Kerala
            # Gramin, paint each character 2-4x for a faux-bold effect, which otherwise
            # comes out as "CCUUSSTTOOMMEERR"). Harmless no-op for clean PDFs like Federal.
            clean = page.dedupe_chars(tolerance=1)
            text = clean.extract_text() or ""
            char_counts.append(len(text.strip()))
            all_tables.extend(clean.extract_tables() or [])
            dump.append(f"----- page {page.page_number} raw text -----")
            dump.append(text)

        total_chars = sum(char_counts)
        scanned = all(c < SCANNED_CHAR_THRESHOLD for c in char_counts) if char_counts else True
        lines.append(f"pages           : {len(pages)}")
        lines.append(f"extractable text: {total_chars} chars  (per page: {char_counts})")
        lines.append(
            "verdict         : "
            + ("SCANNED / image-only -> needs OCR (out of S06 scope)" if scanned else "TEXT PDF")
        )
        lines.append(f"tables found    : {len(all_tables)}")

        # A statement table can span pages; pdfplumber returns one table per page and
        # the header appears only on page 1. So find the header in any table, then treat
        # every table's rows as one concatenated set.
        header_ti = header_hi = -1
        for ti, t in enumerate(all_tables):
            hi = find_header_row(t)
            if hi >= 0:
                header_ti, header_hi = ti, hi
                break

        all_rows = [r for t in all_tables for r in t]
        if header_ti >= 0:
            header = all_tables[header_ti][header_hi]
            cols = detect_columns(header)
            date_idx = cols.get("date", 0)
            txn_rows = [r for r in all_rows if looks_like_date(cell(r, date_idx))]
            lines.append(f"table (all pages): {len(all_rows)} rows x {len(header)} cols")
            # Mask the header too: a bank banner (account no / name) can be misdetected
            # as the header row, and the redaction contract is "mask anything printed".
            masked_header = [mask_digits((c or "").replace("\n", " ")) for c in header]
            lines.append(f"header row      : {masked_header}")
            lines.append(f"detected columns: {cols}")
            lines.append(f"transaction rows: {len(txn_rows)} date-like of {len(all_rows)} total")
            lines.append("sample rows (digits masked, cells truncated):")
            for r in txn_rows[:5]:
                shown = [mask_digits(cell(r, i))[:24] for i in range(len(r))]
                lines.append(f"  {shown}")
        elif all_tables:
            lines.append(f"tables          : {len(all_tables)} found but no header row detected")
        else:
            lines.append("tables          : none -- borderless layout; needs text/position parsing")

        # Full, unredacted table dump goes to the gitignored file only.
        for t_no, t in enumerate(all_tables):
            dump.append(f"----- table {t_no} ({len(t)} rows) -----")
            for r in t:
                dump.append(" | ".join((c or "").replace("\n", " / ") for c in r))

    return lines, dump


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe a bank-statement PDF (spike).")
    parser.add_argument("pdf", type=Path, help="path to the statement PDF")
    parser.add_argument(
        "--password",
        default=os.environ.get("MONEYBOX_PDF_PW"),
        help="PDF password (or set MONEYBOX_PDF_PW); omit for unprotected files",
    )
    args = parser.parse_args()

    if not args.pdf.exists():
        print(f"error: file not found: {args.pdf}", file=sys.stderr)
        return 2

    redacted, dump = build_report(args.pdf, args.password)

    print("\n=== PDF PROBE (redacted) ===")
    for line in redacted:
        print(line)

    if dump:
        dump_path = args.pdf.with_suffix(args.pdf.suffix + ".probe.txt")
        dump_path.write_text("\n".join(dump), encoding="utf-8")
        print(f"\nfull raw extraction (gitignored) -> {dump_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
