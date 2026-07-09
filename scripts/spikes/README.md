# Sprint-05 PDF import spike

Throwaway probe to de-risk the S06 bank-statement import. It does **not** touch the
app — it just proves we can decrypt + extract a real statement, and tells us whether
each PDF is text or a scanned image.

## Privacy — read first

- Real statements and any raw extract dumps live under `docs/scratch/`, which is
  **gitignored** (`*.pdf` is ignored everywhere too). Nothing sensitive is committed.
- The PDF password is passed **transiently** — as a CLI argument or the
  `MONEYBOX_PDF_PW` environment variable. It is never written to any file.
- The findings write-up (`docs/sprints/sprint-05/findings.md`) is **redacted**: no
  account numbers, identity-linked balances, or names.

## Where to drop files

Put the statement PDFs here (already gitignored):

```
docs/scratch/Federal bank.pdf          # password-protected
docs/scratch/Kerala_gramin_bank.pdf    # no password
```

## Run it

Use `python -m` / a direct file path (project convention — bare `uv run <tool>`
trampolines fail on this machine; see lesson L1):

```powershell
# Federal (password-protected) — pass the password as an argument:
uv run python scripts/spikes/pdf_probe.py "docs/scratch/Federal bank.pdf" --password <PASSWORD>

# ...or via the environment variable instead of --password:
$env:MONEYBOX_PDF_PW = "<PASSWORD>"
uv run python scripts/spikes/pdf_probe.py "docs/scratch/Federal bank.pdf"

# Kerala Gramin (no password):
uv run python scripts/spikes/pdf_probe.py "docs/scratch/Kerala_gramin_bank.pdf"
```

The script prints a **redacted** summary (page count, encrypted?, decrypt method,
text-vs-scanned, table/column detection, row counts) and writes the **full** raw
extraction to a gitignored dump next to the PDF (`<name>.probe.txt` under
`docs/scratch/`) for your own eyes only.
