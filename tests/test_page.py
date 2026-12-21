import datetime as dt

from sgengine import page, valuation

D = dt.date


def test_page_has_the_figures_and_leaves_out_references(book):
    now = valuation.value(book, D(2026, 1, 26))
    before = valuation.value(book, D(2026, 1, 23))
    text = page.build(book, now, before)
    assert text.startswith("<!doctype html>") and "noindex" in text
    assert "Fund value" in text and "Since 23 Jan" in text and "Leg A" in text
    assert "Coupons received to date" in text and "net interest earned" in text and "repo interest paid" in text
    assert "Collected in cash" not in text
    for private in ("OR-1", "OR-2", "R-1", "R-2", "F-1", "LKB00000X301", "dealer\"", "<script"):
        assert private not in text
    assert "10.00% Aug 2030" in text and "forward, settles 20 Apr 2026" in text


def test_page_without_a_comparison(book):
    text = page.build(book, valuation.value(book, D(2026, 1, 26)))
    assert "What moved" not in text


def test_millions_round_half_up():
    assert page._m(24_525_000) == "24.53M" and page._m(-24_525_000, True) == "-24.53M"


def test_gains_line_adds_realised_and_net_interest(book):
    now = valuation.value(book, D(2026, 1, 26))
    f = now.fund
    text = page.build(book, now)
    assert "Gains to date" in text
    assert f"so {page._m(f['realised'] + f['net_interest'])} in all" in text
