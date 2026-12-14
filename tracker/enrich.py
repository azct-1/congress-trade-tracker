"""
enrich.py - the outside data that two of the flag rules need.

    load_committees(cache)          -> ({"CA11": ["HSBA", ...]}, note)
    load_industries(tickers, cache) -> ({"JPM": (6021, "National Commercial Banks")}, note)
    load_prices(tickers, since, cache) -> ({"JPM": [(date, close), ...], "SPY": [...]}, note)

Each function returns its data plus a one-line note for the web page. When a
source can't be reached, the data comes back empty and the note says so: the
weekly report still builds, it just skips that rule for the week.

Where the data comes from (all free, public, no account or API key)
------------------------------------------------------------------
* Committee rosters: the congress-legislators project on GitHub, a public,
  regularly updated dataset of current members and their committee seats.
* Company industries: the SEC's own ticker list and each company's filing
  profile (sec.gov / data.sec.gov). The SEC asks for a User-Agent that names
  the tool and a contact address, and for no more than 10 requests a second.
* Daily closing prices: Stooq's CSV download, with SPY (an S&P 500 fund) as
  the market benchmark. Since March 2026 Stooq asks for a free API key. The
  key is read from the STOOQ_APIKEY environment variable (a GitHub Actions
  secret), never from the code. With no key, rule 5 is skipped and the page
  says so. A failure only turns rule 5 off for the week.

Safety
------
* Every download goes through sources.download: HTTPS only, and only to the
  hosts listed in ENRICH_HOSTS. Any other address is refused before a
  connection is made. Each download has a size cap and a timeout.
* Tickers are checked against a strict pattern before they go into a URL or
  a file name, so a strange ticker in a filing can't reach another page or
  write outside the cache folder.
* JSON is parsed with the standard json module (no code runs from data).
* The Stooq key never appears in a file name, a printed message or the page:
  errors are reported by type only, and cache files are named by ticker.
"""

import csv
import io
import json
import os
import re
import urllib.error
from datetime import date, datetime, timedelta

from .sources import UnsafeDataError, download

# Published on the project's gh-pages branch (its old theunitedstates.io address is gone).
LEGISLATORS_URL = ("https://raw.githubusercontent.com/unitedstates/congress-legislators/"
                   "gh-pages/legislators-current.json")
MEMBERSHIP_URL = ("https://raw.githubusercontent.com/unitedstates/congress-legislators/"
                  "gh-pages/committee-membership-current.json")
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_PROFILE_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
PRICES_URL = "https://stooq.com/q/d/l/?s={symbol}.us&i=d&d1={start:%Y%m%d}&d2={end:%Y%m%d}&apikey={key}"
PRICE_KEY_ENV = "STOOQ_APIKEY"

ENRICH_HOSTS = ("raw.githubusercontent.com", "www.sec.gov", "data.sec.gov", "stooq.com")
# The SEC asks for "Name email" and refuses requests that don't look like that.
SEC_USER_AGENT = "Alex Turner 185873162+azct-1@users.noreply.github.com"
MAX_BYTES = 20 * 1024 * 1024
MAX_TICKERS = 250                # a normal month has far fewer; stops a runaway job
TICKER = re.compile(r"^[A-Z]{1,5}([.-][A-Z]{1,2})?$")
FAILURES = (urllib.error.URLError, OSError, UnsafeDataError, ValueError, KeyError, TypeError)


def safe_ticker(ticker):
    """Return the ticker if it looks like a real U.S. ticker, else None.

    >>> safe_ticker("BRK.B"), safe_ticker("../etc"), safe_ticker("aapl")
    ('BRK.B', None, None)
    """
    return ticker if ticker and TICKER.match(ticker) else None


def why(error):
    """A short, safe description of a failure for the page: type and HTTP code only.

    Never includes the address, so a key in a URL can't leak into the page.
    """
    code = getattr(error, "code", None)
    return f"{type(error).__name__} {code}" if code else type(error).__name__


def _get(url, cache_path, user_agent=None, delay=0.2):
    kwargs = {"allowed_hosts": ENRICH_HOSTS, "delay": delay, "max_bytes": MAX_BYTES}
    if user_agent:
        kwargs["user_agent"] = user_agent
    return download(url, cache_path, **kwargs)


# ------------------------------------------------------------------ committees


def seats_by_district(legislators, membership):
    """Combine the two congress-legislators files into {"CA11": ["HSBA", ...]}.

    Only full committees count (4-letter IDs like HSBA), not subcommittees.
    At-large districts are stored under both "AK00" and "AKAL".

    >>> seats_by_district(
    ...     [{"id": {"bioguide": "X1"}, "terms": [{"type": "rep", "state": "ZZ", "district": 1}]}],
    ...     {"HSBA": [{"bioguide": "X1"}], "HSBA01": [{"bioguide": "X1"}]})
    {'ZZ01': ['HSBA']}
    """
    district_of = {}
    for person in legislators:
        term = person["terms"][-1]
        if term.get("type") != "rep":
            continue
        number = int(term.get("district", 0))
        keys = [f"{term['state']}{number:02d}"] + ([f"{term['state']}AL"] if number == 0 else [])
        district_of[person["id"]["bioguide"]] = keys
    seats = {}
    for committee, members in membership.items():
        if len(committee) != 4:
            continue
        for member in members:
            for key in district_of.get(member.get("bioguide"), []):
                seats.setdefault(key, []).append(committee)
    return seats


def load_committees(cache_dir):
    try:
        legislators = json.loads(_get(LEGISLATORS_URL, os.path.join(cache_dir, "legislators.json")))
        membership = json.loads(_get(MEMBERSHIP_URL, os.path.join(cache_dir, "membership.json")))
        seats = seats_by_district(legislators, membership)
        return seats, f"Committee rosters loaded for {len(seats)} districts."
    except FAILURES as error:
        return {}, f"Committee rosters were unavailable this week, so rule 4 was skipped ({why(error)})."


# ------------------------------------------------------------------ industries


def load_industries(tickers, cache_dir):
    tickers = sorted({t for t in tickers if safe_ticker(t)})[:MAX_TICKERS]
    try:
        listing = json.loads(_get(SEC_TICKERS_URL, os.path.join(cache_dir, "sec_tickers.json"),
                                  SEC_USER_AGENT))
        cik_of = {row["ticker"].upper(): int(row["cik_str"]) for row in listing.values()}
    except FAILURES as error:
        return {}, f"SEC industry codes were unavailable this week, so rule 4 was skipped ({why(error)})."

    industries = {}
    for ticker in tickers:
        cik = cik_of.get(ticker.replace(".", "-")) or cik_of.get(ticker)
        if not cik:
            continue                      # funds, bonds and foreign listings often have none
        try:
            profile = json.loads(_get(SEC_PROFILE_URL.format(cik=cik),
                                      os.path.join(cache_dir, "sec", f"{cik}.json"),
                                      SEC_USER_AGENT, delay=0.15))
            if str(profile.get("sic", "")).isdigit():
                industries[ticker] = (int(profile["sic"]), profile.get("sicDescription", ""))
        except FAILURES:
            continue
    return industries, f"SEC industry codes found for {len(industries)} of {len(tickers)} tickers."


# ------------------------------------------------------------------ prices


def parse_price_csv(text):
    """Stooq CSV -> sorted [(date, close)]. Anything that isn't price data -> [].

    >>> parse_price_csv("Date,Open,High,Low,Close,Volume\\n2026-01-02,1,1,1,10.5,100\\n")
    [(datetime.date(2026, 1, 2), 10.5)]
    >>> parse_price_csv("No data")
    []
    """
    if not text.startswith("Date,"):
        return []
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            rows.append((datetime.strptime(row["Date"], "%Y-%m-%d").date(), float(row["Close"])))
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(rows)


def load_prices(tickers, since, cache_dir, today=None, key=None):
    today = today or date.today()
    key = key if key is not None else os.environ.get(PRICE_KEY_ENV, "")
    if not re.match(r"^[A-Za-z0-9_-]{8,128}$", key or ""):
        return {}, ("Price checks need a free Stooq API key, which isn't set up yet, "
                    "so rule 5 was skipped.")
    start, stamp = since - timedelta(days=7), f"{today:%Y%m%d}"
    wanted = ["SPY"] + sorted({t for t in tickers if safe_ticker(t)} - {"SPY"})[:MAX_TICKERS]
    prices = {}
    for ticker in wanted:
        symbol = ticker.lower().replace(".", "-")
        try:
            text = _get(PRICES_URL.format(symbol=symbol, start=start, end=today, key=key),
                        os.path.join(cache_dir, "prices", f"{symbol}-{stamp}.csv"), delay=1.0)
            series = parse_price_csv(text.decode("utf-8", "replace"))
        except FAILURES:
            series = []
        if series:
            prices[ticker] = series
        elif ticker == "SPY":
            return {}, "Daily prices were unavailable this week, so rule 5 was skipped."
    return prices, f"Daily prices loaded for {len(prices) - 1} of {len(wanted) - 1} tickers."
