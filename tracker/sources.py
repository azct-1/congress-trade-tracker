"""
sources.py - download the official House disclosure data (free, no API key).

Where the data comes from
-------------------------
Under the STOCK Act, members of the U.S. House must report stock trades in a
Periodic Transaction Report (PTR). The Clerk of the House publishes them at
https://disclosures-clerk.house.gov:

* A yearly index:  /public_disc/financial-pdfs/{YEAR}FD.zip
  The zip holds {YEAR}FD.xml, one <Member> entry per filing. Entries with
  FilingType "P" are PTRs (stock trade reports).
* One PDF per PTR: /public_disc/ptr-pdfs/{YEAR}/{DocID}.pdf

Being polite to a government server
-----------------------------------
* Every file is saved in a local cache folder and never downloaded twice.
* There is a pause between downloads (``DELAY_SECONDS``).
* Requests identify the tool with a User-Agent header.

Safety (this file talks to the internet, so it is the one place to lock down)
------------------------------------------------------------------------------
* Downloads are only allowed over HTTPS from ONE host, the official Clerk site
  (``ALLOWED_HOST``). Any other address is refused before a connection is made.
* Redirects are checked too: if a server answers "go to this other address",
  that address must pass the same host check, or the download stops.
* Every download has a size cap and a timeout, so a broken or hostile server
  can't fill the disk or hang the program.
* DocIDs and years from the index are checked to be plain numbers before they
  are used in a file path, so a tampered index can't write outside the cache
  folder (a "path traversal" attack such as ``../../something``).
* The XML index is parsed with defusedxml, which refuses XML bombs and
  external entities.
* No accounts, logins, API keys or paid services are used anywhere.
"""

import io
import os
import re
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass

from defusedxml import ElementTree as ET

BASE_URL = "https://disclosures-clerk.house.gov/public_disc"
INDEX_URL = BASE_URL + "/financial-pdfs/{year}FD.zip"
PTR_URL = BASE_URL + "/ptr-pdfs/{year}/{doc_id}.pdf"

USER_AGENT = "congress-trade-tracker/1.0 (personal research project)"
DELAY_SECONDS = 1.0
TIMEOUT_SECONDS = 30

ALLOWED_HOST = "disclosures-clerk.house.gov"
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024   # the yearly index is a few MB; PDFs are small
DOC_ID = re.compile(r"^\d{5,12}$")      # DocIDs are plain numbers


class UnsafeDataError(ValueError):
    """Raised when an address or a value from the index fails a safety check."""


def check_url(url, allowed_hosts=(ALLOWED_HOST,)):
    """Refuse anything that isn't HTTPS on one of ``allowed_hosts``.

    The default is the official Clerk site only. tracker/enrich.py passes its
    own short list for the three extra public data sources the flags use.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in allowed_hosts:
        raise UnsafeDataError(f"Refusing to download from {url!r}: only https://"
                              + " or https://".join(allowed_hosts))


def check_doc_id(doc_id):
    """Return ``doc_id`` if it is a plain number, otherwise raise UnsafeDataError."""
    if not DOC_ID.match(doc_id or ""):
        raise UnsafeDataError(f"Unexpected DocID {doc_id!r} in the index")
    return doc_id


@dataclass
class Filing:
    """One row of the yearly index."""
    doc_id: str
    name: str            # "Hon. Jane Doe"
    state_district: str  # "CA11"
    filing_type: str     # "P" = Periodic Transaction Report
    filing_date: str     # as published, e.g. "1/14/2025"
    year: int

    @property
    def is_trade_report(self):
        """True for PTRs, the reports that list stock trades."""
        return self.filing_type == "P"

    @property
    def is_paper_filing(self):
        """Paper filings are scanned images with no text to read. Their DocIDs
        start with 8 or 9; electronic filings start with 2."""
        return self.doc_id[:1] in ("8", "9")

    @property
    def pdf_url(self):
        """Where this filing's PDF lives on the Clerk's site."""
        return PTR_URL.format(year=int(self.year), doc_id=check_doc_id(self.doc_id))


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only if the new address passes check_url as well.

    Without this, urllib would follow a redirect to ANY site, quietly getting
    around the host allowlist.
    """

    def __init__(self, allowed_hosts):
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, cache_path, allowed_hosts=(ALLOWED_HOST,), user_agent=USER_AGENT,
             delay=DELAY_SECONDS, max_bytes=MAX_DOWNLOAD_BYTES):
    """Return the bytes at ``url``, using ``cache_path`` if it already exists.

    Raises urllib.error.URLError / HTTPError when the download fails, so the
    caller can decide whether to skip the file or stop.
    """
    check_url(url, allowed_hosts)
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as handle:
            return handle.read()
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    # The scheme and host were checked by check_url above, so this can only
    # ever reach an allowed host over HTTPS.
    opener = urllib.request.build_opener(_CheckedRedirects(allowed_hosts))
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:  # nosec B310
        # Read one byte more than the cap: if that byte exists, the file is too big.
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise UnsafeDataError(f"{url} is larger than {max_bytes:,} bytes")
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "wb") as handle:
        handle.write(data)
    time.sleep(delay)               # only after a real download, not a cache hit
    return data


def _child_text(element, name):
    """Text of the child tag ``name`` (case-insensitive), or "" if it is missing.

    Case-insensitive because a small change in the Clerk's file shouldn't break
    the whole tool.
    """
    for child in element:
        if child.tag.lower() == name.lower():
            return (child.text or "").strip()
    return ""


def parse_index(xml_bytes):
    """Turn the yearly index XML into a list of Filing objects.

    Entries whose DocID or year isn't a plain number are skipped (and counted
    in the message), because those values end up in file paths and URLs.
    """
    root = ET.fromstring(xml_bytes)
    filings, rejected = [], 0
    for member in root:
        doc_id = _child_text(member, "DocID")
        year = _child_text(member, "Year")
        if not DOC_ID.match(doc_id) or not re.match(r"^\d{4}$", year):
            rejected += 1
            continue
        parts = [_child_text(member, tag) for tag in ("Prefix", "First", "Last", "Suffix")]
        filings.append(Filing(
            doc_id=doc_id,
            name=" ".join(p for p in parts if p),
            state_district=_child_text(member, "StateDst"),
            filing_type=_child_text(member, "FilingType"),
            filing_date=_child_text(member, "FilingDate"),
            year=int(year),
        ))
    if rejected:
        print(f"Skipped {rejected} index entr{'y' if rejected == 1 else 'ies'} with an unexpected DocID or year")
    return filings


def load_index(year, cache_dir):
    """Download (or reuse) the index for ``year`` and return its filings."""
    year = int(year)                              # never a path piece like "../"
    zip_bytes = download(INDEX_URL.format(year=year),
                         os.path.join(cache_dir, f"{year}FD.zip"))
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        info = next(i for i in archive.infolist() if i.filename.lower().endswith(".xml"))
        if info.file_size > MAX_DOWNLOAD_BYTES:     # zip bomb check before unpacking
            raise UnsafeDataError(f"The {year} index unpacks to {info.file_size:,} bytes")
        return parse_index(archive.read(info))


def load_ptr_pdf(filing, cache_dir):
    """Download (or reuse) the PDF of one trade report and return its path."""
    doc_id = check_doc_id(filing.doc_id)
    path = os.path.join(cache_dir, "ptr", str(int(filing.year)), f"{doc_id}.pdf")
    download(filing.pdf_url, path)
    return path
