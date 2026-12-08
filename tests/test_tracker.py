"""
Tests for the tracker. They use invented sample data only and never touch the
internet, so they run anywhere:

    python -m pytest
"""

import io
import os
import zipfile
from datetime import date

import pytest

from tracker.__main__ import pick_filings
from tracker.analysis import days_to_disclose, markdown_report, most_active_members, top_tickers
from tracker.parser import is_fragment, parse_trades
from tracker.sources import (Filing, UnsafeDataError, check_url, download, load_index,
                             parse_index)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

SAMPLE_INDEX = b"""<?xml version="1.0" encoding="utf-8"?>
<FinancialDisclosure>
  <Member><Prefix>Hon.</Prefix><Last>Example</Last><First>Jane Q.</First><Suffix />
    <FilingType>P</FilingType><StateDst>ZZ01</StateDst><Year>2025</Year>
    <FilingDate>3/5/2025</FilingDate><DocID>20099999</DocID></Member>
  <Member><Prefix>Hon.</Prefix><Last>Sample</Last><First>John</First><Suffix>Jr.</Suffix>
    <FilingType>O</FilingType><StateDst>ZZ02</StateDst><Year>2025</Year>
    <FilingDate>5/15/2025</FilingDate><DocID>10099998</DocID></Member>
  <Member><Prefix>Hon.</Prefix><Last>Paper</Last><First>Pat</First><Suffix />
    <FilingType>P</FilingType><StateDst>ZZ03</StateDst><Year>2025</Year>
    <FilingDate>2/1/2025</FilingDate><DocID>8220001</DocID></Member>
</FinancialDisclosure>"""


def sample_trades():
    with open(os.path.join(FIXTURES, "sample_ptr.txt"), encoding="utf-8") as handle:
        return parse_trades(handle.read(), "Hon. Jane Q. Example", "ZZ01", "20099999")


# ---------------------------------------------------------------- index


def test_parse_index_reads_names_and_types():
    filings = parse_index(SAMPLE_INDEX)
    assert [f.name for f in filings] == ["Hon. Jane Q. Example", "Hon. John Sample Jr.",
                                         "Hon. Pat Paper"]
    assert [f.is_trade_report for f in filings] == [True, False, True]
    assert filings[0].pdf_url.endswith("/ptr-pdfs/2025/20099999.pdf")
    assert filings[2].is_paper_filing


def test_load_index_reads_the_cached_zip(tmp_path):
    # A zip already in the cache folder is used instead of downloading.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("2025FD.xml", SAMPLE_INDEX)
    (tmp_path / "2025FD.zip").write_bytes(buffer.getvalue())
    assert len(load_index(2025, str(tmp_path))) == 3


def test_pick_filings_filters_by_date_member_and_type():
    filings = parse_index(SAMPLE_INDEX)
    assert [f.doc_id for f in pick_filings(filings, date(2025, 1, 1))] == ["20099999", "8220001"]
    assert pick_filings(filings, date(2025, 1, 1), member="example")[0].doc_id == "20099999"
    assert pick_filings(filings, date(2025, 4, 1)) == []


# ---------------------------------------------------------------- PTR parsing


def test_parse_every_row_of_the_sample_report():
    trades = sample_trades()
    assert [(t.ticker, t.transaction, t.owner) for t in trades] == [
        ("AAPL", "Purchase", "Spouse"),
        ("NVDA", "Partial sale", "Self"),       # ticker wrapped onto the next line
        ("GOOGL", "Purchase", "Joint"),         # amount split across two lines
        ("", "Sale", "Self"),                   # a bond: no ticker
        ("EXMF", "Exchange", "Self"),           # "Over $50,000,000"
    ]


def test_wrapped_amount_is_rejoined():
    googl = sample_trades()[2]
    assert googl.amount_range == "$500,001 - $1,000,000"
    assert (googl.amount_low, googl.amount_high) == (500001, 1000000)
    assert googl.asset_type == "OP"


def test_detail_lines_do_not_leak_into_asset_names():
    names = [t.asset for t in sample_trades()]
    assert names[0] == "Apple Inc. - Common Stock"
    assert not any("Bought" in n or "Brokerage" in n for n in names)


def test_asset_name_that_starts_on_the_line_above():
    text = ("$200?\nSP Vanguard Total Stock Market Index Fund ETF\n"
            "Shares (VTI) [EF] P 04/01/2025 04/02/2025 $1,001 - $15,000\n")
    trade = parse_trades(text)[0]
    assert trade.asset == "Vanguard Total Stock Market Index Fund ETF Shares"
    assert (trade.ticker, trade.owner) == ("VTI", "Spouse")


def test_is_fragment():
    assert is_fragment("(NVDA) [ST]")
    assert is_fragment("(GOOGL) [OP] $1,000,000")
    assert not is_fragment("Microsoft Corporation")


# ---------------------------------------------------------------- analysis


def test_top_tickers_and_members():
    trades = sample_trades()
    assert top_tickers(trades, "Purchase")[0][0] in ("AAPL", "GOOGL")
    assert {t for t, *_ in top_tickers(trades, "Sale")} == {"NVDA"}   # partial sale counts
    assert most_active_members(trades)[0][:2] == ("Hon. Jane Q. Example", 5)


def test_days_to_disclose():
    assert days_to_disclose(sample_trades()[2]) == 7


def test_report_mentions_estimates_and_handles_no_trades():
    report = markdown_report(sample_trades(), "Test")
    assert "## Most bought" in report and "estimates" in report
    assert "No trades found" in markdown_report([], "Empty")


def test_filing_without_text_is_paper():
    assert Filing("8220001", "x", "ZZ01", "P", "1/1/2025", 2025).is_paper_filing
    assert not Filing("20099999", "x", "ZZ01", "P", "1/1/2025", 2025).is_paper_filing


# ---------------------------------------------------------------- safety

@pytest.mark.parametrize("url", [
    "http://disclosures-clerk.house.gov/public_disc/x.zip",      # not HTTPS
    "https://evil.example.com/public_disc/x.zip",                # wrong host
    "https://disclosures-clerk.house.gov.evil.com/x.zip",        # look-alike host
    "file:///etc/passwd",                                        # local file
])
def test_only_the_official_https_site_is_allowed(url):
    with pytest.raises(UnsafeDataError):
        check_url(url)


def test_download_refuses_other_sites_even_with_a_cached_file(tmp_path):
    cached = tmp_path / "x.zip"
    cached.write_bytes(b"cached")
    with pytest.raises(UnsafeDataError):
        download("https://evil.example.com/x.zip", str(cached))


def test_tampered_doc_ids_are_dropped_from_the_index():
    tampered = SAMPLE_INDEX.replace(b"<DocID>20099999</DocID>",
                                    b"<DocID>../../../evil</DocID>")
    assert [f.doc_id for f in parse_index(tampered)] == ["10099998", "8220001"]


def test_pdf_url_refuses_a_bad_doc_id():
    with pytest.raises(UnsafeDataError):
        Filing("../evil", "x", "ZZ01", "P", "1/1/2025", 2025).pdf_url


def test_xml_bomb_in_the_index_is_refused():
    from defusedxml import DefusedXmlException
    bomb = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">'
            b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><d>&b;</d>')
    with pytest.raises(DefusedXmlException):
        parse_index(bomb)
