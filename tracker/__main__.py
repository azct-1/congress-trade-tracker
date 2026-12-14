"""
Command line entry point.

    python -m tracker                          # last 30 days of House trade reports
    python -m tracker --days 90 --member Pelosi
    python -m tracker --year 2025 --max-reports 25 --out output
    python -m tracker --site                   # also build the web page

Output (in the --out folder):
    trades.csv   every trade, one row each
    report.md    summary: most bought / sold, most active members, latest trades
    site/        with --site: index.html, trades.csv and flags.csv, the page GitHub Pages serves

With --site, trades are also checked against the flag rules in tracker/flags.py,
using free public data from tracker/enrich.py. Add --no-enrich to skip the
outside data (the large, options and cluster rules still run).
"""

import argparse
import csv
import os
import shutil
import sys
import urllib.error
from datetime import date, datetime, timedelta

from .analysis import markdown_report, parse_date, save_csv
from .enrich import load_committees, load_industries, load_prices
from .flags import flag_trades, flags_csv_rows
from .parser import parse_trades, pdf_text
from .site import build_site
from .sources import UnsafeDataError, load_index, load_ptr_pdf


def pick_filings(filings, since, member=None, max_reports=None):
    """Keep trade reports filed on or after ``since``, optionally for one member,
    newest first, at most ``max_reports``."""
    def filed(f):
        try:
            return datetime.strptime(f.filing_date, "%m/%d/%Y").date()
        except ValueError:
            return None

    chosen = [f for f in filings
              if f.is_trade_report and filed(f) and filed(f) >= since
              and (not member or member.lower() in f.name.lower())]
    chosen.sort(key=filed, reverse=True)
    return chosen[:max_reports] if max_reports else chosen


def normalize_date(text):
    """'1/5/2026' -> '01/05/2026', so every date in the output looks the same.

    >>> normalize_date("1/5/2026")
    '01/05/2026'
    """
    try:
        return datetime.strptime(text, "%m/%d/%Y").strftime("%m/%d/%Y")
    except ValueError:
        return text


def years_to_read(since, today, year=None):
    """Which yearly indexes to load. In early January, the last 30 days reach
    back into last year, so both years are read.

    >>> years_to_read(date(2026, 11, 10), date(2026, 12, 10))
    [2026]
    >>> years_to_read(date(2025, 12, 8), date(2026, 1, 7))
    [2025, 2026]
    >>> years_to_read(date(2025, 12, 8), date(2026, 1, 7), year=2024)
    [2024]
    """
    if year:
        return [year]
    return list(range(since.year, today.year + 1))


def run_flags(trades, cache_dir, today, enrich=True):
    """Load the outside data (unless ``enrich`` is False) and apply the flag rules.

    Returns (flagged trades, notes for the page). Outside data never stops the run.
    """
    committees = industries = prices = None
    notes = []
    if enrich and trades:
        cache = os.path.join(cache_dir, "enrich")
        tickers = {t.ticker for t in trades if t.ticker}
        committees, note = load_committees(cache)
        notes.append(note)
        industries, note = load_industries(tickers, cache)
        notes.append(note)
        earliest = min((parse_date(t.trade_date) for t in trades if parse_date(t.trade_date)),
                       default=today)
        prices, note = load_prices(tickers, earliest, cache, today)
        notes.append(note)
        for line in notes:
            print(line)
    elif not enrich:
        notes.append("Outside data was switched off for this run, so the committee and price rules were skipped.")
    flagged = flag_trades(trades, committees, industries, prices)
    print(f"{len(flagged)} trade(s) flagged as worth a closer look")
    return flagged, notes


def save_flags_csv(flagged, path):
    """Write the flagged trades, one row each, with their reasons."""
    rows = list(flags_csv_rows(flagged))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        if rows:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        else:
            handle.write("No trades were flagged in this period.\n")


def main(argv=None):
    """Download, parse and summarize. Returns a process exit code."""
    parser = argparse.ArgumentParser(prog="tracker",
                                     description="Track stock trades disclosed by U.S. House members.")
    parser.add_argument("--year", type=int, default=None,
                        help="filing year to read (default: every year the --days window covers)")
    parser.add_argument("--days", type=int, default=30,
                        help="only reports filed in the last N days (default: 30)")
    parser.add_argument("--member", help="only members whose name contains this text")
    parser.add_argument("--max-reports", type=int, default=50,
                        help="download at most this many reports (default: 50, 0 = no limit)")
    parser.add_argument("--out", default="output", help="folder for trades.csv and report.md")
    parser.add_argument("--cache", default=".cache", help="folder for downloaded files")
    parser.add_argument("--site", action="store_true",
                        help="also build the web page in OUT/site (used by the weekly job)")
    parser.add_argument("--no-enrich", action="store_true",
                        help="skip the outside data for the committee and price flags")
    args = parser.parse_args(argv)

    today = date.today()
    since = today - timedelta(days=args.days)
    filings, loaded = [], 0
    for year in years_to_read(since, today, args.year):
        try:
            filings += load_index(year, args.cache)
            loaded += 1
        except (urllib.error.URLError, UnsafeDataError, ValueError) as error:
            # A brand-new year's index may not exist yet on January 1st.
            print(f"Could not load the {year} index: {error}", file=sys.stderr)
    if not loaded:
        return 1

    chosen = pick_filings(filings, since, args.member, args.max_reports or None)
    print(f"{len(chosen)} trade report(s) to read")

    trades, skipped, read = [], 0, 0
    for number, filing in enumerate(chosen, start=1):
        if filing.is_paper_filing:
            skipped += 1
            continue
        try:
            text = pdf_text(load_ptr_pdf(filing, args.cache))
        except (urllib.error.URLError, OSError, UnsafeDataError) as error:
            print(f"  skipped {filing.doc_id} ({error})", file=sys.stderr)
            continue
        read += 1
        found = parse_trades(text, filing.name, filing.state_district, filing.doc_id)
        for trade in found:
            trade.filed_date = normalize_date(filing.filing_date)
        print(f"  [{number}/{len(chosen)}] {filing.name}: {len(found)} trade(s)")
        trades.extend(found)

    os.makedirs(args.out, exist_ok=True)
    save_csv(trades, os.path.join(args.out, "trades.csv"))
    title = f"House trade disclosures since {since:%b %d, %Y}"
    if args.member:
        title += f" - {args.member}"
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(markdown_report(trades, title, skipped))
    if args.site:
        site = os.path.join(args.out, "site")
        os.makedirs(site, exist_ok=True)
        flagged, notes = run_flags(trades, args.cache, today, enrich=not args.no_enrich)
        save_flags_csv(flagged, os.path.join(site, "flags.csv"))
        with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as handle:
            handle.write(build_site(trades, since, today, read, skipped, flagged, notes))
        shutil.copy(os.path.join(args.out, "trades.csv"), os.path.join(site, "trades.csv"))
        print(f"Web page written to {site}/index.html")
    print(f"\n{len(trades)} trade(s) saved to {args.out}/trades.csv and {args.out}/report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
