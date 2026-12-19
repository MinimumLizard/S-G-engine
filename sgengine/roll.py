"""Repo rolls: what falls due, and booking the new tickets.

`plan(record, day)` shows, for each leg maturing within a week, what it
repays, the coupons waiting to go against it, the Leg 1 the new ticket
should show if nothing else changes, and its cover at today's marks.

`book(...)` turns the fields you type from FCT's ticket into a REPO row and
checks them before anything is saved:

* the leg it rolls (same chain, maturing on the new value date) exists;
* Leg 2 follows from Leg 1, the rate and the days (to the rupee), or the
  ticket is refused unless you say it is right;
* any change between the old Leg 2 and the new Leg 1 is explained by
  coupons applied that day; anything left is shown as a paydown or a
  step-up, so a typing slip cannot pass silently.
"""

import datetime as dt

from sgengine import record as rec
from sgengine.valuation import DAYS, leg2_of


def _live(record, day):
    return [e for e in record.of("REPO") if e.value_date <= day < e.maturity]


def plan(record, day: dt.date, valuation=None, horizon_days: int = 7) -> list[dict]:
    out = []
    for e in sorted(_live(record, day), key=lambda e: (e.maturity, e.leg)):
        if (e.maturity - day).days > horizon_days:
            continue
        coupons = [c for c in record.of("COUPON")
                   if (c.where or "").upper() in (f"REPO:{e.leg}".upper(), "REPO")
                   and e.value_date < c.date <= e.maturity]
        applied = sum(c.amount for c in coupons)
        row = {"leg": e.leg, "ref": e.ref, "matures": e.maturity, "rate_pct": e.rate_pct,
               "repay": leg2_of(e), "coupons": coupons, "coupons_applied": applied,
               "expected_leg1": leg2_of(e) - applied, "haircut_pct": e.haircut_pct}
        if valuation is not None:
            cover = next((c for c in valuation.cover if c["leg"] == e.leg), None)
            if cover:
                h = cover["haircut_pct"] / 100
                row["collateral"] = cover["collateral"]
                row["cover_after_roll"] = cover["collateral"] * (1 - h) - row["expected_leg1"] * (
                    1 + (e.rate_pct or 0) / 100 * 7 / DAYS)
        out.append(row)
    return out


def book(record, *, leg: str, value_date: dt.date, maturity: dt.date, rate_pct: float,
         leg1: float, ref: str = "", trade_date: dt.date | None = None,
         leg2: float | None = None, haircut_pct: float | None = None, note: str = "",
         force: bool = False) -> tuple[rec.Event, list[str]]:
    """A checked REPO event for a new ticket, and notes on what it changed."""
    notes = []
    event = rec.make({"date": (trade_date or value_date).isoformat(), "type": "REPO", "ref": ref,
                      "leg": leg, "value_date": value_date.isoformat(),
                      "maturity": maturity.isoformat(), "rate_pct": rate_pct, "amount": leg1,
                      "amount2": leg2, "haircut_pct": haircut_pct, "note": note})
    expected = round(leg1 * (1 + rate_pct / 100 * (maturity - value_date).days / DAYS), 2)
    if leg2 is not None and abs(leg2 - expected) > 1.0 and not force:
        raise rec.RecordError(
            f"Leg 2 {leg2:,.2f} does not follow from Leg 1 {leg1:,.2f} at {rate_pct}% for "
            f"{(maturity - value_date).days} days ({expected:,.2f}). Check the ticket, or "
            f"pass --force if FCT's figure is right.")
    if leg2 is None:
        notes.append(f"Leg 2 worked out as {expected:,.2f}")
    prior = [e for e in record.of("REPO") if e.leg == leg and e.maturity == value_date]
    if not prior:
        notes.append(f"no leg {leg} matures on {value_date}, so this is booked as a new leg")
        return event, notes
    old = prior[-1]
    due = leg2_of(old)
    coupons = sum(c.amount for c in record.of("COUPON")
                  if (c.where or "").upper() in (f"REPO:{leg}".upper(), "REPO")
                  and old.value_date < c.date <= value_date)
    change = leg1 - due
    unexplained = change + coupons
    notes.append(f"rolls {old.ref or 'leg ' + leg}: repaid {due:,.2f}, new Leg 1 {leg1:,.2f} "
                 f"({change:+,.2f})")
    if coupons:
        notes.append(f"coupons applied: {coupons:,.2f}")
    if abs(unexplained) > 1.0:
        kind = "step-up (more borrowed)" if unexplained > 0 else "paydown (less borrowed)"
        notes.append(f"{abs(unexplained):,.2f} is not explained by coupons: a {kind}. If that is "
                     f"right, note where the cash came from or went (MMF row).")
    if old.haircut_pct is not None and haircut_pct is None:
        notes.append(f"no haircut given; the last one on leg {leg} ({old.haircut_pct}%) is used "
                     f"for the cover check until you add it")
    return event, notes
