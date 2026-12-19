"""Draft the Sunday update from two valuations: this week's and last week's.

The draft is a starting point to read and edit, never something sent by
itself. Every figure in it comes from the engine; where something could not
be worked out (no marks for last week, say) the draft says so instead of
guessing.
"""

import datetime as dt

from sgengine import bondmath as bm


def _m(x):
    return f"LKR {x / 1e6:,.2f}M"


def draft(record, now, before=None) -> str:
    f = now.fund
    lines = [f"# S&G Capital Partners: weekly update, {now.day:%A %d %B %Y}", "",
             "*Draft from the book engine. Check every figure before it goes out.*", ""]
    lines.append(f"**Fund value {_m(f['value'])}**, {f['return']:+.2%} on {_m(f['capital'])} of capital.")
    if before is not None:
        b = before.fund
        change = f["value"] - b["value"]
        parts = [("interest earned, net of repo", f["net_interest"] - b["net_interest"]),
                 ("bond prices", f["unrealised_bonds"] - b["unrealised_bonds"]),
                 ("forwards", f["unrealised_forwards"] - b["unrealised_forwards"]),
                 ("realised on sales", f["realised"] - b["realised"])]
        capital_in = f["capital"] - b["capital"]
        text = ", ".join(f"{name} {x / 1e6:+,.2f}M" for name, x in parts if abs(x) >= 5e3)
        lines.append(f"Since {before.day:%d %b}: {change / 1e6:+,.2f}M"
                     + (f" ({text})" if text else "") + "."
                     + (f" Capital paid in: {_m(capital_in)}." if capital_in else ""))
    lines.append(f"Pull to par earned to date on bonds held: {_m(f['pull_to_par'])}. "
                 f"Realised and collected in cash: {_m(now.collected['net'])}.")
    lines += ["", "## The book", ""]
    lines.append("| Bond | Face | Yield used | Value | Since cost |")
    lines.append("|---|---:|---:|---:|---:|")
    for name, i in now.by_bond.items():
        lines.append(f"| {name} | {i['face'] / 1e6:,.0f}M | {i['mark']:.2f}% ({now.marks[name].source}) | "
                     f"{i['market_value'] / 1e6:,.2f}M | {i['unrealised'] / 1e6:+,.2f}M |")
    for fw in now.forwards:
        if fw["status"] == "Open":
            lines.append(f"| {fw['bond']} forward ({fw['settles']:%d %b %y}) | {fw['face'] / 1e6:,.0f}M | "
                         f"{fw['mark']:.2f}% | MTM {fw['mtm'] / 1e6:+,.2f}M | |")
    lines += ["", "## Funding and cover", ""]
    r = now.repo
    lines.append(f"Repo outstanding {_m(r['outstanding'])} at {r['rate']:.2%}, next roll "
                 f"{r['maturity']:%a %d %b}." if r["maturity"] else "No repo outstanding.")
    for c in now.cover:
        state = {"ok": "covered", "thin": "covered, but thin", "SHORT": "short"}[c["status"]]
        lines.append(f"- Leg {c['leg']}: {state}, {c['cushion'] / 1e6:+,.2f}M after the "
                     f"{c['haircut_pct']:.2f}% haircut; a {abs(c['cushion_bp']):.0f}bp "
                     f"{'rise uses it up' if c['cushion'] >= 0 else 'fall would restore it'}.")
    up = next(s["total"] for s in now.scenarios if s["shift_bp"] == 25)
    lines += ["", f"A 0.25% rise in yields would change the fund value by {up / 1e6:+,.2f}M. "
                  f"Net carry at today's repo rate is about {f['net_carry_pa'] / 1e6:,.2f}M a year.", ""]
    lines += ["## Coming up", ""]
    coming = []
    horizon = now.day + dt.timedelta(days=45)
    bonds = record.bonds()
    for name, i in now.by_bond.items():
        b = bonds[name]
        for d in bm.coupon_dates_between(b.maturity, now.day, horizon):
            coming.append((d, f"{name} coupon, {_m(b.rate_pct / 200 * i['face'])}"))
    for fw in now.forwards:
        if fw["status"] == "Open":
            coming.append((fw["settles"], f"{fw['bond']} forward settles ({fw['face'] / 1e6:,.0f}M)"))
    if r["maturity"]:
        coming.append((r["maturity"], "repo roll"))
    for d, what in sorted(coming):
        lines.append(f"- {d:%a %d %b}: {what}")
    t = now.thin_cap
    lines += ["", f"Thin-cap headroom {_m(t['headroom_now'])} now, "
                  f"{_m(t['headroom_if_forwards_settle'])} if every open forward settles."]
    if now.warnings:
        lines += ["", "## For us, not for the update", ""] + [f"- {w}" for w in now.warnings]
    return "\n".join(lines) + "\n"
