"""
Tests for the "worth a closer look" flags (tracker/flags.py), the outside-data
helpers (tracker/enrich.py) and the Flags tab. Invented data only, no internet:

    python -m pytest
"""

from datetime import date, timedelta

import pytest

from tracker import enrich
from tracker.flags import committee_overlap, excess_return, flag_trades
from tracker.parser import Trade
from tracker.site import FLAG_DISCLAIMER, build_site
from tracker.sources import UnsafeDataError


def make_trade(**changes):
    """One invented, ordinary trade (matches no rule) with any field overridden."""
    fields = dict(member="Hon. Test Person", state_district="ZZ01", doc_id="20000001",
                  owner="Self", asset="Example Corp", ticker="EXC", asset_type="ST",
                  transaction="Purchase", trade_date="03/02/2026", notified_date="03/03/2026",
                  amount_range="$1,001 - $15,000", amount_low=1001, amount_high=15000,
                  filed_date="03/20/2026")
    fields.update(changes)
    return Trade(**fields)


def codes(flagged):
    return [[r.code for r in f.reasons] for f in flagged]


def series(start, values, step=1):
    """Invented daily closes starting at ``start``."""
    return [(start + timedelta(days=i * step), v) for i, v in enumerate(values)]


# ---------------------------------------------------------------- rules


def test_ordinary_trade_is_not_flagged():
    assert flag_trades([make_trade()]) == []


def test_large_trade_rule_starts_at_250001():
    big = make_trade(amount_range="$250,001 - $500,000", amount_low=250001, amount_high=500000)
    just_under = make_trade(amount_range="$100,001 - $250,000", amount_low=100001, amount_high=250000)
    assert codes(flag_trades([big, just_under])) == [["large"]]


def test_options_rule():
    by_tag = make_trade(asset_type="OP")
    by_name = make_trade(asset="Example Corp call options", asset_type="")
    assert codes(flag_trades([by_tag, by_name])) == [["options"], ["options"]]


def test_cluster_needs_three_different_members_same_side_within_7_days():
    a = make_trade(member="Hon. A", trade_date="03/02/2026")
    b = make_trade(member="Hon. B", trade_date="03/05/2026")
    c = make_trade(member="Hon. C", trade_date="03/09/2026")
    seller = make_trade(member="Hon. D", transaction="Sale", trade_date="03/04/2026")
    flagged = flag_trades([a, b, c, seller])
    assert len(flagged) == 3 and all(f.trade.transaction == "Purchase" for f in flagged)
    assert "3 members bought EXC within 7 days" in flagged[0].reasons[0].text
    # One person trading three times is not a cluster.
    same_person = [make_trade(trade_date=d) for d in ("03/02/2026", "03/03/2026", "03/04/2026")]
    assert flag_trades(same_person) == []


def test_committee_rule_matches_by_district_and_industry():
    trade = make_trade(ticker="JPM", state_district="ZZ01")
    committees = {"ZZ01": ["HSBA", "HSAG"]}
    industries = {"JPM": ("Financials", "Diversified Banks")}
    assert committee_overlap(trade, committees, industries) == ["Financial Services"]
    reason = flag_trades([trade], committees, industries)[0].reasons[0]
    assert reason.code == "committee"
    assert "Financial Services" in reason.text and "Diversified Banks" in reason.text
    # Same trade, member not on a matching committee: no flag.
    assert flag_trades([trade], {"ZZ01": ["HSAG"]}, industries) == []


def test_excess_return_versus_the_market():
    start = date(2026, 3, 2)
    stock = series(start, [100, 130], step=30)        # +30%
    market = series(start, [100, 105], step=30)       # +5%
    assert excess_return(stock, market, start) == 25.0
    assert excess_return(stock[:1], market, start) is None   # 30 days not in the data yet


def test_price_rule_flags_buys_that_beat_and_sells_that_trailed():
    start = date(2026, 3, 2)
    market = series(start, [100, 100], step=30)
    prices = {"SPY": market, "UP": series(start, [50, 60], step=30), "DOWN": series(start, [50, 40], step=30)}
    buy_up = make_trade(ticker="UP")
    sell_down = make_trade(ticker="DOWN", transaction="Sale")
    buy_down = make_trade(ticker="DOWN")
    flagged = flag_trades([buy_up, sell_down, buy_down], prices=prices)
    texts = [f.reasons[0].text for f in flagged]
    assert len(flagged) == 2
    assert "UP beat the S&P 500 by 20 points in the 30 days after buying" in texts
    assert "DOWN trailed the S&P 500 by 20 points in the 30 days after selling" in texts


def test_same_rules_for_every_member():
    """Flags never depend on who the member is: swapping names changes nothing."""
    big = dict(amount_range="$1,000,001 - $5,000,000", amount_low=1000001, amount_high=5000000,
               asset_type="OP")
    one = flag_trades([make_trade(member="Hon. Alpha", **big)])
    two = flag_trades([make_trade(member="Hon. Beta", state_district="QQ09", **big)])
    assert codes(one) == codes(two) == [["large", "options"]]


def test_most_reasons_listed_first():
    big_option = make_trade(amount_range="$250,001 - $500,000", amount_low=250001,
                            amount_high=500000, asset_type="OP")
    option = make_trade(asset_type="OP")
    assert codes(flag_trades([option, big_option])) == [["large", "options"], ["options"]]


# ---------------------------------------------------------------- outside data


def test_enrich_refuses_other_hosts_and_bad_tickers(tmp_path):
    with pytest.raises(UnsafeDataError):
        enrich._get("https://evil.example.com/x.json", str(tmp_path / "x"))
    assert enrich.safe_ticker("../../etc") is None and enrich.safe_ticker("BRK.B") == "BRK.B"


def test_seats_by_district_counts_full_committees_only():
    legislators = [{"id": {"bioguide": "A1"}, "terms": [{"type": "rep", "state": "ZZ", "district": 1}]},
                   {"id": {"bioguide": "S1"}, "terms": [{"type": "sen", "state": "ZZ"}]},
                   {"id": {"bioguide": "AL"}, "terms": [{"type": "rep", "state": "QQ", "district": 0}]}]
    membership = {"HSBA": [{"bioguide": "A1"}, {"bioguide": "S1"}], "HSBA04": [{"bioguide": "A1"}],
                  "HSAG": [{"bioguide": "AL"}]}
    assert enrich.seats_by_district(legislators, membership) == {
        "ZZ01": ["HSBA"], "QQ00": ["HSAG"], "QQAL": ["HSAG"]}


def test_outside_data_failure_skips_the_rule_instead_of_crashing(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        raise OSError("no network")
    monkeypatch.setattr(enrich, "download", offline)
    seats, note = enrich.load_committees(str(tmp_path))
    prices, price_note = enrich.load_prices({"EXC"}, date(2026, 3, 1), str(tmp_path),
                                            key="test-key-123")
    assert seats == {} and "skipped" in note
    assert prices == {} and "skipped" in price_note


# ---------------------------------------------------------------- the page


def test_flags_tab_shows_disclaimer_reasons_and_owner():
    trade = make_trade(owner="Spouse", amount_range="$1,000,001 - $5,000,000",
                       amount_low=1000001, amount_high=5000000, asset_type="OP")
    page = build_site([trade], date(2026, 3, 1), date(2026, 4, 6), 1, 0,
                      flag_trades([trade]), ["Daily prices were unavailable this week, so rule 5 was skipped."])
    assert ">Flags (1)</button>" in page
    assert FLAG_DISCLAIMER in page
    assert "Large trade ($250,001 or more)" in page and "$1,000,001 - $5,000,000" in page
    assert "Options trade" in page
    assert "Spouse trade" in page and "rule 5 was skipped" in page
    assert "insider" not in page.lower()          # never labels anyone


def test_flag_reasons_are_escaped():
    trade = make_trade(asset='<img src=x onerror=alert(1)> option', ticker="")
    page = build_site([trade], date(2026, 3, 1), flagged=flag_trades([trade]))
    assert "<img src=x" not in page and "&lt;img" in page


def test_no_flags_tab_when_flags_not_run():
    assert "Flags (" not in build_site([make_trade()], date(2026, 3, 1))


def test_price_rule_is_skipped_without_a_key(tmp_path, monkeypatch):
    monkeypatch.delenv(enrich.PRICE_KEY_ENV, raising=False)
    prices, note = enrich.load_prices({"EXC"}, date(2026, 3, 1), str(tmp_path))
    assert prices == {} and "API key" in note and "skipped" in note


def test_redirects_to_other_sites_are_refused():
    import urllib.request
    from tracker.sources import _CheckedRedirects
    handler = _CheckedRedirects(("www.sec.gov",))
    request = urllib.request.Request("https://www.sec.gov/files/company_tickers.json")
    with pytest.raises(UnsafeDataError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example.com/x")


def test_committee_mapping_by_sector_and_sub_industry():
    lmt = make_trade(ticker="LMT")
    nvda = make_trade(ticker="NVDA")
    industries = {"LMT": ("Industrials", "Aerospace & Defense"), "NVDA": ("Information Technology", "Semiconductors")}
    assert committee_overlap(lmt, {"ZZ01": ["HSAS", "HSAG"]}, industries) == ["Armed Services"]
    assert committee_overlap(nvda, {"ZZ01": ["HLIG"]}, industries) == ["Intelligence"]
    assert committee_overlap(nvda, {"ZZ01": ["HSAS"]}, industries) == []


def test_parse_industries_skips_bad_rows():
    text = ("Symbol,Security,GICS Sector,GICS Sub-Industry\n"
            "JPM,JPMorgan Chase,Financials,Diversified Banks\n"
            "../x,Bad,Financials,Diversified Banks\n"
            "BRK.B,Berkshire Hathaway,Financials,Multi-Sector Holdings\n")
    assert enrich.parse_industries(text) == {"JPM": ("Financials", "Diversified Banks"),
                                             "BRK.B": ("Financials", "Multi-Sector Holdings")}
