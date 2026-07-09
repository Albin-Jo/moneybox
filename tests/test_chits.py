"""Sprint 07 — chitty (chit-fund) tracker.

Covers the pure chit maths (net position, position-at-a-date, summary), the chit term in
`net_worth()` and `net_worth_trend()` (positive receivable, negative after a payout,
completed excluded, all-buckets sum), the CRUD + entry-mirroring routes (a payment mirrors
into one tagged expense, a payout into one tagged income, edits update the SAME record with
no duplicate — the L3 guard — and clears/deletes remove the mirror), and the rendered Chits
list + detail pages (row-only assertions, L9).

FIXED_TODAY is 2026-07-15, so the 6-month net-worth trend window is Feb..Jul 2026.
"""

from datetime import date

from fastapi.testclient import TestClient

from app import services as svc
from app import storage


def _chit(
    cid: str = "c1",
    *,
    name: str = "Test Chit",
    organizer: str = "Org",
    months: int = 20,
    installment: float = 10000,
    start: str = "2026-01",
    completed: bool = False,
    entries: list | None = None,
) -> dict:
    return {
        "id": cid,
        "name": name,
        "organizer": organizer,
        "total_value": float(installment * months),
        "months": months,
        "installment": float(installment),
        "start_month": start,
        "completed": completed,
        "entries": entries if entries is not None else [],
    }


def _entry(
    month: str,
    paid: float,
    payout: float = 0.0,
    *,
    d: str | None = None,
    expense_id: str | None = None,
    income_id: str | None = None,
) -> dict:
    return {
        "id": "e_" + month,
        "month": month,
        "paid": float(paid),
        "payout": float(payout),
        "date": d or (month + "-01"),
        "notes": "",
        "expense_id": expense_id,
        "income_id": income_id,
    }


def _add_chit(
    client: TestClient,
    *,
    name: str = "Test Chit",
    organizer: str = "Org",
    months: int = 20,
    installment: int = 10000,
    start: str = "2026-01",
) -> str:
    client.post(
        "/chits/add",
        data={
            "name": name,
            "organizer": organizer,
            "total_value": str(installment * months),
            "months": str(months),
            "installment": str(installment),
            "start_month": start,
        },
        follow_redirects=False,
    )
    return str(storage.load("chits")[-1]["id"])


# ------------------------------------------------------------------ pure maths


def test_chit_net_position_receivable() -> None:
    chit = _chit(entries=[_entry("2026-01", 9000), _entry("2026-02", 8000)])
    assert svc.chit_net_position(chit) == 17000.0  # paid in, nothing drawn -> positive


def test_chit_net_position_negative_after_payout() -> None:
    chit = _chit(entries=[_entry("2026-01", 9000), _entry("2026-02", 9000, 200000)])
    # paid 18000, received 200000 -> you have drawn more than you paid (a payable)
    assert svc.chit_net_position(chit) == -182000.0


def test_chit_summary_fields() -> None:
    chit = _chit(
        months=4,
        installment=10000,
        entries=[_entry("2026-01", 9000), _entry("2026-02", 9500, 40000)],
    )
    s = svc.chit_summary(chit)
    assert s["contributed"] == 18500.0
    assert s["received"] == 40000.0
    assert s["net"] == -21500.0
    assert s["expected_total"] == 40000.0  # installment * months
    assert s["months_total"] == 4
    assert s["months_recorded"] == 2
    assert s["progress_pct"] == 50
    assert s["next_month"] == "2026-03"  # first scheduled month with no entry
    assert s["completed"] is False


def test_chit_position_at_counts_only_dated_entries() -> None:
    chit = _chit(
        entries=[
            _entry("2026-01", 9000, d="2026-01-05"),
            _entry("2026-02", 9000, d="2026-02-05"),
            _entry("2026-03", 0, 200000, d="2026-03-05"),
        ]
    )
    assert svc.chit_position_at(chit, date(2026, 1, 31)) == 9000.0
    assert svc.chit_position_at(chit, date(2026, 2, 28)) == 18000.0
    assert svc.chit_position_at(chit, date(2026, 3, 31)) == 18000.0 - 200000.0


def test_chit_schedule_months() -> None:
    assert svc.chit_schedule_months(_chit(months=3, start="2026-11")) == [
        "2026-11",
        "2026-12",
        "2027-01",
    ]


# ------------------------------------------------------------------ net worth


def test_net_worth_includes_chit(temp_storage: str) -> None:
    storage.save(
        "chits", [_chit(entries=[_entry("2026-01", 9000), _entry("2026-02", 8000)])], backup=False
    )
    nw = svc.net_worth()
    assert nw["chits"] == 17000.0
    assert nw["net"] == 17000.0  # everything else empty -> net is exactly the chit term


def test_net_worth_negative_chit_after_payout(temp_storage: str) -> None:
    storage.save(
        "chits",
        [_chit(entries=[_entry("2026-01", 9000), _entry("2026-02", 9000, 200000)])],
        backup=False,
    )
    nw = svc.net_worth()
    assert nw["chits"] == -182000.0
    assert nw["net"] == -182000.0  # a drawn-out chit lowers net worth


def test_net_worth_excludes_completed_chit(temp_storage: str) -> None:
    storage.save("chits", [_chit(completed=True, entries=[_entry("2026-01", 9000)])], backup=False)
    nw = svc.net_worth()
    assert nw["chits"] == 0.0  # completed -> residual already in cash, dropped
    assert nw["net"] == 0.0


def test_net_worth_all_buckets_sum(temp_storage: str) -> None:
    # L12: every bucket non-empty at once, so a bug reading the chit term from the wrong
    # list (or one bucket shadowing another) changes the total.
    storage.save("assets", [{"id": "as1", "value": 300000, "value_history": []}], backup=False)
    storage.save("accounts", [{"id": "a1", "balance": 120000}], backup=False)
    storage.save(
        "lending",
        [
            {"id": "l1", "direction": "lent", "amount": 50000, "date": "2026-01-01"},
            {"id": "l2", "direction": "borrowed", "amount": 20000, "date": "2026-01-01"},
        ],
        backup=False,
    )
    storage.save("chits", [_chit(entries=[_entry("2026-01", 9000)])], backup=False)
    nw = svc.net_worth()
    assert nw["assets"] == 300000.0
    assert nw["accounts"] == 120000.0
    assert nw["lent"] == 50000.0
    assert nw["borrowed"] == 20000.0  # a SUBTRACTED bucket is also non-zero (full L12)
    assert nw["chits"] == 9000.0
    # signed sum: the chit term adds, borrowed subtracts — a bug conflating them is caught
    assert nw["net"] == 300000.0 + 120000.0 + 50000.0 + 9000.0 - 20000.0


def test_net_worth_trend_includes_chit_stake(temp_storage: str, fixed_today: object) -> None:
    storage.save(
        "chits",
        [
            _chit(
                entries=[
                    _entry("2026-03", 10000, d="2026-03-10"),
                    _entry("2026-04", 10000, d="2026-04-10"),
                ]
            )
        ],
        backup=False,
    )
    out = svc.net_worth_trend(6)  # Feb, Mar, Apr, May, Jun, Jul
    assert len(out) == 6
    assert out[0]["net"] == 0.0  # Feb: before the first entry
    assert out[1]["net"] == 10000.0  # Mar: one payment counted
    assert out[-1]["net"] == 20000.0  # Jul (current): both payments
    assert out[-1]["net"] == svc.net_worth()["net"]  # current point matches the headline


def test_net_worth_trend_current_excludes_completed_chit(
    temp_storage: str, fixed_today: object
) -> None:
    # A completed chit drops out of the CURRENT point (matches net_worth()) but stays in the
    # past months where it was a real stake — the same rule closed loans use.
    storage.save(
        "chits",
        [_chit(completed=True, entries=[_entry("2026-03", 10000, d="2026-03-10")])],
        backup=False,
    )
    out = svc.net_worth_trend(6)
    assert out[1]["net"] == 10000.0  # March: still present in the past
    assert out[-1]["net"] == 0.0  # July (current): completed chit excluded


# ------------------------------------------------------------------ routes / mirroring


def test_chit_add_creates_chit(client: TestClient) -> None:
    client.post(
        "/chits/add",
        data={
            "name": "Margadarshi",
            "organizer": "MC",
            "total_value": "200000",
            "months": "20",
            "installment": "10000",
            "start_month": "2026-01",
        },
        follow_redirects=False,
    )
    c = storage.load("chits")[0]
    assert c["name"] == "Margadarshi"
    assert c["months"] == 20
    assert c["installment"] == 10000.0
    assert c["start_month"] == "2026-01"
    assert c["completed"] is False
    assert c["entries"] == []


def test_chit_entry_records_tagged_expense(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    exp = storage.load("expenses")
    assert len(exp) == 1
    assert exp[0]["amount"] == 9000.0
    assert exp[0]["category"] == "Chitty"
    assert exp[0]["chit_id"] == cid
    assert exp[0]["date"] == "2026-01-05"
    entry = storage.load("chits")[0]["entries"][0]
    assert entry["expense_id"] == exp[0]["id"]  # entry links to its mirrored expense
    assert storage.load("income") == []  # no payout -> no income


def test_chit_entry_payout_records_income(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-02", "paid": "9000", "payout": "200000", "date": "2026-02-05"},
        follow_redirects=False,
    )
    inc = storage.load("income")
    assert len(inc) == 1
    assert inc[0]["amount"] == 200000.0
    assert inc[0]["source"] == "Chit payout"
    assert inc[0]["chit_id"] == cid
    assert len(storage.load("expenses")) == 1  # the month's payment is still an expense


def test_chit_entry_edit_updates_same_expense(client: TestClient) -> None:
    # L3 guard: editing a month's payment must update the SAME expense, not orphan/duplicate.
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    eid = storage.load("expenses")[0]["id"]
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "8500", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    exp = storage.load("expenses")
    assert len(exp) == 1  # no duplicate
    assert exp[0]["id"] == eid  # same record
    assert exp[0]["amount"] == 8500.0  # amount updated
    assert len(storage.load("chits")[0]["entries"]) == 1  # one entry for the month


def test_chit_entry_clear_paid_removes_expense(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "0", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    assert storage.load("expenses") == []  # cleared to zero -> mirror removed
    assert storage.load("chits")[0]["entries"] == []  # empty entry dropped, not left as a zombie


def test_chit_entry_delete_removes_mirrors(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-02", "paid": "9000", "payout": "200000", "date": "2026-02-05"},
        follow_redirects=False,
    )
    assert len(storage.load("expenses")) == 1
    assert len(storage.load("income")) == 1
    client.post(f"/chits/{cid}/entry/2026-02/delete", follow_redirects=False)
    assert storage.load("expenses") == []
    assert storage.load("income") == []
    assert storage.load("chits")[0]["entries"] == []


def test_chit_delete_cascades_mirrors(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-02", "paid": "9000", "payout": "200000", "date": "2026-02-05"},
        follow_redirects=False,
    )
    client.post(f"/chits/{cid}/delete", follow_redirects=False)
    assert storage.load("chits") == []
    assert storage.load("expenses") == []  # cascade removed both mirrored expenses
    assert storage.load("income") == []  # and the payout income


def test_chit_complete_excludes_from_net_worth(client: TestClient) -> None:
    cid = _add_chit(client)
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    assert svc.net_worth()["chits"] == 9000.0
    client.post(f"/chits/{cid}/complete", follow_redirects=False)
    assert storage.load("chits")[0]["completed"] is True
    assert svc.net_worth()["chits"] == 0.0


# ------------------------------------------------------------------ render (L9)


def test_chits_page_renders_row(client: TestClient) -> None:
    cid = _add_chit(client, name="Margadarshi", organizer="Zeta Chit House")
    client.post(
        f"/chits/{cid}/entry",
        data={"month": "2026-01", "paid": "9000", "payout": "0", "date": "2026-01-05"},
        follow_redirects=False,
    )
    html = client.get("/chits").text
    # Organizer text appears ONLY inside a rendered chit row, never in a form label/placeholder.
    assert "Zeta Chit House" in html


def test_chit_detail_renders_schedule(client: TestClient) -> None:
    cid = _add_chit(client, name="Margadarshi", months=3, installment=10000, start="2026-01")
    # Record one month so the assertions target ENTRY-gated output, not just schedule
    # scaffolding that renders from months/start_month alone (L9).
    client.post(
        f"/chits/{cid}/entry",
        data={
            "month": "2026-01",
            "paid": "9000",
            "payout": "0",
            "date": "2026-01-05",
            "notes": "chit-note-xyz",
        },
        follow_redirects=False,
    )
    html = client.get(f"/chits/{cid}").text
    assert "Month 3" in html  # schedule scaffolding renders
    # The note and the recorded paid amount render ONLY for the recorded row (other months
    # default the paid input to the 10000 instalment and carry no note).
    assert "chit-note-xyz" in html
    assert 'value="9000.0"' in html
