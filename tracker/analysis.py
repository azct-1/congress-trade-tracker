"""
analysis.py - turn a list of trades into the numbers worth looking at.

Because the law only requires a dollar *range* for each trade, every dollar
figure here is an estimate built from the midpoint of the range. The report
says so, so nobody mistakes it for exact amounts.
"""

import csv
from collections import Counter, defaultdict
from datetime import datetime

from .parser import Trade


def midpoint(trade):
    """Estimated dollar size of a trade: the middle of its reported range."""
    return (trade.amount_low + trade.amount_high) // 2


def parse_date(text):
    """'01/14/2025' -> date(2025, 1, 14); None if the text isn't a date."""
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def days_to_disclose(trade):
    """How many days passed between the trade and the member being notified.
    (The STOCK Act gives 30 days from notification, 45 from the trade, to file.)"""
    traded, notified = parse_date(trade.trade_date), parse_date(trade.notified_date)
    return (notified - traded).days if traded and notified else None


LATE_AFTER_DAYS = 45   # the STOCK Act's outer limit: file within 45 days of the trade


def days_to_file(trade):
    """How many days passed between the trade and the report being filed.

    Filed more than ``LATE_AFTER_DAYS`` after the trade means the report was late.
    Returns None when either date is missing.
    """
    traded, filed = parse_date(trade.trade_date), parse_date(trade.filed_date)
    return (filed - traded).days if traded and filed else None


def filing_speed(trades):
    """Group trades by how fast they were reported.

    Returns a dict: {"within 30 days": n, "31 to 45 days": n, "late (over 45)": n,
    "median": days or None, "counted": n}. Trades with no filing date are left out.
    """
    days = sorted(d for d in (days_to_file(t) for t in trades) if d is not None)
    return {
        "within 30 days": sum(d <= 30 for d in days),
        "31 to 45 days": sum(30 < d <= LATE_AFTER_DAYS for d in days),
        "late (over 45)": sum(d > LATE_AFTER_DAYS for d in days),
        "median": days[len(days) // 2] if days else None,
        "counted": len(days),
    }


def top_tickers(trades, transaction="Purchase", limit=10):
    """The tickers with the most trades of one kind.

    Returns a list of (ticker, number of trades, number of different members,
    estimated dollars), biggest first.
    """
    counts = Counter()
    members = defaultdict(set)
    dollars = Counter()
    for trade in trades:
        # "Sale" also matches "Partial sale"; "Purchase" matches only purchases.
        if trade.ticker and transaction.lower() in trade.transaction.lower():
            counts[trade.ticker] += 1
            members[trade.ticker].add(trade.member)
            dollars[trade.ticker] += midpoint(trade)
    return [(ticker, count, len(members[ticker]), dollars[ticker])
            for ticker, count in counts.most_common(limit)]


def most_active_members(trades, limit=10):
    """Members with the most reported trades: (member, trades, estimated dollars)."""
    counts, dollars = Counter(), Counter()
    for trade in trades:
        counts[trade.member] += 1
        dollars[trade.member] += midpoint(trade)
    return [(member, count, dollars[member]) for member, count in counts.most_common(limit)]


def save_csv(trades, path):
    """Write every trade to a CSV file, one row per trade."""
    fields = list(Trade.__dataclass_fields__)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for trade in trades:
            writer.writerow(trade.as_row())


def _money(value):
    """12345 -> '$12K', 2500000 -> '$2.5M' for compact tables."""
    if value >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"${value / 1_000:.0f}K"
    return f"${value}"


def markdown_report(trades, title, skipped=0):
    """Build a short Markdown report: totals, top buys, top sells, most active
    members and the latest trades."""
    lines = [f"# {title}", ""]
    if not trades:
        return "\n".join(lines + ["No trades found for these filters."])

    lag = [d for d in (days_to_disclose(t) for t in trades) if d is not None]
    lines.append(f"- **{len(trades)}** trades from **{len({t.member for t in trades})}** members")
    if lag:
        lines.append(f"- Median days from trade to notification: **{sorted(lag)[len(lag) // 2]}**")
    if skipped:
        lines.append(f"- Paper filings skipped (scanned images, no text): **{skipped}**")
    lines += ["- Dollar figures are estimates from the middle of each reported range.", ""]
    for heading, kind in (("Most bought", "Purchase"), ("Most sold", "Sale")):
        lines += [f"## {heading}", "", "| Ticker | Trades | Members | Est. $ |", "|---|---|---|---|"]
        lines += [f"| {t} | {n} | {m} | {_money(d)} |" for t, n, m, d in top_tickers(trades, kind)]
        lines.append("")

    lines += ["## Most active members", "", "| Member | Trades | Est. $ |", "|---|---|---|"]
    lines += [f"| {m} | {n} | {_money(d)} |" for m, n, d in most_active_members(trades)]
    lines += ["", "## Latest trades", "",
              "| Date | Member | Ticker | Type | Amount |", "|---|---|---|---|---|"]
    latest = sorted(trades, key=lambda t: parse_date(t.trade_date) or datetime.min.date(),
                    reverse=True)[:15]
    lines += [f"| {t.trade_date} | {t.member} | {t.ticker or t.asset[:30]} | "
              f"{t.transaction} | {t.amount_range} |" for t in latest]
    return "\n".join(lines) + "\n"
