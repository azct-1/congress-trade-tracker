"""
site.py - build the one-page public report that GitHub Pages serves.

    build_site(trades, since, generated_on, reports_read, skipped) -> HTML text

The weekly GitHub Actions job (.github/workflows/weekly-report.yml) runs the
tracker every Monday, calls this to write output/site/index.html, and publishes
that folder. Nobody has to run anything by hand.

The page has tabs (Overview, Bought, Sold, Members, Filing speed, Latest) so no
view needs a long scroll, and it works on a phone.

Safety notes:
* Every value that came from a PDF or the index (names, assets, tickers) is
  HTML-escaped before it goes on the page, so a strange filing can't inject code.
* The page loads no trackers or analytics. Its only outside requests are
  for fonts from Google Fonts.
* A Content-Security-Policy tag allows only this page's own tab script (by its
  exact hash), its own styles and those fonts. Anything else is blocked.
* The page has no forms, no accounts and no cookies.
"""

import base64
import hashlib
import html
from datetime import date

from .analysis import (LATE_AFTER_DAYS, _money, days_to_file, filing_speed,
                       most_active_members, parse_date, top_tickers)

REPO_URL = "https://github.com/azct-1/congress-trade-tracker"
SOURCE_URL = "https://disclosures-clerk.house.gov/FinancialDisclosure"
HOW_TO_USE = (
    "This page updates itself every Monday from official U.S. House disclosures. "
    "Use the tabs to see the most bought and sold tickers, the most active members, "
    "and how long trades took to be reported. The Flags tab marks trades worth a closer look "
    "and says exactly why."
)

# The tab script. Its SHA-256 hash goes in the Content-Security-Policy, so the
# browser runs this exact script and nothing else.
_SCRIPT = """
document.documentElement.classList.add("js");
const tabs = [...document.querySelectorAll('[role="tab"]')];
function show(tab) {
  for (const t of tabs) {
    const on = t === tab;
    t.setAttribute("aria-selected", on);
    t.tabIndex = on ? 0 : -1;
    document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
  }
}
tabs.forEach((tab, i) => {
  tab.addEventListener("click", () => show(tab));
  tab.addEventListener("keydown", (e) => {
    const step = {ArrowRight: 1, ArrowLeft: -1}[e.key];
    if (!step) return;
    const next = tabs[(i + step + tabs.length) % tabs.length];
    show(next); next.focus();
  });
});
show(tabs[0]);
""".strip()

_CSS = """
:root{--paper:#f7f5f0;--card:#fffdf8;--ink:#17202a;--muted:#55606b;--rule:#dcd7cc;
--accent:#1f3b63;--accent-ink:#fff;--buy:#1e6b47;--sell:#a63d2f;--late:#a63d2f;--bar:#e7e2d6}
@media (prefers-color-scheme:dark){:root{--paper:#13171c;--card:#1b2128;--ink:#ecebe6;
--muted:#a9b1ba;--rule:#2e3640;--accent:#8fb3e8;--accent-ink:#0e1624;--buy:#6fcf9c;
--sell:#f0907f;--late:#f0907f;--bar:#2a323c}}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.5 "Public Sans",system-ui,sans-serif}
main{max-width:880px;margin:0 auto;padding:32px 16px 48px}
h1{font-size:clamp(28px,5vw,40px);line-height:1.1;margin:0 0 8px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 24px}
.howto{background:var(--card);border-left:4px solid var(--accent);padding:12px 16px;margin:0 0 24px}
.howto b{color:var(--accent)}
.tabs{display:flex;gap:4px;overflow-x:auto;border-bottom:1px solid var(--rule);margin:0 0 24px;
scrollbar-width:none}
.tabs button{font:600 15px "Public Sans",system-ui,sans-serif;color:var(--muted);background:none;
border:0;border-bottom:3px solid transparent;padding:12px 12px 9px;cursor:pointer;white-space:nowrap}
.tabs button:hover{color:var(--ink);background:var(--bar)}
.tabs button:active{transform:translateY(1px)}
.tabs button[aria-selected=true]{color:var(--ink);border-bottom-color:var(--accent)}
button:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
html:not(.js) .tabs{display:none}
section h2{font-size:20px;margin:0 0 4px}
section .note{color:var(--muted);font-size:14px;margin:0 0 16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:0 0 24px}
.stat{background:var(--card);padding:16px;border-radius:4px}
.stat .n{font:600 32px/1.1 "IBM Plex Mono",ui-monospace,monospace}
.stat .l{color:var(--muted);font-size:14px}
.stat.late .n{color:var(--late)}
.bars{list-style:none;margin:0;padding:0}
.bars li{display:grid;grid-template-columns:88px 1fr auto;gap:12px;align-items:center;
padding:8px 0;border-bottom:1px solid var(--rule)}
.bars .t{font:600 15px "IBM Plex Mono",ui-monospace,monospace}
.bars .track{height:12px;background:var(--bar);border-radius:2px;overflow:hidden}
.bars .fill{display:block;height:100%;background:var(--accent)}
.buy .fill{background:var(--buy)} .sell .fill{background:var(--sell)}
.bars .v{font:14px "IBM Plex Mono",ui-monospace,monospace;color:var(--muted);text-align:right;width:270px}
.member .t,.speed .t{font-family:"Public Sans",system-ui,sans-serif}
.member li,.speed li{grid-template-columns:200px 1fr auto}
.speed .v{width:110px}
.speed li:last-child .fill{background:var(--late)}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:var(--muted);font-weight:600;border-bottom:1px solid var(--rule);padding:8px 8px 8px 0}
td{border-bottom:1px solid var(--rule);padding:8px 8px 8px 0;vertical-align:top}
td.mono{font-family:"IBM Plex Mono",ui-monospace,monospace;white-space:nowrap}
.scroll{overflow-x:auto}
.P{color:var(--buy);font-weight:600} .S{color:var(--sell);font-weight:600}
.empty{background:var(--card);padding:24px;color:var(--muted)}
.why{display:flex;flex-wrap:wrap;gap:4px}
.why span{font-size:13px;background:var(--bar);border-radius:4px;padding:2px 8px}
.owner{color:var(--muted);font-size:13px;font-weight:400}
.flags{list-style:none;margin:0 0 12px;padding:0}
.flags li{padding:12px 0;border-bottom:1px solid var(--rule)}
.flags .who{font-weight:600}
.flags .what{color:var(--muted);font-size:14px;margin:2px 0 8px}
.flags .what b{color:var(--ink)}
.mono{font-family:"IBM Plex Mono",ui-monospace,monospace}
.note a{color:var(--accent)}
.rules{margin:0 0 16px;padding-left:20px;color:var(--muted);font-size:14px}
.rules li{margin:2px 0}
footer{margin-top:48px;padding-top:16px;border-top:1px solid var(--rule);color:var(--muted);font-size:14px}
footer a,.sub a{color:var(--accent)}
@media (max-width:520px){.stat{padding:12px}.stat .n{font-size:26px}
.bars li,.member li,.speed li{grid-template-columns:72px 1fr;gap:4px 12px}
.member li,.speed li{grid-template-columns:1fr}
.bars .v{grid-column:1/-1;text-align:left;width:auto}}
""".strip()

_FONTS = ("https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600"
          "&family=Public+Sans:wght@400;600;700&display=swap")


def _e(value):
    """HTML-escape any value for safe display."""
    return html.escape(str(value), quote=True)


def _bars(rows, css_class, empty_text):
    """A list of horizontal bars. ``rows`` = [(label, size, right-hand text)]."""
    if not rows:
        return f'<p class="empty">{_e(empty_text)}</p>'
    biggest = max(size for _, size, _ in rows) or 1
    items = "".join(
        f'<li><span class="t">{_e(label)}</span>'
        f'<span class="track"><span class="fill" style="width:{max(2, round(100 * size / biggest))}%">'
        f'</span></span><span class="v">{_e(text)}</span></li>'
        for label, size, text in rows)
    return f'<ul class="bars {css_class}">{items}</ul>'


def _ticker_rows(trades, kind):
    rows = []
    for ticker, count, members, dollars in top_tickers(trades, kind, limit=10):
        people = f"{members} member{'s' if members != 1 else ''}"
        rows.append((ticker, count, f"{count} trade{'s' if count != 1 else ''} · {people} · ~{_money(dollars)}"))
    return rows


def _panel(key, title, note, body):
    return (f'<section id="p-{key}" role="tabpanel" aria-labelledby="t-{key}">'
            f"<h2>{_e(title)}</h2><p class=\"note\">{_e(note)}</p>{body}</section>")


# Shown above the Flags table, word for word, so readers know what a flag is.
FLAG_DISCLAIMER = ("A flag means a trade matches a pattern worth a closer look. It is not evidence of "
                   "wrongdoing: disclosures show what was traded and when, not what anyone knew. "
                   "The same rules apply to every member.")
FLAG_RULES = [
    "Large: a reported amount of $250,001 or more.",
    "Options: calls or puts, which pay off more when the timing is right.",
    "Cluster: 3 or more members made the same kind of trade in the same stock within 7 days.",
    "Committee: the member sits on a House committee that oversees the company's industry "
    "(matched by industry for S&P 500 companies, so approximate).",
    "Price move: in the 30 days after the trade, the stock beat the S&P 500 by 10 points or more "
    "after a purchase, or trailed it by 10 points or more after a sale.",
]


def _flags_panel(flagged, notes):
    rules = "<ul class=\"rules\">" + "".join(f"<li>{_e(r)}</li>" for r in FLAG_RULES) + "</ul>"
    data_notes = ("<ul class=\"rules\">" + "".join(f"<li>{_e(n)}</li>" for n in notes) + "</ul>") if notes else ""
    if not flagged:
        return rules + data_notes + '<p class="empty">No trades matched a flag rule in this period.</p>'
    cards = []
    for item in flagged[:50]:
        t = item.trade
        owner = "" if t.owner in ("", "Self") else f' <span class="owner">{_e(t.owner)} trade</span>'
        why = "".join(f"<span>{_e(r.text)}</span>" for r in item.reasons)
        cards.append(f'<li><div class="who">{_e(t.member)}{owner}</div>'
                     f'<div class="what"><b class="mono">{_e(t.ticker or t.asset[:28])}</b> · '
                     f'<span class="{_e(t.transaction[:1])}">{_e(t.transaction)}</span> · '
                     f'<span class="mono">{_e(t.amount_range)}</span> · traded {_e(t.trade_date)}</div>'
                     f'<div class="why">{why}</div></li>')
    more = (f'<p class="note">Showing the top 50 of {len(flagged)}. All of them are in '
            '<a href="flags.csv">flags.csv</a>.</p>') if len(flagged) > 50 else \
        '<p class="note">Download them: <a href="flags.csv">flags.csv</a>.</p>'
    return rules + data_notes + '<ul class="flags">' + "".join(cards) + "</ul>" + more


def build_site(trades, since, generated_on=None, reports_read=0, skipped=0, flagged=None, flag_notes=()):
    """Return the full HTML page for these trades.

    ``flagged`` is the output of flags.flag_trades (None hides the Flags tab);
    ``flag_notes`` are one-line notes about which outside data loaded this week.
    """
    generated_on = generated_on or date.today()
    members = {t.member for t in trades}
    speed = filing_speed(trades)
    late = speed["late (over 45)"]

    if trades:
        overview = (
            '<div class="stats">'
            f'<div class="stat"><div class="n">{len(trades)}</div><div class="l">trades reported</div></div>'
            f'<div class="stat"><div class="n">{len(members)}</div><div class="l">members trading</div></div>'
            f'<div class="stat"><div class="n">{_e(speed["median"] if speed["median"] is not None else "-")}</div>'
            '<div class="l">median days to report a trade</div></div>'
            f'<div class="stat late"><div class="n">{late} of {speed["counted"]}</div>'
            f'<div class="l">filed more than {LATE_AFTER_DAYS} days after the trade</div></div></div>'
            + _bars(_ticker_rows(trades, "Purchase")[:5], "buy", "No purchases with a ticker.")
        )
    else:
        overview = '<p class="empty">No trade reports were filed in this period.</p>'

    speed_rows = [(label, speed[label], f"{speed[label]} trade{'s' if speed[label] != 1 else ''}")
                  for label in ("within 30 days", "31 to 45 days", "late (over 45)")]
    # Shown as "over 45 days": the law's limit, without calling any one filing late,
    # because an amended report can re-list a trade that was first filed on time.
    speed_rows[-1] = ("over 45 days",) + speed_rows[-1][1:]
    slowest = sorted((t for t in trades if (days_to_file(t) or 0) > LATE_AFTER_DAYS),
                     key=days_to_file, reverse=True)[:10]
    slow_table = ""
    if slowest:
        slow_table = ("<h2 style=\"margin-top:24px\">Longest gaps from trade to filing</h2><div class=\"scroll\"><table>"
                      "<tr><th>Member</th><th>Ticker</th><th>Traded</th><th>Filed</th><th>Days</th></tr>"
                      + "".join(f"<tr><td>{_e(t.member)}</td><td class=\"mono\">{_e(t.ticker or '-')}</td>"
                                f"<td class=\"mono\">{_e(t.trade_date)}</td><td class=\"mono\">{_e(t.filed_date)}</td>"
                                f"<td class=\"mono\">{days_to_file(t)}</td></tr>" for t in slowest)
                      + "</table></div>")

    latest = sorted(trades, key=lambda t: parse_date(t.trade_date) or date.min, reverse=True)[:25]
    latest_table = ('<div class="scroll"><table><tr><th>Traded</th><th>Member</th><th>Ticker</th>'
                    "<th>Type</th><th>Amount</th></tr>"
                    + "".join(f"<tr><td class=\"mono\">{_e(t.trade_date)}</td><td>{_e(t.member)}</td>"
                              f"<td class=\"mono\">{_e(t.ticker or t.asset[:28])}</td>"
                              f"<td class=\"{_e(t.transaction[:1])}\">{_e(t.transaction)}</td>"
                              f"<td class=\"mono\">{_e(t.amount_range)}</td></tr>" for t in latest)
                    + "</table></div>") if trades else '<p class="empty">No trades.</p>'

    member_rows = [(m, n, f"{n} trade{'s' if n != 1 else ''} · ~{_money(d)}")
                   for m, n, d in most_active_members(trades, limit=10)]

    panels = [
        ("overview", "Overview", "Overview",
         "Top five purchases by number of trades, below the totals.", overview),
    ] + ([("flags", f"Flags ({len(flagged)})", "Worth a closer look", FLAG_DISCLAIMER,
           _flags_panel(flagged, flag_notes))] if flagged is not None else []) + [
        ("bought", "Bought", "Most bought tickers",
         "Ranked by number of purchases. Dollar figures are estimates.",
         _bars(_ticker_rows(trades, "Purchase"), "buy", "No purchases with a ticker.")),
        ("sold", "Sold", "Most sold tickers",
         "Ranked by number of sales, including partial sales.",
         _bars(_ticker_rows(trades, "Sale"), "sell", "No sales with a ticker.")),
        ("members", "Members", "Most active members",
         "Ranked by number of trades reported in this period.",
         _bars(member_rows, "member", "No members traded.")),
        ("speed", "Filing speed", "How fast trades were reported",
         f"The law allows up to {LATE_AFTER_DAYS} days from the trade to the filing. Some longer gaps "
         "may be amended reports that re-list a trade first filed on time.",
         _bars(speed_rows, "speed", "No filing dates.") + slow_table),
        ("latest", "Latest", "Latest trades", "The 25 most recent trades by trade date.", latest_table),
    ]
    tabs = "".join(
        f'<button role="tab" id="t-{k}" aria-controls="p-{k}" aria-selected="{str(i == 0).lower()}">{_e(label)}</button>'
        for i, (k, label, *_rest) in enumerate(panels))
    body = "".join(_panel(k, title, note, content) for k, _label, title, note, content in panels)

    script_hash = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    csp = ("default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline' https://fonts.googleapis.com; "
           f"font-src https://fonts.gstatic.com; script-src 'sha256-{script_hash}'; "
           "base-uri 'none'; form-action 'none'")
    paper = f" Paper filings skipped (scanned images, no text): {skipped}." if skipped else ""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="referrer" content="no-referrer">
<title>Congress Trade Tracker</title>
<meta name="description" content="Stock trades disclosed by U.S. House members, updated every Monday.">
<link rel="stylesheet" href="{_FONTS}">
<style>{_CSS}</style>
</head>
<body>
<main>
<h1>Congress Trade Tracker</h1>
<p class="sub">Stock trades reported by U.S. House members since {since:%B %-d, %Y}.
Updated {generated_on:%A, %B %-d, %Y} from {reports_read} report{'s' if reports_read != 1 else ''}.
<a href="trades.csv">Download every trade (CSV)</a></p>
<p class="howto"><b>How to use this page:</b> {_e(HOW_TO_USE)}</p>
<nav class="tabs" role="tablist" aria-label="Report sections">{tabs}</nav>
{body}
<footer>
Source: <a href="{SOURCE_URL}">Clerk of the U.S. House</a> (public under the STOCK Act).
Amounts are reported as ranges, so dollar figures are estimates from the middle of each range.{paper}
This is a research project, not investment advice.<br>
Built by Alex Turner. Code, tests and debugging log: <a href="{REPO_URL}">github.com/azct-1/congress-trade-tracker</a>
</footer>
</main>
<script>{_SCRIPT}</script>
</body>
</html>
"""
