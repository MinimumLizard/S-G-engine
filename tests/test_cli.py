import csv

from sgengine.__main__ import main
from tests.conftest import rows
from sgengine import record as rec


def test_add_buy_works_out_settlement_and_appends(tmp_path, capsys):
    path = tmp_path / "record.csv"
    rec.save(rec.from_rows(rows()), path)
    code = main(["add", "buy", "--record", str(path), "--lot", "C", "--bond", "Y36", "--face", "10m",
                 "--yield", "12.05", "--value", "2026-01-28", "--ref", "OR-3", "--book", "Carry"])
    assert code == 0
    assert "settlement worked out" in capsys.readouterr().out
    again = rec.load(path)
    buy = next(e for e in again.events if e.lot == "C")
    assert buy.amount > 9_000_000


def test_roll_then_value_then_workbook_and_update(tmp_path, capsys):
    path = tmp_path / "record.csv"
    rec.save(rec.from_rows(rows()), path)
    assert main(["roll", "--record", str(path), "--leg", "A", "--value", "2026-01-29", "--maturity",
                 "2026-02-05", "--rate", "10.25", "--leg1", "88,337,858.47", "--haircut", "10.1",
                 "--ref", "R-3", "--pledge", "Y36=5m"]) == 0
    assert main(["value", "--record", str(path), "--date", "2026-01-30"]) == 0
    out = capsys.readouterr().out
    assert "Leg A: 88,337,858.47 at 10.25%" in out
    xlsx = tmp_path / "wb.xlsx"
    assert main(["workbook", "--record", str(path), "--date", "2026-01-30", "--out", str(xlsx)]) == 0
    assert xlsx.exists()
    md = tmp_path / "u.md"
    assert main(["update", "--record", str(path), "--date", "2026-01-30", "--out", str(md)]) == 0
    assert "Fund value" in md.read_text()
