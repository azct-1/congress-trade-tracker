# Congress Trade Tracker

[![tests](https://github.com/azct-1/congress-trade-tracker/actions/workflows/tests.yml/badge.svg)](https://github.com/azct-1/congress-trade-tracker/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Security scans](https://img.shields.io/badge/bandit%20%7C%20pip--audit-clean-brightgreen)

**Downloads the stock trades that U.S. House members are legally required to disclose, pulls each trade out of the PDF filings, and summarizes what's being bought and sold.**

The data is public under the STOCK Act, but the Clerk of the House publishes it as one PDF per filing, so you can't sort it, search it or add it up. This tool turns those PDFs into a clean CSV and a one-page report.

Free, official data. No API keys, no paid services.

## See it live

**[Open the live report](https://azct-1.github.io/congress-trade-tracker/)**, rebuilt automatically every Monday.

**How to use it:** This page updates itself every Monday from official U.S. House disclosures. Use the tabs to see the most bought and sold tickers, the most active members, and how long trades took to be reported. The Flags tab marks trades worth a closer look and says exactly why.

A scheduled GitHub Actions job ([`weekly-report.yml`](.github/workflows/weekly-report.yml)) runs the tests, downloads the last 30 days of filings, builds the page with `python -m tracker --site`, and publishes it to GitHub Pages. If the House site is down that week, the job stops and last week's page stays up.

## Flags: trades worth a closer look

I built this tracker to see where members of Congress might be trading on information the public doesn't have. Disclosures can't prove that: they show what was traded and when, not what anyone knew. So the tracker doesn't accuse anyone. It **flags trades that match patterns researchers and journalists use to decide where to look**, and shows the exact reason next to each one.

| Rule | A trade is flagged when | Data it uses |
|---|---|---|
| Large | The reported amount is $250,001 or more | The filing |
| Options | It's an options trade (calls or puts) | The filing |
| Cluster | 3 or more members made the same kind of trade in the same stock within 7 days | All filings in the period |
| Committee | The member sits on a House committee that oversees the company's industry | Committee rosters ([congress-legislators](https://github.com/unitedstates/congress-legislators)) and industries from the [S&P 500 company list](https://github.com/datasets/s-and-p-500-companies) |
| Price move | In the 30 days after the trade, the stock beat the S&P 500 by 10+ points after a buy, or trailed it by 10+ points after a sale | Daily prices (Stooq, needs a free key; skipped until one is set) |

**The same rules run on every member's trades.** Nothing in [`tracker/flags.py`](tracker/flags.py) looks at a member's name or party, and a test checks that swapping names never changes a flag. Trades made by a spouse or dependent are labeled that way on the page.

If an outside data source is down, the report still builds: that rule is skipped for the week and the page says so.

## Highlights

- **A real data pipeline.** Download → cache → parse messy PDFs → structured records → analysis → report.
- **Parsing text that has no clean structure.** These PDFs aren't real tables, and rows wrap across lines. See the [Debugging log](#debugging-log) for how that was solved.
- **Careful with someone else's server.** It caches every download, waits between requests, has timeouts and size caps, and is locked to one official site.
- **Runs itself.** A weekly GitHub Actions job rebuilds and publishes the live report. No server, no cost.
- **Fair, checkable flags.** Five plain rules, the same for everyone, each with its reason shown, and a disclaimer that a flag is not evidence of wrongdoing.
- **Tested without the internet.** 51 tests run on invented sample data, on every push, through GitHub Actions. That includes a test that a booby-trapped asset name can't inject code into the web page.
- **Honest numbers.** Amounts are legally reported as ranges, so the report labels every dollar figure as an estimate.

## What you get

`python -m tracker --days 30` writes two files:

- **`output/trades.csv`**, one row per trade: member, district, owner, asset, ticker, purchase/sale, trade date, notification date, amount range, low and high dollar bounds, plus the date the report was filed
- **`output/report.md`**, a short report covering the most bought and most sold tickers, the most active members, the latest trades and how long members took to be notified

Add `--site` to also build **`output/site/index.html`**, the tabbed web page behind the live report, including how many trades were filed more than 45 days after they happened (the legal limit).

See [`sample_report.md`](sample_report.md) for the report format. That sample was built from invented test data.

A piece of the sample report (invented test data):

> ## Most bought
> | Ticker | Trades | Members | Est. $ |
> |---|---|---|---|
> | AAPL | 1 | 1 | $8K |
> | GOOGL | 1 | 1 | $750K |
>
> ## Most sold
> | Ticker | Trades | Members | Est. $ |
> |---|---|---|---|
> | NVDA | 1 | 1 | $32K |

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
| `tracker/analysis.py` | Summary numbers, filing speed, CSV export and the Markdown report |
| `tracker/flags.py` | The five flag rules. Pure logic with no network, so every rule is tested with invented trades |
| `tracker/enrich.py` | Committee rosters, company industries and daily prices, each locked to its official host and allowed to fail without stopping the report |
| `tracker/site.py` | The tabbed web page published to GitHub Pages. Every value from a filing is HTML-escaped, and a Content-Security-Policy allows only the page's own script |
| `tracker/__main__.py` | Command line: filters by date, member and how many reports to download |
| `tests/` | pytest suite. It uses invented sample data and never touches the internet |

## Debugging log

The bugs worth telling. Each one shows what went wrong, why, how it was fixed, and the test that keeps it fixed.

### 1. Tickers missing and two trades merged into one

- **Symptom:** The first version of the parser gave NVIDIA no ticker. Then it glued the next trade (an Alphabet purchase) onto a bond sale, producing one bogus trade with a nonsense asset name.
- **Cause:** the PDFs have no real table. Long rows wrap, so the ticker, the asset type or the second half of an amount drops to the next line. The first version matched the whole document as one long string, so wrapped pieces got attached to the wrong trade.
- **Fix:** described in the next section, "The interesting problem: rows that wrap."
- **Proof:** `test_parse_every_row_of_the_sample_report` and `test_wrapped_amount_is_rejoined`

### 2. The first trade on every report lost its owner

- **Symptom:** The first trade came out as "T SP Apple Inc." owned by "Self", when it really belonged to the member's spouse.
- **Cause:** the Clerk's PDFs draw the "TRANSACTIONS" heading in a special font that turns into junk when the text is extracted. A stray "T" survived and was glued onto the first row, so the "SP" (spouse) marker was no longer at the start of the line where the parser looked for it.
- **Fix:** junk characters are stripped, and any page-header or filer-detail line now resets the half-read text, so nothing above the table can leak into a row.
- **Proof:** `test_detail_lines_do_not_leak_into_asset_names` (clean asset names) and `test_parse_every_row_of_the_sample_report` (the first trade is owned by Spouse).

### 3. Partial sales left out of "Most sold"

- **Symptom:** NVIDIA was sold in the sample data but didn't appear in the "Most sold" table.
- **Cause:** the filter checked whether the transaction *started with* "Sale". A partial sale is recorded as "Partial sale", so it was skipped.
- **Fix:** the filter checks whether the word appears anywhere, so "Partial sale" counts as a sale and "Purchase" stays separate.
- **Proof:** `test_top_tickers_and_members`. This bug was caught by the test before it ever reached real data.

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

Requires Python 3.10+.

```bash
python -m pip install -r requirements.txt

python -m tracker                                # reports filed in the last 30 days
python -m tracker --days 90 --member Pelosi      # one member
python -m tracker --year 2025 --days 365 --max-reports 0   # a whole year (slow; be polite)

python -m pytest                                 # run the tests (no internet needed)
```

Downloads go into `.cache/` and are reused on the next run, so each file is only downloaded once.

## Design choices

- **Parsing is separate from downloading.** `parser.py` works on plain text, so every parsing rule can be tested in milliseconds without the network.
- **Each trade is a `dataclass`**, a typed record with named fields, rather than a loose dictionary. That makes the CSV columns and the analysis code hard to get wrong.
- **Standard library first.** Downloading, unzipping and CSV writing use built-in Python, leaving only two runtime dependencies.

## Security

- **No logins or paid services.** The only key is optional and free (Stooq, for the price flag). It lives in a GitHub Actions secret, never in the code, and is never printed or saved.
- **Locked to a short list of official sites.** Filings come only from `disclosures-clerk.house.gov`; the flag data only from `raw.githubusercontent.com` (two open datasets) and Stooq. Every other address is refused before a connection is made, **redirects are checked against the same list**, and both are covered by tests.
- **Path-traversal protection.** Values from the downloaded index (DocIDs, years) must be plain numbers before they're used in a file path, so a tampered file can't write outside the cache folder.
- **Safe XML parsing** with `defusedxml`. Downloads and unzipping both have **size caps and timeouts**.
- **Pinned dependencies**, checked with `pip-audit` (no known vulnerabilities). The code is scanned with `bandit` (no issues) and `detect-secrets` (nothing found).

## Limits, stated honestly

- **A flag is not evidence of insider trading.** It's a pattern match that says where to look. Many flagged trades will have ordinary explanations.
- **The committee match is approximate and covers S&P 500 companies only.** It pairs each committee with industry categories, which don't map perfectly to what each committee oversees. Smaller companies get no committee check.
- **Prices need a free Stooq key.** Until one is set as a GitHub secret, the price rule is skipped and the page says so.

- **House only.** Senate filings live on a different site that requires accepting terms first. That's the next thing I'd add.
- **Paper filings are skipped.** Some members file on paper, and those PDFs are scans with no text. The report counts how many were skipped. Reading them would take OCR.
- **Amounts are ranges by law** ($1,001–$15,000 and so on), so every dollar total is an estimate built from the middle of each range.
- A description that wraps onto several lines can occasionally end up in the next asset's name. The ticker and amount are not affected.
- **Filing speed counts days from the trade to the filing.** An amended report can re-list a trade that was first filed on time, so the page shows trades filed more than 45 days after the trade without calling any one of them late.
- This is a research tool, not investment advice. Trades are reported up to 45 days after they happen.

## What I'd add next

- **Senate filings.** They're on a separate site that requires accepting terms first.
- **OCR for paper filings**, so scanned reports can be read instead of skipped.

## Tech

Python standard library (`urllib`, `zipfile`, `csv`, `dataclasses`) · `defusedxml` · `pdfplumber` · `pytest` · GitHub Actions
