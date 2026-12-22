"""Collect 100 PDFs from a domain-year candidate pool: 2 or 3 per (domain, year) cell.

Quotas. 100 papers over 4 domains x 10 years is 2.5 per cell, so half the cells take 3 and
half take 2, in a checkerboard: each domain gets 25 (five years of 3, five of 2) and each year
gets 10 (two domains with 3, two with 2). A cell of 3 takes 2 open + 1 closed, a cell of 2
takes 1 open + 1 closed, so the set is 60 open / 40 closed. checkerboard: flipped in the
config swaps which cells take 3 and which take 2, for a second batch from the same pool: the two
batches together give every cell 5 papers.

Order. Within a cell, each group's candidates are tried in rank_in_group order until the
group's quota is met. With backfill on, a group that runs out is made up from the other
group's remaining candidates (marked in filled_for); without it the cell is left short.
Each candidate tries the routes in the config's order and stops at the first PDF:
  openalex   OpenAlex content endpoint, when OpenAlex holds the PDF ($0.01 each, OPENALEX_API_KEY)
  publisher  the publisher's TDM API, for the publishers (and access groups) switched on in the config
             (written for Elsevier and Wiley; Springer Nature, T&F and IEEE not yet: PUBLISHER_FETCHERS)
  oa_url     best_oa_location.pdf_url, a free link; may be an accepted manuscript

Config (config.yaml in the dataset folder, or --config): the routes; for each of the five
publishers, whether to use its API for closed papers (closed: false skips its closed
candidates) and for open ones (open: false leaves them to the other routes), and the .secrets
key names it needs; journals to exclude; papers to exclude (exclude_papers: the papers.csv of
an earlier batch); the checkerboard (standard or flipped); backfill; and non_research, which drops items that
are not research papers: before download, candidates OpenAlex lists with no references and
only a few pages (news, editorials, conference abstracts); after download, PDFs whose first
page is labelled e.g. "EDITORIAL" or "NEWS & REPORTS" (rejected, or only flagged in papers.csv).

A download counts only if it starts with %PDF- and ends with %%EOF. title_match is the share
of title words found in the first two pages (pdftotext), to catch a wrong paper.

Reruns. PDFs already in <out>/content/pdfs count first, in rank order, so a rerun only fetches
what is still missing and never pays twice for a PDF it has. If OpenAlex's daily budget runs
out, the run stops (keeping everything downloaded so far): rerun the next day.

Progress. One line per cell and per candidate tried, with running totals and OpenAlex spend.
-v adds each route's reason for having no PDF; -q shows only warnings and the summary;
--log-file also writes the full (-v) log to a file. Every request made is appended to
attempts.csv as it happens (routes skipped without a request, e.g. "OpenAlex has no PDF", are
only logged), so an interrupted run (Ctrl-C) loses nothing but papers.csv, which a rerun rebuilds.

Writes:
  <out>/content/pdfs/<openalex_id>.pdf
  <out>/papers.csv             the selected papers, paper_id first, with route and checks
  <out>/source/attempts.csv    every download request, appended across runs

Usage (defaults: this dataset's source/candidates.csv and this dataset's folder):
  uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py [candidates.csv out_dir] \\
      [--config config.yaml] [--dry-run] [-v | -q] [--log-file run.log]
Batch 2 (factors/datasets/trial3-batch2-100papers) uses this pool and its own folder and config:
  uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py \\
      factors/datasets/trial3-100papers/source/candidates.csv factors/datasets/trial3-batch2-100papers \\
      --config factors/datasets/trial3-batch2-100papers/config.yaml
API keys are read from .secrets (KEY=VALUE lines).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

from pif.providers import load_secrets

log = logging.getLogger("collect_pdfs")

DATASET = Path(__file__).resolve().parents[1]
ROUTES = ("openalex", "publisher", "oa_url")
PUBLISHERS = ("Elsevier", "Springer Nature", "Wiley", "Taylor & Francis (Informa)", "IEEE")
OPENALEX_PRICE = 0.01  # dollars per PDF from the content endpoint
USER_AGENT = "pif-pdf-collector"
EXTRA_COLUMNS = ["filled_for", "route", "pdf_path", "bytes", "sha256", "title_match", "first_page_label",
                 "fetched_at"]
ATTEMPT_COLUMNS = ["at", "openalex_id", "domain", "year", "access_group", "route", "outcome",
                   "note", "url", "bytes"]
LOW_TITLE_MATCH = 0.6
LABEL_MODES = ("reject", "flag", "off")
CHECKERBOARDS = ("standard", "flipped")
# Article-type labels that publishers print at the top of the first page of items that are not
# research papers. A label must be a whole line among the first LABEL_LINES lines, so body text
# ("the genome draft", "Correspondence: Dr X", Elsevier's "Highlights" box) does not count.
# Deliberately left out: "Letter" (Nature's research Letters), "Review", "Case report", "Abstract".
NON_RESEARCH_LABEL = re.compile(
    r"news|news (&|and) (reports|views)|news (feature|focus|in brief)|in the news|"
    r"(guest )?editorial|editor'?s'? (note|choice|introduction)|opinion|commentary|comment|"
    r"perspectives?|viewpoint|letter to the editor|cover (profile|feature|picture|story)|"
    r"book reviews?|interview|obituary|in memoriam|erratum|corrigendum|correction|"
    r"retraction( note)?|expression of concern|research highlights?|"
    r"(meeting|conference) (report|abstracts?)")
WELCOME_LINE = re.compile(r"welcome to the .{0,40}issue", re.I)  # a magazine's issue introduction
LABEL_LINES = 10


# ---------------------------------------------------------------------------- config

def load_config(path: Path) -> dict:
    """Read and check config.yaml; see that file for what each setting means."""
    cfg = yaml.safe_load(path.read_text()) or {}
    errors = []
    routes = cfg.get("routes") or []
    if not isinstance(routes, list) or not routes or any(r not in ROUTES for r in routes):
        errors.append(f"routes must be a list from {', '.join(ROUTES)}")
    publishers = cfg.get("publishers") or {}
    if unknown := [p for p in publishers if p not in PUBLISHERS]:
        errors.append(f"unknown publisher(s) {unknown}; names are {', '.join(PUBLISHERS)}")
    for name in PUBLISHERS:
        p = publishers.setdefault(name, {})
        if not isinstance(p, dict):
            errors.append(f"publishers.{name} must be a mapping")
            continue
        if "try" in p:
            errors.append(f"publishers.{name}.try has been split into closed: and open:")
        for group in ("closed", "open"):
            if not isinstance(p.setdefault(group, False), bool):
                errors.append(f"publishers.{name}.{group} must be true or false")
        if not isinstance(p.setdefault("keys", []), list):
            errors.append(f"publishers.{name}.keys must be a list")
    cfg["publishers"] = publishers
    cfg["exclude_journals"] = {str(j) for j in cfg.get("exclude_journals") or []}
    excluded_papers = cfg.get("exclude_papers") or []
    cfg["exclude_papers"] = {}  # papers.csv path -> its openalex ids
    if not isinstance(excluded_papers, list):
        errors.append("exclude_papers must be a list of papers.csv paths")
        excluded_papers = []
    for entry in excluded_papers:
        csv_path = (path.parent / str(entry)).resolve()  # relative to the config file
        if not csv_path.is_file():
            errors.append(f"exclude_papers: {entry} not found (looked for {csv_path})")
            continue
        cfg["exclude_papers"][csv_path] = {r["openalex_id"] for r in read_csv(csv_path)}
    if cfg.setdefault("checkerboard", "standard") not in CHECKERBOARDS:
        errors.append(f"checkerboard must be one of {', '.join(CHECKERBOARDS)}")
    if not isinstance(cfg.setdefault("backfill", False), bool):
        errors.append("backfill must be true or false")
    nr = cfg.get("non_research") or {}
    if not isinstance(nr, dict):
        errors.append("non_research must be a mapping")
        nr = {}
    if not isinstance(nr.setdefault("skip_unreferenced", False), bool):
        errors.append("non_research.skip_unreferenced must be true or false")
    max_pages = nr.setdefault("max_pages", 3)
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 0:
        errors.append("non_research.max_pages must be a whole number of pages")
    if nr.setdefault("first_page_label", "off") not in LABEL_MODES:
        errors.append(f"non_research.first_page_label must be one of {', '.join(LABEL_MODES)}")
    cfg["non_research"] = nr
    if errors:
        raise SystemExit(f"{path}:\n  " + "\n  ".join(errors))
    return cfg


def non_research_reason(row: dict, cfg: dict) -> str:
    """Why OpenAlex's metadata marks this candidate as likely not a research paper, or "".
    With skip_unreferenced on: no references and at most max_pages pages (or no page range).
    Long papers with no references are kept: their references are usually just missing."""
    nr = cfg["non_research"]
    if not nr["skip_unreferenced"] or row.get("referenced_works_count") != "0":
        return ""
    span = row.get("page_span", "")
    if span == "" or int(span) <= nr["max_pages"]:
        return f"no references, {span or 'unknown'} page(s)"
    return ""


def usable(row: dict, cfg: dict) -> bool:
    """False for a candidate from an excluded journal, a closed one from a publisher that is off,
    or one the non_research settings rule out before download."""
    if {row["journal_id"], row["issn_l"]} & cfg["exclude_journals"]:
        return False
    if row["access_group"] == "closed" and not cfg["publishers"][row["closed_publisher_group"]]["closed"]:
        return False
    return not non_research_reason(row, cfg)


# ---------------------------------------------------------------------------- quotas

def cell_quota(domain_index: int, year: int, flipped: bool = False) -> dict[str, int]:
    """3 (2 open + 1 closed) or 2 (1 + 1) papers, alternating by domain and year. Flipped swaps
    the two, so a cell that takes 3 in the standard checkerboard takes 2, and the other way round."""
    three = (domain_index + year) % 2 == (1 if flipped else 0)
    return {"open": 2, "closed": 1} if three else {"open": 1, "closed": 1}


# ---------------------------------------------------------------------------- routes

class BudgetExhausted(Exception):
    """OpenAlex refused for lack of budget (or kept rate-limiting after every retry)."""


class StopRun(Exception):
    """Stop the run early but cleanly, keeping what has been downloaded."""


class PublisherUnavailable(Exception):
    """A publisher's API refuses every request (bad key, no access, quota used up): stop trying
    that publisher for the rest of the run."""


class Fetcher:
    def __init__(self, cfg, secrets, delay, timeout, dry_run):
        self.routes, self.publishers, self.secrets = list(cfg["routes"]), cfg["publishers"], secrets
        self.delay, self.timeout, self.dry_run = delay, timeout, dry_run
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.paid = 0
        self.disabled: dict[str, str] = {}  # publisher -> why it was switched off for this run
        self.stats: dict[str, Counter] = defaultdict(Counter)  # publisher -> outcome counts
        self.state: dict[str, dict] = defaultdict(dict)  # publisher -> e.g. its rate-limit window

    def request(self, url, params=None, headers=None, what="request", allow_redirects=True,
                give_up=None) -> requests.Response:
        """GET, retrying HTTP 429 after 5, 15 and 45 s, unless give_up(response) is true
        (e.g. a quota that will not reset within the run). Does not raise on HTTP errors."""
        waits = (5, 15, 45)
        for attempt in range(len(waits) + 1):
            r = self.session.get(url, params=params, headers=headers, timeout=self.timeout,
                                 allow_redirects=allow_redirects)
            if r.status_code != 429 or attempt == len(waits) or (give_up and give_up(r)):
                break
            log.warning("    %s rate-limited (HTTP 429): waiting %ds, retry %d/%d",
                        what, waits[attempt], attempt + 1, len(waits))
            time.sleep(waits[attempt])
        time.sleep(self.delay)
        return r

    def get(self, url, params=None, headers=None, what="request") -> bytes:
        r = self.request(url, params=params, headers=headers, what=what)
        r.raise_for_status()
        return r.content

    def openalex(self, row):
        """OpenAlex's cached copy. Returns (pdf bytes or None, note, url logged without the key)."""
        if row["openalex_pdf"] != "True":
            return None, "OpenAlex has no PDF", ""
        url = row["openalex_content_url"]
        if self.dry_run:
            return b"", "", url
        key = self.secrets.get("OPENALEX_API_KEY")
        try:
            data = self.get(url, params={"api_key": key} if key else None, what="OpenAlex")
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (402, 429):
                raise BudgetExhausted(f"HTTP {e.response.status_code}") from e
            raise
        self.paid += 1
        return data, "", url

    def publisher(self, row):
        publisher = row["closed_publisher_group"]
        if not publisher:
            return None, "not one of the five publishers", ""
        group = "closed" if row["access_group"] == "closed" else "open"
        if not self.publishers[publisher][group]:
            return None, f"{publisher} is off for {group} papers in the config", ""
        if publisher in self.disabled:
            return None, f"{publisher} switched off for this run ({self.disabled[publisher]})", ""
        if self.dry_run:
            if publisher in PUBLISHER_FETCHERS:
                return None, f"{publisher} API not called in a dry run", ""
            return None, f"{publisher} API not written yet", ""
        return fetch_from_publisher(row, self.secrets, self)

    def oa_url(self, row):
        url = row["oa_pdf_url"]
        if not url:
            return None, "no oa_pdf_url", ""
        if self.dry_run:
            return b"", "", url
        return self.get(url, what="OA link"), "", url


def fetch_from_publisher(row: dict, secrets: dict, fetcher: Fetcher):
    """Fetch the version of record for row["doi"] from its publisher's TDM API.

    Dispatches on row["closed_publisher_group"] to the function in PUBLISHER_FETCHERS, after
    checking that the .secrets keys named in config.yaml are present. A publisher with no
    function yet raises NotImplementedError.

    Each publisher function takes (row, secrets, fetcher) and returns (pdf_bytes, note, url):
    pdf_bytes is None when there is no copy for us, with note saying why. url is logged, so must
    not contain a key. It raises PublisherUnavailable when no request to that publisher can
    succeed this run (key rejected, quota used up), so the run stops trying it. Use
    fetcher.request()/get() for HTTP: they back off on 429 and space requests by --delay.
    """
    publisher = row["closed_publisher_group"]
    missing = [k for k in fetcher.publishers[publisher]["keys"] if not secrets.get(k)]
    if missing:
        return None, f"no {', '.join(missing)} in .secrets", ""
    if publisher not in PUBLISHER_FETCHERS:
        raise NotImplementedError(f"{publisher} API not written yet")
    return PUBLISHER_FETCHERS[publisher](row, secrets, fetcher)


def pdf_pages(data: bytes) -> int | None:
    """Page count from pdfinfo (poppler), or None if it cannot tell."""
    if not shutil.which("pdfinfo"):
        return None
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdfinfo", f.name], capture_output=True, text=True).stdout
    m = re.search(r"^Pages:\s+(\d+)", out, re.M)
    return int(m.group(1)) if m else None


# -- Elsevier ------------------------------------------------------------------------------
# Article Retrieval API, https://dev.elsevier.com/tecdoc_text_mining.html and
# https://dev.elsevier.com/documentation/ArticleRetrievalAPI.wadl (read 2026-12-04):
#   GET https://api.elsevier.com/content/article/doi/{doi}, Accept: application/pdf
#   X-ELS-APIKey: the API key (ELSEVIER_API_KEY). Entitlement comes from the caller's IP address
#     (a subscribing institution's network), or, off campus, from an institutional token sent as
#     X-ELS-Insttoken (ELSEVIER_INSTTOKEN in .secrets, optional; ask the library for one).
#   200 PDF; 303 redirect to the PDF (Location); 401 key missing/invalid; 403 not entitled;
#   404 not found; 429 throttled (10 requests/s) or, with X-ELS-Status: QUOTA_EXCEEDED, the
#   weekly quota is used up (resets after 7 days; X-RateLimit-Reset gives the epoch time).
#   Not entitled: the docs are silent, but in tests (2026-12-04) Elsevier returned HTTP 200 with a
#   1-page PDF and X-ELS-Status: "WARNING - Response limited to first page because requestor not
#   entitled to resource". That header is checked, and as a backstop any 1-page PDF is rejected.
#   amsRedirect is left off: it would substitute the author manuscript when not entitled.
ELSEVIER_API = "https://api.elsevier.com/content/article/doi/"


def fetch_elsevier(row: dict, secrets: dict, fetcher: Fetcher):
    url = ELSEVIER_API + urllib.parse.quote(row["doi"], safe="/()")
    headers = {"X-ELS-APIKey": secrets["ELSEVIER_API_KEY"], "Accept": "application/pdf"}
    if secrets.get("ELSEVIER_INSTTOKEN"):
        headers["X-ELS-Insttoken"] = secrets["ELSEVIER_INSTTOKEN"]
    stats = fetcher.stats["Elsevier"]

    r = fetcher.request(url, headers=headers, what="Elsevier", allow_redirects=False,
                        give_up=lambda r: r.headers.get("X-ELS-Status") == "QUOTA_EXCEEDED")
    for _ in range(3):  # follow the PDF redirect; send the key only to api.elsevier.com
        if r.status_code not in (301, 302, 303, 307, 308) or not r.headers.get("Location"):
            break
        target = urllib.parse.urljoin(r.url, r.headers["Location"])
        same_host = urllib.parse.urlparse(target).hostname == "api.elsevier.com"
        r = fetcher.request(target, headers=headers if same_host else {"Accept": "application/pdf"},
                            what="Elsevier", allow_redirects=False)
    if remaining := r.headers.get("X-RateLimit-Remaining"):
        log.debug("    Elsevier quota remaining this week: %s", remaining)

    if r.status_code == 401:
        raise PublisherUnavailable("HTTP 401: API key missing or rejected")
    if r.status_code == 429:
        if r.headers.get("X-ELS-Status") == "QUOTA_EXCEEDED":
            reset = r.headers.get("X-RateLimit-Reset", "")
            when = datetime.fromtimestamp(int(reset), timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if reset.isdigit() else "?"
            raise PublisherUnavailable(f"weekly quota used up; resets {when}")
        raise PublisherUnavailable("HTTP 429: still throttled after retries")
    if r.status_code == 403:
        # AUTHENTICATION_ERROR ("Requestor configuration settings insufficient ...") means Elsevier
        # does not see the request as coming from a subscriber: off campus without an insttoken,
        # or a key not yet enabled for full text. Seen 2026-12-04 even for metadata-only requests.
        status = r.headers.get("X-ELS-Status", "").split(" - ")[0] or "not entitled"
        stats[status] += 1
        if stats[status] == 5 and not stats["ok"] and status == "AUTHENTICATION_ERROR":
            log.warning("Elsevier: the first 5 papers sent to it were all refused with AUTHENTICATION_ERROR, "
                        "so Elsevier does not recognise this machine as a subscriber. Run on the "
                        "university network or VPN, or add ELSEVIER_INSTTOKEN to .secrets.")
        return None, f"HTTP 403: {status}", url
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}", url
    if not r.content.startswith(b"%PDF-"):
        return None, f"got {r.headers.get('Content-Type', '?')}, not a PDF", url
    if "first page" in r.headers.get("X-ELS-Status", "").lower():
        stats["first_page"] += 1
        return None, "first page only: not entitled to the full text", url
    pages = pdf_pages(r.content)
    if pages is not None and pages <= 1:
        stats["first_page"] += 1
        return None, "1-page PDF: probably a first-page preview (not entitled)", url
    stats["ok"] += 1
    return r.content, "", url


# -- Wiley ---------------------------------------------------------------------------------
# Wiley TDM API. Wiley's own TDM page could not be read (HTTP 403 to automated fetches); this follows
# Wiley's client https://github.com/WileyLabs/tdm-client (read 2026-12-04) and a live test:
#   GET https://api.wiley.com/onlinelibrary/tdm/v1/articles/{doi, fully URL-encoded incl. the slash}
#   Wiley-TDM-Client-Token: the token (WILEY_TDM_TOKEN). Access is by IP address only: the request
#     must come from the subscribing institution's network (not off campus, not the cloud).
#   302 to a one-off download URL on alm.wiley.com (no token in it): followed without the token.
#   403 access denied (not entitled, or IP not recognised); 404 unknown DOI.
#   Rate limit: 60 requests per 10 minutes (and at most 3 a second), reported in the response
#   headers CR-TDM-Rate-Limit, CR-TDM-Rate-Limit-Remaining and CR-TDM-Rate-Limit-Reset (epoch ms):
#   when the window is used up, wait for its reset rather than retrying blindly.
# Tested 2026-12-04 on the university network: 3 of 3 closed candidates returned complete PDFs.
WILEY_API = "https://api.wiley.com/onlinelibrary/tdm/v1/articles/"


def _wiley_wait_for_window(state: dict):
    if state.get("remaining", 1) > 0:
        return
    wait = state.get("reset", time.time() + 600) - time.time() + 1
    if wait > 0:
        log.warning("    Wiley: %s-request limit for this 10-minute window reached; waiting %ds for it "
                    "to reset (%s)", state.get("limit", 60), wait,
                    datetime.fromtimestamp(time.time() + wait).strftime("%H:%M:%S"))
        time.sleep(wait)
    state.pop("remaining", None)


def _wiley_note_window(state: dict, r: requests.Response):
    h = r.headers
    if h.get("CR-TDM-Rate-Limit-Remaining", "").isdigit():
        state["remaining"] = int(h["CR-TDM-Rate-Limit-Remaining"])
    if h.get("CR-TDM-Rate-Limit-Reset", "").isdigit():
        state["reset"] = int(h["CR-TDM-Rate-Limit-Reset"]) / 1000
    if h.get("CR-TDM-Rate-Limit", "").isdigit():
        state["limit"] = int(h["CR-TDM-Rate-Limit"])
    if "remaining" in state:
        log.debug("    Wiley: %s requests left in this window", state["remaining"])


def fetch_wiley(row: dict, secrets: dict, fetcher: Fetcher):
    url = WILEY_API + urllib.parse.quote(row["doi"], safe="")
    headers = {"Wiley-TDM-Client-Token": secrets["WILEY_TDM_TOKEN"]}
    state, stats = fetcher.state["Wiley"], fetcher.stats["Wiley"]

    for attempt in range(2):  # a 429 means the window is used up: wait for its reset, try once more
        _wiley_wait_for_window(state)
        r = fetcher.request(url, headers=headers, what="Wiley", allow_redirects=False,
                            give_up=lambda r: True)
        _wiley_note_window(state, r)
        if r.status_code != 429:
            break
        state["remaining"] = 0
        state.setdefault("reset", time.time() + 600)
    for _ in range(3):  # follow the redirect to the download URL, without the token off api.wiley.com
        if r.status_code not in (301, 302, 303, 307, 308) or not r.headers.get("Location"):
            break
        target = urllib.parse.urljoin(r.url, r.headers["Location"])
        same_host = urllib.parse.urlparse(target).hostname == "api.wiley.com"
        r = fetcher.request(target, headers=headers if same_host else None, what="Wiley download",
                            allow_redirects=False)

    if r.status_code == 401:
        raise PublisherUnavailable("HTTP 401: token missing or rejected")
    if r.status_code == 429:
        raise PublisherUnavailable("HTTP 429: still rate-limited after waiting for the window to reset")
    if r.status_code == 403:
        stats["403"] += 1
        if stats["403"] == 5 and not stats["ok"]:
            log.warning("Wiley: the first 5 papers sent to it were all refused (HTTP 403). Wiley's TDM access "
                        "is by IP address only: run on the university network, not off campus or in the cloud.")
        return None, "HTTP 403: access denied (not entitled, or IP not recognised)", url
    if r.status_code == 404:
        return None, "HTTP 404: DOI unknown to Wiley", url
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}", url
    if not r.content.startswith(b"%PDF-"):
        return None, f"got {r.headers.get('Content-Type', '?')}, not a PDF", url
    stats["ok"] += 1
    return r.content, "", url


PUBLISHER_FETCHERS = {
    "Elsevier": fetch_elsevier,
    "Wiley": fetch_wiley,
}


# ---------------------------------------------------------------------------- checks

def is_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1024:
        return False
    with open(path, "rb") as f:
        head = f.read(5)
        f.seek(-1024, os.SEEK_END)
        tail = f.read()
    return head == b"%PDF-" and b"%%EOF" in tail


def words(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]{3,}", s)


def title_match(path: Path, title: str) -> str:
    if not shutil.which("pdftotext"):
        return ""
    res = subprocess.run(["pdftotext", "-l", "2", "-enc", "UTF-8", str(path), "-"],
                         capture_output=True, text=True)
    found, want = set(words(res.stdout)), words(title)
    return str(round(sum(w in found for w in want) / len(want), 2)) if want else ""


def first_page_label(path: Path) -> str:
    """The non-research article-type label near the top of the PDF's first page, as printed
    (e.g. "EDITORIAL", "NEWS & REPORTS"), or "" if there is none or pdftotext is missing."""
    if not shutil.which("pdftotext"):
        return ""
    res = subprocess.run(["pdftotext", "-l", "1", "-enc", "UTF-8", str(path), "-"],
                         capture_output=True, text=True)
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()][:LABEL_LINES]
    for line in lines:
        norm = " ".join(re.sub(r"^[\W_]+|[\W_]+$", "", line.lower()).split())
        if NON_RESEARCH_LABEL.fullmatch(norm) or WELCOME_LINE.search(line):
            return line[:80]
    return ""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def size(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} kB"


# ---------------------------------------------------------------------------- attempts log

class AttemptLog:
    """attempts.csv, appended a row at a time so an interrupted run keeps its record."""

    def __init__(self, path: Path, enabled: bool):
        self.path, self.rows, self.file = path, 0, None
        self.ok_route: dict[str, tuple[str, str]] = {}  # openalex_id -> (route, at) of its last download
        if path.exists():
            with open(path, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r["outcome"] == "ok":
                        self.ok_route[r["openalex_id"]] = (r["route"], r["at"])
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = not path.exists()
            self.file = open(path, "a", newline="", encoding="utf-8")
            self.writer = csv.DictWriter(self.file, fieldnames=ATTEMPT_COLUMNS, lineterminator="\n")
            if new:
                self.writer.writeheader()

    def add(self, **row):
        if self.file:
            self.writer.writerow(row)
            self.file.flush()
            self.rows += 1

    def close(self):
        if self.file:
            self.file.close()


# ---------------------------------------------------------------------------- selection

class Collector:
    def __init__(self, fetcher: Fetcher, pdf_dir: Path, attempts: AttemptLog, label_mode: str = "off"):
        self.fetcher, self.pdf_dir, self.attempts = fetcher, pdf_dir, attempts
        self.label_mode = label_mode
        self.warned: set[str] = set()
        self.rejected: dict[str, str] = {}  # openalex_id -> first-page label that ruled it out

    def pdf_path(self, row) -> Path:
        return self.pdf_dir / f"{row['openalex_id']}.pdf"

    @staticmethod
    def label(row) -> str:
        source = row["closed_publisher_group"] or row["publisher"] or row["journal"] or "?"
        return f"{row['openalex_id']} {row['access_group']} #{row['rank_in_group']} · {source} · {row['field']}"

    def warn_once(self, key: str, msg: str, *args):
        if key not in self.warned:
            self.warned.add(key)
            log.warning(msg, *args)

    def reject_label(self, row) -> str:
        """With first_page_label: reject, the non-research label on the PDF on disk, if any (and
        the candidate is remembered as rejected, so it is neither taken nor downloaded again)."""
        if self.label_mode != "reject":
            return ""
        label = first_page_label(self.pdf_path(row))
        if label:
            self.rejected[row["openalex_id"]] = label
        return label

    def existing(self, row) -> dict | None:
        if self.fetcher.dry_run or not is_pdf(self.pdf_path(row)):
            return None
        if label := self.reject_label(row):
            log.info("  ✗ %s: already downloaded, but its first page says %r: not a research paper",
                     self.label(row), label)
            return None
        route, at = self.attempts.ok_route.get(row["openalex_id"], ("manual", ""))
        return {"route": route, "fetched_at": at}

    def try_fetch(self, row) -> dict | None:
        reasons, error = [], False
        for route in self.fetcher.routes:
            entry = {"openalex_id": row["openalex_id"], "domain": row["domain"], "year": row["year"],
                     "access_group": row["access_group"], "route": route, "at": now()}
            started = time.monotonic()
            try:
                data, note, url = getattr(self.fetcher, route)(row)
            except BudgetExhausted as e:
                self.attempts.add(**entry, url=row["openalex_content_url"], outcome="budget exhausted", note=str(e))
                raise StopRun(f"OpenAlex refused a download ({e}): the daily budget looks used up. "
                              "Rerun tomorrow to continue.") from e
            except PublisherUnavailable as e:
                publisher = row["closed_publisher_group"]
                log.error("%s: %s. Not trying %s again this run; its papers fall to the next "
                          "candidates (or backfill).", publisher, e, publisher)
                self.fetcher.disabled[publisher] = str(e)
                data, note, url = None, f"{publisher} unavailable: {e}", ""
                error = True
            except NotImplementedError as e:
                self.warn_once(f"impl:{row['closed_publisher_group']}",
                               "%s: no fetch function written yet (PUBLISHER_FETCHERS), so its "
                               "candidates cannot come from the publisher route.", row["closed_publisher_group"])
                data, note, url = None, f"not implemented: {e}", ""
            except requests.RequestException as e:
                code = getattr(e.response, "status_code", None)
                data, note, url = None, f"HTTP {code}" if code else type(e).__name__, ""
                error = True
            if data is None and note.startswith("no ") and "in .secrets" in note:
                self.warn_once(f"key:{row['closed_publisher_group']}", "%s: %s; its publisher route "
                               "will fail until the key is added.", row["closed_publisher_group"], note)
            entry.update(url=url, note=note)
            if data is None:
                log.debug("    %s: %s", route, note)
                reasons.append(f"{route}: {note}")
                if url or error:  # a request was made; skipped routes are only logged
                    self.attempts.add(**entry, outcome="failed" if error else "unavailable")
                continue
            if self.fetcher.dry_run:
                log.info("  ✓ %s: would use %s", self.label(row), route)
                return {"route": route, "fetched_at": ""}
            seconds = time.monotonic() - started
            fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=self.pdf_dir)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if is_pdf(Path(tmp)):
                os.chmod(tmp, 0o644)
                os.replace(tmp, self.pdf_path(row))
                label = self.reject_label(row)
                self.attempts.add(**{**entry, "note": f"first page says {label!r}: rejected" if label else note},
                                  outcome="ok", bytes=len(data))
                spend = f" · OpenAlex spend ${self.fetcher.paid * OPENALEX_PRICE:.2f}" if route == "openalex" else ""
                if label:  # the PDF stays on disk so a rerun does not pay for it again
                    log.info("  ✗ %s: %s, %s, but its first page says %r: not a research paper%s",
                             self.label(row), route, size(len(data)), label, spend)
                    return None
                log.info("  ✓ %s: %s, %s in %.1fs%s", self.label(row), route, size(len(data)), seconds, spend)
                return {"route": route, "fetched_at": entry["at"]}
            os.remove(tmp)
            log.debug("    %s: response was not a PDF (%s)", route, size(len(data)))
            reasons.append(f"{route}: not a PDF ({size(len(data))})")
            self.attempts.add(**entry, outcome="not a PDF", bytes=len(data))
            error = True
        (log.warning if error else log.info)("  ✗ %s: %s", self.label(row), "; ".join(reasons) or "no routes left")
        return None

    def fill(self, candidates: list[dict], need: int, chosen: list[dict], filled_for: str = "") -> int:
        """Add up to `need` rows to `chosen`: PDFs already on disk first, then fetches."""
        taken = {r["openalex_id"] for r in chosen}
        got = 0
        for pass_ in ("existing", "fetch"):
            for row in candidates:
                if got >= need:
                    return got
                if row["openalex_id"] in taken or row["openalex_id"] in self.rejected:
                    continue
                if pass_ == "existing":
                    result = self.existing(row)
                    if result:
                        log.info("  ✓ %s: already downloaded (%s)", self.label(row), result["route"])
                else:
                    result = self.try_fetch(row)
                if result:
                    chosen.append({**row, **result, "filled_for": filled_for})
                    taken.add(row["openalex_id"])
                    got += 1
        return got


# ---------------------------------------------------------------------------- main

def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def setup_logging(verbose: bool, quiet: bool, log_file: Path | None):
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.DEBUG if verbose else logging.WARNING if quiet else logging.INFO)
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    handlers = [console]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
        handlers.append(fh)
    log.setLevel(logging.DEBUG)
    for h in handlers:
        log.addHandler(h)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("candidates", type=Path, nargs="?", default=DATASET / "source" / "candidates.csv",
                    help="candidates.csv from build_candidates.py")
    ap.add_argument("out_dir", type=Path, nargs="?", default=DATASET)
    ap.add_argument("--config", type=Path, default=DATASET / "config.yaml")
    ap.add_argument("--dry-run", action="store_true",
                    help="download nothing: show what would be picked, assuming every listed "
                         "OpenAlex PDF or oa_pdf_url works and no publisher API does yet")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--timeout", type=float, default=120)
    noise = ap.add_mutually_exclusive_group()
    noise.add_argument("-v", "--verbose", action="store_true", help="also log why each route had no PDF")
    noise.add_argument("-q", "--quiet", action="store_true", help="only warnings and the summary")
    ap.add_argument("--log-file", type=Path, help="also write the full (verbose) log here")
    a = ap.parse_args()
    setup_logging(a.verbose, a.quiet, a.log_file)
    started = time.monotonic()

    cfg = load_config(a.config)
    on = {g: ", ".join(p for p in PUBLISHERS if cfg["publishers"][p][g]) or "none" for g in ("closed", "open")}
    log.info("%s from %s", "DRY RUN: nothing will be downloaded. Planning" if a.dry_run else "Collecting PDFs",
             a.candidates)
    log.info("Config %s: routes %s · publisher API for closed papers: %s · for open papers: %s · "
             "%d journal(s) excluded · %s checkerboard · backfill %s",
             a.config, " → ".join(cfg["routes"]), on["closed"], on["open"],
             len(cfg["exclude_journals"]), cfg["checkerboard"], "on" if cfg["backfill"] else "off")
    nr = cfg["non_research"]
    log.info("Non-research filter: skip unreferenced items of up to %d pages %s · first-page label check: %s",
             nr["max_pages"], "on" if nr["skip_unreferenced"] else "off", nr["first_page_label"])

    rows = read_csv(a.candidates)
    if nr["skip_unreferenced"] and "referenced_works_count" not in rows[0]:
        raise SystemExit(f"{a.candidates} has no referenced_works_count/page_span columns, which "
                         "non_research.skip_unreferenced needs. Add them with:\n  python3 "
                         "factors/datasets/trial3-100papers/scripts/enrich_candidates.py")
    # Domain positions come from the whole pool, before exclusions, so the checkerboard is the same
    # for every batch drawn from it.
    domain_index = {d: i for i, d in enumerate(dict.fromkeys(r["domain"] for r in rows))}
    for csv_path, ids in cfg["exclude_papers"].items():
        before = len(rows)
        rows = [r for r in rows if r["openalex_id"] not in ids]
        log.info("Excluding %d papers already in %s (%d of them in this pool)",
                 len(ids), csv_path, before - len(rows))
    cells: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in rows:
        cells[(r["domain"], int(r["year"]))].append(r)
    order = sorted(cells, key=lambda c: (domain_index[c[0]], c[1]))
    quotas = {c: cell_quota(domain_index[c[0]], c[1], cfg["checkerboard"] == "flipped") for c in order}
    target = Counter()
    for q in quotas.values():
        target.update(q)
    skipped = Counter(r["access_group"] for r in rows if not usable(r, cfg))
    non_research = [r for r in rows if non_research_reason(r, cfg)]
    log.info("%d candidates in %d cells; the config skips %d open and %d closed (%d of them as likely "
             "non-research: no references, at most %d pages)", len(rows), len(cells), skipped["open"],
             skipped["closed"], len(non_research), nr["max_pages"])
    for r in non_research:
        log.debug("  skipped as likely non-research (%s): %s %s", non_research_reason(r, cfg),
                  r["openalex_id"], r["title"][:80])
    log.info("Target: %d papers (%d open, %d closed)", sum(target.values()), target["open"], target["closed"])

    pdf_dir = a.out_dir / "content" / "pdfs"
    papers_csv = a.out_dir / "papers.csv"
    secrets = {}
    if not a.dry_run:
        pdf_dir.mkdir(parents=True, exist_ok=True)
        secrets = load_secrets()
        secrets.setdefault("OPENALEX_API_KEY", os.environ.get("OPENALEX_API_KEY", ""))
        if "openalex" in cfg["routes"]:
            if secrets["OPENALEX_API_KEY"]:
                log.info("OpenAlex API key found: $1/day budget, i.e. 100 PDFs at $%.2f", OPENALEX_PRICE)
            else:
                log.warning("No OPENALEX_API_KEY: the content endpoint's keyless budget is $0.10/day "
                            "shared per IP, about 10 PDFs.")
        on_disk = sum(1 for r in rows if is_pdf(pdf_dir / f"{r['openalex_id']}.pdf"))
        log.info("PDFs already on disk for %d candidates; they count first and are not re-downloaded", on_disk)
    attempts = AttemptLog(a.out_dir / "source" / "attempts.csv", enabled=not a.dry_run)

    fetcher = Fetcher(cfg, secrets, a.delay, a.timeout, a.dry_run)
    collector = Collector(fetcher, pdf_dir, attempts, nr["first_page_label"])
    selected, shortfalls, interrupted = [], [], False
    try:
        for i, cell in enumerate(order, 1):
            domain, year = cell
            quota = quotas[cell]
            by_group = {g: sorted((r for r in cells[cell] if r["access_group"] == g and usable(r, cfg)),
                                  key=lambda r: int(r["rank_in_group"])) for g in quota}
            log.info("[%2d/%d] %s %d: need %d open + %d closed (%d open, %d closed candidates usable)",
                     i, len(order), domain, year, quota["open"], quota["closed"],
                     len(by_group["open"]), len(by_group["closed"]))
            chosen: list[dict] = []
            missing = {g: n - collector.fill(by_group[g], n, chosen) for g, n in quota.items()}
            for group, short in missing.items():
                if short and cfg["backfill"]:  # take the rest from the other group, best-ranked first
                    other = [g for g in quota if g != group][0]
                    log.info("  backfilling %d %s slot(s) from %s candidates", short, group, other)
                    missing[group] -= collector.fill(by_group[other], short, chosen, filled_for=group)
            chosen.sort(key=lambda r: int(r["rank_in_cell"]))
            selected.extend(chosen)
            short_text = ", ".join(f"{n} {g}" for g, n in missing.items() if n)
            if short_text:
                shortfalls.append(f"{domain} {year}: short {short_text}")
            elapsed = timedelta(seconds=int(time.monotonic() - started))
            (log.warning if short_text else log.info)(
                "[%2d/%d] %s %d: %d/%d%s · total %d/%d · OpenAlex spend $%.2f · %s elapsed",
                i, len(order), domain, year, len(chosen), sum(quota.values()),
                f" (short {short_text})" if short_text else "", len(selected), sum(target.values()),
                fetcher.paid * OPENALEX_PRICE, elapsed)
    except (KeyboardInterrupt, StopRun) as e:
        interrupted = True
        log.error("%s PDFs downloaded so far are kept and attempts.csv is up to date; rerun to "
                  "finish (papers.csv is not rewritten).", e if isinstance(e, StopRun) else "Interrupted.")
    finally:
        attempts.close()

    by_route = Counter(r["route"] for r in selected)
    by_group = Counter(r["access_group"] for r in selected)
    backfilled = Counter(r["filled_for"] for r in selected if r["filled_for"])
    elapsed = timedelta(seconds=int(time.monotonic() - started))
    log.warning("Selected %d/%d (%d/%d open, %d/%d closed) in %s; by route: %s",
                len(selected), sum(target.values()), by_group["open"], target["open"],
                by_group["closed"], target["closed"], elapsed,
                ", ".join(f"{k} {v}" for k, v in by_route.most_common()) or "none")
    for group, n in backfilled.items():
        other = "open" if group == "closed" else "closed"
        log.warning("Backfilled: %d %s slot(s) filled with %s papers (filled_for=%s in papers.csv)",
                    n, group, other, group)
    if shortfalls:
        log.warning("%d cell(s) short:\n  %s", len(shortfalls), "\n  ".join(shortfalls))
    if collector.rejected:
        log.warning("%d PDF(s) rejected because their first page marks them as non-research (kept in %s, "
                    "never selected):\n  %s", len(collector.rejected), pdf_dir,
                    "\n  ".join(f"{i}: {lab!r}" for i, lab in collector.rejected.items()))
    if a.dry_run:
        log.warning("Dry run: nothing downloaded. OpenAlex PDFs it would buy: %d ($%.2f).",
                    by_route["openalex"], by_route["openalex"] * OPENALEX_PRICE)
        return
    log.warning("OpenAlex PDFs bought this run: %d ($%.2f); %d attempt(s) appended to %s",
                fetcher.paid, fetcher.paid * OPENALEX_PRICE, attempts.rows, attempts.path)
    if interrupted:
        return

    log.info("Checking %d PDFs (sha256, title match) and writing %s", len(selected), papers_csv)
    cols = ["paper_id"] + list(rows[0]) + EXTRA_COLUMNS
    low, flagged = [], []
    with open(papers_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in selected:
            path = collector.pdf_path(r)
            match = title_match(path, r["title"])
            if match and float(match) < LOW_TITLE_MATCH:
                low.append(f"{r['openalex_id']} ({match}): {r['title'][:80]}")
            label = first_page_label(path) if nr["first_page_label"] != "off" else ""
            if label:
                flagged.append(f"{r['openalex_id']} ({label!r}): {r['title'][:80]}")
            w.writerow({**r, "paper_id": r["openalex_id"], "pdf_path": path.relative_to(a.out_dir),
                        "bytes": path.stat().st_size, "sha256": sha256(path), "title_match": match,
                        "first_page_label": label})
    if low:
        log.warning("%d PDF(s) with title_match below %.1f; check by hand that they are the right paper:\n  %s",
                    len(low), LOW_TITLE_MATCH, "\n  ".join(low))
    if flagged:
        log.warning("%d selected PDF(s) whose first page marks them as non-research (first_page_label in "
                    "papers.csv); check them, or set non_research.first_page_label: reject:\n  %s",
                    len(flagged), "\n  ".join(flagged))
    log.warning("Wrote %s (%d papers)", papers_csv, len(selected))


if __name__ == "__main__":
    main()
