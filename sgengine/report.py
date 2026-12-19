"""Plain-text reports for the terminal."""

M = 1e6


def money(x, width=16) -> str:
    return f"{x:>{width},.0f}"


def mn(x) -> str:
    return f"{x / M:,.2f}M"


def valuation_text(v) -> str:
    f = v.fund
    out = [f"S&G book on {v.day}", ""]
    out.append("Marks")
    for name, m in v.marks.items():
        out.append(f"  {name:<8} {m.yield_pct:7.3f}%  {m.source:<6} {m.as_of}  {m.note[:70]}")
    out += ["", "Fund value"]
    for label, key in (("Bonds at market (dirty)", "bonds"), ("Money market fund", "mmf"),
                       ("Forwards MTM", "forwards_mtm"), ("Repo outstanding", "repo"),
                       ("Repo interest accrued", "repo_accrued"),
                       ("Cash not yet on a statement", "pending"),
                       ("Cash placed with the dealer", "reverse_repo")):
        if f[key]:
            out.append(f"  {label:<34}{money(f[key])}")
    out.append(f"  {'Fund value':<34}{money(f['value'])}   ({f['return']:+.2%} on "
               f"{mn(f['capital'])} capital)")
    out += ["", "  of which"]
    for label, key in (("Capital", "capital"), ("Realised", "realised"),
                       ("Unrealised, bonds", "unrealised_bonds"),
                       ("Unrealised, forwards", "unrealised_forwards"),
                       ("Net interest", "net_interest")):
        out.append(f"  {label:<34}{money(f[key])}")
    out.append(f"  {'Realised and collected (cash)':<34}{money(v.collected['net'])}")
    out += ["", f"{'Lot':<5}{'Bond':<7}{'Book':<9}{'Face':>14}{'Mark':>8}{'Clean':>9}"
                f"{'Value':>15}{'Unrealised':>13}{'PVBP':>9}"]
    for l in v.lots:
        out.append(f"{l['lot']:<5}{l['bond']:<7}{l['book']:<9}{l['face']:>14,.0f}{l['mark']:>8.3f}"
                   f"{l['clean_now']:>9.4f}{l['market_value']:>15,.0f}{l['unrealised']:>13,.0f}"
                   f"{l['pvbp']:>9,.0f}")
    out += ["", "Repo legs live"]
    for leg, d in sorted(v.repo["legs"].items()):
        e = d["rows"][0]
        out.append(f"  Leg {leg}: {d['leg1']:,.2f} at {e.rate_pct:.2f}%, {e.value_date} to "
                   f"{e.maturity}, repays {d['leg2']:,.2f}")
    out += ["", "Cover against the dealer's haircut (our marks)"]
    for c in v.cover:
        rise = c["rise_to_zero_bp"]
        out.append(f"  Leg {c['leg']}: collateral {c['collateral']:,.0f} less {c['haircut_pct']:.2f}% = "
                   f"{c['after_haircut']:,.0f} vs {c['repay']:,.0f} -> {c['cushion']:+,.0f} "
                   f"({c['cushion_bp']:+.0f}bp; exact {rise:+.0f}bp)  [{c['status']}]"
                   if rise is not None else
                   f"  Leg {c['leg']}: cushion {c['cushion']:+,.0f}  [{c['status']}]")
    free = {n: i["free_face"] for n, i in v.by_bond.items() if i["free_face"] > 0.5}
    if free:
        out.append("  Free to pledge: " + ", ".join(f"{n} {x:,.0f}" for n, x in free.items()))
    if v.forwards:
        out += ["", "Forwards"]
        for fw in v.forwards:
            if fw["status"] == "Open":
                out.append(f"  {fw['lot']} {fw['bond']} {fw['face']:,.0f} at {fw['contract_yield']:.2f}% "
                           f"settles {fw['settles']}: MTM {fw['mtm']:+,.0f}, margin {fw['margin']:,.0f}"
                           f" ({fw['margin_as'] or 'none'})")
            else:
                out.append(f"  {fw['lot']} {fw['bond']} closed: realised {fw['realised']:,.0f}")
    t = v.thin_cap
    out += ["", "Thin cap", f"  Headroom now {t['headroom_now']:,.0f}; if every open forward settles "
            f"by {t['projected_to']}: {t['headroom_if_forwards_settle']:,.0f}"]
    out += ["", "Parallel moves (change in fund value)"]
    for s in v.scenarios:
        if s["shift_bp"] in (-50, -25, 25, 50, 100):
            cush = ", ".join(f"{k} {x:+,.0f}" for k, x in s["cushions"].items())
            out.append(f"  {s['shift_bp']:+4d}bp {s['total']:+14,.0f}   cushions: {cush}")
    out += ["", f"Net carry a year at today's repo rate: {f['net_carry_pa']:,.0f}; "
                f"leverage {f['leverage']:.2f}x"]
    if v.pending:
        out += ["", "Cash not yet on a statement"]
        out += [f"  {p['date']} {p['what']}: {p['amount']:,.0f}" for p in v.pending]
    out += ["", "Checks"]
    out += [f"  {'ok ' if abs(x) < 1 else 'OFF'} {name} ({x:,.2f})" for name, x in v.checks]
    if v.warnings:
        out += ["", "Warnings"] + [f"  ! {w}" for w in v.warnings]
    return "\n".join(out)


def plan_text(rows) -> str:
    if not rows:
        return "No repo leg matures in the next week."
    out = []
    for r in rows:
        out.append(f"Leg {r['leg']} ({r['ref']}) matures {r['matures']}: repays {r['repay']:,.2f}")
        for c in r["coupons"]:
            out.append(f"  coupon {c.bond} {c.date}: {c.amount:,.2f} goes against it")
        out.append(f"  new Leg 1 if nothing else changes: {r['expected_leg1']:,.2f}")
        if "cover_after_roll" in r:
            out.append(f"  cover after the roll at the last haircut ({r['haircut_pct']:.2f}%): "
                       f"{r['cover_after_roll']:+,.0f}")
        out.append(f"  then: python -m sgengine roll --leg {r['leg']} --value {r['matures']} "
                   f"--maturity <date> --rate <%> --leg1 <amount> --leg2 <amount> "
                   f"--haircut <%> --ref <ticket>")
    return "\n".join(out)


CHECK_ITEMS = (("fund_value", "Fund value", lambda v: v.fund["value"]),
               ("bonds", "Bonds at market", lambda v: v.fund["bonds"]),
               ("mmf", "Money market fund", lambda v: v.fund["mmf"]),
               ("repo", "Repo outstanding", lambda v: v.fund["repo"]),
               ("repo_accrued", "Repo accrued", lambda v: v.fund["repo_accrued"]),
               ("pending", "Cash not yet on a statement", lambda v: v.fund["pending"]),
               ("realised", "Realised", lambda v: v.fund["realised"]),
               ("unrealised_bonds", "Unrealised, bonds", lambda v: v.fund["unrealised_bonds"]),
               ("unrealised_forwards", "Unrealised, forwards", lambda v: v.fund["unrealised_forwards"]),
               ("net_interest", "Net interest", lambda v: v.fund["net_interest"]),
               ("collected", "Realised and collected", lambda v: v.collected["net"]),
               ("net_carry_pa", "Net carry a year", lambda v: v.fund["net_carry_pa"]),
               ("headroom_now", "Thin-cap headroom now", lambda v: v.thin_cap["headroom_now"]),
               ("headroom_if_forwards_settle", "Headroom if forwards settle",
                lambda v: v.thin_cap["headroom_if_forwards_settle"]),
               ("up25", "+25bp", lambda v: next(s["total"] for s in v.scenarios if s["shift_bp"] == 25)),
               ("down25", "-25bp", lambda v: next(s["total"] for s in v.scenarios if s["shift_bp"] == -25)))


def compare(v, shown: dict) -> tuple[list, int]:
    """Rows of (label, tracker, engine, difference) and how many differ by
    a rupee or more."""
    rows, off = [], 0
    items = list(CHECK_ITEMS)
    for c in v.cover:
        items.append((f"cushion_{c['leg']}", f"Leg {c['leg']} cushion",
                      lambda v, leg=c["leg"]: next(x["cushion"] for x in v.cover if x["leg"] == leg)))
    for key, label, get in items:
        if key not in shown:
            continue
        ours = get(v)
        diff = ours - shown[key]
        if abs(diff) >= 1:
            off += 1
        rows.append((label, shown[key], ours, diff))
    return rows, off


def compare_text(rows, off) -> str:
    out = [f"{'':<30}{'Tracker':>18}{'Engine':>18}{'Difference':>14}"]
    for label, theirs, ours, diff in rows:
        out.append(f"{label:<30}{theirs:>18,.2f}{ours:>18,.2f}{diff:>14,.2f}")
    out.append("")
    out.append("Every figure matches to the rupee." if not off
               else f"{off} figure(s) differ by a rupee or more.")
    return "\n".join(out)
