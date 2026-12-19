"""The importer finds tables by their headers, so a tracker whose columns
move or whose rows shift still reads the same. The workbook here is built in
the test with made-up figures, laid out like the v9.x tracker."""

import datetime as dt

import openpyxl
import pytest

from sgengine import importer, record as rec, valuation, workbook

D = dt.datetime


def _table(ws, top, headers, rows):
    for c, h in enumerate(headers, start=1):
        ws.cell(top, c, h)
    for r, row in enumerate(rows, start=top + 1):
        for c, value in enumerate(row, start=1):
            ws.cell(r, c, value)


def make_tracker(path, shuffle=False, offset=0):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    inp = wb.create_sheet("Inputs")
    inp.cell(4 + offset, 1, "Valuation date"); inp.cell(4 + offset, 2, D(2026, 1, 26))
    inp.cell(5 + offset, 4, "Marks taken on"); inp.cell(5 + offset, 5, D(2026, 1, 26))
    heads = ["Bond", "ISIN", "Coupon", "Maturity", "Mark yield", "Source of the mark"]
    data = [["X30", "LKB00000X301", 0.10, D(2030, 8, 1), 0.109, "dealer"],
            ["Y36", "LKB00000Y361", 0.1085, D(2036, 8, 15), 0.121, "dealer"]]
    if shuffle:
        order = [4, 0, 5, 2, 1, 3]
        heads = [heads[i] for i in order]
        data = [[row[i] for i in order] for row in data]
    _table(inp, 8 + offset, heads, data)
    labels = [("Stated capital for thin cap (LKR)", 50_000_000), ("Thin-cap multiple (IRA s.18)", 4),
              ("Assumed MMF accrual rate p.a.", 0.08), ("FCT effective haircut, Leg A", 0.10)]
    for i, (label, value) in enumerate(labels):
        inp.cell(20 + offset + i, 1, label); inp.cell(20 + offset + i, 2, value)

    book = wb.create_sheet("Book")
    _table(book, 5 + offset, ["Lot", "Book", "Bond", "ISIN", "Confirmation", "Trade", "Value", "Face (LKR)",
                              "Cost yield", "Clean (FCT)", "Accrued (FCT)", "Settlement (FCT)"],
           [["A", "Carry", "X30", "LKB00000X301", "OR-1", D(2026, 1, 12), D(2026, 1, 15), 100_000_000,
             0.11, 96.5, 1_520_000, 98_020_000]])
    book.cell(7 + offset, 1, "TOTAL OPEN")

    repo = wb.create_sheet("Repo")
    _table(repo, 5, ["#", "Confirmation", "Chain", "Trade", "Value", "Maturity", "Days", "Rate",
                     "Leg 1 (LKR)", "Leg 2 (LKR)"],
           [[1, "R-1", "A", D(2026, 1, 15), D(2026, 1, 15), D(2026, 1, 22), 7, 0.10, 88_000_000, 88_168_767.12],
            [2, "R-2", "A", D(2026, 1, 21), D(2026, 1, 22), D(2026, 1, 29), 7, 0.10, 88_168_767.12, None]])
    repo.cell(8, 1, "REVERSE REPOS")
    _table(repo, 20, ["Use", "Bond", "Face (LKR)", "Dirty /100", "Market value"],
           [["Leg A", "X30", 100_000_000, 99.0, 99_000_000]])
    repo.cell(22, 2, "TOTAL")

    cash = wb.create_sheet("Cash")
    _table(cash, 5, ["Date", "Movement", "Units", "Total units", "Unit price", "Amount (LKR)"],
           [[D(2026, 1, 5), "Subscription", 10_000, 10_000, 5000, 50_000_000],
            [D(2026, 1, 14), "Redemption", -2000, 8000, 5010, -10_020_000],
            [D(2026, 1, 14), "Statement balance", None, 8000, 5010, None]])
    _table(cash, 12, ["Date", "Event", "Bonds bought / (sold)", "Capital in"],
           [[D(2026, 1, 5), "Capital", 0, 50_000_000]])
    _table(cash, 16, ["Date", "Bond", "Face on record date", "Amount (LKR)", "Where it went"],
           [[D(2026, 1, 20), "X30", 100_000_000, 10_000, "Paid into the MMF"]])
    wb.save(path)


@pytest.mark.parametrize("shuffle,offset", [(False, 0), (True, 3)])
def test_tracker_reads_the_same_when_columns_and_rows_move(tmp_path, shuffle, offset):
    path = tmp_path / "t.xlsx"
    make_tracker(path, shuffle, offset)
    events, facts = importer.read(path)
    kinds = sorted({e.type for e in events})
    assert kinds == ["BOND", "BUY", "CAPITAL", "COUPON", "MARK", "MMF", "PLEDGE", "REPO", "SETTING"]
    assert facts["valuation_date"] == dt.date(2026, 1, 26)
    marks = {e.bond: e.yield_pct for e in events if e.type == "MARK"}
    assert marks == {"X30": pytest.approx(10.9), "Y36": pytest.approx(12.1)}
    buy = next(e for e in events if e.type == "BUY")
    assert (buy.lot, buy.face, buy.amount, buy.yield_pct) == ("A", 100_000_000, 98_020_000, pytest.approx(11.0))
    live = [e for e in events if e.type == "REPO" and e.ref == "R-2"][0]
    assert live.haircut_pct == pytest.approx(10.0) and live.rate_pct == pytest.approx(10.0)
    assert len([e for e in events if e.type == "MMF"]) == 2        # statement balance line skipped
    coupon = next(e for e in events if e.type == "COUPON")
    assert coupon.where == "MMF"
    setting = {e.ref: e.amount for e in events if e.type == "SETTING"}
    assert setting["mmf_rate_pct"] == pytest.approx(8.0) and setting["stated_capital"] == 50_000_000


def test_engine_workbook_reads_back_to_the_same_record(tmp_path):
    path = tmp_path / "t.xlsx"
    make_tracker(path)
    events, _ = importer.read(path)
    record = rec.Record(events)
    record.validate()
    v = valuation.value(record, dt.date(2026, 1, 26))
    out = tmp_path / "engine.xlsx"
    workbook.write(record, v, out)
    again, facts = importer.read(out)
    assert facts["kind"] == "engine"
    assert sorted(e.key() for e in again) == sorted(e.key() for e in record.events)


def test_a_yield_typed_on_the_marks_tab_comes_back_as_a_mark(tmp_path):
    path = tmp_path / "t.xlsx"
    make_tracker(path)
    events, _ = importer.read(path)
    record = rec.Record(events)
    v = valuation.value(record, dt.date(2026, 1, 26))
    out = tmp_path / "engine.xlsx"
    workbook.write(record, v, out)
    wb = openpyxl.load_workbook(out)
    ws = wb["Marks"]
    row = next(r for r in range(2, 10) if ws.cell(r, 1).value == "Y36")
    ws.cell(row, 9, 0.1195)
    ws.cell(row, 11, "a dealer quote")
    wb.save(out)
    again, _ = importer.read(out)
    new = record.add(again)
    assert len(new) == 1 and new[0].type == "MARK" and new[0].yield_pct == pytest.approx(11.95)
    assert new[0].date == dt.date(2026, 1, 26) and new[0].note == "a dealer quote"
