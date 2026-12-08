# Congress Trade Tracker

**Downloads the stock trades that U.S. House members are legally required to disclose, pulls each trade out of the PDF filings, and summarizes what's being bought and sold.**

The data is public under the STOCK Act, but the Clerk of the House publishes it as one PDF per filing, so you can't sort it, search it or add it up. This tool turns those PDFs into a clean CSV and a one-page report.

Free, official data. No API keys, no paid services.

## What you get

`python -m tracker --days 30` writes two files:

- **`output/trades.csv`**, one row per trade: member, district, owner, asset, ticker, purchase/sale, trade date, notification date, amount range, plus low and high dollar bounds
- **`output/report.md`**, a short report covering the most bought and most sold tickers, the most active members, the latest trades and how long members took to be notified

See [`sample_report.md`](sample_report.md) for the report format. That sample was built from invented test data.

## How it works

```
House Clerk yearly index (.zip → .xml)
        │  sources.py: download + cache, keep FilingType "P" (trade reports)
        ▼
One PDF per trade report
        │  parser.py: PDF → text → one Trade per row
        ▼
List of Trade objects
        │  analysis.py: top tickers, active members, disclosure delay
        ▼
trades.csv + report.md
```

| File | Job |
|---|---|
| `tracker/sources.py` | Downloads the yearly index and each report from `disclosures-clerk.house.gov`. Caches everything locally, waits between requests and identifies itself with a User-Agent |
| `tracker/parser.py` | Reads the trades out of a report's text |
| `tracker/analysis.py` | Summary numbers, CSV export and the Markdown report |
| `tracker/__main__.py` | Command line: filters by date, member and how many reports to download |
| `tests/` | pytest suite. It uses invented sample data and never touches the internet |

## The interesting problem: rows that wrap

PDFs don't contain tables, only text placed on a page. In these filings, long rows wrap:

```
NVIDIA Corporation - Common Stock S (partial) 01/20/2025 01/22/2025 $15,001 - $50,000
(NVDA) [ST]                                   ← ticker dropped to the next line
JT Alphabet Inc. - Class A Common Stock P 02/03/2025 02/10/2025 $500,001 -
(GOOGL) [OP] $1,000,000                       ← and here, half the amount did too
```

A simple "one line = one trade" reader gets the ticker wrong and cuts amounts in half. So the parser:

1. Finds each row by its **anchor**: the part that is always on one line (transaction type, two dates, start of the amount)
2. Attaches a following line that holds *only* leftovers (a ticker, `[ST]`, or the end of an amount) to the row above
3. Treats any other line as the start of the *next* row's asset name, since names can also begin on the line above their anchor
4. Throws away page headers, filer details and description lines so they can't leak into an asset name

Every one of those cases has its own test.

## Run it

Requires Python 3.9+.

```bash
python -m pip install -r requirements.txt

python -m tracker                                # reports filed in the last 30 days
python -m tracker --days 90 --member Pelosi      # one member
python -m tracker --year 2025 --days 365 --max-reports 0   # a whole year (slow; be polite)

python -m pytest                                 # run the tests (no internet needed)
```

Downloads go into `.cache/` and are reused on the next run, so each file is only downloaded once.

## Security

- **No API keys, logins or paid services anywhere**, so there's nothing to steal and nothing to run up a bill.
- **Locked to one website.** Downloads are allowed only over HTTPS from `disclosures-clerk.house.gov`. Every other address is refused before a connection is made, and that's covered by tests.
- **Path-traversal protection.** Values from the downloaded index (DocIDs, years) must be plain numbers before they're used in a file path, so a tampered file can't write outside the cache folder.
- **Safe XML parsing** with `defusedxml`. Downloads and unzipping both have **size caps and timeouts**.
- **Pinned dependencies**, checked with `pip-audit` (no known vulnerabilities). The code is scanned with `bandit` (no issues) and `detect-secrets` (nothing found).

## Limits, stated honestly

- **House only.** Senate filings live on a different site that requires accepting terms first. That's the next thing I'd add.
- **Paper filings are skipped.** Some members file on paper, and those PDFs are scans with no text. The report counts how many were skipped. Reading them would take OCR.
- **Amounts are ranges by law** ($1,001–$15,000 and so on), so every dollar total is an estimate built from the middle of each range.
- A description that wraps onto several lines can occasionally end up in the next asset's name. The ticker and amount are not affected.
- This is a research tool, not investment advice. Trades are reported up to 45 days after they happen.

## Tech

Python standard library (`urllib`, `zipfile`, `csv`, `dataclasses`) · `defusedxml` · `pdfplumber` · `pytest`
