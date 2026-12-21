# S&G book engine

Code that does the S&G Capital Partners tracker's sums: values the book, books
repo rolls, checks each leg's cover against FCT's haircut, and drafts the
Sunday update. It is its own model, separate from the Nelson-Siegel
repository: it reads that repository's published curve database for marks,
but never imports its code.

**The engine owns one trade record** (`private/record.csv`, never in git).
Every tracker workbook is either read into it or written from it, so making
a brand-new workbook never breaks anything and nothing needs linking:

```
any v9.x tracker ──import──▶  trade record (one CSV)  ──▶ value / roll-plan / warnings
engine workbook  ──import──▶        ▲                 ──▶ fresh tracker workbook
                                     │                 ──▶ Sunday update draft
               add a trade ──────────┘
```

## Set up once

```bash
python3 -m pip install -r requirements.txt
python3 -m sgengine import "SGCP Fund Tracker - 16 Dec re-mark + 17 Dec roll prep.xlsx" --write
python3 -m sgengine check  "SGCP Fund Tracker - 16 Dec re-mark + 17 Dec roll prep.xlsx"
```

`check` values the tracker's own trades at the tracker's own marks and puts
the engine's figures beside the tracker's. On the 16 Dec and 11 Dec trackers
every figure matches to the rupee (fund value, each part of it, realised and
collected, net carry, thin-cap headroom, ±25bp and each leg's cushion).

## Day to day

| You want to | Run |
|---|---|
| Add a purchase | `python3 -m sgengine add buy --lot J --bond 2036 --face 50m --yield 12.10 --value 2026-12-24 --ref OR20261222-010 --book Carry` |
| Record a dealer's quote | `python3 -m sgengine add mark --bond 2036 --yield 12.05 --note "dealer quote"` |
| See what the next roll repays | `python3 -m sgengine roll-plan` |
| Book FCT's roll ticket | `python3 -m sgengine roll --leg A --value 2026-12-17 --maturity 2026-12-24 --rate 10.60 --leg1 200000000 --leg2 200406575.34 --haircut 10.40 --ref RR2026...` |
| Value the book | `python3 -m sgengine value --download-curve` |
| Make a new tracker workbook | `python3 -m sgengine workbook --out "SGCP Fund Tracker 18 Dec.xlsx"` |
| Draft Sunday's update | `python3 -m sgengine update --since 2026-12-11 --out update.md` |
| Make the update page to share | `python3 -m sgengine page --since 2026-12-11`, then commit `site/index.html` to main |

You can also add a trade by typing one row into the CSV, or into the Record
tab of any workbook the engine made and then importing that workbook. A
dealer yield typed in a workbook's Marks tab comes back the same way. Only
rows not already in the record are added, so importing the same file twice
changes nothing.

## Marks

For each bond, the first of these that exists is used, and every report says
which:

1. **own**: your MARK row (a dealer quote), up to 3 days old;
2. **curve** (default) or **screen** (`--mark screen`), from the Nelson-Siegel
   database: the fitted yield at the bond's maturity, or the PDMO quote mid;
3. **stale**: your newest MARK, however old, with a warning.

`--download-curve` fetches the published database into `private/`; or point
`--curve-db` (or `SG_CURVE_DB`) at a copy.

## What the warnings catch

* a repo leg short of FCT's haircut at today's marks, or within 25bp of it
  (`warn_cushion_bp`), with the exact yield rise that would use it up;
* a leg maturing without a new ticket entered: it is carried forward at its
  last rate (so the fund value stays right) and flagged until you book it;
* a Leg 2 that does not follow from Leg 1, the rate and the days, and a
  change in Leg 1 that coupons do not explain (a paydown or step-up);
* a forward settling within two weeks, with the cash and repo it needs;
* thin-cap headroom under 5M if every open forward settles;
* more face pledged or posted than is held, and marks that are old;
* the ledger check: net interest built up from coupons, accrual, fund income
  and repo must equal the fund value less capital, realised and unrealised.
  If a purchase or cash move is missing from the record, this is what shows.

The record format, with every row type, is in `sgengine/record.py`; the
sums are in `sgengine/valuation.py`.

## The shared page

`python3 -m sgengine page` writes the weekly update as one web page,
`site/index.html`. The "publish the update page" workflow puts it on GitHub
Pages (Settings > Pages > Source: GitHub Actions), at
https://minimumlizard.github.io/S-G-engine/: when `site/` changes on `main`,
and every weekday at 3 PM Colombo, when it rebuilds the page off that day's
Nelson-Siegel curve from the record kept in the repository secret
`SG_RECORD_CSV` (Settings > Secrets and variables > Actions; paste the whole
of `private/record.csv`). Update the secret whenever the record changes, or
the page goes on showing the old trades. It leaves out lot
and ticket numbers, names and the engine's warnings, and asks search
engines not to index it, but **anyone with the link can read it**, and on a
public repository anyone can read `site/index.html` itself. GitHub Pages on a
private repository needs a paid GitHub plan.

## Privacy

`private/`, `*.csv`, `*.xlsx` and `*.sqlite` are ignored by git. Positions,
the record and workbooks never enter the repository; tests use made-up
figures. The one exception is the update page in `site/`, which is published
on purpose.
