"""
Tests for the weekly web page (tracker/site.py) and the filing-speed numbers.
Invented data only, no internet:

    python -m pytest
"""

import base64
import hashlib
import os
import re
from datetime import date

from tracker.analysis import days_to_file, filing_speed
from tracker.parser import Trade, parse_trades
from tracker.site import HOW_TO_USE, _SCRIPT, build_site

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def sample_trades(filed="03/05/2025"):
    """The five invented sample trades, all filed on ``filed``."""
    with open(os.path.join(FIXTURES, "sample_ptr.txt"), encoding="utf-8") as handle:
        trades = parse_trades(handle.read(), "Hon. Jane Q. Example", "ZZ01", "20099999")
    for trade in trades:
        trade.filed_date = filed
    return trades


def make_trade(**changes):
    """One invented trade, with any field overridden."""
    fields = dict(member="Hon. Test Person", state_district="ZZ09", doc_id="20000001",
                  owner="Self", asset="Example Corp", ticker="EXC", asset_type="ST",
                  transaction="Purchase", trade_date="01/01/2025", notified_date="01/02/2025",
                  amount_range="$1,001 - $15,000", amount_low=1001, amount_high=15000,
                  filed_date="01/10/2025")
    fields.update(changes)
    return Trade(**fields)


# ---------------------------------------------------------------- filing speed


def test_days_to_file_counts_from_trade_to_filing():
    assert days_to_file(make_trade(trade_date="01/01/2025", filed_date="03/01/2025")) == 59
    assert days_to_file(make_trade(filed_date="")) is None


def test_filing_speed_buckets_and_late_count():
    trades = [make_trade(filed_date="01/10/2025"),     # 9 days
              make_trade(filed_date="02/10/2025"),     # 40 days
              make_trade(filed_date="03/01/2025"),     # 59 days: late
              make_trade(filed_date="")]               # no date: not counted
    speed = filing_speed(trades)
    assert (speed["within 30 days"], speed["31 to 45 days"], speed["late (over 45)"]) == (1, 1, 1)
    assert speed["counted"] == 3 and speed["median"] == 40


# ---------------------------------------------------------------- web page


def test_page_shows_how_to_text_tabs_and_the_data():
    page = build_site(sample_trades(), date(2025, 1, 1), date(2025, 3, 10), reports_read=1)
    assert HOW_TO_USE in page
    for tab in ("Overview", "Bought", "Sold", "Members", "Filing speed", "Latest"):
        assert f">{tab}</button>" in page
    assert "AAPL" in page and "NVDA" in page and "Hon. Jane Q. Example" in page
    assert "Monday, March 10, 2025" in page and "from 1 report." in page
    assert 'href="trades.csv"' in page


def test_late_filings_are_counted_on_the_page():
    # Sample trades happen Jan 14 to Mar 1, all filed Mar 5. Only Jan 14 is late
    # (50 days). Jan 20 is 44 days: on time, just under the limit.
    page = build_site(sample_trades(), date(2025, 1, 1), date(2025, 3, 10))
    assert "1 of 5" in page and "Longest gaps from trade to filing" in page
    # Never call a filing "late" outright: an amended report can re-list an on-time trade.
    assert "days late" not in page and "amended reports" in page


def test_page_escapes_values_from_filings():
    sneaky = make_trade(asset='<script>alert("x")</script>', ticker="",
                        member='Hon. <img src=x onerror=alert(1)>')
    page = build_site([sneaky], date(2025, 1, 1))
    assert "<script>alert" not in page and "<img src=x" not in page
    assert "&lt;script&gt;" in page


def test_only_the_pages_own_script_is_allowed():
    page = build_site(sample_trades(), date(2025, 1, 1))
    expected = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    assert f"script-src 'sha256-{expected}'" in page
    assert len(re.findall(r"<script", page)) == 1          # one script, the tab switcher


def test_empty_week_still_builds_a_page():
    page = build_site([], date(2025, 1, 1))
    assert "No trade reports were filed in this period." in page


# ---------------------------------------------------------------- command line helpers


def test_new_year_week_reads_both_years():
    from tracker.__main__ import years_to_read
    assert years_to_read(date(2026, 11, 10), date(2026, 12, 10)) == [2026]
    assert years_to_read(date(2025, 12, 8), date(2026, 1, 7)) == [2025, 2026]
    assert years_to_read(date(2025, 12, 8), date(2026, 1, 7), year=2024) == [2024]


def test_filing_dates_are_written_the_same_way():
    from tracker.__main__ import normalize_date
    assert normalize_date("1/5/2026") == "01/05/2026"
    assert normalize_date("not a date") == "not a date"
