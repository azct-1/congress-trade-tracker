"""
Command line entry point.

    python -m tracker                          # last 30 days of House trade reports
    python -m tracker --days 90 --member Pelosi
    python -m tracker --year 2025 --max-reports 25 --out output
    python -m tracker --site                   # also build the web page

Output (in the --out folder):
    trades.csv   every trade, one row each
    report.md    summary: most bought / sold, most active members, latest trades
    site/        with --site: index.html + trades.csv, the page GitHub Pages serves
"""

import argparse
import os
import shutil
import sys
import urllib.error
from datetime import date, datetime, timedelta

from .analysis import markdown_report, save_csv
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
        with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as handle:
            handle.write(build_site(trades, since, today, read, skipped))
        shutil.copy(os.path.join(args.out, "trades.csv"), os.path.join(site, "trades.csv"))
        print(f"Web page written to {site}/index.html")
    print(f"\n{len(trades)} trade(s) saved to {args.out}/trades.csv and {args.out}/report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
