"""Cash-flow bond maths on real dates: pure functions, no I/O.

Copied from the Nelson-Siegel repository's `curves/bondmath.py` (merged in
its PR #25), so this engine stands on its own and the two repositories never
depend on each other's code. Semiannual Sri Lankan government bonds, clean
price for settlement on the given date, first period discounted by the
fraction of the coupon period still to run. That is the same arithmetic as
Excel's PRICE(settle, maturity, coupon, yield, 100, 2, 1), which the S&G
tracker uses, so a value computed here matches the tracker to the rupee.

Two additions for the tracker's own conventions:

* `fct_settlement`: FCT rounds the clean price and the accrued interest to
  four decimals before multiplying by face, so a confirmation's settlement
  amount is reproduced exactly.
* `ns_yield`: the Nelson-Siegel yield at a maturity from a fitted curve's
  three betas and lambda, used to mark a bond off the curve.
"""

import calendar
import datetime as dt
from typing import NamedTuple

FREQUENCY = 2          # Sri Lankan government bonds pay semiannually


class Price(NamedTuple):
    dirty: float       # per 100 face, what settlement actually pays
    clean: float       # per 100 face, what the PDMO quotes
    accrued: float     # per 100 face


def _months_back(day: dt.date, months: int) -> dt.date:
    """`day` moved back by whole months, clamped to the month's end.

    A bond maturing on the 31st pays on the 30th or 28th in shorter months;
    clamping is the usual convention and what the PDMO's prices imply.
    """
    month_index = day.year * 12 + (day.month - 1) - months
    year, month = divmod(month_index, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day.day, last))


def schedule(maturity: dt.date, settle: dt.date,
             frequency: int = FREQUENCY) -> tuple[dt.date, list[dt.date]]:
    """(previous coupon date, coupon dates strictly after `settle`).

    Dates are generated backwards from maturity, so a short or long first
    period is handled by whatever fraction of it actually remains.
    """
    if maturity <= settle:
        raise ValueError(f"bond matured on {maturity}, before settlement {settle}")
    step = 12 // frequency
    dates = [maturity]
    while dates[-1] > settle:
        dates.append(_months_back(maturity, step * len(dates)))
    previous = dates[-1]
    return previous, sorted(day for day in dates if day > settle)


def cashflows(coupon_pct: float, maturity: dt.date, settle: dt.date,
              frequency: int = FREQUENCY):
    """(times in coupon periods, amounts per 100, accrued per 100, dates)."""
    previous, future = schedule(maturity, settle, frequency)
    period_days = (future[0] - previous).days
    fraction = (future[0] - settle).days / period_days
    times = [fraction + k for k in range(len(future))]
    amounts = [coupon_pct / frequency] * len(future)
    amounts[-1] += 100.0
    accrued = coupon_pct / frequency * (1.0 - fraction)
    return times, amounts, accrued, future


def price(yield_pct: float, coupon_pct: float, maturity: dt.date, settle: dt.date,
          frequency: int = FREQUENCY) -> Price:
    """Dirty, clean and accrued per 100 face at a yield (percent)."""
    times, amounts, accrued, _ = cashflows(coupon_pct, maturity, settle, frequency)
    base = 1.0 + yield_pct / 100.0 / frequency
    dirty = sum(amount * base ** -time for time, amount in zip(times, amounts))
    return Price(dirty, dirty - accrued, accrued)


def yield_from_clean(clean: float, coupon_pct: float, maturity: dt.date,
                     settle: dt.date, frequency: int = FREQUENCY,
                     guess_pct: float = 10.0) -> float:
    """The yield (percent) at which a clean price is fair. Newton's method;
    price is smooth and monotone in yield, so it converges in a few steps."""
    times, amounts, accrued, _ = cashflows(coupon_pct, maturity, settle, frequency)
    target = clean + accrued
    rate = guess_pct / 100.0
    for _ in range(60):
        base = 1.0 + rate / frequency
        value = sum(a * base ** -t for t, a in zip(times, amounts))
        slope = sum(-t / frequency * a * base ** (-t - 1) for t, a in zip(times, amounts))
        step = (value - target) / slope
        rate -= step
        if abs(step) < 1e-12:
            break
    return rate * 100.0


def dv01(yield_pct: float, coupon_pct: float, maturity: dt.date, settle: dt.date,
         frequency: int = FREQUENCY) -> float:
    """Fall in dirty price per 100 face for a 1bp RISE in yield.

    Positive for a long position. Central difference over +-1bp, so it is
    the slope at the yield rather than a one-sided step.
    """
    up = price(yield_pct + 0.01, coupon_pct, maturity, settle, frequency).dirty
    down = price(yield_pct - 0.01, coupon_pct, maturity, settle, frequency).dirty
    return (down - up) / 2.0


def modified_duration(yield_pct: float, coupon_pct: float, maturity: dt.date,
                      settle: dt.date, frequency: int = FREQUENCY) -> float:
    """Years: percent change in dirty price per 1 percentage point of yield."""
    dirty = price(yield_pct, coupon_pct, maturity, settle, frequency).dirty
    return dv01(yield_pct, coupon_pct, maturity, settle, frequency) / dirty * 1e4


def convexity(yield_pct: float, coupon_pct: float, maturity: dt.date,
              settle: dt.date, frequency: int = FREQUENCY) -> float:
    """Second-order price sensitivity, in years squared."""
    h = 0.01  # 1bp, in percent
    mid = price(yield_pct, coupon_pct, maturity, settle, frequency).dirty
    up = price(yield_pct + h, coupon_pct, maturity, settle, frequency).dirty
    down = price(yield_pct - h, coupon_pct, maturity, settle, frequency).dirty
    return (up + down - 2.0 * mid) / (mid * (h / 100.0) ** 2)


def coupons_paid(coupon_pct: float, maturity: dt.date, start: dt.date, end: dt.date,
                 frequency: int = FREQUENCY) -> float:
    """Cash per 100 face paid on dates in (start, end], principal included.

    This is the cash a holder from `start` to `end` receives. A P&L over the
    period is the change in dirty value PLUS this: a coupon date makes the
    dirty price drop by the coupon, and that drop is not a loss.
    """
    if end <= start:
        return 0.0
    paid = 0.0
    step = 12 // frequency
    k = 0
    while True:
        day = _months_back(maturity, step * k)
        if day <= start:
            break
        if day <= end:
            paid += coupon_pct / frequency + (100.0 if k == 0 else 0.0)
        k += 1
    return paid


# ---------------------------------------------------------------------------
# The tracker's own conventions
# ---------------------------------------------------------------------------

def clean_price(yield_pct: float, coupon_pct: float, maturity: dt.date,
                settle: dt.date) -> float:
    """Clean price per 100, Excel PRICE(..., 2, 1)."""
    return price(yield_pct, coupon_pct, maturity, settle).clean


def accrued(coupon_pct: float, maturity: dt.date, settle: dt.date) -> float:
    """Accrued interest per 100 on `settle` (Act/Act, semiannual)."""
    return cashflows(coupon_pct, maturity, settle)[2]


def fct_settlement(yield_pct: float, coupon_pct: float, maturity: dt.date,
                   settle: dt.date, face: float) -> float:
    """Rupees paid on settlement as FCT prints it: clean and accrued per 100
    each rounded to four decimals, then times face / 100."""
    quote = price(yield_pct, coupon_pct, maturity, settle)
    return (round(quote.clean, 4) + round(quote.accrued, 4)) / 100.0 * face


def pvbp_clean(yield_pct: float, coupon_pct: float, maturity: dt.date,
               settle: dt.date, face: float) -> float:
    """Rupees lost on `face` for a 1bp rise, by the tracker's one-sided bump of
    the clean price (Book!X: PRICE(y) - PRICE(y + 0.01%))."""
    return (clean_price(yield_pct, coupon_pct, maturity, settle)
            - clean_price(yield_pct + 0.01, coupon_pct, maturity, settle)) / 100.0 * face


def coupon_dates_between(maturity: dt.date, start: dt.date, end: dt.date) -> list[dt.date]:
    """Coupon dates in (start, end], maturity included."""
    out, k = [], 0
    while True:
        day = _months_back(maturity, 6 * k)
        if day <= start:
            break
        if day <= end:
            out.append(day)
        k += 1
    return sorted(out)


def ns_yield(betas, lambda_years: float, tau_years: float) -> float:
    """Nelson-Siegel yield (percent) at `tau_years` to maturity."""
    import math
    b0, b1, b2 = betas
    x = tau_years / lambda_years
    slope = (1.0 - math.exp(-x)) / x
    return b0 + b1 * slope + b2 * (slope - math.exp(-x))
