import datetime as dt

import pytest

from sgengine import bondmath as bm
from sgengine import record as rec
from sgengine import valuation
from tests.conftest import rows

D = dt.date
DAY = D(2026, 1, 26)


def test_fund_value_is_the_sum_of_its_parts(book):
    v = valuation.value(book, DAY)
    f = v.fund
    parts = f["bonds"] + f["mmf"] + f["forwards_mtm"] + f["repo"] + f["repo_accrued"] + f["pending"]
    assert f["value"] == pytest.approx(parts)
    for name, diff in v.checks:
        assert abs(diff) < 0.01, name


def test_lot_valued_at_its_mark_with_fct_settlement(book):
    v = valuation.value(book, DAY)
    lot = next(l for l in v.lots if l["lot"] == "A")
    assert lot["mark"] == 10.90 and v.marks["X30"].source == "own"
    q = bm.price(10.90, 10.0, D(2030, 8, 1), DAY)
    assert lot["market_value"] == pytest.approx(q.dirty * 1e6)
    assert lot["settle_paid"] == 98_020_000          # as entered from the confirmation
    assert lot["accrued_paid"] == pytest.approx(98_020_000 - 96_500_000)


def test_settlement_worked_out_when_not_entered():
    r = rows()
    del r[6]["amount"], r[6]["clean"]
    v = valuation.value(rec.from_rows(r), DAY)
    lot = next(l for l in v.lots if l["lot"] == "A")
    assert lot["settle_paid"] == pytest.approx(bm.fct_settlement(11.0, 10.0, D(2030, 8, 1), D(2026, 1, 15), 1e8))


def test_repo_accrues_from_the_live_ticket(book):
    v = valuation.value(book, DAY)
    assert v.repo["outstanding"] == 88168767.12
    assert v.repo["accrued"] == pytest.approx(88168767.12 * 0.10 * 4 / 365)
    matured = 88168767.12 - 88000000
    assert v.repo["interest_since_inception"] == pytest.approx(matured + v.repo["accrued"])


def test_money_market_fund_accrues_from_the_last_statement(book):
    v = valuation.value(book, DAY)
    assert v.mmf["units"] == 4300
    assert v.mmf["value"] == pytest.approx(4300 * 5012 * (1 + 0.08 * 4 / 365))


def test_cushion_is_collateral_after_haircut_less_leg_2(book):
    v = valuation.value(book, DAY)
    c = v.cover[0]
    leg2 = round(88168767.12 * (1 + 0.10 * 7 / 365), 2)
    mv = bm.price(10.90, 10.0, D(2030, 8, 1), DAY).dirty * 1e6
    assert c["cushion"] == pytest.approx(mv * 0.9 - leg2)
    assert c["status"] in ("ok", "thin")
    # the exact rise that uses it up brings the cushion to zero
    y = 10.90 + c["rise_to_zero_bp"] / 100
    assert bm.price(y, 10.0, D(2030, 8, 1), DAY).dirty * 1e6 * 0.9 == pytest.approx(leg2, abs=1)


def test_short_leg_is_warned(book):
    book.add([rec.make({"date": "2026-01-26", "type": "MARK", "bond": "X30", "yield_pct": "14"})])
    v = valuation.value(book, DAY)
    assert v.cover[0]["status"] == "SHORT"
    assert any("short of the dealer" in w for w in v.warnings)


def test_forward_mtm_uses_fct_rounding_and_todays_repo_rate(book):
    v = valuation.value(book, DAY)
    f = v.forwards[0]
    contract = bm.fct_settlement(12.20, 10.85, D(2036, 8, 15), D(2026, 4, 20), 1e7)
    market = bm.fct_settlement(12.10, 10.85, D(2036, 8, 15), D(2026, 4, 20), 1e7)
    disc = 1 / (1 + 0.10 * (D(2026, 4, 20) - DAY).days / 365)
    assert f["mtm"] == pytest.approx((market - contract) * disc)
    assert f["mtm"] > 0     # yield fell below the contract yield
    # margin posted in Y36 bonds reduces what is free to pledge
    assert v.by_bond["Y36"]["forward_margin_face"] == pytest.approx(1.2e6 / (v.by_bond["Y36"]["dirty"] / 100))


def test_coupon_into_the_fund_counts_until_a_statement_shows_it(book):
    book.add([rec.make({"date": "2026-02-01", "type": "COUPON", "bond": "X30", "amount": "5m",
                        "where": "MMF"})])
    v = valuation.value(book, D(2026, 2, 3))
    assert v.fund["pending"] == 5_000_000
    book.add([rec.make({"date": "2026-02-02", "type": "MMF", "units": "998", "price": "5010",
                        "amount": "5000000"})])
    v = valuation.value(book, D(2026, 2, 3))
    assert v.fund["pending"] == 0


def test_matured_leg_with_no_ticket_is_assumed_rolled_and_warned(book):
    v = valuation.value(book, D(2026, 2, 2))      # R-2 matured 29 Jan
    assert v.repo["outstanding"] == round(88168767.12 * (1 + 0.10 * 7 / 365), 2)
    assert any("assumed rolled" in w for w in v.warnings)


def test_sold_lot_gets_its_share_of_coupons_and_funding():
    r = rows() + [
        {"date": "2026-02-01", "type": "COUPON", "bond": "X30", "amount": "5m", "where": "REPO:A"},
        {"date": "2026-03-01", "type": "SELL", "lot": "A", "face": "40m", "value_date": "2026-03-03",
         "amount": "40500000", "funding_lkr": "300000"},
    ]
    book = rec.from_rows(r)
    v = valuation.value(book, D(2026, 3, 4), marks=None)
    c = v.closed[0]
    assert c["coupons"] == pytest.approx(2_000_000)
    paid = 98_020_000 * 0.4
    assert c["realised"] == pytest.approx(40_500_000 - paid + 2_000_000 - 300_000)
    assert next(l for l in v.lots if l["lot"] == "A")["face"] == 60_000_000


def test_scenarios_lose_money_when_yields_rise(book):
    v = valuation.value(book, DAY)
    up = next(s for s in v.scenarios if s["shift_bp"] == 25)
    down = next(s for s in v.scenarios if s["shift_bp"] == -25)
    assert up["total"] < 0 < down["total"]
    assert abs(down["total"]) > abs(up["total"])     # convexity


def test_no_mark_stops_the_run():
    r = [x for x in rows() if x["type"] != "MARK"]
    with pytest.raises(SystemExit, match="no mark"):
        valuation.value(rec.from_rows(r), DAY)


def test_old_mark_is_used_but_flagged(book):
    v = valuation.value(book, D(2026, 2, 20))
    assert v.marks["X30"].source == "stale"
    assert any("old level" in w for w in v.warnings)


def test_pull_to_par_is_the_discount_earned_back_at_the_purchase_yield(book):
    v = valuation.value(book, D(2026, 3, 1))
    lot = next(l for l in v.lots if l["lot"] == "A")
    at_cost = bm.clean_price(11.0, 10.0, D(2030, 8, 1), D(2026, 3, 1))
    assert lot["pull_to_par"] == pytest.approx(at_cost / 100 * 1e8 - 96_500_000)
    assert v.fund["pull_to_par"] == pytest.approx(sum(l["pull_to_par"] for l in v.lots))
