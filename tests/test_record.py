import datetime as dt

import pytest

from sgengine import record as rec
from tests.conftest import rows


def test_amounts_accept_commas_rupees_and_suffixes():
    assert rec.parse_amount("Rs 1,250,000") == 1_250_000
    assert rec.parse_amount("50m") == 50_000_000
    assert rec.parse_amount("2.5k") == 2_500
    assert rec.parse_amount("") is None


def test_round_trip_through_csv(tmp_path, book):
    path = rec.save(book, tmp_path / "record.csv")
    again = rec.load(path)
    assert sorted(e.key() for e in again.events) == sorted(e.key() for e in book.events)


def test_columns_found_by_name_in_any_order(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text("note,type,bond,ref,maturity,rate_pct,extra\n"
                    "a bond,BOND,Z,LKB1,2030-01-01,10,kept\n", encoding="utf-8")
    r = rec.load(path)
    assert r.events[0].bond == "Z" and r.events[0].extra == {"extra": "kept"}


def test_an_implausible_yield_is_refused():
    bad = rows()
    bad[6]["yield_pct"] = "45"
    with pytest.raises(rec.RecordError, match="implausible"):
        rec.from_rows(bad)


def test_missing_bond_row_is_named():
    bad = [r for r in rows() if r.get("bond") != "Y36" or r["type"] != "BOND"]
    with pytest.raises(rec.RecordError, match="Y36"):
        rec.from_rows(bad)


def test_duplicate_lot_and_orphan_sell_are_refused():
    dup = rows() + [dict(rows()[6], ref="OR-9")]
    with pytest.raises(rec.RecordError, match="already used"):
        rec.from_rows(dup)
    orphan = rows() + [{"date": "2026-02-01", "type": "SELL", "lot": "Q", "face": "1m",
                        "value_date": "2026-02-01"}]
    with pytest.raises(rec.RecordError, match="no BUY"):
        rec.from_rows(orphan)


def test_add_skips_rows_already_there(book):
    again = rec.from_rows(rows()).events
    assert book.add(again) == []
    new = rec.make({"date": "2026-02-01", "type": "MARK", "bond": "X30", "yield_pct": "11"})
    assert book.add([new]) == [new]


def test_private_folder_is_ignored_by_git():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    ignore = (root / ".gitignore").read_text()
    assert "private/" in ignore and "*.xlsx" in ignore and "*.csv" in ignore
