"""The book on a date, worked out from the record alone.

`value(record, day)` returns everything the tracker's Dashboard, Book, Repo,
Forwards, Cash and Risk tabs show, computed the same way, so a valuation
here matches a tracker built by hand to the rupee:

* each open lot at its mark (Excel PRICE, Act/Act, semiannual), with its
  unrealised price move against what was paid and its PVBP;
* sold lots: proceeds less cost plus coupons received while held, less the
  repo funding charged to them;
* repo legs live on the day, their accrued interest and what each repays;
* the money market fund from its last statement, accrued at the fund's rate;
* forwards marked for their own settlement date with FCT's rounding and
  discounted at today's repo rate; closed forwards' realised gain;
* cash received but not yet on a statement (a coupon paid into the fund
  after its last statement, say), so the fund value never drops a rupee
  between statements;
* the fund value, and a second route to the same net interest from the
  ledgers, which must agree to the rupee (the check the tracker runs);
* cover against each repo leg after the dealer's haircut, the yield rise
  that would use it up, and warnings before a leg runs short;
* capital tied up and free, thin-capitalisation headroom now and if every
  open forward settles, and parallel-shift scenarios.
"""

import datetime as dt
import math
from dataclasses import dataclass, field

from sgengine import bondmath as bm
from sgengine import marks as marks_module

SHIFTS_BP = (-100, -50, -25, -10, 10, 25, 50, 100)
DAYS = 365.0


@dataclass
class Valuation:
    day: dt.date
    marks: dict = field(default_factory=dict)        # bond -> Mark
    lots: list = field(default_factory=list)
    closed: list = field(default_factory=list)
    by_bond: dict = field(default_factory=dict)
    repo: dict = field(default_factory=dict)
    rrepo: dict = field(default_factory=dict)
    mmf: dict = field(default_factory=dict)
    forwards: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    fund: dict = field(default_factory=dict)
    interest: dict = field(default_factory=dict)
    collected: dict = field(default_factory=dict)
    cover: list = field(default_factory=list)
    collateral: list = field(default_factory=list)
    capital: dict = field(default_factory=dict)
    thin_cap: dict = field(default_factory=dict)
    scenarios: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _r(pct):
    return (pct or 0.0) / 100.0


def leg2_of(e) -> float:
    """Leg 2 as printed, else Leg 1 x (1 + rate x days / 365) to the cent."""
    if e.amount2 is not None:
        return e.amount2
    return round(e.amount * (1 + _r(e.rate_pct) * (e.maturity - e.value_date).days / DAYS), 2)


def lot_cost(e, bond) -> tuple[float, float]:
    """(settlement paid, clean value) for a BUY row, using FCT's figures where
    they were entered and FCT's rounding where they were not."""
    settle = e.amount
    if settle is None:
        settle = bm.fct_settlement(e.yield_pct, bond.rate_pct, bond.maturity, e.value_date, e.face)
    clean = e.clean
    if clean is None:
        clean = bm.clean_price(e.yield_pct, bond.rate_pct, bond.maturity, e.value_date)
    return settle, clean / 100.0 * e.face


def value(record, day: dt.date, curve_db=None, mode: str = "curve",
          marks: dict | None = None) -> Valuation:
    """Everything about the book on `day`. `marks` ({bond: Mark}) replaces the
    usual choice of marks, for a check against a tracker's own levels."""
    v = Valuation(day)
    bonds = record.bonds()
    held_names = []

    # ---- lots ---------------------------------------------------------
    sells = {}
    for e in record.of("SELL"):
        if e.settles <= day:
            sells.setdefault(e.lot, []).append(e)
    buys = [e for e in record.of("BUY") if e.settles <= day]
    coupons = sorted((e for e in record.of("COUPON") if e.date <= day), key=lambda e: e.date)
    coupon_share = _allocate_coupons(record, coupons)

    for e in buys:
        bond = bonds[e.bond]
        settle_paid, clean_cost = lot_cost(e, bond)
        sold = sells.get(e.lot, [])
        sold_face = sum(s.face for s in sold)
        if sold_face > e.face + 0.5:
            raise SystemExit(f"lot {e.lot}: sold {sold_face:,.0f}, more than its {e.face:,.0f}")
        for s in sold:
            share = s.face / e.face
            proceeds = s.amount
            if proceeds is None:
                proceeds = bm.fct_settlement(s.yield_pct, bond.rate_pct, bond.maturity,
                                             s.value_date, s.face)
            cpn = coupon_share.get((e.lot, "closed"), 0.0) * share
            gross = proceeds - settle_paid * share + cpn
            funding = s.funding_lkr
            estimated = funding is None
            if estimated:
                funding = _funding_estimate(record, e, s, settle_paid * share)
            v.closed.append({"lot": e.lot, "bond": e.bond, "face": s.face, "cost": settle_paid * share,
                             "proceeds": proceeds, "coupons": cpn, "gross": gross,
                             "funding": funding, "funding_estimated": estimated,
                             "realised": gross - funding, "sold": s.value_date,
                             "bought": e.value_date})
        face = e.face - sold_face
        if face <= 0.5:
            continue
        share = face / e.face
        if e.bond not in held_names:
            held_names.append(e.bond)
        v.lots.append({"lot": e.lot, "book": e.book, "bond": e.bond, "isin": bond.ref,
                       "face": face, "cost_yield": e.yield_pct, "settle_paid": settle_paid * share,
                       "clean_cost": clean_cost * share, "value_date": e.value_date,
                       "ref": e.ref, "leg": e.leg, "note": e.note})

    # ---- marks -------------------------------------------------------
    fwd_rows = [e for e in record.of("FWD") if e.date <= day]
    for name in held_names + [e.bond for e in fwd_rows if e.bond not in held_names]:
        if marks and name in marks:
            v.marks[name] = marks[name]
        else:
            v.marks[name] = marks_module.choose(record, bonds[name], day, curve_db, mode)
        if v.marks[name].source == "stale":
            v.warnings.append(f"{name} is marked at {v.marks[name].yield_pct:.2f}% from "
                              f"{v.marks[name].as_of}, an old level: add a MARK or a curve")

    pvbp_unit = {}
    dirty_of = {}
    for lot in v.lots:
        bond = bonds[lot["bond"]]
        y = v.marks[lot["bond"]].yield_pct
        q = bm.price(y, bond.rate_pct, bond.maturity, day)
        lot.update({"mark": y, "clean_now": q.clean, "accrued_now": q.accrued,
                    "dirty_now": q.dirty, "market_value": q.dirty / 100 * lot["face"],
                    "unrealised": q.clean / 100 * lot["face"] - lot["clean_cost"],
                    "duration": bm.modified_duration(y, bond.rate_pct, bond.maturity, day),
                    "pvbp": bm.pvbp_clean(y, bond.rate_pct, bond.maturity, day, lot["face"]),
                    "coupon_pa": _r(bond.rate_pct) * lot["face"],
                    "accrued_paid": lot["settle_paid"] - lot["clean_cost"],
                    "accrued_lkr": q.accrued / 100 * lot["face"],
                    # the discount earned back towards 100 since purchase, at the purchase yield
                    "pull_to_par": (bm.clean_price(lot["cost_yield"], bond.rate_pct, bond.maturity, day)
                                    / 100 * lot["face"] - lot["clean_cost"])})
        pvbp_unit[lot["bond"]] = bm.pvbp_clean(y, bond.rate_pct, bond.maturity, day, 1.0)
        dirty_of[lot["bond"]] = q.dirty
    for name in held_names:
        rows = [l for l in v.lots if l["bond"] == name]
        books = {}
        for l in rows:
            books[l["book"]] = books.get(l["book"], 0) + l["face"]
        v.by_bond[name] = {
            "face": sum(l["face"] for l in rows), "market_value": sum(l["market_value"] for l in rows),
            "unrealised": sum(l["unrealised"] for l in rows), "pvbp": sum(l["pvbp"] for l in rows),
            "coupon_pa": sum(l["coupon_pa"] for l in rows), "mark": v.marks[name].yield_pct,
            "dirty": dirty_of[name], "clean": rows[0]["clean_now"],
            "book": max(books, key=books.get) if books else ""}

    # ---- repo --------------------------------------------------------
    assumed = assumed_rolls(record, day)
    for e in assumed:
        if e.value_date <= day < e.maturity:
            v.warnings.append(f"repo leg {e.leg}: no ticket after {e.value_date}, so it is assumed "
                              f"rolled at {e.rate_pct:.2f}% on {e.amount:,.2f}; enter FCT's "
                              f"ticket with python -m sgengine roll")
    repos = [e for e in record.of("REPO") + assumed if e.value_date <= day]
    live = [e for e in repos if e.maturity > day]
    legs = {}
    for e in live:
        d = legs.setdefault(e.leg, {"leg1": 0.0, "accrued": 0.0, "leg2": 0.0, "rows": []})
        d["leg1"] += e.amount
        d["accrued"] += e.amount * _r(e.rate_pct) * (day - e.value_date).days / DAYS
        d["leg2"] += leg2_of(e)
        d["rows"].append(e)
    out = sum(d["leg1"] for d in legs.values())
    matured_interest = sum(leg2_of(e) - e.amount for e in repos if e.maturity <= day)
    acc = sum(d["accrued"] for d in legs.values())
    rate = (sum(e.amount * _r(e.rate_pct) for e in live) / out) if out else 0.0
    live_vd = (dt.date.fromordinal(round(sum(e.amount * e.value_date.toordinal() for e in live) / out))
               if out else day)
    v.repo = {"legs": legs, "outstanding": out, "accrued": acc, "rate": rate,
              "interest_since_inception": matured_interest + acc, "live_value_date": live_vd,
              "maturity": min((e.maturity for e in live), default=None)}
    for e in repos:   # rolls: does each ticket's Leg 2 follow from its Leg 1?
        if e.amount2 is not None:
            expected = e.amount * (1 + _r(e.rate_pct) * (e.maturity - e.value_date).days / DAYS)
            if abs(e.amount2 - expected) > 1.0:
                v.warnings.append(f"repo {e.ref or e.leg} ({e.value_date}): Leg 2 "
                                  f"{e.amount2:,.2f} is {e.amount2 - expected:,.2f} away from "
                                  f"Leg 1 x (1 + rate x days/365)")
    for leg, d in legs.items():
        if (d["rows"][0].maturity - day).days <= 1:
            v.warnings.append(f"repo leg {leg} matures on {d['rows'][0].maturity}: enter the "
                              f"roll ticket (python -m sgengine roll)")

    rr = [e for e in record.of("RREPO") if e.value_date <= day]
    rr_income = sum(leg2_of(e) - e.amount for e in rr if e.maturity <= day)
    rr_live = [e for e in rr if e.maturity > day]
    rr_live_value = sum(e.amount * (1 + _r(e.rate_pct) * (day - e.value_date).days / DAYS)
                        for e in rr_live)
    rr_income += rr_live_value - sum(e.amount for e in rr_live)
    v.rrepo = {"income": rr_income, "live_value": rr_live_value}

    # ---- money market fund ------------------------------------------
    mmf = [e for e in record.of("MMF") if e.date <= day]
    units = sum(e.units for e in mmf)
    put_in = sum(e.amount or 0.0 for e in mmf)
    if mmf:
        last = max(mmf, key=lambda e: (e.date, e.row))
        mmf_rate = record.setting("mmf_rate_pct")
        if mmf_rate is None:
            mmf_rate = _implied_rate(mmf) * 100
        price_now = last.price * (1 + _r(mmf_rate) * (day - last.date).days / DAYS)
        statement = last.date
    else:
        price_now, mmf_rate, statement = 0.0, 0.0, None
    mmf_value = units * price_now
    v.mmf = {"units": units, "statement_date": statement, "statement_price": mmf[-1].price if mmf else 0,
             "rate_pct": mmf_rate, "price_now": price_now, "value": mmf_value,
             "put_in": put_in, "income": mmf_value - put_in}

    # ---- forwards ----------------------------------------------------
    closes = {e.lot: e for e in record.of("FWD_CLOSE") if e.date <= day}
    fwd_hc = _r(record.setting("fwd_margin_haircut_pct", 0.0))
    settle_hc = _r(record.setting("fwd_settle_haircut_pct", 12.0))
    for e in fwd_rows:
        bond = bonds[e.bond]
        contract = e.amount
        if contract is None:
            contract = bm.fct_settlement(e.yield_pct, bond.rate_pct, bond.maturity, e.value_date, e.face)
        f = {"lot": e.lot, "bond": e.bond, "face": e.face, "contract_yield": e.yield_pct,
             "settles": e.value_date, "contract": contract, "ref": e.ref,
             "status": "Closed" if e.lot in closes else "Open"}
        if e.lot in closes:
            c = closes[e.lot]
            realised = c.amount
            if realised is None:
                realised = bm.fct_settlement(c.yield_pct, bond.rate_pct, bond.maturity,
                                             e.value_date, e.face) - contract
            paid = c.value_date or e.value_date
            disc = 1 / (1 + rate * (paid - day).days / DAYS) if paid > day else 1.0
            f.update({"realised": realised, "realised_today": realised * disc, "paid": paid,
                      "mtm": 0.0, "pvbp": 0.0, "margin": 0.0, "margin_face": 0.0})
        else:
            if e.value_date <= day:
                v.warnings.append(f"forward {e.lot} settled on {e.value_date}: enter it as a "
                                  f"BUY (and a FWD_CLOSE with amount 0)")
            y = v.marks[e.bond].yield_pct
            market = bm.fct_settlement(y, bond.rate_pct, bond.maturity, e.value_date, e.face)
            days = max(0, (e.value_date - day).days)
            disc = 1 / (1 + rate * days / DAYS)
            margin = _r(e.haircut_pct) * abs(e.face)
            posted_as = (e.where or "").strip()
            if posted_as.upper() == "CASH":
                margin_face = margin
            elif posted_as and posted_as in dirty_of:
                margin_face = margin / (dirty_of[posted_as] / 100 * (1 - fwd_hc))
            else:
                margin_face = 0.0
            f.update({"mark": y, "market": market, "gain_at_settle": market - contract,
                      "discount": disc, "mtm": (market - contract) * disc,
                      "pvbp": bm.pvbp_clean(y, bond.rate_pct, bond.maturity, e.value_date,
                                            e.face) * disc,
                      "margin": margin, "margin_as": posted_as, "margin_face": margin_face,
                      "repo_if_settles": contract * (1 - settle_hc) if e.face > 0 else 0.0,
                      "cash_if_settles": contract * settle_hc if e.face > 0 else 0.0,
                      "realised": 0.0, "realised_today": 0.0, "days": days})
            if 0 < days <= 14:
                v.warnings.append(f"forward {e.lot} ({e.bond}, {e.face:,.0f}) settles on "
                                  f"{e.value_date}: about {f['cash_if_settles']:,.0f} of own cash "
                                  f"and {f['repo_if_settles']:,.0f} of new repo")
        v.forwards.append(f)
    open_fwds = [f for f in v.forwards if f["status"] == "Open"]
    fwd_mtm = sum(f["mtm"] for f in open_fwds)
    fwd_realised = sum(f["realised_today"] for f in v.forwards)
    fwd_realised_nominal = sum(f["realised"] for f in v.forwards)

    # ---- cash received but not yet on a statement --------------------
    for f in v.forwards:
        if f["status"] == "Closed" and (f["paid"] > day or (statement and f["paid"] > statement)):
            v.pending.append({"what": f"forward {f['lot']} close-out", "date": f["paid"],
                              "amount": f["realised_today"]})
    for e in coupons:
        where = (e.where or "").upper()
        if where in ("MMF", "") and (statement is None or e.date > statement):
            v.pending.append({"what": f"{e.bond} coupon, not yet on a fund statement",
                              "date": e.date, "amount": e.amount})
        elif where == "CASH":
            v.pending.append({"what": f"{e.bond} coupon held as cash", "date": e.date,
                              "amount": e.amount})
        elif where.startswith("REPO"):
            leg = e.where.split(":", 1)[1] if ":" in e.where else ""
            applied = [r for r in repos if r.value_date >= e.date and (not leg or r.leg == leg)]
            if not applied:
                v.pending.append({"what": f"{e.bond} coupon, to go against repo leg "
                                          f"{leg or '?'} at the next roll",
                                  "date": e.date, "amount": e.amount})
    pending = sum(p["amount"] for p in v.pending)

    # ---- fund value --------------------------------------------------
    capital = sum(e.amount for e in record.of("CAPITAL") if e.date <= day)
    bonds_mv = sum(l["market_value"] for l in v.lots)
    fund_value = bonds_mv + mmf_value + fwd_mtm - out - acc + pending + rr_live_value
    realised = sum(c["realised"] for c in v.closed) + fwd_realised
    unrealised_bonds = sum(l["unrealised"] for l in v.lots)
    v.fund = {"capital": capital, "bonds": bonds_mv, "mmf": mmf_value, "forwards_mtm": fwd_mtm,
              "repo": -out, "repo_accrued": -acc, "pending": pending, "reverse_repo": rr_live_value,
              "value": fund_value, "return": fund_value / capital - 1 if capital else 0.0,
              "realised": realised, "unrealised_bonds": unrealised_bonds,
              "unrealised_forwards": fwd_mtm,
              "net_interest": fund_value - capital - realised - unrealised_bonds - fwd_mtm,
              "forward_realised_nominal": fwd_realised_nominal,
              "pull_to_par": sum(l["pull_to_par"] for l in v.lots)}

    closed_coupons = sum(c["coupons"] for c in v.closed)
    closed_funding = sum(c["funding"] for c in v.closed)
    coupons_received = sum(e.amount for e in coupons)
    acc_now = sum(l["accrued_lkr"] for l in v.lots)
    acc_paid = sum(l["accrued_paid"] for l in v.lots)
    built = (coupons_received + acc_now - acc_paid + v.mmf["income"] + rr_income
             - v.repo["interest_since_inception"] + (closed_funding - closed_coupons))
    v.interest = {"coupons_received": coupons_received, "accrued_now": acc_now,
                  "accrued_paid": -acc_paid, "mmf_income": v.mmf["income"],
                  "reverse_repo_income": rr_income,
                  "repo_interest": -v.repo["interest_since_inception"],
                  "sold_lots_funding_less_coupons": closed_funding - closed_coupons,
                  "built": built, "difference": built - v.fund["net_interest"]}
    v.checks.append(("net interest from the ledgers = fund value less the rest (if not, a "
                     "purchase, sale, repo or fund line is missing from the record)",
                     built - v.fund["net_interest"]))

    # realised and collected: cash profit already locked in
    paid_accrued = 0.0
    for l in v.lots:
        bond = bonds[l["bond"]]
        nxt = bm.schedule(bond.maturity, l["value_date"])[1][0]
        if nxt <= day:
            paid_accrued += l["accrued_paid"]
    rows = {"realised": realised,
            "coupons_on_held": coupons_received - closed_coupons,
            "accrued_paid_on_couponed_lots": -paid_accrued,
            "mmf_income": v.mmf["income"], "reverse_repo_income": rr_income,
            "repo_interest_on_matured_rolls": -(v.repo["interest_since_inception"] - acc - closed_funding)}
    rows["net"] = sum(rows.values())
    rows["accrued_not_yet_paid"] = acc_now - acc_paid + paid_accrued
    v.collected = rows

    # ---- collateral, cover, capital ----------------------------------
    pledges = {}
    for e in sorted((e for e in record.of("PLEDGE") if e.date <= day), key=lambda e: (e.date, e.row)):
        pledges[(e.leg, e.bond)] = e.face
    pledged_by_bond = {}
    for (leg, name), face in pledges.items():
        if leg in legs and face:
            pledged_by_bond[name] = pledged_by_bond.get(name, 0.0) + face
    margin_by_bond = {}
    for f in open_fwds:
        if f["margin_as"] and f["margin_as"].upper() != "CASH":
            margin_by_bond[f["margin_as"]] = margin_by_bond.get(f["margin_as"], 0.0) + f["margin_face"]
    for name, info in v.by_bond.items():
        free = info["face"] - pledged_by_bond.get(name, 0.0) - margin_by_bond.get(name, 0.0)
        info["pledged"] = pledged_by_bond.get(name, 0.0)
        info["forward_margin_face"] = margin_by_bond.get(name, 0.0)
        info["free_face"] = free
        if free < -0.5:
            v.warnings.append(f"{name}: {-free:,.0f} more face is pledged or posted than is held")
    for name in pledged_by_bond:
        if name not in v.by_bond:
            v.warnings.append(f"{name} is pledged to repo but no lot holds it")

    warn_bp = record.setting("warn_cushion_bp", 25.0)
    cap_rows = []
    for leg in sorted(legs):
        d = legs[leg]
        lines = [(name, face) for (l, name), face in pledges.items() if l == leg and face and name in v.by_bond]
        mv = sum(face * v.by_bond[n]["dirty"] / 100 for n, face in lines)
        loan = d["leg1"] + d["accrued"]
        for name, face in lines:
            line_mv = face * v.by_bond[name]["dirty"] / 100
            share = loan * line_mv / mv if mv else 0.0
            cap_rows.append({"use": f"Leg {leg}", "bond": name, "face": face, "market_value": line_mv,
                             "loan": share, "capital": line_mv - share,
                             "book": v.by_bond[name]["book"]})
        haircut = _haircut(record, leg, day)
        if haircut is None:
            v.warnings.append(f"repo leg {leg}: no haircut on record, so its cover is not checked")
            continue
        h = _r(haircut)
        cushion = mv * (1 - h) - d["leg2"]
        pvbp = sum(face * pvbp_unit[n] for n, face in lines) * (1 - h)
        bp = cushion / pvbp if pvbp else math.inf
        after = {}
        for s in (25, 50, 100):
            mv_s = sum(face * bm.price(v.by_bond[n]["mark"] + s / 100, bonds[n].rate_pct,
                                       bonds[n].maturity, day).dirty / 100 for n, face in lines)
            after[s] = mv_s * (1 - h) - d["leg2"]
        exact = _rise_to_zero(lines, v.by_bond, bonds, day, h, d["leg2"])
        row = {"leg": leg, "collateral": mv, "haircut_pct": haircut, "after_haircut": mv * (1 - h),
               "repay": d["leg2"], "cushion": cushion, "cushion_bp": bp, "after": after,
               "rise_to_zero_bp": exact, "maturity": d["rows"][0].maturity,
               "lines": lines, "status": "ok"}
        if cushion < 0:
            row["status"] = "SHORT"
            v.warnings.append(f"repo leg {leg} is {-cushion:,.0f} short of the dealer's "
                              f"{haircut:.2f}% haircut at these marks: they can call for more "
                              f"collateral or cash at the {row['maturity']} roll")
        elif bp < warn_bp:
            row["status"] = "thin"
            v.warnings.append(f"repo leg {leg}'s cover runs out after a {bp:.0f}bp rise "
                              f"(warning level {warn_bp:.0f}bp)")
        v.cover.append(row)
    for name, info in v.by_bond.items():
        if info["free_face"] > 0.5:
            cap_rows.append({"use": "Unencumbered", "bond": name, "face": info["free_face"],
                             "market_value": info["free_face"] * info["dirty"] / 100, "loan": 0.0,
                             "capital": info["free_face"] * info["dirty"] / 100, "book": "Free"})
        if info["forward_margin_face"] > 0.5:
            mvm = info["forward_margin_face"] * info["dirty"] / 100
            cap_rows.append({"use": "Forward margin", "bond": name, "face": info["forward_margin_face"],
                             "market_value": mvm, "loan": 0.0, "capital": mvm, "book": "Forward"})
    v.collateral = cap_rows
    fwd_cash = sum(f["margin"] for f in open_fwds if (f["margin_as"] or "").upper() == "CASH")
    tied = {}
    for row in cap_rows:
        tied[row["book"]] = tied.get(row["book"], 0.0) + row["capital"]
    free_bonds = tied.pop("Free", 0.0)
    free_cash = mmf_value - fwd_cash + pending + rr_live_value
    v.capital = {"tied_by_book": tied, "forward_cash": fwd_cash, "forwards_mtm": fwd_mtm,
                 "tied": sum(tied.values()) + fwd_cash + fwd_mtm,
                 "free_bonds": free_bonds, "free_cash": free_cash, "free": free_bonds + free_cash}
    v.checks.append(("tied up + free = fund value", v.capital["tied"] + v.capital["free"] - fund_value))
    v.checks.append(("faces in collateral table = holdings",
                     sum(r["face"] for r in cap_rows) - sum(i["face"] for i in v.by_bond.values())))

    coupons_pa = sum(l["coupon_pa"] for l in v.lots)
    v.fund["net_carry_pa"] = coupons_pa - (out + acc) * rate
    v.fund["leverage"] = out / fund_value if fund_value else math.inf

    # ---- thin capitalisation ------------------------------------------
    stated = record.setting("stated_capital", capital)
    mult = record.setting("thin_cap_multiple", 4.0)
    ceiling = mult * stated
    reserves = fund_value - capital
    last_fwd = max((f["settles"] for f in open_fwds), default=live_vd)
    weekly = 1 + rate * 7 / DAYS
    grown = out * weekly ** ((last_fwd - live_vd).days / 7)
    applied = 0.0
    for e in coupons:
        if live_vd < e.date <= last_fwd and (e.where or "").upper().startswith("REPO"):
            applied += e.amount * weekly ** ((last_fwd - e.date).days / 7)
    for name, info in v.by_bond.items():
        bond = bonds[name]
        for d in bm.coupon_dates_between(bond.maturity, max(live_vd, day), last_fwd):
            applied += _r(bond.rate_pct) / 2 * info["face"] * weekly ** ((last_fwd - d).days / 7)
    projected = grown - applied
    repo_need = sum(f["repo_if_settles"] for f in open_fwds)
    v.thin_cap = {"repo_now": out + acc, "ceiling": ceiling, "headroom_now": ceiling - out - acc,
                  "ceiling_with_reserves": mult * (stated + reserves),
                  "headroom_now_with_reserves": mult * (stated + reserves) - out - acc,
                  "projected_to": last_fwd, "projected_repo": projected,
                  "repo_for_forwards": repo_need,
                  "headroom_if_forwards_settle": ceiling - projected - repo_need,
                  "headroom_if_forwards_settle_with_reserves":
                      mult * (stated + reserves) - projected - repo_need}
    if open_fwds and v.thin_cap["headroom_if_forwards_settle"] < 5e6:
        v.warnings.append(f"thin-cap headroom if every open forward settles is "
                          f"{v.thin_cap['headroom_if_forwards_settle']:,.0f}")

    # ---- scenarios ---------------------------------------------------
    for s in SHIFTS_BP:
        by = {}
        for name, info in v.by_bond.items():
            bond = bonds[name]
            y = info["mark"]
            by[name] = info["face"] * (bm.clean_price(y + s / 100, bond.rate_pct, bond.maturity, day)
                                       - bm.clean_price(y, bond.rate_pct, bond.maturity, day)) / 100
        fwd = 0.0
        for f in open_fwds:
            bond = bonds[f["bond"]]
            moved = bm.fct_settlement(f["mark"] + s / 100, bond.rate_pct, bond.maturity,
                                      f["settles"], f["face"])
            fwd += (moved - f["market"]) * f["discount"]
        total = sum(by.values()) + fwd
        cushions = {}
        for row in v.cover:
            h = _r(row["haircut_pct"])
            mv_s = sum(face * bm.price(v.by_bond[n]["mark"] + s / 100, bonds[n].rate_pct,
                                       bonds[n].maturity, day).dirty / 100 for n, face in row["lines"])
            cushions[row["leg"]] = mv_s * (1 - h) - row["repay"]
        v.scenarios.append({"shift_bp": s, "by_bond": by, "forwards": fwd, "total": total,
                            "fund_value": fund_value + total, "cushions": cushions})
    return v


def assumed_rolls(record, day: dt.date) -> list:
    """Stand-in tickets for legs that matured with no new ticket entered yet.

    A leg still has bonds pledged to it, so it has not been repaid: until
    FCT's ticket is entered it is carried forward week by week at its last
    rate, less any coupon going against it, and every report says so.
    """
    from sgengine import record as rec
    pledged = {}
    for e in sorted((e for e in record.of("PLEDGE") if e.date <= day), key=lambda e: (e.date, e.row)):
        pledged[(e.leg, e.bond)] = e.face
    legs = {leg for (leg, _), face in pledged.items() if face}
    out = []
    for leg in sorted(legs):
        tickets = sorted((e for e in record.of("REPO") if e.leg == leg), key=lambda e: e.value_date)
        if not tickets:
            continue
        last = tickets[-1]
        while last.maturity <= day:
            start = last.maturity
            applied = sum(c.amount for c in record.of("COUPON")
                          if (c.where or "").upper() in (f"REPO:{leg}".upper(), "REPO")
                          and last.value_date < c.date <= start)
            leg1 = round(leg2_of(last) - applied, 2)
            nxt = rec.Event(date=start, type="REPO", ref="(assumed roll)", leg=leg,
                            rate_pct=last.rate_pct, amount=leg1, value_date=start,
                            maturity=start + dt.timedelta(days=7), haircut_pct=None,
                            note="assumed: no ticket entered yet")
            out.append(nxt)
            last = nxt
    return out


def _haircut(record, leg, day):
    rows = [e for e in record.of("REPO") if e.leg == leg and e.value_date <= day
            and e.haircut_pct is not None]
    rows.sort(key=lambda e: (e.value_date, e.row))
    return rows[-1].haircut_pct if rows else None


def _rise_to_zero(lines, by_bond, bonds, day, h, repay):
    """The parallel rise (bp) at which a leg's cushion reaches zero, by full
    repricing. Negative if it is short already."""
    def cushion(s):
        return sum(face * bm.price(by_bond[n]["mark"] + s / 100, bonds[n].rate_pct,
                                   bonds[n].maturity, day).dirty / 100
                   for n, face in lines) * (1 - h) - repay
    lo, hi = -1000.0, 1000.0
    if cushion(lo) < 0 or cushion(hi) > 0:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if cushion(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _allocate_coupons(record, coupons) -> dict:
    """{(lot, 'closed' or 'open'): coupon rupees received while held}, sharing
    each coupon over the lots holding that bond on its date by face."""
    out = {}
    buys = record.of("BUY")
    sells = {}
    for s in record.of("SELL"):
        sells.setdefault(s.lot, []).append(s)
    for c in coupons:
        holders = []
        for b in buys:
            if b.bond != c.bond or b.settles >= c.date:
                continue
            gone = sum(s.face for s in sells.get(b.lot, []) if s.settles <= c.date)
            face = b.face - gone
            if face > 0.5:
                sold_later = any(s.settles > c.date for s in sells.get(b.lot, []))
                holders.append((b.lot, face, sold_later))
        total = sum(f for _, f, _ in holders)
        for lot, face, sold_later in holders:
            key = (lot, "closed" if sold_later else "open")
            out[key] = out.get(key, 0.0) + c.amount * face / total
    return out


def _funding_estimate(record, buy, sell, cost) -> float:
    """Repo interest on `cost` from the buy to the sale, at the rates of the
    leg funding the lot (or every live leg if none is named), day by day."""
    total = 0.0
    day = buy.settles
    while day < sell.settles:
        rows = [e for e in record.of("REPO") if e.value_date <= day < e.maturity
                and (not buy.leg or e.leg == buy.leg)]
        if rows:
            r = sum(e.amount * _r(e.rate_pct) for e in rows) / sum(e.amount for e in rows)
            total += cost * r / DAYS
        day += dt.timedelta(days=1)
    return total


def _implied_rate(mmf_rows) -> float:
    priced = sorted({(e.date, e.price) for e in mmf_rows if e.price})
    for i in range(len(priced) - 1, 0, -1):
        (d1, p1), (d0, p0) = priced[i], priced[0]
        if (d1 - d0).days >= 14:
            return (p1 / p0 - 1) * DAYS / (d1 - d0).days
    return 0.0
