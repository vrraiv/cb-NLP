"""Federal Reserve (FOMC): statements, minutes and Chair press-conference transcripts.

Meeting spine: the Fed's own FOMC calendar, https://www.federalreserve.gov/monetarypolicy/
``fomccalendars.htm`` (the years it currently lists, 2021 onward) and ``fomchistorical{YYYY}.htm``
for older years. The two pages use different markup and have separate parsers. Which years come
from which page is read off the current page, not hard-coded.

Documents (all English):
  * ``fomc_statement``  HTML press release ``/newsevents/pressreleases/monetary{date}a.htm``
  * ``fomc_minutes``    HTML ``/monetarypolicy/fomcminutes{date}.htm``; release date from the calendar
  * ``transcript``      Chair press-conference PDF, found via the calendar's "Press Conference"
                        landing page (the Jan 2026 URL spells it ``fomcpressconf``)

Calendar rows are classified by the calendar's own label: regular meetings and ``(unscheduled)``
meetings are in the spine (except the exceptions listed in ``EXCLUDED_UNSCHEDULED``);
``(notation vote)`` and ``(cancelled)`` rows are not meetings and are skipped.
Meeting dates are the calendar's. Where a document's own date differs (March 2020: calendar
"March 2", statement and press conference dated March 3) both are kept and the disagreement
is flagged in ``documents.flags``.
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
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
    parse_date,
)
from cb_nlp.ingest.banks.htmlutil import blocks as _blocks
from cb_nlp.ingest.banks.htmlutil import clean as _clean

log = logging.getLogger(__name__)

CODE = "fed"
PARSER_VERSION = "2"
BASE = "https://www.federalreserve.gov"
CURRENT_CALENDAR = f"{BASE}/monetarypolicy/fomccalendars.htm"
DOC_SUBTYPES = (
    ("statement", "fomc_statement"),
    ("minutes", "fomc_minutes"),
    ("pressconf", "transcript"),
)

# Non-regular calendar rows (the calendar's own labels), and how they are treated:
#   * "(unscheduled)" meetings are in the spine (2020-03-02, 2020-03-15), except 2019-10-04.
#   * "(notation vote)" rows are NOT meetings, with one exception: 2020-03-23, the statement
#     announcing open-ended asset purchases, is included as an unscheduled meeting
#     (INCLUDED_NOTATION). Excluded: 2019-10-04 call, 2020-03-17/18 (cancelled),
#     2020-03-19, 2020-03-31, 2020-08-27, 2025-08-22 (longer-run-goals statement).
INCLUDED_NOTATION = {date(2020, 3, 23)}

# Unscheduled calendar rows that are not policy-decision meetings.
EXCLUDED_UNSCHEDULED = {
    date(2019, 10, 4): "statement dated 2019-10-11 is a balance-sheet implementation note "
    "(T-bill purchases by notation vote), no rate decision, no minutes, no press conference",
}
PRESSCONF_QUARTERLY_UNTIL = date(2019, 1, 1)  # before this, only Mar/Jun/Sep/Dec meetings
MINUTES_LAG_DAYS = 22  # minutes come out three weeks after the decision (+1 day slack)
MINUTES_BUNDLED = {
    date(2020, 3, 2): "no separate minutes; covered by the 2020-03-15 minutes",
    date(2020, 3, 23): "notation-vote statement; no minutes of its own",
}
NO_PRESSCONF = {date(2020, 3, 23): "notation-vote statement; no press conference"}
BOILERPLATE_PREFIXES = ("For media inquiries", "Implementation Note issued", "Share", "Last Update")


def historical_url(year: int) -> str:
    return f"{BASE}/monetarypolicy/fomchistorical{year}.htm"


# --------------------------------------------------------------------------------------------
# Calendar parsing (pure: html string -> rows)
# --------------------------------------------------------------------------------------------


@dataclass
class CalRow:
    year: int
    start: date
    end: date
    kind: str  # regular | unscheduled | notation | cancelled
    label: str
    source: str
    statement_url: str | None = None
    minutes_url: str | None = None
    minutes_release: date | None = None
    press_url: str | None = None


_LABEL_RE = re.compile(
    r"^(?P<m1>[A-Za-z]+)(?:/(?P<m2>[A-Za-z]+))?\s+(?P<d1>\d{1,2})"
    r"(?:\s*-\s*(?P<d2>\d{1,2}))?\s*\*?\s*(?P<rest>.*)$"
)
_RELEASED_RE = re.compile(r"Released\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})")
_STATEMENT_URL_RE = re.compile(r"monetary(\d{8})a\.htm$")
_PRESSCONF_URL_RE = re.compile(r"fomcpress?conf(\d{8})\.htm$")


def parse_meeting_label(label: str, year: int) -> tuple[date, date, str]:
    """``"Jan/Feb 31-1"``, ``"17-18*"`` style cells -> (start, end, kind).

    Accepts the current page's ``month + date cell`` joined by a space and the historical
    headings (``"March 2 (unscheduled) Meeting - 2020"``). Raises ValueError if unparseable.
    """
    s = _clean(label)
    s = re.sub(r"\s*-\s*\d{4}$", "", s)  # historical headings end in " - 2015"
    s = re.sub(r"\s+Meeting\b", "", s)
    m = _LABEL_RE.match(s)
    if not m:
        raise ValueError(f"unparseable FOMC date label: {label!r}")
    m1 = month_number(m["m1"])
    m2 = month_number(m["m2"]) if m["m2"] else m1
    start = date(year, m1, int(m["d1"]))
    end = date(year, m2, int(m["d2"])) if m["d2"] else start
    rest = m["rest"].lower()
    kind = "regular"
    for key, k in (
        ("unscheduled", "unscheduled"),
        ("notation", "notation"),
        ("cancel", "cancelled"),
    ):
        if key in rest:
            kind = k
    if end < start:
        raise ValueError(f"end before start in {label!r}")
    return start, end, kind


def _released(text: str) -> date | None:
    m = _RELEASED_RE.search(_clean(text))
    return parse_date(m[1], "%B %d, %Y") if m else None


def _a_by_text(root: Tag, text: str) -> list[Tag]:
    return [a for a in root.find_all("a", href=True) if _clean(a.get_text()) == text]


def parse_current_calendar(html: str, source: str) -> list[CalRow]:
    """Rows from ``fomccalendars.htm`` (div.panel per year, div.fomc-meeting per meeting)."""
    soup = BeautifulSoup(html, "html.parser")
    rows: list[CalRow] = []
    for panel in soup.select("div.panel"):
        head = panel.select_one(".panel-heading")
        m = re.match(r"(\d{4}) FOMC Meetings", _clean(head.get_text())) if head else None
        if not m:
            continue
        year = int(m[1])
        for el in panel.select("div.fomc-meeting"):
            month = el.select_one(".fomc-meeting__month")
            dates = el.select_one(".fomc-meeting__date")
            if month is None or dates is None:
                continue
            label = f"{_clean(month.get_text())} {_clean(dates.get_text())}"
            start, end, kind = parse_meeting_label(label, year)
            row = CalRow(year, start, end, kind, label, source)
            stmt_col = next(
                (
                    s.find_parent("div")
                    for s in el.find_all("strong")
                    if _clean(s.get_text()) == "Statement:"
                ),
                None,
            )
            if stmt_col is not None:
                for a in _a_by_text(stmt_col, "HTML"):
                    row.statement_url = urljoin(source, a["href"])
            minutes_col = el.select_one(".fomc-meeting__minutes")
            if minutes_col is not None:
                for a in _a_by_text(minutes_col, "HTML"):
                    row.minutes_url = urljoin(source, a["href"])
                row.minutes_release = _released(minutes_col.get_text())
            for a in _a_by_text(el, "Press Conference"):
                row.press_url = urljoin(source, a["href"])
            rows.append(row)
    return rows


def parse_historical_calendar(html: str, source: str) -> list[CalRow]:
    """Rows from ``fomchistorical{YYYY}.htm`` (div.panel with an h5 heading per meeting)."""
    soup = BeautifulSoup(html, "html.parser")
    rows: list[CalRow] = []
    for panel in soup.select("div.panel"):
        head = panel.select_one(".panel-heading")
        if head is None:
            continue
        label = _clean(head.get_text())
        ym = re.search(r"-\s*(\d{4})$", label)
        if not ym:
            continue
        year = int(ym[1])
        start, end, kind = parse_meeting_label(label, year)
        row = CalRow(year, start, end, kind, label, source)
        for a in _a_by_text(panel, "Statement"):
            row.statement_url = urljoin(source, a["href"])
        for a in _a_by_text(panel, "Press Conference"):
            row.press_url = urljoin(source, a["href"])
        for p in panel.find_all("p"):
            if _clean(p.get_text()).startswith("Minutes"):
                for a in _a_by_text(p, "HTML"):
                    row.minutes_url = urljoin(source, a["href"])
                row.minutes_release = _released(p.get_text())
        rows.append(row)
    return rows


def find_transcript_pdf(html: str, source: str) -> str | None:
    """Press-conference transcript PDF linked from a landing page."""
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        if re.search(r"/mediacenter/files/FOMCpresconf\d{8}\.pdf$", a["href"], re.IGNORECASE):
            return urljoin(source, a["href"])
    return None


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    rows: list[CalRow] = []

    cur = store.get(
        CURRENT_CALENDAR,
        bank=CODE,
        doc_type="calendar",
        relpath=f"{CODE}/calendar/fomccalendars.html",
        refresh=True,  # new meetings and newly released minutes appear here
    )
    if cur is not None:
        rows += parse_current_calendar(cur.decode("utf-8-sig"), CURRENT_CALENDAR)
    covered = {r.year for r in rows}
    for year in range(start.year, end.year + 1):
        if year in covered:
            continue
        url = historical_url(year)
        raw = store.get(
            url,
            bank=CODE,
            doc_type="calendar",
            relpath=f"{CODE}/calendar/fomchistorical{year}.html",
        )
        if raw is None:
            notes.append(f"{year}: calendar page {url} unavailable")
            continue
        rows += parse_historical_calendar(raw.decode("utf-8-sig"), url)

    meetings: list[Meeting] = []
    refs: list[DocRef] = []
    for row in sorted(rows, key=lambda r: r.end):
        if row.kind == "notation" and row.start in INCLUDED_NOTATION and row.statement_url:
            row.kind = "unscheduled"
        if row.kind in ("notation", "cancelled"):
            if start <= row.end <= end:
                notes.append(f"skipped {row.end} ({row.kind}): {row.label!r}")
            continue
        if not start <= row.end <= end:
            continue
        if row.kind == "unscheduled" and row.start in EXCLUDED_UNSCHEDULED:
            notes.append(f"skipped {row.start} (unscheduled): {EXCLUDED_UNSCHEDULED[row.start]}")
            continue
        m = _STATEMENT_URL_RE.search(row.statement_url) if row.statement_url else None
        # Announcement = the statement's own date (its URL date); calendar date if no statement.
        ann = parse_date(m[1], "%Y%m%d") if m else row.end
        mtg = Meeting(CODE, row.start, row.end, row.kind == "unscheduled", row.source, ann)
        meetings.append(mtg)
        d = mtg.decision_date
        if row.statement_url:
            if m and m[1] != f"{d:%Y%m%d}":
                notes.append(
                    f"{d}: statement URL date {m[1]} differs from calendar date ({row.label!r})"
                )
            refs.append(DocRef(CODE, "statement", "fomc_statement", d, row.statement_url, "html"))
        if row.minutes_url:
            refs.append(
                DocRef(
                    CODE, "minutes", "fomc_minutes", d, row.minutes_url, "html",
                    release_date=row.minutes_release,
                )
            )  # fmt: skip
            if row.minutes_release is None:
                notes.append(f"{d}: minutes listed without a release date")
        if row.press_url:
            page = store.get(
                row.press_url,
                bank=CODE,
                doc_type="pressconf_page",
                relpath=f"{CODE}/pressconf_page/{d:%Y%m%d}_landing.html",
            )
            if page is None:
                notes.append(f"{d}: press conference page unavailable ({row.press_url})")
                continue
            pdf = find_transcript_pdf(page.decode("utf-8-sig"), row.press_url)
            if pdf is None:
                # Recent landing pages build the transcript link in JavaScript (video-player
                # metadata), so it is absent from the static HTML. The PDF still lives at the
                # standard address; the PDF magic check in Store.get() vouches for it.
                m = _PRESSCONF_URL_RE.search(row.press_url)
                if m:
                    pdf = f"{BASE}/mediacenter/files/FOMCpresconf{m[1]}.pdf"
                    notes.append(
                        f"{d}: transcript URL constructed (no static link on landing page)"
                    )
            if pdf:
                refs.append(DocRef(CODE, "pressconf", "transcript", d, pdf, "pdf"))
            else:
                notes.append(f"{d}: no transcript PDF found for {row.press_url}")
    return Discovery(meetings, refs, notes)


# --------------------------------------------------------------------------------------------
# Expected-empty rules (dates only; never look at what was found)
# --------------------------------------------------------------------------------------------


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "transcript":
        if meeting.start_date in NO_PRESSCONF:
            return NO_PRESSCONF[meeting.start_date]
        if d < PRESSCONF_QUARTERLY_UNTIL and d.month not in (3, 6, 9, 12):
            return "no press conference (quarterly until 2018)"
    elif doc_subtype == "fomc_minutes":
        if meeting.start_date in MINUTES_BUNDLED:
            return MINUTES_BUNDLED[meeting.start_date]
        if today < d + timedelta(days=MINUTES_LAG_DAYS):
            return "minutes not yet due"
    return None


# --------------------------------------------------------------------------------------------
# HTML parsers (statement, minutes)
# --------------------------------------------------------------------------------------------


def _soup(raw: bytes) -> BeautifulSoup:
    return BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")


def parse_statement(raw: bytes, ref: DocRef | None = None) -> ParsedDoc:
    soup = _soup(raw)
    art = soup.select_one("#article")
    if art is None:
        raise ValueError("no #article element")
    warnings: list[str] = []
    heading = art.select_one(".heading")
    head_lines = (
        [_clean(x) for x in heading.get_text("\n").split("\n") if _clean(x)] if heading else []
    )
    t = art.select_one(".article__time")
    released = None
    if t is not None:
        try:
            released = parse_date(_clean(t.get_text()), "%B %d, %Y")
        except ValueError:
            warnings.append(f"unparseable page date {t.get_text()!r}")
    else:
        warnings.append("no page date")
    title = head_lines[1] if len(head_lines) > 1 else None
    # The body is the content column that is not the heading (largest text block).
    cols = [d for d in art.find_all("div", recursive=False) if d is not heading]
    body = max(cols, key=lambda d: len(d.get_text()), default=None)
    if body is None:
        raise ValueError("no statement body")
    paras = [b for b in _blocks(body) if not b.startswith(BOILERPLATE_PREFIXES)]
    return ParsedDoc(
        title=title,
        text="\n\n".join(paras),
        release_date=released,
        stated_dates=(released, released) if released else None,
        warnings=warnings,
    )


_STATED_RE = re.compile(
    r"^(?P<m1>[A-Za-z]+)\s+(?P<d1>\d{1,2})\s*(?:[-–—]\s*(?:(?P<m2>[A-Za-z]+)\s+)?(?P<d2>\d{1,2}))?"
    r",\s*(?P<y>\d{4})$"
)


def parse_stated_dates(line: str) -> tuple[date, date] | None:
    """``"January 27-28, 2015"`` / ``"January 31-February 1, 2017"`` / ``"March 15, 2020"``."""
    m = _STATED_RE.match(_clean(normalize_text(line)))
    if not m:
        return None
    try:
        y = int(m["y"])
        m1 = month_number(m["m1"])
        start = date(y, m1, int(m["d1"]))
        m2 = month_number(m["m2"]) if m["m2"] else m1
        end = date(y, m2, int(m["d2"])) if m["d2"] else start
    except ValueError:
        return None
    return start, end


_FULL_DATE_RE = re.compile(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})")


def _dates_in_first_paragraph(text: str) -> tuple[date, date] | None:
    """Fallback when minutes carry no date line: dates named in the opening sentence."""
    found = []
    for m in _FULL_DATE_RE.finditer(text):
        try:
            found.append(date(int(m[3]), month_number(m[1]), int(m[2])))
        except ValueError:
            continue
    return (min(found), max(found)) if found else None


def _is_footnote_start(el: Tag) -> bool:
    if el.name == "hr" or "footnotes" in (el.get("class") or []):
        return True
    return (
        el.name == "p"
        and "Return to text" in el.get_text()
        and re.match(r"\d+\.", el.get_text().strip())
    )


def parse_minutes(raw: bytes, ref: DocRef | None = None) -> ParsedDoc:
    soup = _soup(raw)
    art = soup.select_one("#article")
    if art is None:
        raise ValueError("no #article element")
    for a in art.select('a[href^="#fn"]'):  # footnote reference markers
        a.decompose()
    title_el = art.find("h3")
    title = _clean(title_el.get_text()) if title_el else None
    # Content ends where the closing footnotes begin: a top-level <hr>, a div.footnotes, or the
    # first "1. ... Return to text" paragraph (the layouts differ between years). A reprinted
    # document can carry a footnote block of its own in the middle of the minutes (2016-09,
    # 2017-06): the content then ends at the last run of footnote elements, and the earlier
    # ones are dropped without ending it.
    top = art.find_all(True, recursive=False)
    notes = [_is_footnote_start(c) for c in top]
    cut = None
    for i in range(len(top) - 1, -1, -1):
        if notes[i]:
            cut = i
        elif _clean(top[i].get_text()) and cut is not None:
            break
    holder = BeautifulSoup("<div></div>", "html.parser").div
    for c, note in zip(top[:cut], notes[:cut], strict=True):
        if c is not title_el and not note:
            holder.append(c.extract())
    # A directive or statement quoted as bare text in a <blockquote> (2015-01, 2016-01) has no
    # block element inside it, and the block reader would skip it.
    for quote in holder.find_all("blockquote"):
        if not quote.find(["p", "li", "table", "div", "ul", "ol", "blockquote"]):
            quote.name = "p"
    blocks = list(_blocks(holder))
    warnings: list[str] = []
    if cut is None:
        blocks = [b for b in blocks if "Return to text" not in b]
        warnings.append("no footnote start found")
    stated = parse_stated_dates(blocks[0]) if blocks else None
    if stated is None:
        stated = next(
            (d for b in blocks[:3] if (d := _dates_in_first_paragraph(b)) is not None), None
        )
    if stated is None:
        warnings.append("meeting date not found at top of minutes")
    return ParsedDoc(title=title, text="\n\n".join(blocks), stated_dates=stated, warnings=warnings)


# --------------------------------------------------------------------------------------------
# Press-conference transcripts: PDF -> lines -> turns (the second step needs no PDF)
# --------------------------------------------------------------------------------------------

# Running page header, e.g. "March 18, 2015 Chair Yellen's Press Conference FINAL". Variants seen:
# "PressConference" (no space), "Press Conference Call". It can be fused with the first body line
# of a page, so it is removed wherever it occurs in a line, not only matched whole.
_RUNNING_HEADER_RE = re.compile(
    r"[A-Z][a-z]+ \d{1,2}, \d{4} [A-Z][a-z]+ [A-Z][a-z]+[’']s Press ?Conference(?: Call)?(?: FINAL)? ?"
)
_PAGE_FOOTER_RE = re.compile(r"^Page \d+ of \d+$")
_TOKEN = r"(?:[A-Z][A-Z'’\-]+|[A-Z]\.)"
_SPEAKER_RE = re.compile(rf"^(?P<label>{_TOKEN}(?: {_TOKEN}){{1,3}})[.:](?:\s+|$)")
_DATE_LINE_RE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
MODERATORS = {"MICHELLE SMITH"}
_UNKNOWN_FIRST = {"UNIDENTIFIED", "UNKNOWN", "QUESTIONER", "PARTICIPANT", "REPORTER", "SPEAKER"}


def pdf_to_lines(raw: bytes) -> list[tuple[float, str]]:
    """(x0, text) for each printed line, concatenated over pages."""
    import io

    import pdfplumber

    out: list[tuple[float, str]] = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for page in pdf.pages:
            for ln in page.extract_text_lines():
                out.append((float(ln["x0"]), ln["text"]))
    return out


def _close(a: str, b: str, cutoff: float = 0.85) -> bool:
    return difflib.SequenceMatcher(None, a, b).ratio() >= cutoff


def speaker_role(label: str) -> str:
    """Role from the label as printed. The Fed's transcripts contain typos (``CHAIMRAN POWELL``,
    ``MICHELLE SMTH``), so the chair and moderator are matched approximately."""
    first = label.split()[0]
    if first in ("CHAIR", "CHAIRMAN", "CHAIRWOMAN") or label.startswith("VICE CHAIR"):
        return "official"
    if any(_close(first, w) for w in ("CHAIR", "CHAIRMAN", "CHAIRWOMAN")):
        return "official"
    if label in MODERATORS or any(_close(label, m) for m in MODERATORS):
        return "moderator"
    if first in _UNKNOWN_FIRST:
        return "unknown"
    return "journalist"


def _join_lines(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        if not out:
            out = ln
        elif out[-1] in "-–—":  # wrapped compound or dash: no space was lost
            out += ln
        else:
            out += " " + ln
    return out


def parse_transcript_lines(
    lines: list[tuple[float, str]],
) -> tuple[str | None, date | None, list[Turn]]:
    """Lines -> (title, date printed on the title page, speaker turns).

    A paragraph starts at an indented line (x0 well right of the left margin); a speaker label
    can only open a paragraph, so a wrapped line starting ``U.S.`` is never taken for a speaker.
    """
    cleaned = [(x, _RUNNING_HEADER_RE.sub("", normalize_text(t)).strip()) for x, t in lines]
    body = [(x, t) for x, t in cleaned if t and not _PAGE_FOOTER_RE.match(t)]
    if not body:
        return None, None, []
    margin = min(x for x, _ in body)
    paras: list[list[str]] = []
    for x, t in body:
        if x - margin > 12 or not paras:
            paras.append([t])
        else:
            paras[-1].append(t)
    preamble: list[str] = []
    turns: list[tuple[str, list[str]]] = []
    for lines_ in paras:
        text = _join_lines(lines_)
        m = _SPEAKER_RE.match(text)
        if m:
            turns.append((m["label"], [text[m.end() :].strip()]))
        elif turns:
            turns[-1][1].append(text)
        else:
            preamble.append(text)
    title = next((p for p in preamble if p.startswith("Transcript")), None)
    dline = next((p for p in preamble if _DATE_LINE_RE.match(p)), None)
    printed = None
    if dline:
        try:
            printed = parse_date(dline, "%B %d, %Y")
        except ValueError:
            pass
    return title, printed, [Turn(lab, speaker_role(lab), "\n\n".join(ps)) for lab, ps in turns]


def parse_transcript(raw: bytes, ref: DocRef | None = None) -> ParsedDoc:
    title, printed, turns = parse_transcript_lines(pdf_to_lines(raw))
    warnings = []
    if not turns:
        warnings.append("no speaker turns found")
    if printed is None:
        warnings.append("no date on title page")
    text = "\n\n".join(f"{t.speaker}. {t.text}" for t in turns)
    return ParsedDoc(
        title=title,
        text=text,
        release_date=printed,  # the Fed prints no separate posting date; this is the conference date
        stated_dates=(printed, printed) if printed else None,
        turns=turns,
        warnings=warnings,
    )


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    if ref.doc_subtype == "fomc_statement":
        return parse_statement(raw, ref)
    if ref.doc_subtype == "fomc_minutes":
        return parse_minutes(raw, ref)
    if ref.doc_subtype == "transcript":
        return parse_transcript(raw, ref)
    raise ValueError(f"unknown doc_subtype {ref.doc_subtype!r}")
