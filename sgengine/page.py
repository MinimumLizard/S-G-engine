"""The weekly update as one web page, to share with the group by link.

    python -m sgengine page --since 2026-12-11 --out site/index.html

One self-contained HTML file (no scripts, no outside fonts), built from two
valuations like the Sunday update. It leaves out everything a reader does
not need and a stranger should not see: lot and ticket numbers, the
counterparty's people, settings and the engine's own warnings. It asks
search engines not to index it, but anyone with the link can read it, so
publish it only on purpose (see .github/workflows/pages.yml).
"""

import datetime as dt
import html

from sgengine import bondmath as bm


def _e(text) -> str:
    return html.escape(str(text))


def _m(x, sign=False) -> str:
    m = x / 1e6
    m += 5e-9 if m >= 0 else -5e-9      # 24.525 rounds to 24.53, not 24.52
    return f"{m:+,.2f}M" if sign else f"{m:,.2f}M"


def _label(bond) -> str:
    return f"{bond.rate_pct:.2f}% {bond.maturity:%b %Y}"


CSS = """
:root{--ink:#1d2433;--muted:#5d6678;--line:#e3e7ee;--panel:#f6f8fb;--accent:#1f4e8c;--bad:#b42318;--warn:#a15c07;--good:#1f6f43}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:#fff}
main{max-width:860px;margin:0 auto;padding:28px 18px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:32px 0 10px;color:var(--accent)}
.sub{color:var(--muted);font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-top:20px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}
.tile .k{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.tile .v{font-size:22px;font-weight:600;margin-top:2px}.tile .n{font-size:13px;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:right}
th:first-child,td:first-child{text-align:left}th{color:var(--muted);font-weight:600;font-size:12px}
.bad{color:var(--bad);font-weight:600}.warn{color:var(--warn);font-weight:600}.good{color:var(--good);font-weight:600}
ul{padding-left:18px;margin:6px 0}li{margin:3px 0}.note{font-size:13px;color:var(--muted);margin-top:28px;border-top:1px solid var(--line);padding-top:12px}
.wrap{overflow-x:auto}
"""


def build(record, now, before=None, title="S&G Capital Partners") -> str:
    f = now.fund
    bonds = record.bonds()
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta name="robots" content="noindex,nofollow">',
           f"<title>{_e(title)}: weekly update {now.day:%d %b %Y}</title><style>{CSS}</style></head><body><main>",
           f"<h1>{_e(title)}: weekly update</h1>",
           f'<div class="sub">Valued at {now.day:%A %d %B %Y}. Figures in Sri Lankan rupees.</div>',
           '<div class="tiles">',
           _tile("Fund value", _m(f["value"]), f"{f['return']:+.2%} on {_m(f['capital'])} capital")]
    if before is not None:
        change = f["value"] - before.fund["value"]
        out.append(_tile(f"Since {before.day:%d %b}", _m(change, True),
                         f"{change / before.fund['value']:+.2%}" if before.fund["value"] else ""))
    i = now.interest
    out.append(_tile("Coupons received to date", _m(i["coupons_received"]),
                     f"repo interest paid {_m(-i['repo_interest'])}; "
                     f"net interest earned {_m(f['net_interest'])}"))
    out.append(_tile("Bonds held (face)", _m(sum(i["face"] for i in now.by_bond.values())),
                     f"leverage {f['leverage']:.1f}x fund value"))
    out.append("</div>")
    gains = f["realised"] + f["net_interest"]
    paper = f["unrealised_bonds"] + f["unrealised_forwards"]
    out.append(f"<p>Gains to date: realised profit {_m(f['realised'])} plus net interest "
               f"{_m(f['net_interest'])}, so {_m(gains)} in all, before the paper move of "
               f"{_m(paper, True)} on what we still hold.</p>")

    if before is not None:
        b = before.fund
        parts = [("Interest earned, net of repo", f["net_interest"] - b["net_interest"]),
                 ("Bond prices", f["unrealised_bonds"] - b["unrealised_bonds"]),
                 ("Forwards", f["unrealised_forwards"] - b["unrealised_forwards"]),
                 ("Realised on sales", f["realised"] - b["realised"]),
                 ("Capital paid in", f["capital"] - b["capital"])]
        out.append(f"<h2>What moved since {before.day:%d %b}</h2><div class=wrap><table>")
        out.append("<tr><th>Source</th><th>Change</th></tr>")
        for name, x in parts:
            if abs(x) >= 5e3:
                out.append(f"<tr><td>{_e(name)}</td><td>{_m(x, True)}</td></tr>")
        out.append(f"<tr><td><b>Total</b></td><td><b>{_m(f['value'] - b['value'], True)}</b></td></tr>"
                   "</table></div>")

    out.append("<h2>The book</h2><div class=wrap><table>")
    out.append("<tr><th>Bond</th><th>Face</th><th>Yield used</th><th>Value</th><th>Since cost</th></tr>")
    for name, i in now.by_bond.items():
        out.append(f"<tr><td>{_e(_label(bonds[name]))}</td><td>{_m(i['face'])}</td>"
                   f"<td>{i['mark']:.2f}%</td><td>{_m(i['market_value'])}</td>"
                   f"<td>{_m(i['unrealised'], True)}</td></tr>")
    for fw in now.forwards:
        if fw["status"] == "Open":
            out.append(f"<tr><td>{_e(_label(bonds[fw['bond']]))} forward, settles {fw['settles']:%d %b %Y}</td>"
                       f"<td>{_m(fw['face'])}</td><td>{fw['mark']:.2f}%</td>"
                       f"<td>MTM {_m(fw['mtm'], True)}</td><td>bought at {fw['contract_yield']:.2f}%</td></tr>")
    out.append("</table></div>")
    out.append(f'<div class="sub" style="margin-top:6px">{_e(_marks_line(now))}</div>')

    r = now.repo
    out.append("<h2>Funding and cover</h2>")
    if r["maturity"]:
        out.append(f"<p>Repo outstanding {_m(r['outstanding'])} at {r['rate']:.2%}; next roll "
                   f"{r['maturity']:%a %d %b}.</p>")
    out.append("<div class=wrap><table><tr><th>Repo leg</th><th>Cover after the haircut</th>"
               "<th>Yield move it absorbs</th><th>Status</th></tr>")
    for c in now.cover:
        cls, word = {"ok": ("good", "Covered"), "thin": ("warn", "Thin"), "SHORT": ("bad", "Short")}[c["status"]]
        move = (f"{c['cushion_bp']:.0f}bp rise" if c["cushion"] >= 0
                else f"needs a {abs(c['cushion_bp']):.0f}bp fall")
        out.append(f"<tr><td>Leg {_e(c['leg'])}</td><td>{_m(c['cushion'], True)}</td><td>{move}</td>"
                   f'<td class="{cls}">{word}</td></tr>')
    out.append("</table></div>")

    out.append("<h2>If yields move</h2><div class=wrap><table>"
               "<tr><th>Parallel move</th><th>Fund value change</th><th>Fund value after</th></tr>")
    for s in now.scenarios:
        if s["shift_bp"] in (-50, -25, 25, 50):
            out.append(f"<tr><td>{s['shift_bp']:+d}bp</td><td>{_m(s['total'], True)}</td>"
                       f"<td>{_m(s['fund_value'])}</td></tr>")
    out.append("</table></div>")
    out.append(f"<p>Net carry at today's repo rate: about {_m(f['net_carry_pa'])} a year.</p>")

    coming = []
    horizon = now.day + dt.timedelta(days=60)
    for name, i in now.by_bond.items():
        b = bonds[name]
        for d in bm.coupon_dates_between(b.maturity, now.day, horizon):
            coming.append((d, f"{_label(b)} coupon, {_m(b.rate_pct / 200 * i['face'])}"))
    for fw in now.forwards:
        if fw["status"] == "Open":
            coming.append((fw["settles"], f"{_label(bonds[fw['bond']])} forward settles ({_m(fw['face'])} face)"))
    if r["maturity"]:
        coming.append((r["maturity"], "Repo roll"))
    if coming:
        out.append("<h2>Coming up</h2><ul>")
        out += [f"<li>{d:%a %d %b}: {_e(what)}</li>" for d, what in sorted(coming)]
        out.append("</ul>")

    notes = []
    if any("assumed rolled" in w for w in now.warnings):
        notes.append("Repo legs whose new tickets have not been entered yet are shown rolled at their last rate.")
    notes.append("Bonds are valued at the yields shown, including accrued interest. The money market fund is "
                 "estimated from its last statement.")
    out.append(f'<div class="note">{"<br>".join(_e(n) for n in notes)}<br>'
               f"Made by the S&amp;G book engine on {dt.date.today():%d %b %Y}.</div>")
    out.append("</main></body></html>")
    return "\n".join(out)


def _tile(k, v, n="") -> str:
    return f'<div class="tile"><div class="k">{_e(k)}</div><div class="v">{_e(v)}</div><div class="n">{_e(n)}</div></div>'


def _marks_line(v) -> str:
    sources = {m.source for m in v.marks.values()}
    words = {"own": "our own marks", "curve": "the fitted Nelson-Siegel curve", "screen": "PDMO screen quotes",
             "stale": "older marks"}
    dates = sorted({m.as_of for m in v.marks.values()})
    when = f"{dates[0]:%d %b}" if len(dates) == 1 else f"{dates[0]:%d %b} to {dates[-1]:%d %b}"
    return "Yields from " + " and ".join(words[s] for s in sorted(sources)) + f", as of {when}."
