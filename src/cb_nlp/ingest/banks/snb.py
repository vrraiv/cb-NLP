"""Swiss National Bank: quarterly monetary policy assessments, news-conference remarks, summaries.

Source: the SNB's own decisions page, ``/en/the-snb/mandates-goals/monetary-policy/decisions``,
which lists every assessment (press release ``pre_YYYYMMDD``), the Chairman's introductory remarks
at the news conference (``ref_YYYYMMDD_*``) and, since September 2025, the *Summary of discussion*
(``zus_YYYYMMDD``) back to 2000. The page is the meeting spine; documents never create meetings.

Documents are the English PDFs (older pages are PDF-only; newer ones duplicate the PDF as HTML):
``/public/asset/en/www-snb-ch/<path>/publications0_en/<slug>.en.pdf``.

  * ``assessment``            monetary policy assessment press release     (statement)
  * ``introductory_remarks``  news-conference remarks by the Governing Board (pressconf)
  * ``summary_of_discussions`` published ~4 weeks after the assessment, from Sept 2025 (minutes)

The plan says the SNB publishes no minutes: that is no longer true (summaries from Sept 2025).
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta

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
from cb_nlp.ingest.banks.htmlutil import clean
from cb_nlp.ingest.banks.pdfutil import pdf_paragraphs

log = logging.getLogger(__name__)

CODE = "snb"
PARSER_VERSION = "1"
BASE = "https://www.snb.ch"
DECISIONS = f"{BASE}/en/the-snb/mandates-goals/monetary-policy/decisions"
DOC_SUBTYPES = (
    ("statement", "assessment"),
    ("pressconf", "introductory_remarks"),
    ("minutes", "summary_of_discussions"),
)
# Off-schedule decision outside the four quarterly assessments (end of the EUR/CHF minimum rate).
UNSCHEDULED = {date(2015, 1, 15)}
# Press releases on the decisions page that are not monetary policy decisions (COVID facilities).
NOT_DECISIONS = {date(2020, 3, 25), date(2020, 5, 11)}
# News conferences: June and December only until September 2022, then every assessment. The
# March 2015 conference followed the January floor removal.
QUARTERLY_CONFERENCES_FROM = date(2022, 9, 1)
EXTRA_CONFERENCES = {date(2015, 3, 19)}
FIRST_SUMMARY_MEETING = date(2025, 9, 1)  # summaries start with the September 2025 assessment
SUMMARY_LAG_DAYS = 30  # observed: exactly four weeks after the assessment

_ID_RE = re.compile(r"/((pre|ref|zus)_(\d{8})[^/]*)$")
_SUMMARY_TITLE_RE = re.compile(r"assessment of ([A-Z][a-z]+) (\d{4}): Summary of discussion")


# Two pages whose PDF does not follow the usual file name (read off the page's own link).
PDF_OVERRIDES = {
    "pre_20250619_2": "publications1_en/pre_20250619_2.en.pdf",
    "pre_20240620": "publications0_en/pre_20240620_e.pdf",
}


def pdf_url(href: str) -> str:
    """Decisions-page link ``/en/publications/communication/.../pre_X`` -> English PDF URL."""
    path = href.split("?")[0].removeprefix("/en/")
    slug = path.rsplit("/", 1)[-1]
    tail = PDF_OVERRIDES.get(slug, f"publications0_en/{slug}.en.pdf")
    return f"{BASE}/public/asset/en/www-snb-ch/{path}/{tail}"


def parse_decisions(html: str) -> list[tuple[str, date, str, str]]:
    """(kind pre|ref|zus, date from the URL, title, href) for every item of the decisions page."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.select("a.m-mixed-list-item[href]"):
        m = _ID_RE.search(a["href"])
        text = a.select_one(".m-mixed-list-item__text")
        if not m or text is None:
            continue
        out.append(
            (m[2], parse_date(m[3], "%Y%m%d"), clean(normalize_text(text.get_text())), a["href"])
        )
    return out


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    raw = store.get(
        DECISIONS, bank=CODE, doc_type="calendar", relpath=f"{CODE}/calendar/decisions.html",
        refresh=True,
    )  # fmt: skip
    if raw is None:
        return Discovery([], [], [f"decisions page unavailable: {DECISIONS}"])
    items = parse_decisions(raw.decode("utf-8-sig"))
    meetings: dict[date, Meeting] = {}
    refs: list[DocRef] = []
    for kind, d, title, href in items:
        if kind != "pre" or not start <= d <= end:
            continue
        if d in NOT_DECISIONS:
            notes.append(f"skipped {d}: not a monetary policy decision: {title[:70]}")
            continue
        if not title.startswith("Monetary policy assessment") and d not in UNSCHEDULED:
            notes.append(f"skipped {d}: {title[:70]}")
            continue
        if d in meetings:
            notes.append(f"DUPLICATE assessment {d}: {href} (dropped)")
            continue
        meetings[d] = Meeting(CODE, None, d, d in UNSCHEDULED, DECISIONS, d)
        refs.append(DocRef(CODE, "statement", "assessment", d, pdf_url(href), "pdf", d, title))
    by_month = {(d.year, d.month): d for d in meetings}
    for kind, d, title, href in items:
        if not start <= d <= end:
            continue
        if kind == "ref" and "ntroductory" in title:
            if d in meetings:
                refs.append(
                    DocRef(
                        CODE, "pressconf", "introductory_remarks", d, pdf_url(href), "pdf", d, title
                    )
                )
            else:
                notes.append(f"{d}: introductory remarks without a meeting in the spine")
        elif kind == "zus":
            m = _SUMMARY_TITLE_RE.search(title)
            target = by_month.get((int(m[2]), month_number(m[1]))) if m else None
            if target is None:
                notes.append(f"{d}: summary {title!r} has no meeting in the spine")
                continue
            refs.append(
                DocRef(
                    CODE,
                    "minutes",
                    "summary_of_discussions",
                    target,
                    pdf_url(href),
                    "pdf",
                    d,
                    title,
                )
            )
    seen: set[str] = set()
    uniq = []
    for r in refs:
        if r.doc_id in seen:
            notes.append(f"DUPLICATE {r.doc_id}: {r.url} (dropped)")
            continue
        seen.add(r.doc_id)
        uniq.append(r)
    return Discovery([meetings[d] for d in sorted(meetings)], uniq, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "summary_of_discussions":
        if d < FIRST_SUMMARY_MEETING:
            return "SNB published no summaries of discussion before the September 2025 assessment"
        if today < d + timedelta(days=SUMMARY_LAG_DAYS):
            return "summary of discussion not yet due (about four weeks after)"
    if doc_subtype == "introductory_remarks":
        if d in UNSCHEDULED:
            return "unscheduled decision: no news-conference remarks published"
        if d < QUARTERLY_CONFERENCES_FROM and d.month in (3, 9) and d not in EXTRA_CONFERENCES:
            return "no news conference at March/September assessments (half-yearly until 2022)"
    return None


# --------------------------------------------------------------------------------------------

_DATE_HDR = r"(?:Zurich|Berne|Zurich/Berne|Bern),? \d{1,2} [A-Z][a-z]+ \d{4}"
_FURNITURE = (
    # first-page letterhead of press releases / summaries
    re.compile(r"^(?:Press release|Summary|Speech)\s+Communications P\.O\. Box.*?snb\.ch\s*"),
    re.compile(rf"(?:{_DATE_HDR}|\d{{1,2}} [A-Z][a-z]+ \d{{4}})\s+(?:Press release|Summary)\b\s*"),
    re.compile(r"\bNews conference\b\s*"),  # running header (the text says "news conference")
    re.compile(r"\s*\bPage \d+\s*/\s*\d+\s*"),
    re.compile(rf"(?:(?:Half-yearly|End-of-year)\s+)?Media News Conference(?:\s+{_DATE_HDR})?\s*"),
    re.compile(r"\bEmbargo \d{1,2} [A-Z][a-z]+ \d{4},? \d{1,2}[.:]\d{2}\s*[ap]m\s*"),
)
# Letterhead of the remarks: "News conference Embargo <date>, 10.00 am Introductory remarks by <names
# and titles>" up to the first words of the text itself.
_REMARKS_HEAD = re.compile(
    r"^.{0,400}?Introductory [Rr]emarks by .{0,400}?(?=(?:Ladies and gentlemen|Monetary policy decision"
    r"|Good morning|Welcome|Dear|It is my pleasure))",
    re.DOTALL,
)
_EMBARGO_RE = re.compile(r"Embargo (\d{1,2} [A-Z][a-z]+ \d{4})")
_REL_RE = re.compile(_DATE_HDR)
_COMMUNICATED_RE = re.compile(
    r"communicated its monetary policy decision to the public on (\d{1,2}) ([A-Z][a-z]+) (\d{4})"
)


def _strip(p: str) -> str:
    p = _REMARKS_HEAD.sub("", p, count=1)
    for rx in _FURNITURE:
        p = rx.sub(" ", p)
    return re.sub(r"\s{2,}", " ", p).strip()


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    paras = pdf_paragraphs(raw)
    warnings: list[str] = []
    release = None
    for p in paras[:3]:
        m = _REL_RE.search(p)
        if m:
            release = parse_date(re.sub(r"^[A-Za-z/]+,? ", "", m[0]), "%d %B %Y")
            break
    if release is None:
        m = _EMBARGO_RE.search(" ".join(paras[:2]))
        release = parse_date(m[1], "%d %B %Y") if m else None
    if release is None:
        release = ref.release_date
        warnings.append("no date line in the PDF")
    stated = (release, release) if release else None
    if ref.doc_subtype == "summary_of_discussions":
        stated = None
        for p in paras[:6]:
            m = _COMMUNICATED_RE.search(p)
            if m:
                d = date(int(m[3]), month_number(m[2]), int(m[1]))
                stated = (d, d)
                break
        if stated is None:
            warnings.append("decision date not found")
    body = [q for q in (_strip(p) for p in paras) if q]
    text = "\n\n".join(body)
    # opening statements are a single official turn (plan: pressconf_turns)
    turns = [Turn("SNB Governing Board", "official", text)] if ref.doc_type == "pressconf" else []
    return ParsedDoc(
        title=ref.title,
        text=text,
        turns=turns,
        release_date=release,
        stated_dates=stated,
        warnings=warnings,
    )
