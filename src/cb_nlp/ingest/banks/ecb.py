"""European Central Bank: monetary policy decisions, accounts, press-conference statements.

Source: the ECB's own per-year listing fragments (``.../index_include.en.html``), which carry an
ISO date and the English URL of every item:

  * ``press/govcdec/mopo/{Y}/`` : decisions archive. The meeting spine is its "Monetary policy
    decisions" releases (one per Governing Council monetary policy meeting; decision date = the
    release date, day 2 of the meeting) plus the extraordinary 2020-03-18 meeting (PEPP).
  * ``press/press_conference/monetary-policy-statement/{Y}/``: statement + Q&A pages
  * ``press/accounts/{Y}/``: accounts of the monetary policy meetings (from the January 2015 meeting)

Document subtypes: ``mp_decisions`` (statement), ``account`` (minutes), ``statement_qa`` (pressconf).
The ECB publishes no historical meeting calendar (only the future one), so ``start_date`` is null
(not inferred as decision date minus one) except for the single-day extraordinary meeting.
``announcement_date`` = decision release date. Accounts state the true meeting dates and are
cross-checked against the decision date in build.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from cb_nlp.ingest.banks.base import (
    Discovery,
    DocRef,
    Meeting,
    ParsedDoc,
    Store,
    Turn,
    month_number,
    normalize_text,
    parse_date,
)
from cb_nlp.ingest.banks.htmlutil import blocks, clean

log = logging.getLogger(__name__)

CODE = "ecb"
PARSER_VERSION = "3"
BASE = "https://www.ecb.europa.eu"
DOC_SUBTYPES = (
    ("statement", "mp_decisions"),
    ("minutes", "account"),
    ("pressconf", "statement_qa"),
)
# Extraordinary Governing Council meeting with a policy decision outside the 8-a-year schedule.
EXTRAORDINARY = {date(2020, 3, 18): "pr200318"}  # key: date; value: marker in the release URL
ACCOUNT_LAG_DAYS = 36  # accounts follow ~4 weeks after (5 over the Christmas break)


def listing_url(kind: str, year: int) -> str:
    path = {
        "mopo": "press/govcdec/mopo",
        "statement": "press/press_conference/monetary-policy-statement",
        "account": "press/accounts",
    }[kind]
    return f"{BASE}/{path}/{year}/html/index_include.en.html"


@dataclass(frozen=True)
class Item:
    day: date
    title: str
    url: str


def parse_listing(html: str, source: str) -> list[Item]:
    """(iso date, title, English URL) of every entry of a listing fragment."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for dt in soup.find_all("dt", attrs={"isodate": True}):
        dd = dt.find_next_sibling("dd")
        a = dd.select_one("div.title a") if dd else None
        if a is None or not a.get("href"):
            continue
        out.append(
            Item(
                parse_date(dt["isodate"], "%Y-%m-%d"),
                clean(normalize_text(a.get_text())),
                urljoin(source, a["href"]),
            )
        )
    return out


_DAY_RE = re.compile(
    r"(\d{1,2})(?:\s+([A-Z][a-z]+))?(?:\s*(?:-|–|and)\s*(\d{1,2}))?\s+([A-Z][a-z]+)\s+(\d{4})"
)


def parse_day_range(text: str) -> tuple[date, date] | None:
    """Last ``11-12 September 2024`` / ``22 October 2015`` / ``30 April-1 May 2020`` in ``text``."""
    last = None
    for m in _DAY_RE.finditer(clean(normalize_text(text))):
        last = m
    if last is None:
        return None
    d1, m1, d2, m2, y = last.groups()
    try:
        end_month = month_number(m2)
        start_month = month_number(m1) if m1 else end_month
        end = date(int(y), end_month, int(d2 or d1))
        start = date(int(y), start_month, int(d1))
    except ValueError:
        return None
    return start, end


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    items: dict[str, list[Item]] = {"mopo": [], "statement": [], "account": []}
    for kind in items:
        for year in range(start.year, end.year + 1):
            url = listing_url(kind, year)
            raw = store.get(
                url,
                bank=CODE,
                doc_type="calendar",
                relpath=f"{CODE}/calendar/{kind}_{year}.html",
                refresh=year == end.year,  # the current year's listing grows
            )
            if raw is None:
                notes.append(f"{kind} listing {year} unavailable: {url}")
                continue
            items[kind] += parse_listing(raw.decode("utf-8-sig"), url)

    meetings: dict[date, Meeting] = {}
    refs: list[DocRef] = []
    seen_urls: set[str] = set()
    for it in sorted(items["mopo"], key=lambda i: i.day):
        if it.url in seen_urls or not start <= it.day <= end or it.url.endswith(".pdf"):
            continue
        extra = EXTRAORDINARY.get(it.day)
        if it.title.lower() == "monetary policy decisions":
            src = listing_url("mopo", it.day.year)
            # start_date unknown: the ECB publishes no historical calendar (not inferred)
            meetings[it.day] = Meeting(CODE, None, it.day, False, src, it.day)
        elif extra and extra in it.url:
            src = listing_url("mopo", it.day.year)
            meetings[it.day] = Meeting(CODE, it.day, it.day, True, src, it.day)
        else:
            continue
        seen_urls.add(it.url)
        refs.append(
            DocRef(CODE, "statement", "mp_decisions", it.day, it.url, "html", title=it.title)
        )
    for it in items["mopo"]:
        if (
            start <= it.day <= end
            and it.day not in meetings
            and not it.url.endswith(".pdf")
            and it.title.lower() != "monetary policy statement (with q&a)"
            and not it.title.startswith(("Meeting of", "Combined", "Account", "President"))
        ):
            notes.append(f"skipped {it.day} (not a meeting release): {it.title[:70]}")

    decision_days = sorted(meetings)
    for it in sorted(items["statement"], key=lambda i: i.day):
        if "(with Q&A)" not in it.title and "Introductory statement" not in it.title:
            continue
        if it.day in meetings and it.url not in seen_urls:
            seen_urls.add(it.url)
            refs.append(DocRef(CODE, "pressconf", "statement_qa", it.day, it.url, "html"))
        elif start <= it.day <= end and it.day not in meetings:
            notes.append(f"{it.day}: statement page without a meeting in the spine: {it.url}")
    for it in sorted(items["account"], key=lambda i: i.day):
        if it.url in seen_urls or it.url.endswith(".pdf") or "/press/accounts/" not in it.url:
            continue
        seen_urls.add(it.url)
        rng = parse_day_range(it.title) if it.title.startswith("Meeting of") else None
        if rng and rng[1] in meetings:
            target = rng[1]
        elif rng:
            # a dated account of a meeting outside the spine (e.g. the 7 July 2021 strategy
            # review meeting, or the 25 June 2025 meeting): not a monetary policy meeting
            notes.append(f"account {it.url}: meeting {rng[1]} is not in the spine, skipped")
            continue
        else:
            prior = [d for d in decision_days if d < it.day]
            target = prior[-1] if prior else None
        if target is None:
            notes.append(f"account released {it.day} has no meeting in range: {it.url}")
            continue
        refs.append(DocRef(CODE, "minutes", "account", target, it.url, "html", release_date=it.day))
    dups = {}
    for r in refs:
        if r.doc_id in dups:
            notes.append(f"DUPLICATE {r.doc_id}: {dups[r.doc_id]} vs {r.url} (second dropped)")
        dups.setdefault(r.doc_id, r.url)
    refs = [r for r in refs if dups[r.doc_id] == r.url]
    return Discovery([meetings[d] for d in decision_days], refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "statement_qa" and d in EXTRAORDINARY:
        return "extraordinary meeting: no press conference"
    if doc_subtype == "account" and today < d + timedelta(days=ACCOUNT_LAG_DAYS):
        return "account not yet due"
    return None


# --------------------------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------------------------

_MARKER_RE = re.compile(r"^\*\s*\*\s*\*$")
_ANSWER_PREFIX_RE = re.compile(r"^([A-Z][\w'’\-]+): ")


def _is_bold_only(p) -> bool:
    strong = p.find(["strong", "b"])
    if strong is None:
        return False
    return clean(strong.get_text()) == clean(p.get_text())


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    soup = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
    main = soup.select_one("main") or soup
    h1 = main.select_one("div.title h1")
    title = clean(normalize_text(h1.get_text())) if h1 else None
    if title and title.isupper() and soup.title:  # old layout: h1 is just "PRESS CONFERENCE"
        title = clean(normalize_text(soup.title.get_text()))
    # several div.section exist (search widget, breadcrumb, content): the content is the longest
    sections = main.select("div.section")
    if not sections:
        raise ValueError("no div.section")
    sec = max(sections, key=lambda x: len(x.get_text()))
    warnings: list[str] = []

    pub = main.select_one(".ecb-publicationDate, .ecb-pressContentPubDate")
    subtitle = main.select_one("h2.ecb-pressContentSubtitle")
    release = None
    if pub is not None:
        rng = parse_day_range(pub.get_text())
        release = rng[1] if rng else None
    # pre-2018 layout: "..., Frankfurt am Main, 27 April 2017". An account's subtitle gives the
    # dates of the meeting, not of the account (published about four weeks later): accounts
    # without a publication date take the listing date instead.
    if release is None and subtitle is not None and ref.doc_subtype != "account":
        rng = parse_day_range(subtitle.get_text())
        release = rng[1] if rng else None
    if release is None and ref.release_date is None:
        warnings.append("no publication date")  # accounts take the listing date instead
    stated = None
    if ref.doc_subtype == "account":
        # 2015 pages have a plain <h2> subtitle; the Apr 2018 one omits the year
        h2 = subtitle or sec.find("h2")
        line = clean(normalize_text(h2.get_text(" "))) if h2 else ""
        stated = parse_day_range(line + " " + (title or ""))
        if stated is None:
            m = re.search(r"(\d{1,2})(?:-(\d{1,2}))? ([A-Z][a-z]+)\s*$", line)
            if m:
                try:
                    mon = month_number(m[3])
                    stated = (
                        date(ref.meeting_date.year, mon, int(m[1])),
                        date(ref.meeting_date.year, mon, int(m[2] or m[1])),
                    )
                except ValueError:
                    stated = None
        if stated is None:
            warnings.append("meeting dates not found")
    elif ref.doc_subtype in ("mp_decisions", "statement_qa") and release:
        stated = (release, release)

    if pub is not None:
        pub.extract()  # keep the date out of the body text
    paras: list[str] = []
    turns: list[Turn] = []
    qa_started = False
    bold_style = False
    opener = "ECB"
    if subtitle is not None:
        m = re.match(r"(.*?),\s*President", clean(subtitle.get_text(" ")))
        if m:
            opener = m[1]

    def flush(kind, speaker, buf):
        if buf:
            turns.append(Turn(speaker, kind, "\n\n".join(buf)))

    cur: tuple[str, str] | None = None
    buf: list[str] = []
    body = sec.find("article", recursive=False) or sec  # 2015 pages wrap the text in <article>
    for el in body.find_all(True, recursive=False):
        if el is subtitle or el is pub or (el.name == "a" and "arrow" in (el.get("class") or [])):
            continue
        for b in blocks(BeautifulSoup(f"<div>{el}</div>", "html.parser").div):
            if _MARKER_RE.match(b):
                continue
            paras.append(b)
            if ref.doc_subtype != "statement_qa":
                continue
            if el.name == "p" and (_is_bold_only(el) or b.startswith("Question:")):
                qa_started = True
                bold_style = _is_bold_only(el)
                text = re.sub(r"^Question:\s*", "", b)
                key = ("journalist", "Question")
            elif qa_started and el.name == "p":
                m = _ANSWER_PREFIX_RE.match(b)
                if m:
                    text, key = b[m.end() :], ("official", m[1])
                elif cur is not None and cur[0] == "official" and cur[1] != opener:
                    text, key = b, cur  # continuation of the answer
                elif cur is not None and cur[0] == "journalist" and not bold_style:
                    text, key = b, cur  # follow-up paragraph of a "Question:" block
                else:
                    text, key = b, ("official", "Answer")
            else:
                text = b
                key = ("official", opener)
            if key != cur:
                if cur:
                    flush(cur[0], cur[1], buf)
                cur, buf = key, []
            buf.append(text)
    if cur:
        flush(cur[0], cur[1], buf)
    if ref.doc_subtype == "statement_qa" and not any(t.role == "journalist" for t in turns):
        warnings.append("no questions found")
    return ParsedDoc(
        title=title,
        text="\n\n".join(paras),
        release_date=release,
        stated_dates=stated,
        turns=turns,
        warnings=warnings,
    )
