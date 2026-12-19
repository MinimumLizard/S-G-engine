"""Read a tracker workbook into trade-record rows.

Two kinds of workbook are read:

* **A hand-built S&G tracker** (the v9.x layout: Inputs, Book, Repo,
  Forwards, Cash tabs). Tables are found by their header row, not by cell
  address, so a column moved, a row added above a table or a new version
  number does not break the import. Only the facts are read (confirmations,
  tickets, statement lines, marks, settings), never the tracker's own
  results, which the engine works out again.
* **A workbook this engine wrote**: its Record sheet is the trade record
  itself, so it reads back exactly.

The workbook must have its values calculated (saved by Excel, Google Sheets
or LibreOffice), because only the cell values are read.
"""

import datetime as dt
import re

import openpyxl

from sgengine import record as rec


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def find_table(ws, required: list[str], start_row: int = 1, max_scan: int = 400):
    """(header row number, {header: column}) of the first row at or after
    `start_row` holding every name in `required` (case and spacing ignored)."""
    want = [_norm(r) for r in required]
    for r in range(start_row, min(ws.max_row, start_row + max_scan) + 1):
        cols = {}
        for c in range(1, min(ws.max_column, 60) + 1):
            name = _norm(ws.cell(r, c).value)
            if name and name not in cols:
                cols[name] = c
        if all(w in cols for w in want):
            return r, cols
    return None, None


def rows_under(ws, header_row: int, cols: dict, key: str, stop_words=("total", "open")):
    """Rows below a header until the key column is blank or says TOTAL."""
    key_col = cols[_norm(key)]
    r = header_row + 1
    while r <= ws.max_row:
        k = ws.cell(r, key_col).value
        if k is None or _norm(k) in stop_words or _norm(k).startswith("total"):
            break
        yield r, {name: ws.cell(r, c).value for name, c in cols.items()}
        r += 1


def find_label(ws, text: str, column: int = 1):
    """The row whose column-A label starts with `text`, or None."""
    want = _norm(text)
    for r in range(1, min(ws.max_row, 400) + 1):
        if _norm(ws.cell(r, column).value).startswith(want):
            return r
    return None


def _d(value):
    return rec.parse_date(value) if value not in (None, "") else None


def _pct(value):
    """A yield or rate as percent: 0.1135 -> 11.35, 11.35 stays."""
    if value in (None, ""):
        return None
    x = float(value)
    return round(x * 100, 8) if abs(x) < 1 else x


def _ev(**kw):
    if kw.get("date") is None:
        kw["date"] = kw.get("value_date")
    return rec.Event(**kw)


def read(path) -> tuple[list, dict]:
    """(events, facts) from a workbook. `facts` carries what the import found
    about the workbook (its valuation date, its own marks), for checks."""
    wb = openpyxl.load_workbook(path, data_only=True)
    if "Record" in wb.sheetnames:
        return _read_engine_workbook(wb), {"kind": "engine"}
    missing = [s for s in ("Inputs", "Book", "Repo", "Cash") if s not in wb.sheetnames]
    if missing:
        raise SystemExit(f"{path}: not a tracker this engine knows (no {', '.join(missing)} tab)")
    return _read_tracker(wb)


def _read_engine_workbook(wb):
    ws = wb["Record"]
    header = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    rows = []
    for r in range(2, ws.max_row + 1):
        values = [ws.cell(r, c).value for c in range(1, len(header) + 1)]
        if all(v in (None, "") for v in values):
            continue
        rows.append({h: ("" if v is None else v) for h, v in zip(header, values) if h})
    events = rec.from_rows(rows, "Record sheet").events
    if "Marks" in wb.sheetnames:
        events += _read_engine_marks(wb["Marks"])
    return events


def _read_engine_marks(ws):
    """MARK rows from the 'Your yield' column of an engine workbook's Marks tab."""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(ws["L1"].value or ""))
    val_date = dt.date.fromisoformat(m.group(1)) if m else None
    hr, cols = find_table(ws, ["Bond", "Your yield"])
    out = []
    if not hr:
        return out
    for _, row in rows_under(ws, hr, cols, "Bond"):
        if row.get("your yield") in (None, ""):
            continue
        day = _d(row.get("date of your yield")) or val_date
        if day is None:
            raise SystemExit(f"Marks tab: {row['bond']} has a yield but no date")
        out.append(_ev(date=day, type="MARK", bond=str(row["bond"]).strip(),
                       yield_pct=_pct(row["your yield"]),
                       note=str(row.get("where your yield came from") or "typed in a workbook")))
    return out


def _read_tracker(wb):
    events, facts = [], {"kind": "tracker"}
    inputs, book, repo, cash = wb["Inputs"], wb["Book"], wb["Repo"], wb["Cash"]

    # ---- Inputs: valuation date, bonds and marks, settings ------------
    r = find_label(inputs, "Valuation date")
    val_date = _d(inputs.cell(r, 2).value) if r else None
    facts["valuation_date"] = val_date
    marks_on = val_date
    for rr in range(1, 30):
        for c in range(1, 10):
            if _norm(inputs.cell(rr, c).value) == "marks taken on":
                marks_on = _d(inputs.cell(rr, c + 1).value) or val_date
    hr, cols = find_table(inputs, ["Bond", "ISIN", "Coupon", "Maturity", "Mark yield"])
    facts["marks"] = {}
    source_col = next((n for n in cols if n.startswith("source")), None)
    for _, row in rows_under(inputs, hr, cols, "Bond", stop_words=("total",)):
        name = str(row["bond"]).strip()
        if not row.get("isin"):
            continue
        events.append(_ev(date=dt.date(2000, 1, 1), type="BOND", bond=name, ref=str(row["isin"]).strip(),
                          rate_pct=_pct(row["coupon"]), maturity=_d(row["maturity"])))
        if row.get("mark yield") not in (None, ""):
            y = _pct(row["mark yield"])
            facts["marks"][name] = y
            note = str(row.get(source_col) or "")[:200] if source_col else ""
            events.append(_ev(date=marks_on, type="MARK", bond=name, yield_pct=y,
                              note=note or "from the tracker"))
    settings = {
        "stated capital": "stated_capital", "thin-cap multiple": "thin_cap_multiple",
        "corporate income tax rate": "tax_rate_pct", "assumed mmf accrual rate": "mmf_rate_pct",
        "haircut fct applies to securities posted as forward margin": "fwd_margin_haircut_pct",
        "haircut if a forward settles on repo": "fwd_settle_haircut_pct",
        "fct forward limit": "fwd_limit",
    }
    for label, key in settings.items():
        r = find_label(inputs, label)
        if r and inputs.cell(r, 2).value not in (None, ""):
            x = float(inputs.cell(r, 2).value)
            if key.endswith("_pct") and abs(x) < 1:
                x = round(x * 100, 8)
            events.append(_ev(date=dt.date(2000, 1, 1), type="SETTING", ref=key, amount=x))
    haircuts = {}
    for rr in range(1, inputs.max_row + 1):
        m = re.match(r"fct effective haircut, leg (\w+)", _norm(inputs.cell(rr, 1).value))
        if m and inputs.cell(rr, 2).value not in (None, ""):
            haircuts[m.group(1).upper()] = _pct(inputs.cell(rr, 2).value)

    # ---- Book: open and closed lots ------------------------------------
    hr, cols = find_table(book, ["Lot", "Book", "Bond", "Face (LKR)", "Cost yield", "Settlement (FCT)"])
    for _, row in rows_under(book, hr, cols, "Lot"):
        events.append(_ev(type="BUY", date=_d(row.get("trade")) or _d(row.get("value")),
                          value_date=_d(row.get("value")), ref=str(row.get("confirmation") or ""),
                          lot=str(row["lot"]).strip(), bond=str(row["bond"]).strip(),
                          face=float(row["face (lkr)"]), yield_pct=_pct(row["cost yield"]),
                          clean=_num(row.get("clean (fct)")), accrued=_num(row.get("accrued (fct)")),
                          amount=_num(row.get("settlement (fct)")), book=str(row.get("book") or ""),
                          note=str(row.get("collateral / notes") or "")[:200]))
    hr, cols = find_table(book, ["Lot", "Bond", "Buy value", "Face (LKR)", "Buy yield", "Sell value",
                                 "Proceeds (FCT)"])
    if hr:
        for _, row in rows_under(book, hr, cols, "Lot"):
            lot = str(row["lot"]).strip()
            events.append(_ev(type="BUY", date=_d(row["buy value"]), value_date=_d(row["buy value"]),
                              ref=str(row.get("buy confirmation") or ""), lot=lot,
                              bond=str(row["bond"]).strip(), face=float(row["face (lkr)"]),
                              yield_pct=_pct(row["buy yield"]), clean=_num(row.get("buy clean (fct)")),
                              amount=_num(row.get("cost (fct)")), book="Closed",
                              note="sold (closed lot in the tracker)"))
            events.append(_ev(type="SELL", date=_d(row["sell value"]), value_date=_d(row["sell value"]),
                              lot=lot, face=float(row["face (lkr)"]),
                              yield_pct=_pct(row.get("sell yield")),
                              amount=_num(row["proceeds (fct)"]),
                              funding_lkr=_num(row.get("funding cost")),
                              note=str(row.get("how the funding rate is built") or "")[:200]))

    # ---- Repo: every ticket, reverse repos, collateral -----------------
    hr, cols = find_table(repo, ["#", "Confirmation", "Chain", "Value", "Maturity", "Rate",
                                 "Leg 1 (LKR)", "Leg 2 (LKR)"])
    printed = {}
    phr, pcols = find_table(repo, ["Confirmation", "Leg", "Printed haircut"])
    if phr:
        for _, row in rows_under(repo, phr, pcols, "Confirmation"):
            if row.get("printed haircut") not in (None, ""):
                printed[str(row["confirmation"]).strip()] = _pct(row["printed haircut"])
    repo_events = []
    for _, row in rows_under(repo, hr, cols, "#"):
        if not isinstance(row["#"], (int, float)):
            break
        ref = str(row.get("confirmation") or "").strip()
        e = _ev(type="REPO", date=_d(row.get("trade")) or _d(row["value"]), value_date=_d(row["value"]),
                maturity=_d(row["maturity"]), ref=ref, leg=str(row["chain"]).strip(),
                rate_pct=_pct(row["rate"]), amount=float(row["leg 1 (lkr)"]),
                amount2=_num(row.get("leg 2 (lkr)")), haircut_pct=printed.get(ref),
                note=str(row.get("what it is") or "")[:200])
        repo_events.append(e)
    if val_date:
        for e in repo_events:
            if e.value_date <= val_date < e.maturity and e.leg.upper() in haircuts:
                e.haircut_pct = haircuts[e.leg.upper()]
    events += repo_events
    hr, cols = find_table(repo, ["#", "Confirmation", "Value", "Maturity", "Rate", "Placed", "Returned"])
    if hr:
        for _, row in rows_under(repo, hr, cols, "#"):
            if not isinstance(row["#"], (int, float)):
                break
            events.append(_ev(type="RREPO", date=_d(row.get("trade")) or _d(row["value"]),
                              value_date=_d(row["value"]), maturity=_d(row["maturity"]),
                              ref=str(row.get("confirmation") or ""), rate_pct=_pct(row["rate"]),
                              amount=float(row["placed"]), amount2=_num(row.get("returned")),
                              note=str(row.get("what happened") or "")[:200]))
    hr, cols = find_table(repo, ["Use", "Bond", "Face (LKR)", "Market value"])
    live = [e for e in repo_events if val_date and e.value_date <= val_date < e.maturity]
    pledge_date = min((e.value_date for e in live), default=val_date)
    if hr:
        for _, row in rows_under(repo, hr, cols, "Use"):
            use = str(row["use"]).strip()
            m = re.match(r"(?i)leg (\w+)", use)
            if m and row.get("face (lkr)"):
                events.append(_ev(type="PLEDGE", date=pledge_date, leg=m.group(1).upper(),
                                  bond=str(row["bond"]).strip(), face=float(row["face (lkr)"]),
                                  note=str(row.get("basis") or "")[:200]))

    # ---- Forwards ------------------------------------------------------
    if "Forwards" in wb.sheetnames:
        fw = wb["Forwards"]
        hr, cols = find_table(fw, ["ID", "Status", "Bond", "Forward settlement", "Face (LKR)",
                                   "Contract yield"])
        for _, row in rows_under(fw, hr, cols, "ID"):
            if not row.get("bond"):
                continue
            lot = str(row["id"]).strip()
            events.append(_ev(type="FWD", date=_d(row.get("trade")), value_date=_d(row["forward settlement"]),
                              ref=str(row.get("confirmation") or ""), lot=lot, bond=str(row["bond"]).strip(),
                              face=float(row["face (lkr)"]), yield_pct=_pct(row["contract yield"]),
                              clean=_num(row.get("clean (fct)")), accrued=_num(row.get("accrued (fct)")),
                              amount=_num(row.get("settlement (fct)")),
                              haircut_pct=_pct(row.get("margin % of face")),
                              where=str(row.get("margin posted as") or ""),
                              note=str(row.get("notes") or "")[:200]))
            if _norm(row["status"]) == "closed":
                amount = _num(row.get("close-out net cash per fct (if given)"))
                if amount is None:
                    amount = _num(row.get("realised on close"))
                events.append(_ev(type="FWD_CLOSE", date=_d(row.get("close date")), lot=lot,
                                  yield_pct=_pct(row.get("close yield")), amount=amount,
                                  value_date=_d(row.get("close-out cash paid on"))))

    # ---- Cash: fund statement, capital, coupons -----------------------
    hr, cols = find_table(cash, ["Date", "Movement", "Units", "Unit price", "Amount (LKR)"])
    for _, row in rows_under(cash, hr, cols, "Date"):
        movement = _norm(row["movement"])
        if movement not in ("subscription", "redemption"):
            continue
        events.append(_ev(type="MMF", date=_d(row["date"]), units=float(row["units"]),
                          price=float(row["unit price"]), amount=float(row["amount (lkr)"]),
                          note=str(row.get("what it was") or "")[:200]))
    hr, cols = find_table(cash, ["Date", "Event", "Capital in"])
    if hr:
        for _, row in rows_under(cash, hr, cols, "Date"):
            if row.get("capital in"):
                events.append(_ev(type="CAPITAL", date=_d(row["date"]), amount=float(row["capital in"]),
                                  note=str(row.get("event") or "")[:200]))
    hr, cols = find_table(cash, ["Date", "Bond", "Amount (LKR)", "Where it went"])
    for _, row in rows_under(cash, hr, cols, "Date"):
        if not isinstance(row["date"], (dt.date, dt.datetime)):
            break
        where_text = _norm(row["where it went"])
        if "mmf" in where_text or "unit trust" in where_text:
            where = "MMF"
        else:
            m = re.search(r"(?:chain|leg) (\w+)", where_text)
            where = f"REPO:{m.group(1).upper()}" if m else "REPO"
        events.append(_ev(type="COUPON", date=_d(row["date"]), bond=str(row["bond"]).strip(),
                          amount=float(row["amount (lkr)"]), where=where,
                          note=str(row["where it went"] or "")[:200]))

    # ---- what the tracker itself shows, for the check ------------------
    facts["shown"] = _shown(wb)
    for i, e in enumerate(events, start=1):
        e.row = i
    return events, facts


def _num(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _shown(wb) -> dict:
    """Headline figures the tracker prints, found by label, for `check`."""
    out = {}
    d = wb["Dashboard"] if "Dashboard" in wb.sheetnames else None
    if d is not None:
        labels = {
            "fund_value": "fund value", "realised": "realised profit",
            "unrealised_bonds": "unrealised — bonds held", "unrealised_forwards": "unrealised — open forwards",
            "net_interest": "net interest earned", "bonds": "bonds at market",
            "mmf": "money market fund", "repo": "less repo outstanding",
            "repo_accrued": "less repo interest accrued", "pending": "closed-forward proceeds",
            "collected": "realised and collected to date", "net_carry_pa": "net carry per year",
            "headroom_now": "thin-cap headroom now",
            "headroom_if_forwards_settle": "thin-cap headroom if every open forward settles",
            "up25": "fund value change if yields rise 0.25%",
            "down25": "fund value change if yields fall 0.25%",
        }
        for key, label in labels.items():
            for r in range(1, min(d.max_row, 200) + 1):
                if (_norm(d.cell(r, 1).value).startswith(label)
                        and isinstance(d.cell(r, 2).value, (int, float))):
                    out[key] = float(d.cell(r, 2).value)
                    break
    if "Repo" in wb.sheetnames:
        ws = wb["Repo"]
        hr, cols = find_table(ws, ["Leg", "Haircut (FCT)", "Cushion (+) / shortfall (-)"])
        if hr:
            for _, row in rows_under(ws, hr, cols, "Leg"):
                m = re.match(r"(?i)leg (\w+)", str(row["leg"]))
                if m:
                    out[f"cushion_{m.group(1).upper()}"] = float(row["cushion (+) / shortfall (-)"])
        r = find_label(ws, "Total repo outstanding", column=2)
        if r:
            for c in range(3, 12):
                if isinstance(ws.cell(r, c).value, (int, float)):
                    out["repo_outstanding"] = float(ws.cell(r, c).value)
                    break
    return out
