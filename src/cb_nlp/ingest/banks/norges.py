"""Norges Bank: policy rate decisions and the Executive Board's / Committee's assessment.

Source: the "Monetary policy meetings" list on norges-bank.no (``/en/topics/monetary-policy/
Monetary-policy-meetings/``). The list is JavaScript-rendered; this module reads the JSON-less
HTML fragment endpoint the page itself calls (``/api/NewsList/LoadMoreAndFilter``, ``tab=1``),
which gives one article per meeting: title, link, release date and an intro sentence naming the
meeting day. That list is the meeting spine.

Two page layouts exist:

  * 2019 onward: the meeting page itself carries the rate decision followed by the monetary policy
    assessment as separate ``<h2>`` sections -> ``rate_decision`` and ``assessment`` are cut from it.
  * 2015-2018: the meeting page only links a press release ("Key policy rate decision") and a PDF
    ("The Executive Board's assessment").

``robots.txt`` asks for ``Crawl-delay: 5``; the shared client honours it.

Not ingested: the Governor's introductory statements at the MPR press conferences. They are
published as ``press-conference`` sub-pages for some meetings only (see findings).
"""

from __future__ import annotations

import logging
import re
from datetime import date

from bs4 import BeautifulSoup

from cb_nlp.ingest.banks.base import (
    Discovery,
    DocRef,
    Meeting,
    ParsedDoc,
    Store,
    month_number,
    normalize_text,
)
from cb_nlp.ingest.banks.htmlutil import clean
from cb_nlp.ingest.banks.pdfutil import pdf_paragraphs

log = logging.getLogger(__name__)

CODE = "norges"
PARSER_VERSION = "1"
BASE = "https://www.norges-bank.no"
LIST_PAGE_ID = 78157  # the "Monetary policy meetings" page
LIST_API = (
    f"{BASE}/api/NewsList/LoadMoreAndFilter?currentPageId={LIST_PAGE_ID}&page={{page}}"
    "&clickedCategoryFilter=0&clickedYearFilter=0&language=EN&tab=1"
)
CALENDAR_SOURCE = f"{BASE}/en/topics/monetary-policy/Monetary-policy-meetings/"
DOC_SUBTYPES = (("statement", "rate_decision"), ("minutes", "assessment"))
MAX_LIST_PAGES = 40
# Extraordinary rate decisions taken between scheduled meetings.
UNSCHEDULED: set[date] = {date(2020, 3, 12), date(2020, 3, 19)}

_DATE_RE = re.compile(r"(\d{1,2}) ([A-Z][a-z]+) (\d{4})")
_MEETING_RE = re.compile(r"meeting(?: of the [A-Za-z&’' ]+?)? on (\d{1,2} [A-Z][a-z]+ \d{4})")
_ASSESS_H = re.compile(
    r"^(?:Monetary policy assessment|(?:The )?(?:Executive Board|Committee)[’']?s? assessment"
    r"|Assessment|Basis for the decision)\b",
    re.IGNORECASE,
)
_END_H = re.compile(
    r"^(?:Monetary Policy Report|Advice on|Countercyclical|Press conference|Rates effective|Charts)",
    re.IGNORECASE,
)


def _to_date(s: str) -> date:
    d, m, y = _DATE_RE.fullmatch(s.strip()).groups()  # type: ignore[union-attr]
    return date(int(y), month_number(m), int(d))


def parse_list(html: str) -> list[dict]:
    """One dict per article: title, href, release (date), meeting (date or None)."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for art in soup.select("article.article-list__item"):
        a = art.select_one("h3 a[href]")
        meta = art.select_one(".meta")
        if a is None or meta is None or not _DATE_RE.fullmatch(clean(meta.get_text())):
            continue
        intro = art.select_one(".article-list__intro")
        m = _MEETING_RE.search(clean(intro.get_text())) if intro else None
        out.append(
            {
                "title": clean(normalize_text(a.get_text())),
                "href": a["href"],
                "release": _to_date(clean(meta.get_text())),
                "meeting": _to_date(m[1]) if m else None,
            }
        )
    return out


def _main(soup: BeautifulSoup):
    return soup.select_one("main") or soup


def meeting_links(html: str) -> dict[str, str]:
    """Layout of 2015-2018 pages: {'statement': press-release url, 'assessment': pdf url}."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, str] = {}
    for a in _main(soup).find_all("a", href=True):
        t, h = clean(a.get_text()), a["href"]
        if "/Press-releases/" in h and re.match(
            r"(Key policy rate decision|Rate decision)", t, re.IGNORECASE
        ):
            out.setdefault("statement", BASE + h if h.startswith("/") else h)
        elif re.search(r"assessment|monetary policy decision", t, re.IGNORECASE) and (
            ".pdf" in h.lower() or "/Monetary-policy-meetings/" in h
        ):
            out.setdefault("assessment", BASE + h if h.startswith("/") else h)
    return out


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    items: list[dict] = []
    for page in range(1, MAX_LIST_PAGES + 1):
        url = LIST_API.format(page=page)
        raw = store.get(
            url, bank=CODE, doc_type="calendar", relpath=f"{CODE}/calendar/list_{page:02d}.html",
            refresh=page == 1,
        )  # fmt: skip
        if raw is None:
            notes.append(f"list page {page} unavailable")
            break
        got = parse_list(raw.decode("utf-8-sig"))
        if not got:
            break
        items += got
        if min(i["release"] for i in got) < start:
            break
    meetings: dict[date, Meeting] = {}
    refs: list[DocRef] = []
    for it in sorted(items, key=lambda i: i["release"]):
        if not it["title"].lower().startswith("rate decision") or not (
            start <= it["release"] <= end
        ):
            continue
        d = it["meeting"] or it["release"]
        if d in meetings:
            notes.append(f"DUPLICATE meeting {d}: {it['href']} (dropped)")
            continue
        page_url = BASE + it["href"]
        meetings[d] = Meeting(CODE, None, d, d in UNSCHEDULED, CALENDAR_SOURCE, it["release"])
        raw = store.get(
            page_url, bank=CODE, doc_type="meeting_page", relpath=f"{CODE}/meeting_page/{d:%Y%m%d}.html"
        )  # fmt: skip
        if raw is None:
            notes.append(f"{d}: meeting page unavailable: {page_url}")
            continue
        html = raw.decode("utf-8-sig", errors="replace")
        rel = it["release"]
        links = meeting_links(html)
        if _sections(html)[1]:  # 2019 onward: decision and assessment are sections of the page
            refs.append(
                DocRef(CODE, "statement", "rate_decision", d, page_url, "html", rel, it["title"])
            )
            refs.append(
                DocRef(CODE, "minutes", "assessment", d, page_url, "html", rel, it["title"])
            )
            continue
        # older pages: a linked press release, and the assessment as a sub-page or PDF
        st = links.get("statement")
        st_url = (st if st.startswith("http") else BASE + st) if st else page_url
        refs.append(DocRef(CODE, "statement", "rate_decision", d, st_url, "html", rel, it["title"]))
        asm = links.get("assessment")
        if asm:
            url = asm if asm.startswith("http") else BASE + asm
            fmt = "pdf" if ".pdf" in url.lower() else "html"
            refs.append(DocRef(CODE, "minutes", "assessment", d, url, fmt, rel, it["title"]))
        else:
            notes.append(f"{d}: no assessment section or link on {page_url}")
    return Discovery([meetings[d] for d in sorted(meetings)], refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    return None


# --------------------------------------------------------------------------------------------

_DROP_RE = re.compile(
    r"^(Breadcrumb|Javascript is disabled|Due to this.*|Contact:?|Download[^.]*|Read the [Rr]eport.*|.*@.*|\+?\d[\d ]{6,})$"
)


def _page_blocks(html: str) -> list[tuple[str, str]]:
    """(kind, text) of the page's content: kind is 'h2' for section headings, else 'p'."""
    soup = BeautifulSoup(html, "html.parser")
    main = _main(soup)
    out: list[tuple[str, str]] = []
    for el in main.find_all(["h2", "h3", "p", "li", "table"]):
        if el.find_parent(["nav", "aside", "footer", "header", "table"]) and el.name != "table":
            continue
        if el.name == "p" and el.find_parent("li"):
            continue
        text = clean(normalize_text(el.get_text(" ")))
        if re.fullmatch(r"Contact:?", text):
            out.append(("mark", text))  # end of the press-release part of a meeting page
            continue
        if not text or _DROP_RE.match(text):
            continue
        out.append(("h2" if el.name in ("h2", "h3") else "p", text))
    return out


def _sections(html: str) -> tuple[list[str], list[str]]:
    """(rate decision paragraphs, assessment paragraphs) of a 2019+ meeting page."""
    decision: list[str] = []
    assess: list[str] = []
    mode = "decision"
    for kind, text in _page_blocks(html):
        if kind == "mark":
            if mode == "decision":
                mode = "assess"  # what follows the press release's contact block
            continue
        if kind == "h2":
            if _ASSESS_H.match(text) and mode == "decision":
                mode = "assess"
                continue
            if _END_H.match(text):
                mode = "end"
        if mode == "decision":
            decision.append(text)
        elif mode == "assess":
            assess.append(text)
    return decision, assess


def _title_and_release(html: str, ref: DocRef) -> tuple[str | None, date | None]:
    soup = BeautifulSoup(html, "html.parser")
    h1 = _main(soup).find("h1") or soup.find("h1")
    return (clean(normalize_text(h1.get_text())) if h1 else ref.title), ref.release_date


def _is_subpage(url: str) -> bool:
    """True for ``.../Monetary-policy-meetings/<year>/<meeting>/<sub-page>/`` (not the meeting page)."""
    rest = (
        url.split("/Monetary-policy-meetings/")[-1].strip("/")
        if "/Monetary-policy-meetings/" in url
        else ""
    )
    return rest.count("/") >= 2


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    warnings: list[str] = []
    if ref.source_format == "pdf":
        paras = [clean(p) for p in pdf_paragraphs(raw)]
        body = [p for p in paras if p]
        stated = None
    else:
        html = raw.decode("utf-8-sig", errors="replace")
        if "/Press-releases/" in ref.url or _is_subpage(ref.url):
            body = [t for _k, t in _page_blocks(html)]
            body = [t for t in body if t != ref.title]
        else:
            decision, assess = _sections(html)
            body = assess if ref.doc_subtype == "assessment" else decision
        stated = None
        text = " ".join(body[:6])
        m = _MEETING_RE.search(text)
        if m:
            d = _to_date(m[1])
            stated = (d, d)
    return ParsedDoc(
        title=ref.title,
        text="\n\n".join(body),
        release_date=ref.release_date,
        stated_dates=stated,
        warnings=warnings,
    )
