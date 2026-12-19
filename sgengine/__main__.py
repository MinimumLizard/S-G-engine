"""Command line for the book engine.

    python -m sgengine import TRACKER.xlsx [--write]     read a tracker into the record
    python -m sgengine check TRACKER.xlsx                does the engine reproduce it?
    python -m sgengine value [--date D] [--mark curve|screen]
    python -m sgengine add buy --lot J --bond 2036 --face 50m --yield 12.10 --value 2026-12-24 --ref OR...
    python -m sgengine add mark --bond 2036 --yield 12.05 --note "dealer quote"
    python -m sgengine roll-plan                         what the next roll repays
    python -m sgengine roll --leg A --value 2026-12-17 --maturity 2026-12-24 --rate 10.60 \\
        --leg1 200000000 --leg2 200406575.34 --haircut 10.40 --ref RR2026...
    python -m sgengine workbook --out "SGCP Fund Tracker 18 Dec.xlsx"
    python -m sgengine update --since 2026-12-11 --out update.md
    python -m sgengine page --since 2026-12-11              # site/index.html, published on push

The record is private/record.csv unless SG_RECORD or --record says
otherwise. The curve comes from the Nelson-Siegel database at --curve-db (or
SG_CURVE_DB, or private/sgcp.sqlite); --download-curve fetches the published
copy first.
"""

import argparse
import datetime as dt
import sys
from pathlib import Path

from sgengine import bondmath as bm
from sgengine import importer, marks as marks_module, page, record as rec, report, roll, update, valuation, workbook


def _date(text):
    return dt.date.fromisoformat(text) if text else None


def _common(p):
    p.add_argument("--record", help="the trade record CSV (default private/record.csv)")
    p.add_argument("--date", type=_date, help="valuation date (default today)")
    p.add_argument("--mark", choices=("curve", "screen"), default="curve",
                   help="where marks come from when you have not given one (default curve)")
    p.add_argument("--curve-db", help="the Nelson-Siegel database (sgcp.sqlite)")
    p.add_argument("--download-curve", action="store_true",
                   help="fetch the published Nelson-Siegel database first")


def _value(args, record, day=None):
    db = marks_module.open_curve_db(args.curve_db, args.download_curve)
    return valuation.value(record, day or args.date or dt.date.today(), db, args.mark)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m sgengine", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("import", help="read a tracker (or an engine workbook) into the record")
    p.add_argument("workbook")
    p.add_argument("--record")
    p.add_argument("--write", action="store_true", help="save the new rows (otherwise only list them)")

    p = sub.add_parser("check", help="value a tracker's own record at its own marks and compare")
    p.add_argument("workbook")

    p = sub.add_parser("value", help="print the book on a date")
    _common(p)

    p = sub.add_parser("roll-plan", help="what the next repo roll repays")
    _common(p)

    p = sub.add_parser("roll", help="book a repo ticket")
    p.add_argument("--record")
    p.add_argument("--leg", required=True)
    p.add_argument("--value", type=_date, required=True, help="the new leg's value date")
    p.add_argument("--maturity", type=_date, required=True)
    p.add_argument("--rate", type=float, required=True, help="percent, e.g. 10.60")
    p.add_argument("--leg1", required=True)
    p.add_argument("--leg2")
    p.add_argument("--haircut", type=float, help="the ticket's effective haircut, percent")
    p.add_argument("--ref", default="")
    p.add_argument("--trade", type=_date)
    p.add_argument("--note", default="")
    p.add_argument("--pledge", action="append", default=[],
                   help="BOND=FACE pledged to this leg from the value date, e.g. 2036=40m")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("add", help="add one row to the record")
    p.add_argument("kind", choices=("buy", "sell", "mark", "coupon", "mmf", "fwd", "close", "capital",
                                    "pledge", "setting", "bond"))
    p.add_argument("--record")
    for name in ("date", "value", "maturity"):
        p.add_argument(f"--{name}", type=_date)
    for name in ("ref", "lot", "bond", "leg", "book", "where", "note", "isin"):
        p.add_argument(f"--{name}", default="")
    for name in ("face", "yield", "clean", "accrued", "amount", "rate", "haircut", "units", "price",
                 "funding"):
        p.add_argument(f"--{name}", dest="yield_" if name == "yield" else name)

    p = sub.add_parser("workbook", help="write a fresh tracker workbook")
    _common(p)
    p.add_argument("--out", required=True)

    p = sub.add_parser("page", help="the weekly update as a web page, to share by link")
    _common(p)
    p.add_argument("--since", type=_date, help="compare with this date (default a week earlier)")
    p.add_argument("--out", default="site/index.html")

    p = sub.add_parser("update", help="draft the Sunday update")
    _common(p)
    p.add_argument("--since", type=_date, help="compare with this date (default a week earlier)")
    p.add_argument("--out")

    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except rec.RecordError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def cmd_import(args):
    events, facts = importer.read(args.workbook)
    path = Path(args.record) if args.record else rec.default_path()
    record = rec.load(path) if path.exists() else rec.Record([], str(path))
    added = record.add(events)
    if args.write and added:
        rec.save(record, path)
    print(f"{len(events)} rows read from {args.workbook}; {len(added)} new to {path}"
          + (" (saved)" if args.write and added else ""))
    for e in added[:60]:
        print("  +", ",".join(v for v in e.as_row().values())[:160])
    if len(added) > 60:
        print(f"  ... and {len(added) - 60} more")
    if added and not args.write:
        print("nothing saved: add --write to save them")
    return 0


def cmd_check(args):
    events, facts = importer.read(args.workbook)
    if facts.get("kind") != "tracker":
        raise SystemExit("check compares a hand-built tracker; this is an engine workbook")
    record = rec.Record(events, args.workbook)
    record.validate()
    day = facts["valuation_date"]
    marks = {name: marks_module.Mark(y, "own", day, "the tracker's mark")
             for name, y in facts["marks"].items()}
    v = valuation.value(record, day, marks=marks)
    rows, off = report.compare(v, facts["shown"])
    print(f"{args.workbook}\nvalued at {day}, at the tracker's own marks\n")
    print(report.compare_text(rows, off))
    return 1 if off else 0


def cmd_value(args):
    record = rec.load(args.record)
    print(report.valuation_text(_value(args, record)))
    return 0


def cmd_roll_plan(args):
    record = rec.load(args.record)
    v = _value(args, record)
    print(report.plan_text(roll.plan(record, v.day, v)))
    return 0


def cmd_roll(args):
    path = Path(args.record) if args.record else rec.default_path()
    record = rec.load(path)
    event, notes = roll.book(record, leg=args.leg, value_date=args.value, maturity=args.maturity,
                             rate_pct=args.rate, leg1=rec.parse_amount(args.leg1),
                             leg2=rec.parse_amount(args.leg2), haircut_pct=args.haircut,
                             ref=args.ref, trade_date=args.trade, note=args.note, force=args.force)
    new = [event]
    for item in args.pledge:
        bond, _, face = item.partition("=")
        new.append(rec.make({"date": args.value.isoformat(), "type": "PLEDGE", "leg": args.leg,
                             "bond": bond.strip(), "face": face}))
    record.add(new)
    rec.save(record, path)
    print(f"booked leg {args.leg}: {event.amount:,.2f} at {event.rate_pct}% to {event.maturity}")
    for n in notes:
        print("  -", n)
    return 0


def cmd_add(args):
    path = Path(args.record) if args.record else rec.default_path()
    record = rec.load(path) if path.exists() else rec.Record([], str(path))
    k = args.kind
    row = {"date": (args.date or args.value or dt.date.today()).isoformat(), "ref": args.ref,
           "lot": args.lot, "bond": args.bond, "leg": args.leg, "book": args.book, "where": args.where,
           "note": args.note, "face": args.face, "yield_pct": args.yield_, "clean": args.clean,
           "accrued": args.accrued, "amount": args.amount, "rate_pct": args.rate,
           "haircut_pct": args.haircut, "units": args.units, "price": args.price,
           "funding_lkr": args.funding,
           "value_date": args.value.isoformat() if args.value else "",
           "maturity": args.maturity.isoformat() if args.maturity else ""}
    kind = {"close": "FWD_CLOSE", "fwd": "FWD"}.get(k, k.upper())
    row["type"] = kind
    if kind == "BOND":
        row["ref"] = args.isin or args.ref
    if kind in ("BUY", "FWD") and not args.amount:
        bonds = record.bonds()
        if args.bond in bonds and args.face and args.yield_ and args.value:
            b = bonds[args.bond]
            amount = bm.fct_settlement(float(args.yield_), b.rate_pct, b.maturity, args.value,
                                       rec.parse_amount(args.face))
            row["amount"] = round(amount, 2)
            print(f"settlement worked out with FCT's rounding: {amount:,.2f} (enter --amount "
                  f"from the confirmation if it differs)")
    event = rec.make(row)
    added = record.add([event])
    if not added:
        print("that row is already in the record")
        return 0
    rec.save(record, path)
    print("added:", ",".join(event.as_row().values()))
    return 0


def cmd_workbook(args):
    record = rec.load(args.record)
    v = _value(args, record)
    out = workbook.write(record, v, args.out)
    print(f"wrote {out} (valued at {v.day})")
    for w in v.warnings:
        print("  !", w)
    return 0


def _before(args, record, now):
    since = args.since or now.day - dt.timedelta(days=7)
    try:
        return _value(args, record, since)
    except SystemExit as reason:
        print(f"(no comparison with {since}: {reason})", file=sys.stderr)
        return None


def cmd_page(args):
    record = rec.load(args.record)
    now = _value(args, record)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page.build(record, now, _before(args, record, now)), encoding="utf-8")
    print(f"wrote {out} (valued at {now.day}). Anyone with its link can read it once it is published.")
    return 0


def cmd_update(args):
    record = rec.load(args.record)
    now = _value(args, record)
    since = args.since or now.day - dt.timedelta(days=7)
    try:
        before = _value(args, record, since)
    except SystemExit as reason:
        print(f"(no comparison with {since}: {reason})", file=sys.stderr)
        before = None
    text = update.draft(record, now, before)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


COMMANDS = {"import": cmd_import, "check": cmd_check, "value": cmd_value, "roll-plan": cmd_roll_plan,
            "roll": cmd_roll, "add": cmd_add, "workbook": cmd_workbook, "update": cmd_update,
            "page": cmd_page}


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:          # output piped into head, say
        sys.exit(0)
