"""Bank of Japan: Statements on Monetary Policy, Summary of Opinions, Minutes of the MPM.

Source: the BoJ's own meeting tables, https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm
(current and next year) and ``past.htm`` (one table per year back to 2010). One table row is one
Monetary Policy Meeting (MPM): meeting dates, link to the statement, and (later) links to the
Summary of Opinions and the Minutes. Rows are therefore the spine, independent of which
documents exist. The Minutes and the Summary of Opinions are released after the *next* meeting
/ about ten days later; they are attached to the meeting they are about (the row they sit in).

All documents are the English PDFs (the tables also link HTML for some years; PDFs exist for all).
The Governor's press-conference transcripts are not published in English on the site (only the
Japanese ``/about/press/kaiken_*`` pages), so there is no press-conference subtype.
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
    month_number,
    normalize_text,
    parse_date,
)
from cb_nlp.ingest.banks.htmlutil import clean
from cb_nlp.ingest.banks.pdfutil import pdf_paragraphs

log = logging.getLogger(__name__)

CODE = "boj"
PARSER_VERSION = "3"
BASE = "https://www.boj.or.jp"
CURRENT = f"{BASE}/en/mopo/mpmsche_minu/index.htm"
PAST = f"{BASE}/en/mopo/mpmsche_minu/past.htm"
DOC_SUBTYPES = (
    ("statement", "mp_statement"),
    ("minutes", "summary_of_opinions"),
    ("minutes", "minutes"),
)
# Single-day meetings held outside the schedule (the calendar labels them only by date).
UNSCHEDULED = {date(2020, 3, 16), date(2020, 5, 22)}
FIRST_OPINIONS_MEETING = date(2015, 12, 18)  # Summary of Opinions starts with the Dec 2015 MPM
OPINIONS_LAG_DAYS = 16
# Unscheduled one-day meeting whose release-schedule row shows "-" for the Summary of Opinions.
NO_OPINIONS = {date(2020, 5, 22): "unscheduled meeting: no Summary of Opinions published"}
MINUTES_LAG_DAYS = 66  # released after the next meeting; observed lag 40-62 days


@dataclass
class Row:
    year: int
    start: date
    end: date
    statement: str | None
    opinions: str | None
    minutes: str | None
    opinions_release: date | None
    minutes_release: date | None
    source: str


_DAY_RE = re.compile(r"(?:([A-Z][a-z]+)\.?\s+)?(\d{1,2})\s*\(")
_REL_RE = re.compile(r"^([A-Z][a-z]+)\.?\s+(\d{1,2})\s*\([^)]*\)(?:,\s*(\d{4}))?")


def _cell_text(td) -> str:
    t = clean(normalize_text(td.get_text(" ")))
    return t


def _first_pdf(td, source: str) -> str | None:
    for a in td.find_all("a", href=True):
        if a["href"].lower().endswith(".pdf"):
            return urljoin(source, a["href"])
    return None


def _release(td, meeting_end: date) -> date | None:
    """Release date printed without a year: the first such date on/after the meeting."""
    m = _REL_RE.match(_cell_text(td))
    if not m:
        return None
    mon = month_number(m[1])
    for y in [int(m[3])] if m[3] else [meeting_end.year, meeting_end.year + 1]:
        try:
            d = date(y, mon, int(m[2]))
        except ValueError:
            return None
        if d >= meeting_end:
            return d
    return None


def parse_schedule(html: str, source: str) -> list[Row]:
    soup = BeautifulSoup(html, "html.parser")
    rows: list[Row] = []
    for table in soup.find_all("table"):
        cap = table.find("caption")
        ym = re.search(r"(\d{4})\s*$", cap.get_text(strip=True)) if cap else None
        if not ym:
            continue
        year = int(ym[1])
        heads = [clean(th.get_text(" ")) for th in table.find_all("th")]
        heads = [h for h in heads if h != "Release Schedule"]
        col = {}
        for i, h in enumerate(heads):
            hl = h.lower()
            if "summary of opinions" in hl:
                col["opinions"] = i
            elif "minutes" in hl:
                col["minutes"] = i
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 3:
                continue
            days = _DAY_RE.findall(_cell_text(tds[0]).split("[")[0])
            if not days:
                continue
            ds, mon = [], None
            for m, d in days:
                mon = month_number(m) if m else mon
                ds.append(date(year, mon, int(d)))
            start, end = ds[0], ds[-1]
            row = Row(year, start, end, _first_pdf(tds[0], source), None, None, None, None, source)
            for key, i in col.items():
                if i < len(tds):
                    link, rel = _first_pdf(tds[i], source), _release(tds[i], end)
                    setattr(row, key, link)
                    setattr(row, f"{key}_release", rel)
            rows.append(row)
    return rows


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    rows: list[Row] = []
    for url, rel, refresh in ((CURRENT, "current.html", True), (PAST, "past.html", False)):
        raw = store.get(
            url, bank=CODE, doc_type="calendar", relpath=f"{CODE}/calendar/{rel}", refresh=refresh
        )
        if raw is None:
            notes.append(f"schedule page unavailable: {url}")
            continue
        rows += parse_schedule(raw.decode("utf-8-sig"), url)
    by_end: dict[date, Row] = {}
    for r in rows:
        by_end.setdefault(r.end, r)
    meetings, refs = [], []
    for d in sorted(by_end):
        r = by_end[d]
        if not start <= d <= end:
            continue
        meetings.append(Meeting(CODE, r.start, d, d in UNSCHEDULED, r.source, d))
        if r.statement:
            refs.append(DocRef(CODE, "statement", "mp_statement", d, r.statement, "pdf"))
        if r.opinions:
            refs.append(
                DocRef(
                    CODE,
                    "minutes",
                    "summary_of_opinions",
                    d,
                    r.opinions,
                    "pdf",
                    release_date=r.opinions_release,
                )
            )
        if r.minutes:
            refs.append(
                DocRef(
                    CODE, "minutes", "minutes", d, r.minutes, "pdf", release_date=r.minutes_release
                )
            )
    return Discovery(meetings, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "summary_of_opinions":
        if d in NO_OPINIONS:
            return NO_OPINIONS[d]
        if d < FIRST_OPINIONS_MEETING:
            return "Summary of Opinions not published before the Dec 2015 meeting"
        if today < d + timedelta(days=OPINIONS_LAG_DAYS):
            return "Summary of Opinions not yet due"
    if doc_subtype == "minutes" and today < d + timedelta(days=MINUTES_LAG_DAYS):
        return "minutes not yet due (released after the next meeting)"
    return None


# --------------------------------------------------------------------------------------------

_DATE_LINE_RE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
_HEAD_DATE_RE = re.compile(r"^([A-Z][a-z]+ \d{1,2}, \d{4})")
_BOILER_RE = re.compile(
    r"^(Not to be released|Japan Standard Time on|Please contact the Bank|Secretariat of the Policy"
    r"|P\.O\. Box|Please credit the source|document\.$|\(English translation|Bank of Japan$)"
)
_ON_RE = re.compile(r"on ([A-Z][a-z]+) (\d{1,2})(?: and (?:([A-Z][a-z]+) )?(\d{1,2}))?, (\d{4})")


_NOTICE_RES = (
    re.compile(r"\(English translation[^)]*\)\s*"),
    re.compile(r"Please contact the Bank of Japan at the address below.*?commercial purposes\.\s*"),
    re.compile(r"Please credit the source when quoting, reproducing, or copying[^.]*\.\s*"),
)


# A numbered section title of the minutes that the PDF layout leaves in the middle of a paragraph:
# in most minutes "I. Summary of Staff Reports ..." follows the attendance list on the same line,
# so the first sentences of the staff review were read as part of that list.
_SECTION_START_RE = re.compile(
    r"(?<=\S) (?=[IVX]{1,4}\. (?:Summary of (?:Staff Reports|Discussions)"
    r"|Remarks by Government Representatives|Votes\b|Approval of the|Discussion (?:on|regarding)"
    r"|Amendment to))"
)


def _strip_notices(p: str) -> str:
    for rx in _NOTICE_RES:
        p = rx.sub("", p)
    return p.strip()


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    paras = []
    for p in pdf_paragraphs(raw):
        # Word bullets come out as private-use glyphs (U+F06C...): each bullet is a paragraph
        for piece in re.split(r"\s*[-]\s*", p):
            piece = _strip_notices(piece)
            if piece:
                paras.append(piece)
    if ref.doc_subtype == "minutes":
        paras = [piece for p in paras for piece in _SECTION_START_RE.split(p)]
    warnings: list[str] = []
    release = None
    for i, p in enumerate(paras[:6]):
        m = _HEAD_DATE_RE.match(p)
        if m:
            release = parse_date(m[1], "%B %d, %Y")
            paras[i] = re.sub(r"^Bank of Japan\s*", "", _HEAD_DATE_RE.sub("", p).strip())
            break
    if release is None:
        warnings.append("no date line")
    body = []
    stated = None
    for i, p in enumerate(paras):
        if ref.doc_subtype != "mp_statement" and stated is None and i < 12:
            m = _ON_RE.search(p)
            if m:
                y = int(m[5])
                m1 = month_number(m[1])
                m2 = month_number(m[3]) if m[3] else m1
                stated = (date(y, m1, int(m[2])), date(y, m2, int(m[4] or m[2])))
        if i < 12 and (_DATE_LINE_RE.match(p) or _BOILER_RE.match(p)):
            continue
        if ref.doc_subtype == "mp_statement" and re.fullmatch(r"\(?Reference\)?", p):
            break  # attendance / release-schedule annex
        if _BOILER_RE.match(p) and "Secretariat" in p:
            continue
        body.append(p)
    if ref.doc_subtype == "mp_statement":
        stated = (release, release) if release else None
    elif stated is None:
        warnings.append("meeting dates not found")
    title = body[0] if body else None
    return ParsedDoc(
        title=title,
        text="\n\n".join(body),
        release_date=release,
        stated_dates=stated,
        warnings=warnings,
    )
