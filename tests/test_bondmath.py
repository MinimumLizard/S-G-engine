import datetime as dt

from sgengine import bondmath as bm

D = dt.date


def test_clean_price_matches_excel_price():
    # Excel: =PRICE(DATE(2026,12,16),DATE(2030,8,1),10%,11.35%,100,2,1) = 96.0484555828079
    assert abs(bm.clean_price(11.35, 10.0, D(2030, 8, 1), D(2026, 12, 16)) - 96.0484555828079) < 1e-9


def test_fct_settlement_rounds_clean_and_accrued_to_four_places():
    face = 10_000_000
    q = bm.price(10.40, 10.0, D(2030, 8, 1), D(2026, 5, 20))
    expected = (round(q.clean, 4) + round(q.accrued, 4)) / 100 * face
    assert bm.fct_settlement(10.40, 10.0, D(2030, 8, 1), D(2026, 5, 20), face) == expected
    assert expected != q.dirty / 100 * face      # the rounding matters


def test_par_bond_on_a_coupon_date_prices_at_100():
    assert abs(bm.clean_price(11.0, 11.0, D(2031, 6, 15), D(2026, 6, 15)) - 100) < 1e-9


def test_pvbp_is_positive_and_close_to_duration_times_price():
    p = bm.pvbp_clean(12.0, 10.85, D(2036, 8, 15), D(2026, 12, 16), 1_000_000)
    dur = bm.modified_duration(12.0, 10.85, D(2036, 8, 15), D(2026, 12, 16))
    dirty = bm.price(12.0, 10.85, D(2036, 8, 15), D(2026, 12, 16)).dirty
    assert p > 0
    assert abs(p - dur * dirty / 100 * 1_000_000 / 1e4) / p < 0.01


def test_coupon_dates_between():
    assert bm.coupon_dates_between(D(2034, 6, 15), D(2026, 12, 1), D(2027, 6, 30)) == [D(2026, 12, 15), D(2027, 6, 15)]
    assert bm.coupon_dates_between(D(2034, 6, 15), D(2026, 12, 15), D(2026, 12, 31)) == []


def test_ns_yield_long_end_tends_to_beta0():
    assert abs(bm.ns_yield((13.0, -3.0, 0.5), 2.5, 500) - 13.0) < 0.05
