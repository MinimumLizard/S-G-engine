import datetime as dt

import pytest

from sgengine import record as rec, roll

D = dt.date


def test_a_clean_roll_is_booked_with_notes(book):
    leg2 = round(88168767.12 * (1 + 0.10 * 7 / 365), 2)
    event, notes = roll.book(book, leg="A", value_date=D(2026, 1, 29), maturity=D(2026, 2, 5),
                             rate_pct=10.0, leg1=leg2, haircut_pct=10.2, ref="R-3")
    assert event.type == "REPO" and event.amount == leg2
    assert any("rolls R-2" in n for n in notes)
    assert not any("not explained" in n for n in notes)


def test_leg_2_that_does_not_follow_is_refused(book):
    with pytest.raises(rec.RecordError, match="does not follow"):
        roll.book(book, leg="A", value_date=D(2026, 1, 29), maturity=D(2026, 2, 5), rate_pct=10.0,
                  leg1=88_337_858.47, leg2=88_500_000)


def test_a_coupon_against_the_leg_explains_the_paydown(book):
    book.add([rec.make({"date": "2026-01-28", "type": "COUPON", "bond": "X30", "amount": "5m",
                        "where": "REPO:A"})])
    leg2 = round(88168767.12 * (1 + 0.10 * 7 / 365), 2)
    _, notes = roll.book(book, leg="A", value_date=D(2026, 1, 29), maturity=D(2026, 2, 5),
                         rate_pct=10.0, leg1=leg2 - 5_000_000)
    assert any("coupons applied" in n for n in notes)
    assert not any("not explained" in n for n in notes)
    _, notes = roll.book(book, leg="A", value_date=D(2026, 1, 29), maturity=D(2026, 2, 5),
                         rate_pct=10.0, leg1=leg2 - 7_000_000)
    assert any("paydown" in n for n in notes)


def test_plan_shows_what_falls_due(book):
    rows = roll.plan(book, D(2026, 1, 27))
    assert rows[0]["leg"] == "A" and rows[0]["matures"] == D(2026, 1, 29)
    assert rows[0]["expected_leg1"] == rows[0]["repay"]
