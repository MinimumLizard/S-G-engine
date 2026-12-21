"""Write a fresh tracker workbook from the record.

Every tab holds values, worked out by the engine, so the file opens the
same in Excel, Google Sheets and LibreOffice with nothing to recalculate.
Two tabs are for typing into, and come back in with `import`:

* **Record**: the whole trade record. Add a trade as a new row at the
  bottom (same columns), save, and run `python -m sgengine import <file>
  --write`; only rows not already in the record are added.
* **Marks**: put a dealer's yield in "Your yield" (and its date, if not the
  valuation date); it comes back as a MARK row and beats the curve.

So any number of workbooks can be made, renamed or rebuilt; none of them is
the source of truth, and none needs linking to anything.
"""

import datetime as dt

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from sgengine import record as rec

BOLD = Font(name="Arial", size=10, bold=True)
BODY = Font(name="Arial", size=10)
TITLE = Font(name="Arial", size=14, bold=True)
HEAD_FILL = PatternFill("solid", fgColor="DCE6F1")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
WARN = Font(name="Arial", size=10, color="C00000", bold=True)
LKR = '#,##0;[Red]-#,##0'
LKR2 = '#,##0.00;[Red]-#,##0.00'
PCT = '0.00%'
YLD = '0.000'


def _sheet(wb, title, headers=None, widths=None):
    ws = wb.create_sheet(title)
    if headers:
        for c, h in enumerate(headers, start=1):
            cell = ws.cell(1, c, h)
            cell.font, cell.fill = BOLD, HEAD_FILL
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    return ws


def _row(ws, r, values, formats=None, font=BODY):
    for c, value in enumerate(values, start=1):
        cell = ws.cell(r, c, value)
        cell.font = font
        if formats and c - 1 < len(formats) and formats[c - 1]:
            cell.number_format = formats[c - 1]


def write(record, v, path, title="S&G Capital Partners: Fund Tracker") -> str:
    wb = Workbook()
    wb.remove(wb.active)
    _dashboard(wb, record, v, title)
    _lots(wb, v)
    _repo(wb, record, v)
    _cover(wb, v)
    _forwards(wb, v)
    _cash(wb, record, v)
    _risk(wb, v)
    _marks(wb, record, v)
    _record(wb, record)
    wb.save(path)
    return str(path)


def _dashboard(wb, record, v, title):
    ws = _sheet(wb, "Dashboard", widths=[52, 18, 12, 70])
    ws["A1"], ws["A1"].font = title, TITLE
    ws["A2"] = (f"Valued at {v.day:%d %b %Y}. Made by the book engine from its trade record on "
                f"{dt.date.today():%d %b %Y}; values only. Add trades on the Record tab and dealer "
                f"yields on the Marks tab, then import this file back.")
    ws["A2"].font = BODY
    r = 4
    f = v.fund

    def block(heading, rows):
        nonlocal r
        ws.cell(r, 1, heading).font = BOLD
        r += 1
        for label, x, note in rows:
            total = label in ("Fund value", "Net interest, built up", "Tied up", "Free")
            _row(ws, r, [label, x, x / 1e6 if isinstance(x, (int, float)) else None, note],
                 [None, LKR, '0.00', None], BOLD if total else BODY)
            r += 1
        r += 1

    block("FUND VALUE", [
        ("Capital contributed", f["capital"], ""),
        ("Realised (sold lots net of funding, closed forwards)", f["realised"], ""),
        ("Unrealised: bonds held (price only)", f["unrealised_bonds"], ""),
        ("Unrealised: open forwards", f["unrealised_forwards"], ""),
        ("Net interest (coupons, accrual, fund income, less repo)", f["net_interest"], ""),
        ("Fund value", f["value"], f"{f['return']:+.2%} on capital"),
        ("Pull to par earned to date (bonds held, at purchase yields)", f["pull_to_par"],
         "Price accreted towards 100 since each purchase, at its purchase yield"),
        ("Realised and collected to date (cash profit locked in)", v.collected["net"],
         "Sales, closed forwards, coupons, fund income, less repo interest on matured rolls"),
    ])
    block("WHAT THE FUND VALUE IS MADE OF", [
        ("Bonds at market (dirty)", f["bonds"], ""),
        ("Money market fund (estimated from the last statement)", f["mmf"], ""),
        ("Forwards MTM", f["forwards_mtm"], ""),
        ("less repo outstanding (Leg 1)", f["repo"], ""),
        ("less repo interest accrued since the last roll", f["repo_accrued"], ""),
        ("Cash received, not yet on a statement", f["pending"],
         "; ".join(p["what"] for p in v.pending)),
        ("Cash placed with the dealer (reverse repo)", f["reverse_repo"], ""),
        ("Fund value", f["value"], ""),
    ])
    i = v.interest
    block("NET INTEREST, BUILT UP FROM THE LEDGERS (must equal the line above)", [
        ("Coupons received", i["coupons_received"], ""),
        ("Accrued coupon on bonds held, today", i["accrued_now"], ""),
        ("less accrued paid when buying them", i["accrued_paid"], ""),
        ("Money market fund income (estimated)", i["mmf_income"], ""),
        ("Reverse-repo income", i["reverse_repo_income"], ""),
        ("less repo interest since inception", i["repo_interest"], ""),
        ("add back funding charged to sold lots, less their coupons",
         i["sold_lots_funding_less_coupons"], ""),
        ("Net interest, built up", i["built"], ""),
        ("Difference (should be 0)", i["difference"], ""),
    ])
    c = v.capital
    rows = [(f"Tied up: {book} margin", x, "") for book, x in c["tied_by_book"].items()]
    rows += [("Tied up: forward margin in cash", c["forward_cash"], ""),
             ("Tied up: forwards MTM", c["forwards_mtm"], ""),
             ("Tied up", c["tied"], f"{c['tied'] / f['value']:.0%} of fund value" if f["value"] else ""),
             ("Free: unencumbered bonds", c["free_bonds"], ""),
             ("Free: fund units and cash", c["free_cash"], ""),
             ("Free", c["free"], "")]
    block("CAPITAL: TIED UP AND FREE", rows)
    t = v.thin_cap
    up = next(s["total"] for s in v.scenarios if s["shift_bp"] == 25)
    down = next(s["total"] for s in v.scenarios if s["shift_bp"] == -25)
    block("GOING FORWARD", [
        ("Net carry a year at today's repo rate", f["net_carry_pa"],
         "Coupons on bonds held, less repo (with accrued) at today's rate"),
        ("Fund value change if yields rise 0.25% (incl. forwards)", up, ""),
        ("Fund value change if yields fall 0.25% (incl. forwards)", down, ""),
        ("Thin-cap headroom now (stated capital only)", t["headroom_now"], ""),
        ("Thin-cap headroom if every open forward settles", t["headroom_if_forwards_settle"],
         f"Projected to {t['projected_to']}"),
    ])
    ws.cell(r, 1, "Book leverage (repo / fund value)").font = BODY
    ws.cell(r, 2, f["leverage"]).number_format = '0.00"x"'
    r += 2
    ws.cell(r, 1, "WARNINGS").font = BOLD
    r += 1
    for w in v.warnings or ["None."]:
        ws.cell(r, 1, w).font = WARN if v.warnings else BODY
        r += 1
    r += 1
    ws.cell(r, 1, "CHECKS").font = BOLD
    r += 1
    for name, x in v.checks:
        _row(ws, r, [name, x, None, "ok" if abs(x) < 1 else "CHECK"], [None, LKR2])
        r += 1


def _lots(wb, v):
    ws = _sheet(wb, "Book", ["Lot", "Book", "Bond", "ISIN", "Value date", "Confirmation", "Face (LKR)",
                             "Cost yield", "Settlement paid", "Cost (clean value)",
                             "Accrued paid at purchase", "Mark yield", "Mark source", "Clean now",
                             "Accrued now /100", "Market value (dirty)", "Unrealised (price only)",
                             "Mod. duration", "PVBP (LKR/bp)", "Coupon p.a.", "Notes"],
                [6, 9, 8, 15, 11, 18, 15, 9, 15, 15, 14, 9, 8, 10, 10, 16, 14, 9, 11, 13, 40])
    r = 2
    for l in v.lots:
        _row(ws, r, [l["lot"], l["book"], l["bond"], l["isin"], l["value_date"], l["ref"], l["face"],
                     l["cost_yield"] / 100, l["settle_paid"], l["clean_cost"], l["accrued_paid"],
                     l["mark"] / 100, v.marks[l["bond"]].source, l["clean_now"], l["accrued_now"],
                     l["market_value"], l["unrealised"], l["duration"], l["pvbp"], l["coupon_pa"],
                     l["note"]],
             [None, None, None, None, "dd-mmm-yy", None, LKR, PCT, LKR2, LKR2, LKR2, PCT, None,
              '0.0000', '0.0000', LKR, LKR, '0.00', LKR, LKR])
        r += 1
    _row(ws, r, ["TOTAL", None, None, None, None, None, sum(l["face"] for l in v.lots), None,
                 sum(l["settle_paid"] for l in v.lots), sum(l["clean_cost"] for l in v.lots),
                 sum(l["accrued_paid"] for l in v.lots), None, None, None, None,
                 sum(l["market_value"] for l in v.lots), sum(l["unrealised"] for l in v.lots), None,
                 sum(l["pvbp"] for l in v.lots), sum(l["coupon_pa"] for l in v.lots)],
         [None] * 6 + [LKR, None, LKR2, LKR2, LKR2, None, None, None, None, LKR, LKR, None, LKR, LKR],
         BOLD)
    r += 3
    ws.cell(r, 1, "SOLD LOTS").font = BOLD
    r += 1
    heads = ["Lot", "Bond", "Bought", "Sold", "Face (LKR)", "Cost", "Proceeds",
             "Coupons while held", "Gross P&L", "Funding cost", "Realised, net of funding", "Funding"]
    for c, h in enumerate(heads, start=1):
        ws.cell(r, c, h).font, ws.cell(r, c).fill = BOLD, HEAD_FILL
    r += 1
    for c in v.closed:
        _row(ws, r, [c["lot"], c["bond"], c["bought"], c["sold"], c["face"], c["cost"], c["proceeds"],
                     c["coupons"], c["gross"], c["funding"], c["realised"],
                     "estimated" if c["funding_estimated"] else "as entered"],
             [None, None, "dd-mmm-yy", "dd-mmm-yy", LKR, LKR2, LKR2, LKR2, LKR2, LKR2, LKR2])
        r += 1


def _repo(wb, record, v):
    from sgengine.valuation import leg2_of
    ws = _sheet(wb, "Repo", ["Confirmation", "Leg", "Trade", "Value", "Maturity", "Days", "Rate",
                             "Leg 1 (LKR)", "Leg 2 (LKR)", "Interest", "Haircut", "Live", "Note"],
                [20, 6, 11, 11, 11, 6, 8, 17, 17, 13, 8, 6, 60])
    r = 2
    for e in sorted(record.of("REPO"), key=lambda e: (e.value_date, e.leg)):
        l2 = leg2_of(e)
        live = e.value_date <= v.day < e.maturity
        _row(ws, r, [e.ref, e.leg, e.date, e.value_date, e.maturity, (e.maturity - e.value_date).days,
                     e.rate_pct / 100, e.amount, l2, l2 - e.amount,
                     e.haircut_pct / 100 if e.haircut_pct is not None else None,
                     "yes" if live else "", e.note],
             [None, None, "dd-mmm-yy", "dd-mmm-yy", "dd-mmm-yy", None, PCT, LKR2, LKR2, LKR2, PCT],
             BOLD if live else BODY)
        r += 1
    r += 1
    for label, x in (("Repo outstanding (live Leg 1)", v.repo["outstanding"]),
                     ("Accrued since the last roll", v.repo["accrued"]),
                     ("Weighted rate", v.repo["rate"]),
                     ("Repo interest since inception", v.repo["interest_since_inception"])):
        _row(ws, r, [label, None, None, None, None, None, None, x],
             [None] * 7 + [PCT if label == "Weighted rate" else LKR2], BOLD)
        r += 1
    rr = record.of("RREPO")
    if rr:
        r += 1
        ws.cell(r, 1, "CASH PLACED WITH THE DEALER (reverse repo)").font = BOLD
        r += 1
        for e in rr:
            _row(ws, r, [e.ref, "", e.date, e.value_date, e.maturity, (e.maturity - e.value_date).days,
                         e.rate_pct / 100, e.amount, leg2_of(e), leg2_of(e) - e.amount, None, "", e.note],
                 [None, None, "dd-mmm-yy", "dd-mmm-yy", "dd-mmm-yy", None, PCT, LKR2, LKR2, LKR2])
            r += 1


def _cover(wb, v):
    ws = _sheet(wb, "Cover", ["Leg", "Collateral (our marks)", "Dealer haircut", "After haircut",
                              "Leg 2 repayable", "Cushion (+) / shortfall (-)", "In bp of yield",
                              "Rise that uses it up (exact, bp)", "After +25bp", "After +50bp",
                              "After +100bp", "Status", "Matures"],
                [6, 17, 9, 17, 17, 16, 9, 12, 14, 14, 14, 8, 11])
    r = 2
    for c in v.cover:
        _row(ws, r, [c["leg"], c["collateral"], c["haircut_pct"] / 100, c["after_haircut"], c["repay"],
                     c["cushion"], c["cushion_bp"], c["rise_to_zero_bp"], c["after"][25], c["after"][50],
                     c["after"][100], c["status"], c["maturity"]],
             [None, LKR, PCT, LKR, LKR2, LKR, '0.0', '0.0', LKR, LKR, LKR, None, "dd-mmm-yy"],
             WARN if c["status"] != "ok" else BODY)
        r += 1
    r += 2
    heads = ["Use", "Bond", "Face (LKR)", "Market value", "Loan against it (incl. accrued)",
             "Our capital in it", "Counts in"]
    for i, h in enumerate(heads, start=1):
        ws.cell(r, i, h).font, ws.cell(r, i).fill = BOLD, HEAD_FILL
    r += 1
    for row in v.collateral:
        _row(ws, r, [row["use"], row["bond"], row["face"], row["market_value"], row["loan"],
                     row["capital"], row["book"]], [None, None, LKR, LKR, LKR, LKR])
        r += 1
    r += 1
    ws.cell(r, 1, ("Cushion = pledged bonds at our marks x (1 - the dealer's last printed haircut) "
                   "less Leg 2. The dealer marks off its own yields, so compare the bp figure, "
                   "not the rupees.")).font = BODY


def _forwards(wb, v):
    ws = _sheet(wb, "Forwards", ["ID", "Status", "Confirmation", "Bond", "Face (LKR)", "Contract yield",
                                 "Settles", "Contract amount", "Mark", "At market", "Discount",
                                 "MTM today", "PVBP", "Margin required", "Posted as", "Face posted",
                                 "Repo if it settles", "Own cash if it settles", "Realised"],
                [6, 8, 18, 7, 14, 9, 11, 15, 8, 15, 9, 12, 9, 12, 9, 13, 15, 14, 12])
    r = 2
    for f in v.forwards:
        _row(ws, r, [f["lot"], f["status"], f["ref"], f["bond"], f["face"], f["contract_yield"] / 100,
                     f["settles"], f["contract"], f.get("mark", 0) / 100 if f.get("mark") else None,
                     f.get("market"), f.get("discount"), f["mtm"], f["pvbp"], f["margin"],
                     f.get("margin_as"), f["margin_face"], f.get("repo_if_settles"),
                     f.get("cash_if_settles"), f["realised"]],
             [None, None, None, None, LKR, PCT, "dd-mmm-yy", LKR2, PCT, LKR2, '0.000000', LKR, LKR, LKR,
              None, LKR, LKR, LKR, LKR])
        r += 1


def _cash(wb, record, v):
    ws = _sheet(wb, "Cash", ["Date", "Movement", "Units", "Unit price", "Amount (LKR)", "Note"],
                [11, 30, 12, 11, 16, 60])
    r = 2
    for e in sorted(record.of("MMF"), key=lambda e: (e.date, e.row)):
        _row(ws, r, [e.date, "Subscription" if e.units > 0 else "Redemption", e.units, e.price,
                     e.amount, e.note], ["dd-mmm-yy", None, '#,##0.00', '#,##0.00', LKR2])
        r += 1
    m = v.mmf
    _row(ws, r, [m["statement_date"], "Units at the last statement", m["units"], m["statement_price"],
                 m["units"] * m["statement_price"]], ["dd-mmm-yy", None, '#,##0.00', '#,##0.00', LKR2], BOLD)
    r += 1
    _row(ws, r, [v.day, f"Estimated now, accruing at {m['rate_pct']:.2f}% a year", m["units"],
                 m["price_now"], m["value"]], ["dd-mmm-yy", None, '#,##0.00', '#,##0.00', LKR2], BOLD)
    r += 1
    _row(ws, r, [None, "Fund income to date (estimated)", None, None, m["income"]],
         [None, None, None, None, LKR2])
    r += 3
    ws.cell(r, 1, "COUPONS RECEIVED").font = BOLD
    r += 1
    for e in sorted(record.of("COUPON"), key=lambda e: e.date):
        _row(ws, r, [e.date, f"{e.bond} coupon", None, None, e.amount, f"{e.where}: {e.note}"],
             ["dd-mmm-yy", None, None, None, LKR2])
        r += 1
    r += 2
    ws.cell(r, 1, "CASH RECEIVED, NOT YET ON A STATEMENT").font = BOLD
    r += 1
    for p in v.pending or [{"date": None, "what": "None", "amount": None}]:
        _row(ws, r, [p["date"], p["what"], None, None, p["amount"]], ["dd-mmm-yy", None, None, None, LKR2])
        r += 1
    r += 2
    ws.cell(r, 1, "CAPITAL").font = BOLD
    r += 1
    for e in record.of("CAPITAL"):
        _row(ws, r, [e.date, e.note or "Capital in", None, None, e.amount], ["dd-mmm-yy", None, None, None, LKR])
        r += 1


def _risk(wb, v):
    names = list(v.by_bond)
    legs = [c["leg"] for c in v.cover]
    ws = _sheet(wb, "Risk", ["Shift (bp)"] + names + ["Forwards", "Total", "Fund value after"]
                + [f"Leg {l} cushion after" for l in legs], [10] + [13] * (len(names) + 3 + len(legs)))
    r = 2
    for s in v.scenarios:
        _row(ws, r, [s["shift_bp"]] + [s["by_bond"][n] for n in names] + [s["forwards"], s["total"],
                     s["fund_value"]] + [s["cushions"].get(l) for l in legs],
             [None] + [LKR] * (len(names) + 3 + len(legs)))
        r += 1
    r += 1
    ws.cell(r, 1, ("Full repricing of each bond and open forward at the shifted yield; the dirty "
                   "price moves by the same as the clean.")).font = BODY


def _marks(wb, record, v):
    ws = _sheet(wb, "Marks", ["Bond", "ISIN", "Coupon", "Maturity", "Yield used", "Source", "As of",
                              "Note", "Your yield", "Date of your yield", "Where your yield came from"],
                [8, 15, 8, 11, 10, 8, 11, 50, 11, 12, 40])
    ws["L1"] = f"Valuation date: {v.day.isoformat()}"
    bonds = record.bonds()
    r = 2
    for name, b in bonds.items():
        m = v.marks.get(name)
        _row(ws, r, [name, b.ref, b.rate_pct / 100, b.maturity, m.yield_pct / 100 if m else None,
                     m.source if m else "", m.as_of if m else None, m.note if m else "", None, None, None],
             [None, None, PCT, "dd-mmm-yy", '0.000%', None, "dd-mmm-yy", None, '0.000%', "dd-mmm-yy"])
        for c in (9, 10, 11):
            ws.cell(r, c).fill = INPUT_FILL
        r += 1
    r += 1
    ws.cell(r, 1, ("Type a dealer's yield in 'Your yield' (as 12.05% or 12.05) and import the file; it "
                   "is used instead of the curve for a few days (setting mark_days).")).font = BODY


def _record(wb, record):
    ws = _sheet(wb, "Record", list(rec.COLUMNS), [11, 10, 18, 6, 8, 15, 9, 9, 9, 17, 17, 6, 8, 11, 11,
                                                 8, 10, 10, 8, 8, 12, 50])
    r = 2
    for e in record.sorted():
        row = e.as_row()
        for c, name in enumerate(rec.COLUMNS, start=1):
            text = row[name]
            cell = ws.cell(r, c, _typed(text, name))
            cell.font = BODY
        r += 1


def _typed(text, name):
    if text == "":
        return None
    if name in rec.DATES:
        return dt.date.fromisoformat(text)
    if name in rec.NUMERIC:
        return float(text)
    return text
