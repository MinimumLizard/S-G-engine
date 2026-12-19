"""The trade record: one CSV that is the engine's only source of truth.

Every tracker workbook, report and Sunday update is built from it, so a new
tracker layout never breaks anything: an importer reads the workbook into
this record, and the writers make fresh workbooks from it.

**It never enters git.** It lives outside the repository, by default in
`private/record.csv` (ignored by git) or wherever `SG_RECORD` or `--record`
points. Keep it in your own folder or Drive, not in the repository.

One row per event. Every row has a `date` and a `type`; the other columns
are used only by the types that need them, and may be left empty. Columns
are found by their header name, so their order does not matter and a column
the engine does not know is kept as it is.

    type        what it records                      columns it uses
    ----------  -----------------------------------  -------------------------------------------
    BOND        a bond the book holds or watches     bond (short name), ref (ISIN), rate_pct
                                                     (coupon %), maturity
    CAPITAL     capital paid in (negative = out)     amount
    BUY         a purchase confirmation (one lot)    value_date, ref, lot, bond, face, yield_pct;
                                                     optional clean, accrued, amount (as FCT
                                                     printed them; worked out if left blank),
                                                     book (Carry/Trading), leg (repo funding it)
    SELL        a sale of all or part of a lot       value_date, ref, lot, face, yield_pct,
                                                     amount (proceeds); optional funding_lkr
                                                     (funding cost charged to the lot)
    REPO        one repo ticket (a new leg or roll)  value_date, maturity, ref, leg, rate_pct,
                                                     amount (Leg 1); optional amount2 (Leg 2,
                                                     worked out if blank), haircut_pct
    RREPO       cash placed with the dealer          value_date, maturity, ref, rate_pct, amount;
                                                     optional amount2 (returned)
    PLEDGE      face pledged to a repo leg from      leg, bond, face (0 releases it)
                that date on
    COUPON      a coupon received                    bond, amount, where (MMF, CASH or REPO:<leg>)
    MMF         a money market fund statement line   units (+ subscribed / - redeemed), price,
                                                     amount
    FWD         a forward trade                      value_date (forward settlement), ref, lot,
                                                     bond, face (+ bought / - sold), yield_pct;
                                                     optional amount (FCT settlement),
                                                     haircut_pct (margin % of face), where
                                                     (margin posted as: a bond, or CASH)
    FWD_CLOSE   a forward closed out                 lot, yield_pct, amount (realised, as FCT
                                                     paid it), value_date (cash paid on)
    MARK        your own yield for a bond            bond, yield_pct, note (where it came from).
                (a dealer quote, say)                It beats the curve for `mark_days` days.
    SETTING     a standing assumption                ref (the name), amount (the value)

Settings the engine reads (all optional): stated_capital, thin_cap_multiple
(default 4), mmf_rate_pct, fwd_margin_haircut_pct (default 0),
fwd_settle_haircut_pct (default 12), fwd_limit, mark_days (default 3),
warn_cushion_bp (default 25), tax_rate_pct.

Adding a trade is one row, for example a purchase:

    2026-12-22,BUY,OR20261222-010,J,2036,50000000,12.10,,,,,,,2026-12-24,,,,,Carry,,,

or `python -m sgengine add buy --bond 2036 --face 50m --yield 12.10 ...`,
which works out FCT's settlement amount and appends the row for you.
"""

import csv
import datetime as dt
import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path

COLUMNS = ("date", "type", "ref", "lot", "bond", "face", "yield_pct", "clean", "accrued",
           "amount", "amount2", "leg", "rate_pct", "value_date", "maturity", "haircut_pct",
           "units", "price", "book", "where", "funding_lkr", "note")
NUMERIC = {"face", "yield_pct", "clean", "accrued", "amount", "amount2", "rate_pct",
           "haircut_pct", "units", "price", "funding_lkr"}
DATES = {"date", "value_date", "maturity"}
TYPES = ("BOND", "CAPITAL", "BUY", "SELL", "REPO", "RREPO", "PLEDGE", "COUPON", "MMF",
         "FWD", "FWD_CLOSE", "MARK", "SETTING")
REQUIRED = {
    "BOND": ("bond", "rate_pct", "maturity"),
    "CAPITAL": ("amount",),
    "BUY": ("lot", "bond", "face", "yield_pct", "value_date"),
    "SELL": ("lot", "face", "value_date"),
    "REPO": ("leg", "rate_pct", "amount", "value_date", "maturity"),
    "RREPO": ("rate_pct", "amount", "value_date", "maturity"),
    "PLEDGE": ("leg", "bond", "face"),
    "COUPON": ("bond", "amount"),
    "MMF": ("units", "price"),
    "FWD": ("lot", "bond", "face", "yield_pct", "value_date"),
    "FWD_CLOSE": ("lot",),
    "MARK": ("bond", "yield_pct"),
    "SETTING": ("ref", "amount"),
}
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "private" / "record.csv"


class RecordError(ValueError):
    """A row that cannot be read. The message names the row."""


@dataclass
class Event:
    date: dt.date
    type: str
    ref: str = ""
    lot: str = ""
    bond: str = ""
    face: float | None = None
    yield_pct: float | None = None
    clean: float | None = None
    accrued: float | None = None
    amount: float | None = None
    amount2: float | None = None
    leg: str = ""
    rate_pct: float | None = None
    value_date: dt.date | None = None
    maturity: dt.date | None = None
    haircut_pct: float | None = None
    units: float | None = None
    price: float | None = None
    book: str = ""
    where: str = ""
    funding_lkr: float | None = None
    note: str = ""
    row: int = field(default=0, compare=False)          # line in the file, for messages
    extra: dict = field(default_factory=dict, compare=False)

    @property
    def settles(self) -> dt.date:
        """When the event takes effect: its value date, or its date."""
        return self.value_date or self.date

    def key(self) -> tuple:
        """What makes two rows the same event, for de-duplicating imports."""
        return (self.type, self.date, self.ref, self.lot, self.leg, self.bond,
                _round(self.face), _round(self.amount), _round(self.yield_pct, 6),
                self.value_date)

    def as_row(self) -> dict:
        out = {}
        for name in COLUMNS:
            value = getattr(self, name)
            out[name] = _format(value)
        out.update(self.extra)
        return out


def _round(x, places=2):
    return None if x is None else round(x, places)


def _format(value) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    return str(value)


_SUFFIX = {"k": 1e3, "m": 1e6, "mn": 1e6, "bn": 1e9}


def parse_amount(text, row: int = 0, column: str = "") -> float | None:
    """A number from a cell: allows commas, 'Rs', a trailing %, and 50m / 2.5k."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    cleaned = re.sub(r"(?i)^\s*(rs|lkr)\.?\s*|[,\s]", "", str(text))
    if not cleaned:
        return None
    percent = cleaned.endswith("%")
    cleaned = cleaned.rstrip("%")
    match = re.fullmatch(r"(?i)([-+]?[\d.]+(?:e[-+]?\d+)?)(k|m|mn|bn)?", cleaned)
    if not match:
        raise RecordError(f"row {row}: {column} {text!r} is not a number")
    value = float(match.group(1)) * _SUFFIX.get((match.group(2) or "").lower(), 1.0)
    return value if not percent else value


def parse_date(text, row: int = 0, column: str = "") -> dt.date | None:
    if text is None or text == "":
        return None
    if isinstance(text, dt.datetime):
        return text.date()
    if isinstance(text, dt.date):
        return text
    text = str(text).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d/%m/%Y", "%d %b %Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise RecordError(f"row {row}: {column} {text!r} is not a date (use YYYY-MM-DD)")


def make(row: dict, number: int = 0) -> Event:
    """An Event from a dict of column -> text, checked."""
    values, extra = {}, {}
    for name, text in row.items():
        if name is None:
            continue
        key = name.strip().lower()
        if key not in COLUMNS:
            extra[name] = text
            continue
        if key in NUMERIC:
            values[key] = parse_amount(text, number, key)
        elif key in DATES:
            values[key] = parse_date(text, number, key)
        else:
            values[key] = ("" if text is None else str(text)).strip()
    kind = (values.get("type") or "").upper()
    if kind not in TYPES:
        raise RecordError(f"row {number}: type {values.get('type')!r} is not one of "
                          f"{', '.join(TYPES)}")
    values["type"] = kind
    if values.get("date") is None:
        if kind in ("BOND", "SETTING"):
            values["date"] = dt.date(2000, 1, 1)
        else:
            raise RecordError(f"row {number}: {kind} needs a date")
    for name in REQUIRED[kind]:
        if values.get(name) in (None, ""):
            raise RecordError(f"row {number}: a {kind} row needs {name}")
    event = Event(**{k: v for k, v in values.items() if k in {f.name for f in fields(Event)}},
                  row=number, extra=extra)
    _check(event)
    return event


def _check(e: Event) -> None:
    n = e.row
    if e.type in ("REPO", "RREPO") and e.maturity <= e.value_date:
        raise RecordError(f"row {n}: matures on or before its value date")
    if e.rate_pct is not None and e.type in ("REPO", "RREPO") and not 0 <= e.rate_pct <= 40:
        raise RecordError(f"row {n}: rate {e.rate_pct}% is implausible (write 10.60, not 0.106)")
    if e.yield_pct is not None and not 0 < e.yield_pct <= 40:
        raise RecordError(f"row {n}: yield {e.yield_pct}% is implausible (write 12.10, not 0.121)")
    if e.haircut_pct is not None and not 0 <= e.haircut_pct < 90:
        raise RecordError(f"row {n}: haircut {e.haircut_pct}% is implausible (write 10.39)")
    if e.type in ("BUY",) and e.face is not None and e.face <= 0:
        raise RecordError(f"row {n}: a BUY needs a positive face")
    if e.type == "SELL" and e.face is not None and e.face <= 0:
        raise RecordError(f"row {n}: write a SELL's face as positive")
    if e.type == "COUPON" and e.where and not re.fullmatch(r"(?i)MMF|CASH|REPO(:\S+)?", e.where):
        raise RecordError(f"row {n}: where {e.where!r} should be MMF, CASH or REPO:<leg>")


@dataclass
class Record:
    events: list[Event]
    path: str = ""

    def of(self, *types: str) -> list[Event]:
        return [e for e in self.events if e.type in types]

    def setting(self, name: str, default=None):
        found = [e for e in self.of("SETTING") if e.ref.lower() == name.lower()]
        return found[-1].amount if found else default

    def bonds(self) -> dict:
        return {e.bond: e for e in self.of("BOND")}

    def add(self, events) -> list[Event]:
        """Add events not already in the record; returns the ones added."""
        seen = {e.key() for e in self.events}
        added = []
        for e in events:
            if e.key() in seen:
                continue
            seen.add(e.key())
            self.events.append(e)
            added.append(e)
        self.validate()
        return added

    def validate(self) -> None:
        """Checks across rows: every bond named has a BOND row, lots are
        unique, sells and closes refer to something that exists."""
        bonds = self.bonds()
        lots = {}
        for e in self.events:
            if e.type in ("BUY", "FWD", "PLEDGE", "COUPON", "MARK") and e.bond not in bonds:
                raise RecordError(f"row {e.row}: bond {e.bond!r} has no BOND row "
                                  f"(add one with its ISIN, coupon and maturity)")
            if e.type in ("BUY", "FWD"):
                if e.lot in lots:
                    raise RecordError(f"row {e.row}: lot {e.lot!r} is already used "
                                      f"(row {lots[e.lot].row})")
                lots[e.lot] = e
        for e in self.of("SELL", "FWD_CLOSE"):
            want = "BUY" if e.type == "SELL" else "FWD"
            if e.lot not in lots or lots[e.lot].type != want:
                raise RecordError(f"row {e.row}: {e.type} names lot {e.lot!r}, "
                                  f"which has no {want} row")

    def sorted(self) -> list[Event]:
        order = {t: i for i, t in enumerate(TYPES)}
        return sorted(self.events, key=lambda e: (e.date, order[e.type], e.leg, e.lot, e.ref))


def default_path() -> Path:
    return Path(os.environ.get("SG_RECORD") or DEFAULT_PATH)


def load(path=None) -> Record:
    path = Path(path) if path else default_path()
    if not path.exists():
        raise SystemExit(f"no record at {path}\nImport a tracker first "
                         f"(python -m sgengine import <tracker.xlsx> --write), "
                         f"or pass --record.")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return from_rows(csv.DictReader(handle), str(path))


def from_rows(rows, source: str = "") -> Record:
    events = []
    for number, row in enumerate(rows, start=2):
        if not any((v or "").strip() if isinstance(v, str) else v is not None
                   for v in row.values()):
            continue
        if str(row.get("date") or "").startswith("#"):
            continue
        events.append(make(row, number))
    record = Record(events, source)
    record.validate()
    return record


def save(record: Record, path=None) -> Path:
    path = Path(path) if path else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    extras = []
    for e in record.events:
        for k in e.extra:
            if k not in extras:
                extras.append(k)
    temp = path.with_suffix(".tmp")
    with temp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COLUMNS) + extras)
        writer.writeheader()
        for e in record.sorted():
            writer.writerow(e.as_row())
    temp.replace(path)
    return path
