"""
flags.py - mark trades that are worth a closer look, and say exactly why.

    flag_trades(trades, committees=None, industries=None, prices=None)
        -> [Flagged(trade, reasons), ...]   most reasons first

A flag is NOT a finding of wrongdoing. Disclosures show what was traded and
when; they cannot show whether anyone had private information. A flag only
means a trade matches one of the patterns below, which researchers and
journalists commonly use to decide where to look. The web page says this next
to every flag.

The same rules run on every member's trades, whatever their party or name.
Nothing in this file looks at who the member is.

The five rules (each one becomes a plain-English reason on the page)
-------------------------------------------------------------------
1. LARGE       Reported amount of $250,001 or more.
2. OPTIONS     An options trade (calls or puts). Options pay off more when
               the timing is right, so they get a second look.
3. CLUSTER     3 or more different members made the same kind of trade
               (buy or sell) in the same stock within 7 days.
4. COMMITTEE   The member sits on a House committee that oversees the
               company's industry (industry from the S&P 500 company list,
               so this covers S&P 500 companies and the match is approximate).
5. PRICE MOVE  In the 30 days after the trade, the stock beat the S&P 500 by
               10 points or more after a purchase, or trailed it by 10
               points or more after a sale.

Rules 4 and 5 need outside data (tracker/enrich.py). When that data could not
be downloaded, those rules are simply skipped and the page says so.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .analysis import parse_date

LARGE_TRADE = 250_001          # the start of the $250,001 to $500,000 range
CLUSTER_MEMBERS = 3
CLUSTER_DAYS = 7
PRICE_WINDOW_DAYS = 30
PRICE_MOVE_POINTS = 10.0       # percentage points versus the S&P 500

# House committees and the industries they oversee, using the official sector
# and sub-industry names (GICS) from the S&P 500 company list. Committee IDs
# are the official ones used by the Clerk and congress-legislators. This is an
# approximation of each committee's jurisdiction, and the page says so.
#   committee id: (name, whole sectors, single sub-industries)
COMMITTEE_INDUSTRIES = {
    "HSBA": ("Financial Services", {"Financials", "Real Estate"}, set()),
    "HSIF": ("Energy and Commerce", {"Energy", "Health Care", "Utilities"},
             {"Integrated Telecommunication Services", "Wireless Telecommunication Services",
              "Cable & Satellite", "Broadcasting", "Automobile Manufacturers"}),
    "HSAS": ("Armed Services", set(), {"Aerospace & Defense"}),
    "HSAG": ("Agriculture", set(), {"Agricultural Products & Services", "Fertilizers & Agricultural Chemicals",
                                    "Packaged Foods & Meats", "Agricultural & Farm Machinery",
                                    "Food Distributors", "Tobacco"}),
    "HSPW": ("Transportation and Infrastructure", set(),
             {"Passenger Airlines", "Air Freight & Logistics", "Cargo Ground Transportation",
              "Passenger Ground Transportation", "Rail Transportation", "Construction & Engineering",
              "Construction Machinery & Heavy Transportation Equipment", "Construction Materials",
              "Water Utilities", "Hotels, Resorts & Cruise Lines"}),
    "HSII": ("Natural Resources", set(), {"Oil & Gas Exploration & Production", "Integrated Oil & Gas",
                                          "Copper", "Gold", "Steel", "Timber REITs"}),
    "HSSY": ("Science, Space, and Technology", {"Information Technology"}, {"Aerospace & Defense"}),
    "HLIG": ("Intelligence", {"Information Technology"}, {"Aerospace & Defense", "Interactive Media & Services"}),
    "HSHM": ("Homeland Security", set(), {"Aerospace & Defense", "Systems Software", "Passenger Airlines"}),
    "HSWM": ("Ways and Means", set(), {"Managed Health Care", "Health Care Services", "Health Care Facilities",
                                       "Life & Health Insurance"}),
    "HSJU": ("Judiciary", set(), {"Interactive Media & Services", "Broadline Retail"}),
    "HSED": ("Education and Workforce", set(), {"Human Resource & Employment Services"}),
}


@dataclass
class Reason:
    """One rule a trade matched. ``code`` is for tests and CSS; ``text`` is shown."""
    code: str
    text: str


@dataclass
class Flagged:
    trade: object
    reasons: list = field(default_factory=list)


def direction(trade):
    """'buy', 'sell' or '' (exchanges and anything unclear are left out)."""
    if trade.transaction == "Purchase":
        return "buy"
    if trade.transaction in ("Sale", "Partial sale"):
        return "sell"
    return ""


def is_option(trade):
    """True for options trades: asset type [OP], or the word option in the asset."""
    return trade.asset_type == "OP" or "option" in trade.asset.lower()


def committee_overlap(trade, committees, industries):
    """Names of the member's committees that oversee this company's industry.

    ``committees`` maps "CA11" -> ["HSBA", ...]; ``industries`` maps a ticker to
    (sector, sub_industry), e.g. ("Financials", "Diversified Banks").

    >>> committee_overlap(type("T", (), {"state_district": "ZZ01", "ticker": "JPM"})(),
    ...                   {"ZZ01": ["HSBA"]}, {"JPM": ("Financials", "Diversified Banks")})
    ['Financial Services']
    """
    if not trade.ticker or trade.ticker not in industries:
        return []
    sector, sub_industry = industries[trade.ticker]
    names = []
    for committee in committees.get(trade.state_district, []):
        name, sectors, subs = COMMITTEE_INDUSTRIES.get(committee, ("", set(), set()))
        if sector in sectors or sub_industry in subs:
            names.append(name)
    return names


def excess_return(series, benchmark, start, days=PRICE_WINDOW_DAYS):
    """Stock return minus S&P 500 return, in percentage points, over ``days``.

    ``series`` and ``benchmark`` are sorted lists of (date, close). Uses the
    first close on or after ``start`` and on or after ``start + days``.
    Returns None when either window isn't fully in the data yet.
    """
    def close_on_or_after(rows, day):
        for row_day, close in rows:
            if row_day >= day:
                return close
        return None

    end = start + timedelta(days=days)
    values = [close_on_or_after(rows, d) for rows in (series, benchmark) for d in (start, end)]
    if None in values or 0 in (values[0], values[2]):
        return None
    stock = (values[1] / values[0] - 1) * 100
    market = (values[3] / values[2] - 1) * 100
    return round(stock - market, 1)


def _cluster_reasons(trades):
    """Map id(trade) -> Reason for trades in a same-stock, same-direction cluster."""
    groups = defaultdict(list)
    for trade in trades:
        when = parse_date(trade.trade_date)
        if trade.ticker and direction(trade) and when:
            groups[(trade.ticker, direction(trade))].append((when, trade))

    found = {}
    for (ticker, side), rows in groups.items():
        rows.sort(key=lambda r: r[0])
        for when, trade in rows:
            nearby = {t.member for d, t in rows if abs((d - when).days) <= CLUSTER_DAYS}
            if len(nearby) >= CLUSTER_MEMBERS:
                verb = "bought" if side == "buy" else "sold"
                found[id(trade)] = Reason(
                    "cluster", f"{len(nearby)} members {verb} {ticker} within {CLUSTER_DAYS} days")
    return found


def flag_trades(trades, committees=None, industries=None, prices=None, today=None):
    """Return the trades that match at least one rule, most reasons first.

    ``committees``, ``industries`` and ``prices`` come from tracker/enrich.py and
    may be None, in which case those rules are skipped.
    ``prices`` maps ticker -> sorted [(date, close)], with "SPY" as the market.
    """
    clusters = _cluster_reasons(trades)
    benchmark = (prices or {}).get("SPY")
    flagged = []
    for trade in trades:
        reasons = []
        if trade.amount_low >= LARGE_TRADE:
            reasons.append(Reason("large", "Large trade ($250,001 or more)"))
        if is_option(trade):
            reasons.append(Reason("options", "Options trade"))
        if id(trade) in clusters:
            reasons.append(clusters[id(trade)])
        if committees and industries:
            names = committee_overlap(trade, committees, industries)
            if names:
                industry = industries[trade.ticker][1]
                reasons.append(Reason("committee", f"On {' and '.join(names)}, which oversees "
                                                   f"{trade.ticker}'s industry ({industry})"))
        when = parse_date(trade.trade_date)
        if prices and benchmark and trade.ticker in prices and when and direction(trade):
            move = excess_return(prices[trade.ticker], benchmark, when)
            side = direction(trade)
            if move is not None and ((side == "buy" and move >= PRICE_MOVE_POINTS)
                                     or (side == "sell" and move <= -PRICE_MOVE_POINTS)):
                verb = "beat" if move > 0 else "trailed"
                after = "buying" if side == "buy" else "selling"
                reasons.append(Reason("price", f"{trade.ticker} {verb} the S&P 500 by {abs(move):g} "
                                               f"points in the {PRICE_WINDOW_DAYS} days after {after}"))
        if reasons:
            flagged.append(Flagged(trade, reasons))
    flagged.sort(key=lambda f: (len(f.reasons), f.trade.amount_low,
                                parse_date(f.trade.trade_date) or date.min), reverse=True)
    return flagged


def flags_csv_rows(flagged):
    """Rows for flags.csv: the trade plus its reasons joined with ' | '."""
    for item in flagged:
        row = item.trade.as_row()
        row["reasons"] = " | ".join(r.text for r in item.reasons)
        yield row

