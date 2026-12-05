"""Reserve Bank of Australia: monetary policy decision media releases, Board minutes, media conferences.

Source: the RBA's per-year archive pages (``/monetary-policy/int-rate-decisions/{Y}/`` and
``/monetary-policy/rba-board-minutes/{Y}/``). The decisions archive is the meeting spine: one
entry per Board (from Feb 2025 Monetary Policy Board) meeting, dated with the day the decision
was announced. The same URL scheme continues across the Board -> Monetary Policy Board change.
Meeting start dates are not published in the archive (the minutes state them), so
``start_date`` is therefore null (not inferred).

  * ``mp_decision``  media release announcing the decision        (statement)
  * ``minutes``      minutes of the meeting, two weeks later      (minutes)
  * ``media_conference``  Governor's post-decision conference transcript, from 6 Feb 2024 (pressconf);
    URL ``/speeches/{Y}/mc-gov-{YYYY-MM-DD}.html`` (there is no listing page for them).
"""

from __future__ import annotations

import logging
import re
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
    normalize_text,
    parse_date,
)
from cb_nlp.ingest.banks.ecb import parse_day_range
from cb_nlp.ingest.banks.htmlutil import blocks, clean

log = logging.getLogger(__name__)

CODE = "rba"
PARSER_VERSION = "2"
BASE = "https://www.rba.gov.au"
DOC_SUBTYPES = (
    ("statement", "mp_decision"),
    ("minutes", "minutes"),
    ("pressconf", "media_conference"),
)
FIRST_MEDIA_CONFERENCE = date(2024, 2, 6)
# Emergency Board meeting outside the 11-a-year schedule (the archive lists its media release).
UNSCHEDULED = {date(2020, 3, 19)}
# The Board met on 18 March 2020 and the decision was announced on the 19th: the minutes archive
# files that meeting under 2020-03-18, the decisions archive under 2020-03-19.
MINUTES_ARCHIVE_DATE = {date(2020, 3, 19): date(2020, 3, 18)}
MINUTES_LAG_DAYS = 15
_STOP_HEADINGS = {"Related Information", "Enquiries", "Related Links", "Related"}


def _listing(kind: str, year: int) -> str:
    path = {"decisions": "int-rate-decisions", "minutes": "rba-board-minutes"}[kind]
    return f"{BASE}/monetary-policy/{path}/{year}/"


def parse_listing(html: str, source: str) -> list[tuple[date, str]]:
    """(date, absolute URL) for each dated link in an archive page.

    Only links under the archive's own path count: every page's sidebar also links dated
    Expert Advisory Group meetings (e.g. 2026-06-03, 2026-11-25), which are not Board meetings.
    """
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        t = clean(a.get_text())
        url = urljoin(source, a["href"])
        if re.fullmatch(r"\d{1,2} [A-Z][a-z]+ \d{4}", t) and "/expert-advisory-group/" not in url:
            try:
                out.append((parse_date(t, "%d %B %Y"), url))
            except ValueError:
                continue
    return out


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    found: dict[str, dict[date, str]] = {"decisions": {}, "minutes": {}}
    for kind, store_map in found.items():
        for year in range(start.year, end.year + 1):
            url = _listing(kind, year)
            raw = store.get(
                url,
                bank=CODE,
                doc_type="calendar",
                relpath=f"{CODE}/calendar/{kind}_{year}.html",
                refresh=year == end.year,
            )
            if raw is None:
                notes.append(f"{kind} archive {year} unavailable: {url}")
                continue
            for d, u in parse_listing(raw.decode("utf-8-sig", errors="replace"), url):
                store_map.setdefault(d, u)
    meetings, refs = [], []
    for d in sorted(found["decisions"]):
        if not start <= d <= end:
            continue
        first = MINUTES_ARCHIVE_DATE.get(d)  # else unknown: no calendar publishes it
        meetings.append(Meeting(CODE, first, d, d in UNSCHEDULED, _listing("decisions", d.year), d))
        refs.append(DocRef(CODE, "statement", "mp_decision", d, found["decisions"][d], "html"))
        md = MINUTES_ARCHIVE_DATE.get(d, d)
        if md in found["minutes"]:
            refs.append(DocRef(CODE, "minutes", "minutes", d, found["minutes"][md], "html"))
        if d >= FIRST_MEDIA_CONFERENCE:
            url = f"{BASE}/speeches/{d.year}/mc-gov-{d:%Y-%m-%d}.html"
            refs.append(DocRef(CODE, "pressconf", "media_conference", d, url, "html"))
    mapped = set(MINUTES_ARCHIVE_DATE.values())
    for d in found["minutes"]:
        if start <= d <= end and d not in found["decisions"] and d not in mapped:
            notes.append(f"{d}: minutes without a decision entry (not in spine)")
    return Discovery(meetings, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "media_conference" and d < FIRST_MEDIA_CONFERENCE:
        return "no media conference before Feb 2024"
    if doc_subtype == "minutes" and today < d + timedelta(days=MINUTES_LAG_DAYS):
        return "minutes not yet due (two weeks after the meeting)"
    return None


# --------------------------------------------------------------------------------------------


def _content_blocks(content) -> list[str]:
    out: list[str] = []
    for el in content.find_all(["h2", "h3", "p", "ul", "ol", "table", "blockquote"]):
        if el.find_parent(["aside", "nav", "header", "footer"]) or el.find_parent(
            class_=["box-enquiries", "box-related"]
        ):
            continue
        if el.name in ("ul", "ol") and el.find_parent(["ul", "ol"]):
            continue
        if el.name == "p" and el.find_parent(["blockquote", "li", "table"]):
            continue
        if el.name in ("h2", "h3") and clean(el.get_text()) in _STOP_HEADINGS:
            break
        wrapper = BeautifulSoup(f"<div>{el}</div>", "html.parser").div
        # older pages hard-wrap their HTML source; a newline there is not a line break
        out += [clean(b) for b in blocks(wrapper) if b]
    return out


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    soup = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
    content = soup.select_one("#content") or soup.select_one("main") or soup
    warnings: list[str] = []
    h1 = content.select_one("h1")
    title = clean(normalize_text(h1.get_text(" "))) if h1 else None

    if ref.doc_subtype == "media_conference":
        return _parse_conference(content, title, warnings)

    release = None
    stated = None
    if ref.doc_subtype == "minutes":
        # No date is printed on the page; the publication date is the page's dcterms.created
        # meta tag (e.g. 2022-05-17 for the 3 May 2022 meeting).
        meta = soup.find("meta", attrs={"name": "dcterms.created"})
        if meta is not None and meta.get("content"):
            release = parse_date(meta["content"][:10], "%Y-%m-%d")
            if (release - ref.meeting_date).days < 7:  # some pages carry a stale creation date
                warnings.append(
                    f"dcterms.created {release} implausible for a meeting on {ref.meeting_date}"
                )
                release = None
        loc = next(
            (p for p in content.find_all("p") if re.match(r"^[A-Z][a-z]+ – ", clean(p.get_text()))),
            None,
        )
        stated = parse_day_range(loc.get_text()) if loc else None
        if stated is None:
            warnings.append("meeting dates not found")
        if release is None:
            warnings.append("no release date")
    else:
        t = content.select_one("time[itemprop=datePublished]")
        if t is not None and t.get("datetime"):
            release = parse_date(t["datetime"][:10], "%Y-%m-%d")
        else:
            m = re.search(
                r"Date\s*\|?\s*(\d{1,2} [A-Z][a-z]+ \d{4})", content.get_text("|", strip=True)
            )
            if m:
                release = parse_date(clean(normalize_text(m[1])), "%d %B %Y")
        if release:
            stated = (release, release)
        else:
            warnings.append("no release date")
    paras = _content_blocks(content)
    # drop page furniture before the body: the "Media Release/Number/Date" header lines
    paras = [p for p in paras if not re.fullmatch(r"(Number|Date|Media Release)", p)]
    if title:
        paras = [p for p in paras if p != title]
    return ParsedDoc(
        title=title,
        text="\n\n".join(paras),
        release_date=release,
        stated_dates=stated,
        warnings=warnings,
    )


def _parse_conference(content, title, warnings) -> ParsedDoc:
    transcript = content.select_one("div.page-transcript")
    if transcript is None:
        raise ValueError("no transcript on media conference page")
    h = content.select_one(".js-page-header") or content
    stated = parse_day_range(h.get_text(" "))
    release = stated[1] if stated else None
    if release is None:
        warnings.append("no conference date")
    turns: list[Turn] = []
    speaker = None
    first = None
    for el in transcript.find_all(["h2", "h3", "div"], recursive=False):
        if el.name in ("h2", "h3"):
            speaker = clean(normalize_text(el.get_text(" ")))
        elif speaker and "speech-part" in (el.get("class") or []):
            text = "\n\n".join(clean(normalize_text(p.get_text(" "))) for p in el.find_all("p"))
            if not text:
                continue
            first = first or re.sub(r"^.*?,\s*", "", speaker)
            name = re.sub(r"^.*?,\s*", "", speaker)
            # Headings are bare names. The first speaker is the Governor (opening statement);
            # anyone labelled with an office is an official; everyone else asks questions.
            if name == first or re.match(r"(Deputy |Assistant )?Governor|Chair", speaker):
                role = "official"
            else:
                role = "journalist"
            turns.append(Turn(speaker, role, text))
    text = "\n\n".join(f"{t.speaker}: {t.text}" for t in turns)
    if not turns:
        warnings.append("no speaker turns")
    return ParsedDoc(
        title=title,
        text=text,
        release_date=release,
        stated_dates=(release, release) if release else None,
        turns=turns,
        warnings=warnings,
    )
