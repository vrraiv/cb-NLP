"""Bank of England: MPC summary and minutes, press-conference opening remarks and transcripts,
the 11 March 2020 joint decision release and the June 2020 press-briefing transcript.

ACCESS. ``https://www.bankofengland.co.uk/robots.txt`` (``User-agent: *``) disallows only
``/boeapps/...``, ``/error``, ``/forms``, ``/mfsd``, ``/search`` and ``/test-folder``; the generic
User-Agent works and nothing here is blocked. ``/search`` is never requested.

Sources (all from the bank's own site):

  * The XML sitemap (``/_api/sitemap/getsitemap``) is the page index. Its meeting pages are
    ``/monetary-policy-summary-and-minutes/{Y}/{slug}`` (Aug 2015 onwards; 2015-16 slugs are
    ``mpc-{month}-{Y}``; 2020 has two specials) and, for Jan-Jul 2015 (the old scheme),
    ``/news/2015/{month}/mpc-{month}-2015`` (decision) and
    ``/minutes/2015/monetary-policy-committee-{month}-2015`` (minutes, ~2 weeks later).
  * Dates are read from the page body (``Published on`` and "meeting ending on D Month YYYY"),
    never from slugs. ``decision_date`` is the last day of the meeting; ``announcement_date`` is
    the publication date of the decision. From Aug 2015 summary and minutes are published
    together, the day after the meeting ends (decision day is the same day for the 19 March 2020
    special).
  * Press conferences are held at the Inflation Report / Monetary Policy Report meetings only.
    Each report page (``/inflation-report/{Y}/{month}-{Y}`` to Aug 2019,
    ``/monetary-policy-report/{Y}/{month}-{Y}`` from Nov 2019, and two 2020 pages under
    ``/report/2020/``) links an opening-remarks PDF and a Q&A transcript PDF. File names vary,
    so the links are read off each page. The 11 March 2020 conference has its own news page.
    Before Aug 2015 the report (and conference) came about a week after the decision, so a
    conference is paired with the latest decision announced up to ``PAIR_DAYS`` before it.
  * Two documents sit outside those patterns. The decision of the special meeting ending on
    10 March 2020 was announced on the 11th in a ``/news/`` release of the Bank's three policy
    committees (``DECISION_RELEASES``); the meeting's own page, published on the 13th, carries
    the minutes only. After the June 2020 meeting (not a report meeting) the Bank held a press
    briefing by telephone and linked its transcript from the meeting page (``PRESS_BRIEFINGS``).
  * ``mpcvoting.xlsx`` is saved to raw (calendar) only; it is not parsed here. It is the
    cross-check for the meeting spine (its "Bank Rate Decisions" sheet).

Document subtypes:

  * ``mp_summary_minutes`` (statement) Aug 2015 onwards: the Monetary Policy Summary and the
    minutes. The HTML page carries both only from ``MINUTES_IN_HTML_FROM``; before that the HTML
    page is the summary alone and the minutes are in the PDF linked from it, so the PDF is the
    source there (``source_format`` says which). ``parse`` warns if a page disagrees with the rule.
  * ``mp_decision`` (statement) and ``minutes`` (minutes), Jan-Jul 2015 only. The minutes page
    is a vote stub; the minutes themselves are the linked PDF.
  * ``opening_remarks`` and ``pressconf_transcript`` (pressconf): PDFs. The transcript is split
    into turns; slides PDFs are not ingested.
  * ``joint_decision_release`` (statement), 11 March 2020 only: the HTML news release in which
    the MPC, the FPC and the PRC announced their measures together. Its MPC section is the
    decision text of the 10 March meeting; the FPC and PRC sections (countercyclical capital
    buffer, supervisory guidance) are kept, because ``text`` is the document as published.
  * ``press_briefing_transcript`` (pressconf), June 2020 only: the Q&A transcript of the "MPC
    decision press briefing" (PDF), split into turns like a press-conference transcript. It has
    no opening remarks and no report, so it is not a ``pressconf_transcript``.

Not ingested: the full Inflation / Monetary Policy Reports.
"""

from __future__ import annotations

import itertools
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from cb_nlp.ingest.banks.base import (
    Discovery,
    DocRef,
    Meeting,
    ParsedDoc,
    Store,
    Turn,
    month_number,
    normalize_text,
)
from cb_nlp.ingest.banks.htmlutil import clean
from cb_nlp.ingest.banks.pdfutil import paragraphs, pdf_lines, strip_furniture

log = logging.getLogger(__name__)

CODE = "boe"
PARSER_VERSION = "1"
BASE = "https://www.bankofengland.co.uk"
SITEMAP_URL = f"{BASE}/_api/sitemap/getsitemap"
VOTING_URL = f"{BASE}/-/media/boe/files/monetary-policy-summary-and-minutes/mpcvoting.xlsx"
DOC_SUBTYPES = (
    ("statement", "mp_summary_minutes"),
    ("statement", "mp_decision"),
    ("minutes", "minutes"),
    ("pressconf", "opening_remarks"),
    ("pressconf", "pressconf_transcript"),
    ("statement", "joint_decision_release"),
    ("pressconf", "press_briefing_transcript"),
)

# --------------------------------------------------------------------------------------------
# Date rules (verified against every page 2015-2026; ``parse``/``discover`` note disagreements)
# --------------------------------------------------------------------------------------------

NEW_SCHEME_FROM = date(2015, 8, 5)  # first meeting with summary and minutes published together
MINUTES_IN_HTML_FROM = date(2021, 8, 4)  # first meeting whose HTML page carries the minutes
PAIR_DAYS = 10  # a report/conference follows its decision by 0 days (Aug 2015 on) to ~7 (earlier)
# Unscheduled meetings of March 2020 (decision_date = last day of the meeting).
UNSCHEDULED = {date(2020, 3, 10), date(2020, 3, 19)}
# 10 March: the cut was announced on the 11th (press conference); the minutes page is dated the 13th.
# 8 May 2015 (no override): the meeting was held on 7 and 8 May, the day after the general election,
# and the decision was published on Monday 11 May, the date stamped on the release page.
ANNOUNCED = {date(2020, 3, 10): date(2020, 3, 11)}
PRESSCONF_UNSCHEDULED = {date(2020, 3, 10)}
# Decisions announced in a news release of their own (keyed by the meeting's last day). The
# 11 March 2020 package was issued jointly by the MPC, the FPC and the PRC.
DECISION_RELEASES = {
    date(2020, 3, 10): (
        "/news/2020/march/boe-measures-to-respond-to-the-economic-shock-from-covid-19"
    ),
}
# Meetings outside the report cycle followed by a press briefing whose transcript was published.
PRESS_BRIEFINGS = {date(2020, 6, 17)}
# Months (of the meeting's last day) with a press conference.
_REGULAR_MONTHS = (2, 5, 8, 11)
PRESSCONF_MONTHS: dict[int, tuple[int, ...]] = {y: _REGULAR_MONTHS for y in range(2015, 2026)} | {
    2020: (1, 5, 8, 11),
    2026: (2, 4, 7, 11),
}

# --------------------------------------------------------------------------------------------
# Sitemap
# --------------------------------------------------------------------------------------------

_SUMMARY_RE = re.compile(r"^/monetary-policy-summary-and-minutes/(\d{4})/([a-z0-9-]+)$")
_OLD_DECISION_RE = re.compile(r"^/news/(2015)/([a-z]+)/mpc-([a-z]+)-2015$")
_OLD_MINUTES_RE = re.compile(r"^/minutes/(2015)/monetary-policy-committee-([a-z]+)-2015$")
_REPORT_RES = (
    re.compile(r"^/inflation-report/(\d{4})/([a-z]+-\d{4})$"),
    re.compile(r"^/monetary-policy-report/(\d{4})/([a-z]+-\d{4})$"),
    re.compile(r"^/report/2020/(monetary-policy-report-financial-stability-report-[a-z]+-2020)$"),
    re.compile(r"^/news/2020/march/(press-conference-11-march-2020)$"),
)
_MONTH_SLUG_RE = re.compile(r"(?:^|-)([a-z]{3,9})-(\d{4})$")
_OLD_MONTHS = {"january", "february", "march", "april", "may", "june", "july"}


def sitemap_paths(xml: str) -> list[str]:
    """Site paths (no host) of every ``<loc>`` in the sitemap."""
    out = []
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        if loc.startswith(BASE):
            out.append(loc[len(BASE) :])
    return out


def _slug_month_start(slug: str) -> date | None:
    m = _MONTH_SLUG_RE.search(slug)
    if not m:
        return None
    try:
        return date(int(m[2]), month_number(m[1]), 1)
    except ValueError:
        return None


def _calendar_relpath(path: str) -> str:
    return f"{CODE}/calendar/{path.strip('/').replace('/', '_')}.html"


# --------------------------------------------------------------------------------------------
# Page parsing (HTML meeting pages and report pages)
# --------------------------------------------------------------------------------------------

_DMY = r"(\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})"
_PUBLISHED_RE = re.compile(r"Published on\s+" + _DMY)
_HELD_RE = re.compile(r"[Mm]eeting held on (\d{1,2}) and (\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})")
_END_RES = (
    re.compile(r"[Mm]eetings? ending\s+(?:on\s+)?" + _DMY),
    re.compile(r"[Mm]eeting on\s+" + _DMY),
)
_END_NOYEAR_RE = re.compile(r"[Mm]eeting (?:ending )?on (\d{1,2})\s+([A-Z][a-z]+)\b(?!\s+\d{4})")
_NUMBERED_RE = re.compile(r"^\d{1,2}:\s")
_MINUTES_HEAD_RE = re.compile(
    r"^Minutes of the (?:special )?Monetary Policy Committee", re.IGNORECASE
)
_PLACEHOLDER_RE = re.compile(r"will be published|to be published", re.IGNORECASE)


def _dmy(day: str, mon: str, year: str) -> date | None:
    try:
        return date(int(year), month_number(mon), int(day))
    except ValueError:
        return None


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


@dataclass
class Page:
    path: str
    title: str
    published: date | None
    ended: date | None  # last day of the meeting, from the page text
    started: date | None  # first day, only where the page says "held on 7 and 8 January 2015"
    lead: list[str]  # banner description
    paras: list[str]
    has_minutes: bool  # the HTML body carries the minutes, not just the summary
    placeholder: bool
    pdfs: list[tuple[str, str]] = field(default_factory=list)  # (link text, absolute url)

    @property
    def text(self) -> str:
        return "\n\n".join(self.paras)


def _block_text(el: Tag) -> str:
    return clean(normalize_text(el.get_text(" ")))


def body_paragraphs(root: Tag) -> list[str]:
    """Headings, paragraphs and list items of a content block, in order, nothing nested twice."""
    out: list[str] = []
    for el in root.find_all(["h2", "h3", "h4", "h5", "p", "li", "tr"]):
        if el.name == "p" and el.find_parent("li") is not None:
            continue
        if el.name == "li" and el.find_parent("li") is not None:
            continue
        if el.name == "tr":
            cells = [_block_text(c) for c in el.find_all(["td", "th"])]
            text = ", ".join(c for c in cells if c)
        elif el.name in ("p", "li"):
            for br in el.find_all("br"):
                br.replace_with("\n")
            lines = [clean(normalize_text(x)) for x in el.get_text().split("\n")]
            text = "\n".join(x for x in lines if x)
        else:
            text = _block_text(el)
        if text:
            out.append(text)
    return out


def _body_blocks(main: Tag) -> list[Tag]:
    """Outermost ``content-block`` divs of the page body, in order.

    The banner, the related-links box and a block that is only a PDF link (the sidebar
    "Download the minutes ..." box) are not body text. The ``Published on`` line is not used as
    an anchor: on some pages its column closes before the body begins.
    """
    out = []
    for blk in main.find_all("div", class_="content-block"):
        if blk.find_parent("div", class_="content-block") is not None:
            continue
        if blk.find_parent(class_=("page-banner", "related-links-wrap", "container-latest")):
            continue
        text = clean(blk.get_text(" "))
        if not text or (
            len(text) < 200 and blk.find("a", href=re.compile(r"\.pdf", re.IGNORECASE))
        ):
            continue
        out.append(blk)
    return out


def parse_page(html: str, path: str, base: str = BASE) -> Page:
    """Title, dates, body paragraphs and PDF links of a meeting page.

    The body is the page's ``content-block`` divs (a page may have several). The banner
    description (``lead``) is kept apart: on thin pages it is the only summary text in the HTML.
    """
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = clean(normalize_text(h1.get_text())) if h1 else clean(soup.title.get_text() or "")
    pub_el = soup.select_one("div.published-date")
    published = None
    paras: list[str] = []
    if pub_el is not None:
        m = _PUBLISHED_RE.search(clean(pub_el.get_text(" ")))
        published = _dmy(*m.groups()) if m else None
        blocks = _body_blocks(soup.find("main") or soup)
        for blk in blocks:
            paras += body_paragraphs(blk)
        if not blocks:  # no content-block at all: the paragraphs sitting beside the date
            pub_el.extract()
            paras = body_paragraphs(pub_el.parent) if pub_el.parent else []
    desc = soup.select_one("div.page-description")
    lead = body_paragraphs(desc) if desc is not None else []
    if desc is not None and not lead:
        lead = [clean(normalize_text(desc.get_text(" ")))]
    text = "\n".join(paras)
    started, ended = meeting_dates(text, published)
    if ended is None:
        started, ended = meeting_dates("\n".join([title, *lead]), published)
    n_numbered = sum(1 for p in paras if _NUMBERED_RE.match(p))
    has_minutes = n_numbered >= 5 or any(len(p) < 140 and _MINUTES_HEAD_RE.match(p) for p in paras)
    placeholder = bool(_PLACEHOLDER_RE.search(text)) and len(text) < 1000
    pdfs = []
    for a in (soup.find("main") or soup).find_all("a", href=True):
        href = a["href"]
        if href.lower().split("?")[0].endswith(".pdf"):
            pdfs.append((clean(normalize_text(a.get_text(" "))), urljoin(base + path, href)))
    return Page(path, title, published, ended, started, lead, paras, has_minutes, placeholder, pdfs)


def meeting_dates(text: str, published: date | None) -> tuple[date | None, date | None]:
    """(first day or None, last day) of the meeting a text refers to, else (None, None).

    Forms: "meeting held on 7 and 8 January 2015", "meeting ending (on) 4 November 2026",
    "special meeting on 19 March 2020", and the year-less "meeting on 8 July" (year taken from
    the publication date).
    """
    text = clean(normalize_text(text))
    m = _HELD_RE.search(text)
    if m:
        return _dmy(m[1], m[3], m[4]), _dmy(m[2], m[3], m[4])
    for rx in _END_RES:
        m = rx.search(text)
        if m:
            return None, _dmy(*m.groups())
    m = _END_NOYEAR_RE.search(text)
    if m and published is not None:
        return None, _dmy(m[1], m[2], str(published.year))
    return None, None


_ANCHOR_RE = re.compile(r"<a\s[^>]*?href=\"([^\"]+)\"[^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)


def parse_report_page(html: str, path: str) -> tuple[date | None, list[tuple[str, str]]]:
    """(publication date, PDF links) of an Inflation / Monetary Policy Report page.

    These pages are 3-7 MB, so this reads them with regexes instead of building a tree.
    """
    m = _PUBLISHED_RE.search(html[:400_000]) or _PUBLISHED_RE.search(html)
    published = _dmy(*m.groups()) if m else None
    pdfs = []
    for href, inner in _ANCHOR_RE.findall(html):
        if href.lower().split("?")[0].endswith(".pdf"):
            text = clean(normalize_text(re.sub(r"<[^>]+>", " ", inner)))
            pdfs.append((text, urljoin(BASE + path, href.replace("&amp;", "&"))))
    return published, pdfs


# --------------------------------------------------------------------------------------------
# Press-conference link classification
# --------------------------------------------------------------------------------------------


def classify_pc_link(text: str, url: str) -> str | None:
    """``opening_remarks`` / ``pressconf_transcript`` for a report-page PDF link, else None.

    Slides are excluded first: the Feb 2023 slides file is named ``...-opening-remarks-slides``.
    """
    name = url.lower().rsplit("/", 1)[-1]
    low = (text + " " + name).lower()
    if "slides" in low or "interview" in low:
        return None
    if "transcript" in low:
        return "pressconf_transcript"
    if "opening" in low:
        return "opening_remarks"
    return None


# --------------------------------------------------------------------------------------------
# Loading pages
# --------------------------------------------------------------------------------------------


@dataclass
class Loaded:
    summary: list[Page] = field(default_factory=list)  # /monetary-policy-summary-and-minutes/
    old_decision: list[Page] = field(default_factory=list)  # Jan-Jul 2015
    old_minutes: list[Page] = field(default_factory=list)
    releases: list[Page] = field(default_factory=list)  # DECISION_RELEASES pages
    reports: list[tuple[str, date | None, list[tuple[str, str]]]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _fetch_html(store: Store, path: str, refresh: bool) -> str | None:
    raw = store.get(
        BASE + path,
        bank=CODE,
        doc_type="calendar",
        relpath=_calendar_relpath(path),
        refresh=refresh,
    )
    return _decode(raw) if raw is not None else None


def load_pages(store: Store, start: date, end: date) -> Loaded:
    """Sitemap, then every candidate meeting page and report page in range (all saved to raw)."""
    out = Loaded()
    raw = store.get(
        SITEMAP_URL,
        bank=CODE,
        doc_type="calendar",
        relpath=f"{CODE}/calendar/sitemap.xml",
        refresh=True,
    )
    if raw is None:
        out.notes.append(f"sitemap unavailable: {SITEMAP_URL}")
        return out
    # the xlsx voting history is kept in raw for the spine cross-check (not parsed here)
    store.get(
        VOTING_URL,
        bank=CODE,
        doc_type="calendar",
        relpath=f"{CODE}/calendar/mpcvoting.xlsx",
        refresh=True,
    )
    paths = sorted(set(sitemap_paths(_decode(raw))))
    cur = end.year

    def in_years(year: str) -> bool:
        return start.year <= int(year) <= end.year

    for path in paths:
        m = _SUMMARY_RE.match(path)
        if m and in_years(m[1]):
            ms = _slug_month_start(m[2])
            if ms is not None and not start.replace(day=1) <= ms <= end:
                if ms > end:
                    out.notes.append(f"{path}: month starts after {end}; not fetched")
                continue
            html = _fetch_html(store, path, refresh=int(m[1]) == cur)
            if html is None:
                out.notes.append(f"meeting page unavailable: {path}")
            else:
                out.summary.append(parse_page(html, path))
            continue
        m = _OLD_DECISION_RE.match(path)
        if m and m[2] == m[3] and m[2] in _OLD_MONTHS and in_years(m[1]):
            html = _fetch_html(store, path, refresh=False)
            if html is None:
                out.notes.append(f"decision page unavailable: {path}")
            else:
                out.old_decision.append(parse_page(html, path))
            continue
        m = _OLD_MINUTES_RE.match(path)
        if m and m[2] in _OLD_MONTHS and in_years(m[1]):
            html = _fetch_html(store, path, refresh=False)
            if html is None:
                out.notes.append(f"minutes page unavailable: {path}")
            else:
                out.old_minutes.append(parse_page(html, path))
            continue
        if path in DECISION_RELEASES.values():
            if in_years(path.split("/")[2]):
                html = _fetch_html(store, path, refresh=False)
                if html is None:
                    out.notes.append(f"decision release unavailable: {path}")
                else:
                    out.releases.append(parse_page(html, path))
            continue
        for rx in _REPORT_RES:
            m = rx.match(path)
            if m:
                year = path.split("/")[2] if "/report/" not in path else "2020"
                if path.startswith("/news/2020"):
                    year = "2020"
                if not in_years(year):
                    break
                html = _fetch_html(store, path, refresh=int(year) == cur)
                if html is None:
                    out.notes.append(f"report page unavailable: {path}")
                else:
                    pub, pdfs = parse_report_page(html, path)
                    out.reports.append((path, pub, pdfs))
                break
    return out


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------

_MINUTES_PDF_DIR = "/files/monetary-policy-summary-and-minutes/"


def minutes_pdf(page: Page) -> str | None:
    """The summary-and-minutes (or minutes) PDF linked from a meeting page, if one is clear.

    A page may also link another meeting's minutes (the 2017 pages link Feb 2018) or a press
    briefing transcript, so transcripts are dropped and, if several remain, the one whose file
    name ends with this page's own slug wins.
    """
    urls = [u for _t, u in page.pdfs if _MINUTES_PDF_DIR in u and "transcript" not in u.lower()]
    urls = list(dict.fromkeys(urls))
    if len(urls) > 1:
        core = page.path.rsplit("/", 1)[-1].removeprefix("mpc-")
        urls = [u for u in urls if u.lower().endswith(f"{core}.pdf")]
    return urls[0] if len(urls) == 1 else None


def briefing_transcripts(page: Page) -> list[str]:
    """Press-briefing transcript PDFs linked from a meeting page (June 2020 is the only one)."""
    urls = [
        u
        for t, u in page.pdfs
        if _MINUTES_PDF_DIR in u and "transcript" in f"{t} {u.rsplit('/', 1)[-1]}".lower()
    ]
    return list(dict.fromkeys(urls))


def pdf_meeting_end(raw: bytes) -> date | None:
    """Last day of the meeting, from the cover of a summary-and-minutes PDF (first two pages)."""
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        text = " ".join((pg.extract_text() or "") for pg in pdf.pages[:2])
    return meeting_dates(text, None)[1]


def _meeting_page_dates(
    store: Store, pg: Page, notes: list[str]
) -> tuple[date | None, date | None]:
    """(start, end) of a page's meeting: from the page text, else from its PDF's cover."""
    if pg.ended is not None:
        return pg.started, pg.ended
    pdf = minutes_pdf(pg)
    if pdf is None:
        return None, None
    raw = store.get(
        pdf,
        bank=CODE,
        doc_type="calendar",
        relpath=_calendar_relpath(pg.path).removesuffix(".html") + ".pdf",
        magic=b"%PDF-",
    )
    if raw is None:
        return None, None
    end = pdf_meeting_end(raw)
    if end is not None:
        notes.append(f"{pg.path}: meeting date {end} read from the PDF cover (page text has none)")
    return None, end


def pdf_header_date(raw: bytes) -> date | None:
    """First full date (``Thursday 6 November 2025``) in the first page of a press-conference PDF."""
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        text = clean(normalize_text((pdf.pages[0].extract_text() or "")[:600]))
    m = re.search(_DMY, text)
    return _dmy(*m.groups()) if m else None


def _report_date_from_pdf(store: Store, path: str, pdfs: list[tuple[str, str]]) -> date | None:
    for text, url in pdfs:
        if classify_pc_link(text, url) == "opening_remarks" and "/-/media/boe/files/" in url:
            raw = store.get(
                url,
                bank=CODE,
                doc_type="calendar",
                relpath=_calendar_relpath(path).removesuffix(".html") + "_opening.pdf",
                magic=b"%PDF-",
            )
            return pdf_header_date(raw) if raw else None
    return None


def _url(path: str) -> str:
    return BASE + path


def discover(store: Store, start: date, end: date) -> Discovery:
    L = load_pages(store, start, end)
    notes = list(L.notes)
    meetings: dict[date, Meeting] = {}
    refs: list[DocRef] = []
    seen_docs: dict[str, str] = {}

    def add_ref(ref: DocRef) -> None:
        if ref.doc_id in seen_docs:
            notes.append(f"DUPLICATE {ref.doc_id}: {seen_docs[ref.doc_id]} vs {ref.url} (dropped)")
            return
        seen_docs[ref.doc_id] = ref.url
        refs.append(ref)

    def add_meeting(
        d: date, started: date | None, src: str, announced: date | None, pg_path: str
    ) -> bool:
        if not start <= d <= end:
            return False
        if d in meetings:
            notes.append(f"DUPLICATE meeting {d} from {pg_path} (already from another page)")
            return False
        ann = ANNOUNCED.get(d, announced)
        if announced is not None and ann != announced:
            notes.append(f"{d}: announcement_date {ann} set by rule; page printed {announced}")
        meetings[d] = Meeting(CODE, started, d, d in UNSCHEDULED, src, ann)
        return True

    # -- Aug 2015 onwards: one page per meeting ----------------------------------------------
    for pg in sorted(L.summary, key=lambda p: (p.published or date.min, p.path)):
        if pg.placeholder or pg.published is None:
            notes.append(f"{pg.path}: placeholder or undated page ({pg.title!r}); skipped")
            continue
        if pg.published > end:
            notes.append(f"{pg.path}: published {pg.published}, after {end}; skipped")
            continue
        started, d = _meeting_page_dates(store, pg, notes)
        if d is None:
            notes.append(f"{pg.path}: no meeting date found; skipped")
            continue
        lag = (pg.published - d).days
        if not 0 <= lag <= 3:
            notes.append(f"{pg.path}: published {pg.published} but meeting ended {d} (lag {lag}d)")
        if not add_meeting(d, started, _url(pg.path), pg.published, pg.path):
            continue
        pdf = minutes_pdf(pg)
        html_rule = d >= MINUTES_IN_HTML_FROM
        if pdf is not None and pg.has_minutes != html_rule:
            notes.append(
                f"{pg.path}: HTML has_minutes={pg.has_minutes} but the cutover rule "
                f"({MINUTES_IN_HTML_FROM}) says {html_rule}"
            )
        if html_rule or pdf is None:
            if not pg.has_minutes:
                notes.append(f"{pg.path}: no minutes PDF to fall back on; HTML summary only")
            add_ref(DocRef(CODE, "statement", "mp_summary_minutes", d, _url(pg.path), "html",
                           pg.published, pg.title))  # fmt: skip
        else:
            add_ref(DocRef(CODE, "statement", "mp_summary_minutes", d, pdf, "pdf",
                           pg.published, pg.title))  # fmt: skip
        brief = briefing_transcripts(pg)
        if len(brief) > 1:
            notes.append(f"{pg.path}: {len(brief)} candidate briefing transcripts: {brief}")
        elif brief:
            if d not in PRESS_BRIEFINGS:
                notes.append(f"{pg.path}: briefing transcript at a meeting not in PRESS_BRIEFINGS")
            add_ref(DocRef(CODE, "pressconf", "press_briefing_transcript", d, brief[0], "pdf",
                           pg.published, None))  # fmt: skip
        elif d in PRESS_BRIEFINGS:
            notes.append(f"{pg.path}: no briefing transcript link (expected one for {d})")

    # -- decisions announced in a news release of their own (11 March 2020) ----------------------
    by_path = {pg.path: pg for pg in L.releases}
    for d, path in sorted(DECISION_RELEASES.items()):
        m = meetings.get(d)
        if m is None:  # the meeting is out of range, or its own page was not found
            continue
        pg = by_path.get(path)
        if pg is None:
            notes.append(f"{path}: decision release of meeting {d} not available; not ingested")
            continue
        if pg.published != m.announcement_date or pg.ended not in (None, d):
            notes.append(
                f"{path}: published {pg.published}, names meeting {pg.ended}; expected the "
                f"release of meeting {d} announced {m.announcement_date}; skipped"
            )
            continue
        add_ref(DocRef(CODE, "statement", "joint_decision_release", d, _url(path), "html",
                       pg.published, pg.title))  # fmt: skip

    # -- Jan-Jul 2015: decision release + minutes (the minutes page names the meeting) ----------
    min_by_end: dict[date, Page] = {}
    for pg in L.old_minutes:
        started, d = _meeting_page_dates(store, pg, notes)
        if d is None:
            notes.append(f"{pg.path}: no meeting date found; skipped")
            continue
        min_by_end[d] = pg
        dec_pages = [
            x for x in L.old_decision if (x.ended or x.published) == d and x.published is not None
        ]
        if len(dec_pages) != 1:
            notes.append(f"{pg.path}: {len(dec_pages)} decision pages match meeting {d}")
        ann = dec_pages[0].published if dec_pages else None
        if not add_meeting(d, started, _url(pg.path), ann, pg.path):
            continue
        pdf = minutes_pdf(pg)
        if pdf is not None:
            add_ref(DocRef(CODE, "minutes", "minutes", d, pdf, "pdf", pg.published, pg.title))
        else:
            notes.append(f"{pg.path}: no single minutes PDF; minutes not ingested")
        if dec_pages:
            dp = dec_pages[0]
            add_ref(DocRef(CODE, "statement", "mp_decision", d, _url(dp.path), "html",
                           dp.published, dp.title))  # fmt: skip
    used = {id(x) for x in L.old_decision if (x.ended or x.published) in min_by_end}
    for x in L.old_decision:
        if id(x) not in used:
            notes.append(f"{x.path}: decision page matches no minutes page; skipped")

    # -- press conferences: a report page links the two PDFs -------------------------------------
    paired: dict[date, str] = {}
    dated: list[tuple[str, date, list[tuple[str, str]]]] = []
    for path, pub, pdfs in L.reports:
        if pub is None:  # the Nov 2025 page prints no date: read it off the opening remarks
            pub = _report_date_from_pdf(store, path, pdfs)
            if pub is None:
                notes.append(f"{path}: report page has no date and no dated PDF; skipped")
                continue
            notes.append(f"{path}: report date {pub} read from the opening-remarks PDF header")
        dated.append((path, pub, pdfs))
    for path, pub, pdfs in sorted(dated, key=lambda r: (r[1], r[0])):
        if not start <= pub <= end:
            continue
        cands = [
            m for m in meetings.values()
            if m.announcement_date is not None
            and 0 <= (pub - m.announcement_date).days <= PAIR_DAYS
        ]  # fmt: skip
        if not cands:
            notes.append(f"{path}: published {pub}, no meeting announced in the prior {PAIR_DAYS}d")
            continue
        m = max(cands, key=lambda c: c.announcement_date or date.min)
        if m.decision_date in paired:
            notes.append(
                f"{path}: meeting {m.decision_date} already paired with {paired[m.decision_date]}"
            )
            continue
        paired[m.decision_date] = path
        links: dict[str, list[str]] = {}
        for text, url in pdfs:
            kind = classify_pc_link(text, url)
            if kind and "/-/media/boe/files/" in url:
                links.setdefault(kind, [])
                if url not in links[kind]:
                    links[kind].append(url)
        for kind in ("opening_remarks", "pressconf_transcript"):
            got = links.get(kind, [])
            if len(got) != 1:
                notes.append(f"{path}: {len(got)} candidate PDFs for {kind}: {got}")
                if not got:
                    continue
            add_ref(DocRef(CODE, "pressconf", kind, m.decision_date, got[0], "pdf", pub, None))
        gap = (pub - (m.announcement_date or pub)).days
        if gap:
            notes.append(
                f"{path}: conference {pub} is {gap}d after the decision announced "
                f"{m.announcement_date} (meeting {m.decision_date})"
            )

    return Discovery(sorted(meetings.values(), key=lambda m: m.decision_date), refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    old = d < NEW_SCHEME_FROM
    if doc_subtype == "mp_summary_minutes" and old:
        return "before Aug 2015 the decision (mp_decision) and minutes were separate releases"
    if doc_subtype in ("mp_decision", "minutes") and not old:
        return "from Aug 2015 summary and minutes are one release (mp_summary_minutes)"
    if doc_subtype == "joint_decision_release" and d not in DECISION_RELEASES:
        return "no separate decision release: only the 11 March 2020 joint package has one"
    if doc_subtype == "press_briefing_transcript" and d not in PRESS_BRIEFINGS:
        return "no press briefing transcript: published for the June 2020 meeting only"
    if doc_subtype in ("opening_remarks", "pressconf_transcript"):
        if d in PRESSCONF_UNSCHEDULED:
            return None
        if meeting.unscheduled:
            return "unscheduled meeting: no press conference"
        month = (meeting.announcement_date or d).month  # a meeting ending 31 Jul is the August one
        if month not in PRESSCONF_MONTHS.get(d.year, _REGULAR_MONTHS):
            return "no press conference: held only at Inflation / Monetary Policy Report meetings"
    return None


# --------------------------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------------------------

# Ligature glyphs that the 2024+ transcripts' font exports as "(cid:N)" (checked in context:
# Ka(cid:415)e Mar(cid:415)n = Katie Martin, se(cid:425)lements, se(cid:427)ng, A(cid:332)er, ...).
_CID_TEXT = {"415": "ti", "425": "tt", "427": "tti", "332": "ft", "414": "tf"}
_CID_RE = re.compile(r"\(cid:(\d+)\)")
_ORDINAL_DMY = r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Z][a-z]+)\s+(\d{4})"
_ENDING_ALL_RE = re.compile(
    r"[Mm]eetings? ending\s+(?:on\s+)?" + _DMY + r"(?:\s+and\s+" + _DMY + r")?"
)


def fix_cids(text: str) -> str:
    return _CID_RE.sub(lambda m: _CID_TEXT.get(m[1], "\ufffd"), text)


def _pdf_pages(raw: bytes) -> list[list[dict]]:
    pages = strip_furniture(pdf_lines(raw))
    for lines in pages:
        for ln in lines:
            ln["text"] = fix_cids(ln["text"])
    return pages


def _cover_end(pages: list[list[dict]]) -> date | None:
    """Last day of the meeting named on the cover (first two pages) of a minutes PDF.

    "meeting ending on 4 November 2026"; "meetings ending on 19 March 2020 and 25 March 2020"
    (the combined March 2020 minutes: the later one); "meeting held on 7 and 8 January 2015".
    The first such statement counts: later pages mention the next meeting.
    """
    text = clean(" ".join(ln["text"] for pg in pages[:2] for ln in pg))
    m = _ENDING_ALL_RE.search(text)
    if m:
        g = m.groups()
        return _dmy(*g[3:6]) if g[3] else _dmy(*g[0:3])
    return meeting_dates(text, None)[1]


def _parse_html(raw: bytes, ref: DocRef) -> ParsedDoc:
    page = parse_page(_decode(raw), "/" + ref.url.split("/", 3)[3])
    labels = {t for t, _u in page.pdfs}
    paras = [p for p in page.paras if p not in labels]  # drop PDF-link labels ("Press release")
    warnings = []
    if not paras:
        raise ValueError("no body text in page")
    if (
        ref.doc_subtype == "mp_summary_minutes"
        and ref.meeting_date >= MINUTES_IN_HTML_FROM
        and not page.has_minutes
    ):
        warnings.append("HTML page has no minutes section")
    if page.ended is not None and page.ended != ref.meeting_date:
        warnings.append(f"page says the meeting ended {page.ended}, spine has {ref.meeting_date}")
    stated = (page.ended, page.ended) if page.ended else None
    return ParsedDoc(
        title=ref.title or page.title,
        text="\n\n".join(paras),
        release_date=page.published,
        stated_dates=stated,
        warnings=warnings,
    )


def _parse_minutes_pdf(raw: bytes, ref: DocRef) -> ParsedDoc:
    pages = _pdf_pages(raw)
    if not pages or not any(pages):
        raise ValueError("PDF has no text layer")
    paras = paragraphs(pages)
    head = clean(" ".join(ln["text"] for pg in pages[:2] for ln in pg))
    m = re.search(r"Publication date:\s*" + _DMY, head)
    release = _dmy(*m.groups()) if m else None
    end = _cover_end(pages)
    warnings = []
    if end is None:
        warnings.append("no 'meeting ending on' date on the cover")
    elif end != ref.meeting_date:
        warnings.append(f"cover says the meeting ended {end}, spine has {ref.meeting_date}")
    return ParsedDoc(
        title=ref.title,
        text="\n\n".join(paras),
        release_date=release,
        stated_dates=(end, end) if end else None,
        warnings=warnings,
    )


def _header_date(lines: list[str], last: bool = False) -> date | None:
    """First date in the header lines; the last one where the title names the meeting first."""
    found = [m.groups() for ln in lines for m in re.finditer(_ORDINAL_DMY, ln)]
    if not found:
        return None
    return _dmy(*found[-1 if last else 0])


def _checked_header_date(
    header: list[str], ref: DocRef, warnings: list[str], last: bool = False
) -> date | None:
    """Date printed in the PDF header, unless it is far from the report's own date (a typo in the
    source: the Feb 2023 opening remarks are headed "Thursday 2 February 2022")."""
    d = _header_date(header, last)
    if d is not None and ref.release_date is not None and abs((d - ref.release_date).days) > 7:
        warnings.append(f"header date {d} differs from the report page's {ref.release_date}")
        return None
    return d


def _parse_opening(raw: bytes, ref: DocRef) -> ParsedDoc:
    pages = _pdf_pages(raw)
    if not pages or not any(pages):
        raise ValueError("PDF has no text layer")
    head = [ln["text"] for ln in pages[0][:6]]
    warnings: list[str] = []
    return ParsedDoc(
        title=clean(head[0]) if head else None,
        text="\n\n".join(paragraphs(pages)),
        release_date=_checked_header_date(head, ref, warnings),
        warnings=warnings,
    )


# -- transcripts ------------------------------------------------------------------------------

_NAME_TOK = r"(?:[A-Z][\w'’.\-]*|van|von|de|der|da|di|le|la|bin)"
_NAME = _NAME_TOK + r"(?: " + _NAME_TOK + r"){0,3}"
# "Name: text" and "Name, Outlet: text" (Feb 2015 - May 2024)
# 2017 transcripts introduce initials: "Mark Carney (MC): ..." then "MC: ..."
_COLON_LABEL_RE = re.compile(
    r"^(" + _NAME + r")(?: \(([A-Z]{1,4})\))?(?:,\s*([^:]{2,70}))?:\s*(.*)$"
)
# a line holding only a speaker label (Jul 2024 on): 2-4 capitalised words, optionally
# ", Outlet" ("Faisal Islam, BBC"), no sentence punctuation
_ALONE_LABEL_RE = re.compile(
    r"^([A-Z][A-Za-z'’\-]*(?: [A-Z][A-Za-z'’\-]*){1,3})(?: ?, ?([A-Z][\w&'’\- ]{1,40}))?$"
)
_TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_SENTENCE_END_RE = re.compile(r"[.?!\"”)]$")

# Officials on the panel and press-conference staff (no outlet is printed after their names).
OFFICIALS = frozenset(
    [
        "Mark Carney",
        "Andrew Bailey",
        "Ben Broadbent",
        "Dave Ramsden",
        "Jon Cunliffe",
        "Minouche Shafik",
        "Sam Woods",
        "Clare Lombardelli",
        "Sarah Breeden",
        "Huw Pill",
        "Charlotte Hogg",
        "Nemat Shafik",
        "Silvana Tenreyro",
        "Jonathan Haskel",
        "Michael Saunders",
        "Catherine Mann",
        "Swati Dhingra",
        "Megan Greene",
        "Alan Taylor",
        "Gertjan Vlieghe",
        "Ian McCafferty",
        "Andy Haldane",
        "Martin Weale",
    ]
)
MODERATORS = frozenset(
    [
        "Jenny Scott",
        "Gareth Ramsay",
        "Katie Martin",
        "Mike Peacock",
        "Sebastian Walsh",
        "James Bell",
        "Facilitator",
        "Moderator",
    ]
)
# "Andrew:", "Ben:", "Dave:" (the May 2021 transcript labels panel members by first name):
# an official only where the first name belongs to exactly one panel member.
_FIRST_NAMES = [n.split()[0] for n in OFFICIALS]
OFFICIAL_FIRST_NAMES = frozenset(f for f in _FIRST_NAMES if _FIRST_NAMES.count(f) == 1)
# Transcription typos in the labels of individual transcripts.
SPEAKER_FIXES = {
    "Ban Broadbent": "Ben Broadbent",
    "Marl Carney": "Mark Carney",
    "David Ramsden": "Dave Ramsden",
    "Clare Lombadelli": "Clare Lombardelli",
}


def classify_speaker(name: str, outlet: str | None) -> str:
    """official | moderator | journalist | unknown, from the label alone (no guessing)."""
    if name in OFFICIALS:
        return "official"
    if name in MODERATORS:
        return "moderator"
    if name in OFFICIAL_FIRST_NAMES:
        return "official"
    if outlet:
        return "journalist"
    # a full name that is neither panel nor staff can only be a journalist taking part
    return "journalist" if " " in name else "unknown"


def _join_lines(lines: list[dict], right: float) -> str:
    """Lines -> paragraphs (a short sentence-final line ends one), joined by blank lines."""
    paras: list[str] = []
    prev = None
    for ln in lines:
        text = ln["text"]
        new = prev is None or (
            prev["x1"] < right - 30 and re.search(r"[.:;?!)\]”\"'][0-9]{0,2}\s*$", prev["text"])
        )
        if new:
            paras.append(text)
        elif paras[-1][-1:] in "-–—":
            paras[-1] += text
        else:
            paras[-1] += " " + text
        prev = ln
    return "\n\n".join(paras)


def _is_header_line(text: str) -> bool:
    """Title or date line at the top of a transcript: a date, or short prose-free text."""
    return bool(_header_date([text])) or (len(text) <= 100 and not re.search(r"[.,?!;:]", text))


def _find_marks(
    flat: list[dict], alone_style: bool
) -> list[tuple[int, str, str | None, str | None]]:
    """(line index, name, outlet, text after the label on the same line) for every speaker label."""
    margin = min((ln["x0"] for ln in flat), default=0.0)
    known = set(OFFICIALS) | set(MODERATORS)
    aliases: dict[str, str] = {}
    for ln in flat:
        if alone_style:
            m = _ALONE_LABEL_RE.match(ln["text"])
            if m:
                known.add(m[1])
        else:
            c = _COLON_LABEL_RE.match(ln["text"])
            if c and c[2]:
                aliases[c[2]] = c[1]
    names = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    # "Andrew Bailey Sorry, one more point.": an interjection with no colon (and, from Jul 2024,
    # every turn that is not on a line of its own)
    inline = re.compile(r"^(" + names + r") ([A-Z].*)$")
    marks: list[tuple[int, str, str | None, str | None]] = []
    for i, ln in enumerate(flat):
        text = ln["text"]
        prev = flat[i - 1]["text"] if i else ""
        starts_turn = not prev or bool(_SENTENCE_END_RE.search(prev))
        if not alone_style:
            m = _COLON_LABEL_RE.match(text)
            if m and ln["x0"] - margin < 12:  # labels sit at the left margin (hanging indent)
                marks.append((i, aliases.get(m[1], m[1]), m[3], m[4]))
                continue
        else:
            m = _ALONE_LABEL_RE.match(text)
            if m and len(text) <= 60 and starts_turn:
                marks.append((i, m[1], m[2], None))
                continue
        if starts_turn and not (marks and marks[-1][0] == i - 1):
            m = inline.match(text)
            if m:
                marks.append((i, m[1], None, m[2]))
    return marks


def split_turns(lines: list[dict]) -> tuple[list[Turn], list[str], list[str]]:
    """(turns, header lines, warnings) of a Q&A transcript given its text lines.

    Two layouts: ``Name: text`` / ``Name, Outlet: text`` at the start of a line (Feb 2015 -
    May 2024), and a line holding only the speaker's name (Jul 2024 on), where an interjection
    can also be ``Name text`` for a speaker already seen. Lines before the first label that
    are not a title or date form an unlabelled turn with speaker ``Unknown`` and role
    ``unknown``: nothing says whether it is a question (the first one usually is) or an answer.
    """
    x1s = sorted(ln["x1"] for ln in lines)
    right = x1s[int(0.9 * (len(x1s) - 1))] if x1s else 0.0
    n_colon = sum(1 for ln in lines if _COLON_LABEL_RE.match(ln["text"]))
    alone_style = n_colon < 5  # the Jul 2024+ layout has no "Name:" labels at all
    marks = _find_marks(lines, alone_style)

    turns: list[Turn] = []
    warnings: list[str] = []
    first = marks[0][0] if marks else len(lines)
    header: list[str] = []
    pre: list[dict] = []
    for ln in lines[:first]:
        if not pre and len(header) < 4 and _is_header_line(ln["text"]):
            header.append(ln["text"])
        else:
            pre.append(ln)
    if pre:
        turns.append(Turn("Unknown", "unknown", _join_lines(pre, right)))
        warnings.append(f"{len(pre)} line(s) before the first speaker label: unlabelled turn")
    for k, (i, name, outlet, rest) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = list(lines[i + 1 : end])
        if rest:
            body.insert(0, {**lines[i], "text": rest})
        name = SPEAKER_FIXES.get(name, name)
        speaker = f"{name}, {outlet.strip()}" if outlet else name
        if not body:
            warnings.append(f"empty turn for {speaker!r}")
            continue
        turns.append(Turn(speaker, classify_speaker(name, outlet), _join_lines(body, right)))
    return turns, header, warnings


def turn_quality(turns: list[Turn]) -> dict[str, int]:
    """Counts that show how clean a split is (used by the build report and tests)."""
    roles = [t.role for t in turns]
    return {
        "turns": len(turns),
        "journalist": roles.count("journalist"),
        "official": roles.count("official"),
        "moderator": roles.count("moderator"),
        "unknown_role": roles.count("unknown"),
        # two questions in a row: an answer without a label was merged away or is missing
        "question_runs": sum(1 for a, b in itertools.pairwise(roles) if a == b == "journalist"),
    }


def _parse_transcript(raw: bytes, ref: DocRef) -> ParsedDoc:
    pages = _pdf_pages(raw)
    for lines in pages:  # 2025 transcripts carry "0:38:18" time codes between turns
        lines[:] = [ln for ln in lines if not _TIMESTAMP_RE.match(ln["text"])]
    flat = [ln for pg in pages for ln in pg]
    if not flat:
        raise ValueError("PDF has no text layer")
    turns, header, warnings = split_turns(flat)
    n_journalist = sum(1 for t in turns if t.role == "journalist")
    if n_journalist < 5:  # a Q&A has ~15-35 questions: the questions are not labelled here
        warnings.append(f"only {n_journalist} journalist turn(s): questions probably unlabelled")
    # The briefing's title names the meeting ("... meeting ending on 17 June 2020 Press Briefing
    # Thursday 18 June 2020"): the briefing's own date is the last one, and the first is checked
    # against the spine.
    briefing = ref.doc_subtype == "press_briefing_transcript"
    release = _checked_header_date(header, ref, warnings, last=briefing)
    stated = None
    if briefing:
        end = meeting_dates(" ".join(header), None)[1]
        stated = (end, end) if end else None
        if end is not None and end != ref.meeting_date:
            warnings.append(f"header says the meeting ended {end}, spine has {ref.meeting_date}")
    return ParsedDoc(
        title=clean(" ".join(header[:2])) if header else None,
        text="\n\n".join(paragraphs(pages)),
        release_date=release,
        stated_dates=stated,
        turns=turns,
        warnings=warnings,
    )


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    if ref.source_format == "html":
        return _parse_html(raw, ref)
    if ref.doc_subtype in ("mp_summary_minutes", "minutes"):
        return _parse_minutes_pdf(raw, ref)
    if ref.doc_subtype == "opening_remarks":
        return _parse_opening(raw, ref)
    if ref.doc_subtype in ("pressconf_transcript", "press_briefing_transcript"):
        return _parse_transcript(raw, ref)
    raise ValueError(f"no parser for {ref.doc_subtype} ({ref.source_format})")
