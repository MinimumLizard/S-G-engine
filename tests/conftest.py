"""A small made-up book used across the tests. None of these figures are
real positions."""

import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sgengine import record as rec  # noqa: E402

D = dt.date


def rows():
    return [
        {"type": "BOND", "bond": "X30", "ref": "LKB00000X301", "rate_pct": "10.00", "maturity": "2030-08-01"},
        {"type": "BOND", "bond": "Y36", "ref": "LKB00000Y361", "rate_pct": "10.85", "maturity": "2036-08-15"},
        {"type": "SETTING", "ref": "mmf_rate_pct", "amount": "8.00"},
        {"type": "SETTING", "ref": "stated_capital", "amount": "50m"},
        {"date": "2026-01-05", "type": "CAPITAL", "amount": "50,000,000"},
        {"date": "2026-01-05", "type": "MMF", "units": "10000", "price": "5000", "amount": "50000000"},
        {"date": "2026-01-12", "type": "BUY", "value_date": "2026-01-15", "ref": "OR-1", "lot": "A",
         "bond": "X30", "face": "100m", "yield_pct": "11.00", "book": "Carry", "leg": "A",
         "clean": "96.5", "amount": "98020000"},
        {"date": "2026-01-14", "type": "MMF", "units": "-2000", "price": "5010", "amount": "-10020000"},
        {"date": "2026-01-15", "type": "REPO", "ref": "R-1", "leg": "A", "value_date": "2026-01-15",
         "maturity": "2026-01-22", "rate_pct": "10.00", "amount": "88000000", "haircut_pct": "10"},
        {"date": "2026-01-15", "type": "PLEDGE", "leg": "A", "bond": "X30", "face": "100m"},
        {"date": "2026-01-20", "type": "BUY", "value_date": "2026-01-22", "ref": "OR-2", "lot": "B",
         "bond": "Y36", "face": "20m", "yield_pct": "12.00", "book": "Trading",
         "clean": "91.0", "amount": "18544400"},
        {"date": "2026-01-22", "type": "MMF", "units": "-3700", "price": "5012", "amount": "-18544400"},
        {"date": "2026-01-21", "type": "REPO", "ref": "R-2", "leg": "A", "value_date": "2026-01-22",
         "maturity": "2026-01-29", "rate_pct": "10.00", "amount": "88168767.12", "haircut_pct": "10"},
        {"date": "2026-01-20", "type": "FWD", "value_date": "2026-04-20", "ref": "F-1", "lot": "FW1",
         "bond": "Y36", "face": "10m", "yield_pct": "12.20", "haircut_pct": "12", "where": "Y36"},
        {"date": "2026-01-23", "type": "MARK", "bond": "X30", "yield_pct": "10.90", "note": "dealer"},
        {"date": "2026-01-23", "type": "MARK", "bond": "Y36", "yield_pct": "12.10", "note": "dealer"},
    ]


@pytest.fixture
def book():
    return rec.from_rows(rows(), "test")
