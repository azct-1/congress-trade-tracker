"""
parser.py - read the trades out of one Periodic Transaction Report (PTR) PDF.

What a PTR row looks like once the PDF is turned into text
---------------------------------------------------------
    SP Apple Inc. - Common Stock (AAPL) [ST] P 01/14/2025 01/15/2025 $1,001 - $15,000
    F S : New
    D : Purchased shares in a brokerage account

* ``SP`` (spouse), ``JT`` (joint) or ``DC`` (dependent child) is the owner.
  When it's missing, the member owns it.
* ``(AAPL)`` is the ticker, ``[ST]`` the asset type (ST = stock, OP = option...).
* ``P`` purchase, ``S`` sale, ``S (partial)`` partial sale, ``E`` exchange.
* Two dates: when the trade happened, and when the member was notified.
* The amount is a range, never an exact number - that's how the law works.
* ``F S``, ``D``, ``S O`` lines are extra details (filing status, description,
  sub-account). They are removed before matching so they can't leak into the
  next row's asset name.

Why read line by line instead of using the PDF's table cells?
The table borders are not always in the PDF, and long rows wrap: an asset
name can start on the line above, and the ticker, "[ST]" or the end of the
amount can drop to the line below. So each row is found by its "anchor" - the
part that is always on one line: type, date, date, start of amount - and the
lines around it are attached to the right row (see split_rows).
"""

import re
from dataclasses import asdict, dataclass

# Lines that are part of the page layout or the filer block, not the data.
# When one of them shows up, any half-read text is thrown away, so a page
# header can never end up glued to the next asset name.
_LAYOUT_LINES = re.compile(
    r"^(ID\s+Owner\s+Asset|Type\s+Date|\$200\?|Gains\s*>|Filing ID #|Page \d+|"
    r"Digitally Signed|Clerk of the House|Name:|Status:|State/District:)", re.IGNORECASE)

# Detail lines under a row: "F S : New", "S O : Brokerage", "D : ...", "L : ...", "C : ...".
_DETAIL_LINE = re.compile(r"^(F\s*S|S\s*O|D|L|C)\s*:", re.IGNORECASE)

# The transactions table ends where the footer notes begin.
_TABLE_END = re.compile(
    r"(\* For the complete list of asset type|Initial Public Offerings|"
    r"Certification and Signature)", re.IGNORECASE)

# Characters the Clerk's PDFs draw with a private font; they come out as junk.
_JUNK = re.compile("[\ue000-\uf8ff\ufffd\x00]")

# The part of a row that is always on one line: type, two dates, start of amount.
ANCHOR = re.compile(
    r"(?:^|\s)(?P<type>S \(partial\)|P|S|E)\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s+"
    r"(?P<notified>\d{2}/\d{2}/\d{4})\s*"
    r"(?P<amount>.*)$")
OWNER = re.compile(r"^(SP|JT|DC)\s+")
TICKER = re.compile(r"\(([A-Z][A-Z0-9.\-]{0,6})\)")
ASSET_TYPE = re.compile(r"\[([A-Z]{2})\]")
MONEY = re.compile(r"\$([\d,]+)")

TRANSACTION_NAMES = {"P": "Purchase", "S": "Sale", "S (partial)": "Partial sale",
                     "E": "Exchange"}
OWNER_NAMES = {"SP": "Spouse", "JT": "Joint", "DC": "Dependent child", "": "Self"}


@dataclass
class Trade:
    """One reported trade."""
    member: str
    state_district: str
    doc_id: str
    owner: str
    asset: str
    ticker: str          # "" when the asset has no ticker (bonds, private funds...)
    asset_type: str      # ST, OP, GS, ...
    transaction: str     # Purchase / Sale / Partial sale / Exchange
    trade_date: str      # MM/DD/YYYY as filed
    notified_date: str
    amount_range: str    # "$1,001 - $15,000"
    amount_low: int
    amount_high: int     # for "Over $50,000,000" this equals amount_low
    filed_date: str = ""  # MM/DD/YYYY the report was filed (from the index, not the PDF)

    def as_row(self):
        """The trade as a dict, ready for csv.DictWriter."""
        return asdict(self)


def clean_line(raw):
    """Remove junk characters and surrounding spaces from one line."""
    return _JUNK.sub("", raw).strip()


def is_fragment(line):
    """True when a line holds only leftovers of the row above: a ticker
    "(NVDA)", an asset type "[ST]", and/or the end of an amount "$1,000,000".
    Long rows wrap these onto the next line."""
    rest = MONEY.sub("", ASSET_TYPE.sub("", TICKER.sub("", line)))
    return not rest.replace("-", "").strip()


def amount_bounds(amount):
    """Return (low, high) dollars for an amount range.

    >>> amount_bounds("$1,001 - $15,000")
    (1001, 15000)
    >>> amount_bounds("Over $50,000,000")
    (50000000, 50000000)
    """
    numbers = [int(n.replace(",", "")) for n in MONEY.findall(amount)]
    return (numbers[0], numbers[-1]) if numbers else (0, 0)


def split_rows(text):
    """Group the PDF's lines into raw rows.

    Returns a list of dicts with the anchor parts plus ``asset_lines`` (the
    asset name, which may start on lines *above* the anchor line) and
    ``extra`` (fragments wrapped onto lines *below* it).
    """
    rows, pending = [], []
    for raw in text.splitlines():
        line = clean_line(raw)
        if _TABLE_END.search(line):
            break
        if not line or _DETAIL_LINE.match(line):
            continue
        if _LAYOUT_LINES.match(line):
            pending = []                     # a header resets any half-read text
            continue
        anchor = ANCHOR.search(line)
        if anchor:
            rows.append({**anchor.groupdict(),
                         "asset_lines": pending + [line[:anchor.start()]],
                         "extra": []})
            pending = []
        elif rows and not pending and is_fragment(line):
            rows[-1]["extra"].append(line)   # wrapped end of the row above
        else:
            pending.append(line)             # start of the next row's asset name
    return rows


def parse_trades(text, member="", state_district="", doc_id=""):
    """Return every Trade found in the text of one PTR."""
    trades = []
    for row in split_rows(text):
        asset = " ".join(part for part in row["asset_lines"] if part).strip()
        owner = OWNER.match(asset)
        if owner:
            asset = asset[owner.end():]
        extra = " ".join(row["extra"])
        everything = f"{asset} {row['amount']} {extra}"

        # The amount may be cut in two: "$500,001 -" on the row, "$1,000,000" below.
        amount = ASSET_TYPE.sub("", row["amount"]).strip()
        if amount.endswith("-"):
            tail = MONEY.search(extra)
            amount = f"{amount} ${tail.group(1)}" if tail else amount
        amount = re.sub(r"\s+", " ", amount)
        low, high = amount_bounds(amount)

        ticker = TICKER.search(f"{asset} {extra}")
        type_tag = ASSET_TYPE.search(everything)
        name = TICKER.sub("", ASSET_TYPE.sub("", asset))
        trades.append(Trade(
            member=member, state_district=state_district, doc_id=doc_id,
            owner=OWNER_NAMES[owner.group(1) if owner else ""],
            asset=re.sub(r"\s+", " ", name).strip(" -"),
            ticker=ticker.group(1) if ticker else "",
            asset_type=type_tag.group(1) if type_tag else "",
            transaction=TRANSACTION_NAMES[row["type"]],
            trade_date=row["date"], notified_date=row["notified"],
            amount_range=amount, amount_low=low, amount_high=high,
        ))
    return trades


def pdf_text(path):
    """Return the text of every page of a PDF, joined by newlines."""
    import pdfplumber   # imported here so the tests of parse_trades don't need it

    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)
