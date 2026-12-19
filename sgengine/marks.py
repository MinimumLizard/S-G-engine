"""Where each bond's yield comes from on a valuation date.

In order, the first that exists wins:

1. **own**: a MARK row in the record for that bond, dated on or before the
   valuation date and no more than `mark_days` days old (default 3). This is
   the override column: a dealer's quote you saw, say.
2. **curve** or **screen**, from the Nelson-Siegel database: `curve` is the
   fitted yield at the bond's maturity on the newest fit on or before the
   date; `screen` is the PDMO quote mid for that bond, if no older than 7
   days. Which of the two is used is the `--mark` option (default curve).
   The database is the Nelson-Siegel repository's published
   `data/sgcp.sqlite`; this engine only reads it, never imports its code.
3. **stale**: the newest MARK row, however old, labelled stale so a report
   never passes it off as today's level.

A bond with none of these stops the run rather than being valued at zero.
"""

import datetime as dt
import os
import sqlite3
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from sgengine import bondmath as bm

CURVE_DB_URL = ("https://github.com/MinimumLizard/Nelson-Siegel/raw/main/data/sgcp.sqlite")
SCREEN_STALE_DAYS = 7
CURVE_STALE_DAYS = 7


@dataclass(frozen=True)
class Mark:
    yield_pct: float
    source: str          # own, curve, screen, stale
    as_of: dt.date
    note: str = ""


class CurveDB:
    """Read-only access to the Nelson-Siegel database."""

    def __init__(self, path):
        self.path = str(path)
        self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def curve(self, day: dt.date):
        row = self.conn.execute(
            "SELECT * FROM curve_fits WHERE obs_date <= ? ORDER BY obs_date DESC LIMIT 1",
            (day.isoformat(),)).fetchone()
        if not row:
            return None
        fit_day = dt.date.fromisoformat(row["obs_date"])
        if (day - fit_day).days > CURVE_STALE_DAYS:
            return None
        return (row["beta0"], row["beta1"], row["beta2"]), float(row["lambda_years"]), fit_day

    def curve_yield(self, maturity: dt.date, day: dt.date):
        found = self.curve(day)
        if not found:
            return None
        betas, lam, fit_day = found
        tau = (maturity - fit_day).days / 365.25     # the fit's own clock
        return bm.ns_yield(betas, lam, tau), fit_day

    def screen_yield(self, isin: str, day: dt.date):
        earliest = (day - dt.timedelta(days=SCREEN_STALE_DAYS)).isoformat()
        row = self.conn.execute(
            """SELECT obs_date, mid_yield FROM observations
                WHERE isin = ? AND source = 'pdmo_daily' AND mid_yield IS NOT NULL
                  AND obs_date <= ? AND obs_date >= ?
                ORDER BY obs_date DESC LIMIT 1""", (isin, day.isoformat(), earliest)).fetchone()
        if not row:
            return None
        return float(row["mid_yield"]), dt.date.fromisoformat(row["obs_date"])

    def latest_date(self):
        row = self.conn.execute("SELECT MAX(obs_date) AS d FROM curve_fits").fetchone()
        return dt.date.fromisoformat(row["d"]) if row and row["d"] else None


def open_curve_db(path=None, download: bool = False):
    """The curve database at `path` or SG_CURVE_DB; with `download`, fetch the
    published copy into private/ first. None if there is none."""
    path = path or os.environ.get("SG_CURVE_DB")
    if not path and download:
        target = Path(__file__).resolve().parent.parent / "private" / "sgcp.sqlite"
        target.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(CURVE_DB_URL, target)
        path = target
    if not path:
        default = Path(__file__).resolve().parent.parent / "private" / "sgcp.sqlite"
        path = default if default.exists() else None
    return CurveDB(path) if path else None


def choose(record, bond_row, day: dt.date, curve_db=None, mode: str = "curve",
           mark_days: int | None = None) -> Mark:
    """The mark for one bond on `day` (see the module notes for the order)."""
    if mark_days is None:
        mark_days = int(record.setting("mark_days", 3))
    own = [e for e in record.of("MARK") if e.bond == bond_row.bond and e.date <= day]
    own.sort(key=lambda e: (e.date, e.row))
    if own and (day - own[-1].date).days <= mark_days:
        e = own[-1]
        return Mark(e.yield_pct, "own", e.date, e.note)
    if curve_db is not None:
        isin = bond_row.ref
        if mode == "screen":
            found = curve_db.screen_yield(isin, day) if isin else None
            if found:
                return Mark(found[0], "screen", found[1], "PDMO quote mid")
        found = curve_db.curve_yield(bond_row.maturity, day)
        if found:
            return Mark(found[0], "curve", found[1], "Nelson-Siegel fitted yield")
    if own:
        e = own[-1]
        return Mark(e.yield_pct, "stale", e.date, e.note)
    raise SystemExit(f"no mark for {bond_row.bond} on {day}: add a MARK row, or point "
                     f"--curve-db at the Nelson-Siegel database")
