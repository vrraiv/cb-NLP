"""Bank of Korea: Monetary Policy Board decisions, opening remarks, minutes vote summaries.

ACCESS RULE (decided by the user, enforced by ``HttpClient``). ``https://www.bok.or.kr/robots.txt``
disallows ``/`` and allows only ``/portal/``, ``/history70/``, ``/imer/``, ``/imerEng/``,
``/museum/`` and ``/eng/``; the longest match wins (RFC 9309). So the English pages under ``/eng/``
are fetched and everything else is not. In particular ``/fileSrc/`` (the PDF/HWP/DOC attachments),
the ``/static/`` PDF viewer and the ``file-cdn.bok.or.kr`` embed are never requested. Whatever the
bank publishes only as an attachment is therefore *not available*: that is declared in
``expected_empty``, not worked around.

Sources (all HTML under ``/eng/``):

  * Meeting spine: the "Meeting Dates" page (``/eng/main/contents.do?menuNo=400020``) lists every
    scheduled meeting, one table per year, newest first. The year headings on the page are
    garbled, so each table's year is inferred from its position and checked against the printed
    weekdays. A decision post in the archive with no scheduled date is an unscheduled meeting
    (2020-03-16). The decisions archive (below) is the cross-check and the source of unscheduled
    meetings; if the calendar page is unavailable the spine falls back to the archive alone.
  * Decisions archive, board E0000627, and Minutes, board E0001620: the list pages are
    JavaScript-rendered, but the page's own XHR (``/eng/singl/newsDataEng/listCont.do``) returns the
    row fragment (``li.bbsRowCls``: date, title, link). Posts are fetched as
    ``/eng/bbs/<board>/view.do?nttId=N&menuNo=...`` (own URL: the listing hrefs carry a
    ``pageIndex`` that shifts over time). The decision date is the post date.

Subtypes (partial texts stay distinguishable):

  * ``mp_decision`` (statement)       full decision statement in the HTML body, from the
    2020-07-16 meeting. Earlier posts hold a one- or three-sentence stub.
  * ``mp_decision_stub`` (statement)  that stub (2015-01 to 2020-05): full text is attachment-only.
  * ``opening_remarks`` (pressconf)   from 2022-07-13 the decision post is combined: statement, then
    a heading "Opening Remarks to the Press Conference", then the Governor's remarks. Split there.
  * ``minutes_vote_summary`` (minutes)  the post body, a 250-725 character vote summary. It is
    empty for the meetings before the April 2018 one (the post only attaches the minutes).

Not ingested: the press-releases board (E0000634) mirrors the decisions board with identical
bodies; the Monetary Policy Report board is semi-annual and attachment-only; the Speeches board
has no post-meeting remarks before 2022.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta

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

log = logging.getLogger(__name__)

CODE = "bok"
PARSER_VERSION = "1"
BASE = "https://www.bok.or.kr"
DOC_SUBTYPES = (
    ("statement", "mp_decision"),
    ("statement", "mp_decision_stub"),
    ("pressconf", "opening_remarks"),
    ("minutes", "minutes_vote_summary"),
)

# Date rules (verified against every post 2015-2026; ``parse`` warns when a post disagrees).
FULL_DECISION_FROM = date(2020, 7, 16)  # first post whose body is the full statement
OPENING_REMARKS_FROM = date(2022, 7, 13)  # first combined "Decision & Opening Remarks" post
MINUTES_BODY_FROM = date(2018, 4, 12)  # first meeting whose minutes post has a vote-summary body
MINUTES_LAG = timedelta(days=18)  # shortest observed release lag is 19 days (max 50)
STUB_MAX_CHARS = 1000  # stubs are 120-540 characters, full statements 3,000+

ATTACHMENT_ONLY = "attachment-only (robots.txt)"

BOARDS = {"decisions": ("E0000627", "400022"), "minutes": ("E0001620", "400021")}
PAGE_UNIT = 50
MAX_LIST_PAGES = 20
CALENDAR_URL = f"{BASE}/eng/main/contents.do?menuNo=400020"
ARCHIVE_URL = f"{BASE}/eng/singl/newsDataEng/list.do?menuNo=400022"

_DECISION_RE = re.compile(r"Monetary Policy Decisio\w*|announces .*Base Rate", re.IGNORECASE)
_MINUTES_RE = re.compile(
    r"Minutes of the Monetary Policy \w+ Meeting\s*\(\s*([A-Za-z]+)\s*,?\s*(\d{4})\s*\)"
)
_PAREN_DATE_RE = re.compile(r"\(\s*([A-Za-z]+)\s+(\d{1,2})\s*,\s*(\d{4})\s*\)")
_MEETING_ON_RE = re.compile(r"MeetingOn([A-Za-z]+?)(\d{1,2}),?(\d{4})", re.IGNORECASE)
_REMARKS_RE = re.compile(r"^Opening Remarks to the Press Conference", re.IGNORECASE)
_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


# --------------------------------------------------------------------------------------------
# Listing fragments and titles
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    date: date
    title: str
    ntt: str
    board: str


def list_url(kind: str, page: int) -> str:
    _board, menu = BOARDS[kind]
    return (
        f"{BASE}/eng/singl/newsDataEng/listCont.do?targetDepth=3&menuNo=400022&syncMenuChekKey=1"
        f"&searchCnd=1&searchKwd=&depth2=400417&depth3={menu}&depth=400007&sort=1"
        f"&pageUnit={PAGE_UNIT}&pageIndex={page}"
    )


def view_url(row: Row, kind: str) -> str:
    return f"{BASE}/eng/bbs/{row.board}/view.do?nttId={row.ntt}&menuNo={BOARDS[kind][1]}"


def parse_list(html: str) -> list[Row]:
    """Rows of one listing fragment: post date (YYYY.MM.DD), title, nttId and board code."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for li in soup.select("li.bbsRowCls"):
        a = li.select_one("a.title[href]")
        d = li.select_one("span.date")
        m = re.search(r"/eng/bbs/(\w+)/view\.do\?nttId=(\d+)", a["href"]) if a else None
        if a is None or d is None or m is None:
            continue
        out.append(
            Row(
                parse_date(clean(d.get_text()), "%Y.%m.%d"),
                clean(normalize_text(a.get_text())).lstrip("★ ").strip(),
                m[2],
                m[1],
            )
        )
    return out


def parse_total(html: str) -> int | None:
    m = re.search(r"Total\s*:\s*<strong>\s*([\d,]+)", html)
    return int(m[1].replace(",", "")) if m else None


def _month_year(month: str, year: str) -> tuple[int, int]:
    return int(year), month_number(month)


def is_decision_title(title: str) -> bool:
    """A decision post: ``Monetary Policy Decision(...)`` (the bank's own typo ``Decisioin``
    included), the combined "Decision & Opening Remarks", or the 2020-03-16 emergency cut.
    "Monetary Policy Direction for ...", the meeting-dates posts and the 2024-12-04 market
    stabilisation measures do not match."""
    return bool(_DECISION_RE.search(title))


def title_date(title: str) -> date | None:
    """The date in the trailing ``(August 22,2024)`` / ``(Apr 9, 2020)`` of a decision title."""
    m = _PAREN_DATE_RE.search(title)
    if not m:
        m = re.search(r"\(\s*([A-Za-z]+)\s+(\d{1,2})\s*,?\s*(\d{4})\s*\)", title)
    if not m:
        return None
    try:
        return date(int(m[3]), month_number(m[1]), int(m[2]))
    except ValueError:
        return None


def minutes_month(title: str) -> tuple[int, int] | None:
    """(year, month) of the meeting a minutes post is titled by, e.g. ``(October 2026)``."""
    m = _MINUTES_RE.search(title)
    if not m:
        return None
    try:
        return _month_year(m[1], m[2])
    except ValueError:
        return None


# --------------------------------------------------------------------------------------------
# Meeting Dates page
# --------------------------------------------------------------------------------------------


def parse_calendar(html: str, today: date, notes: list[str] | None = None) -> set[date]:
    """Scheduled meeting dates from the "Meeting Dates" page.

    One table per year, newest first, cells like ``Jan.15 (Thu)``. The page's year headings are
    garbled, so the newest table's year is the latest year (at most next year) in which every
    printed weekday matches, and older tables follow in steps of one year. Each table is checked
    against its weekdays; a mismatch is reported in ``notes`` and the table is skipped.
    """
    notes = notes if notes is not None else []
    soup = BeautifulSoup(html, "html.parser")
    tables: list[list[tuple[int, int, int]]] = []
    for t in soup.find_all("table"):
        cells = []
        for td in t.find_all("td"):
            m = re.match(r"([A-Za-z]{3})\.?\s*(\d{1,2})\s*\(([A-Za-z]{3})\)", clean(td.get_text()))
            if m and m[3].lower() in _WEEKDAYS:
                cells.append((month_number(m[1]), int(m[2]), _WEEKDAYS[m[3].lower()]))
        if cells:
            tables.append(cells)
    if not tables:
        return set()

    def fits(cells, year):
        try:
            return all(date(year, mo, d).weekday() == wd for mo, d, wd in cells)
        except ValueError:
            return False

    first = next((y for y in range(today.year + 1, 1999, -1) if fits(tables[0], y)), None)
    if first is None:
        notes.append("meeting-dates page: newest table matches no year by weekday; page unusable")
        return set()
    out: set[date] = set()
    for i, cells in enumerate(tables):
        year = first - i
        if not fits(cells, year):
            notes.append(f"meeting-dates page: table {i} does not fit year {year}; skipped")
            continue
        out |= {date(year, mo, d) for mo, d, _ in cells}
    return out


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def _list_all(store: Store, kind: str, start: date, notes: list[str]) -> list[Row]:
    """Every row of a board, newest first, down to the first page that predates ``start``.

    All listing pages are re-fetched on every online run: a new post pushes one row across each
    50-row page boundary, so a cached page 2 would lose it.
    """
    rows: dict[str, Row] = {}
    for page in range(1, MAX_LIST_PAGES + 1):
        raw = store.get(
            list_url(kind, page),
            bank=CODE,
            doc_type="calendar",
            relpath=f"{CODE}/calendar/{kind}_{page:02d}.html",
            refresh=True,
        )
        if raw is None:
            notes.append(f"{kind} list page {page} unavailable")
            break
        html = raw.decode("utf-8", errors="replace")
        got = parse_list(html)
        if not got:
            break
        if page == 1:
            total = parse_total(html)
            notes.append(f"{kind} archive: {total} posts listed (all years, all post types)")
        for r in got:
            rows.setdefault(r.ntt, r)
        if min(r.date for r in got) < start:
            break
    return sorted(rows.values(), key=lambda r: (r.date, r.ntt))


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    dec_rows = _list_all(store, "decisions", start, notes)
    min_rows = _list_all(store, "minutes", start, notes)

    cal_raw = store.get(
        CALENDAR_URL,
        bank=CODE,
        doc_type="calendar",
        relpath=f"{CODE}/calendar/meeting_dates.html",
        refresh=True,
    )
    scheduled: set[date] | None = None
    if cal_raw is not None:
        scheduled = parse_calendar(cal_raw.decode("utf-8", errors="replace"), date.today(), notes)
    if not scheduled:
        scheduled = None
        notes.append(
            "meeting-dates page unavailable or unusable; spine comes from the archive only"
        )

    decisions: dict[date, Row] = {}
    for r in dec_rows:
        if not is_decision_title(r.title):
            if r.date >= start:
                notes.append(f"excluded decisions-board post {r.date} {r.ntt}: {r.title!r}")
            continue
        if not start <= r.date <= end:
            continue
        td = title_date(r.title)
        if td is not None and td != r.date:
            notes.append(f"{r.date}: title date {td} differs from post date ({r.title!r})")
        if r.date in decisions:
            notes.append(f"DUPLICATE decision {r.date}: nttId {r.ntt} dropped")
            continue
        decisions[r.date] = r

    spine = set(decisions)
    if scheduled is not None:
        sched_in = {d for d in scheduled if start <= d <= end}
        for d in sorted(sched_in - set(decisions)):
            notes.append(f"{d}: scheduled on the meeting-dates page but no decision post found")
        spine |= sched_in
    meetings: list[Meeting] = []
    for d in sorted(spine):
        unscheduled = scheduled is not None and d not in scheduled
        if unscheduled:
            notes.append(
                f"{d}: decision post with no scheduled date on the meeting-dates page: "
                f"unscheduled ({decisions[d].title!r})"
            )
        meetings.append(
            Meeting(
                CODE,
                None,
                d,
                unscheduled,
                ARCHIVE_URL if unscheduled or scheduled is None else CALENDAR_URL,
                d if d in decisions else None,
            )
        )

    refs: list[DocRef] = []
    for d, r in sorted(decisions.items()):
        url = view_url(r, "decisions")
        sub = "mp_decision" if d >= FULL_DECISION_FROM else "mp_decision_stub"
        refs.append(DocRef(CODE, "statement", sub, d, url, "html", d, r.title))
        if "opening remarks" in r.title.lower():
            if d < OPENING_REMARKS_FROM:
                notes.append(
                    f"{d}: opening remarks before {OPENING_REMARKS_FROM} (rule needs review)"
                )
            refs.append(DocRef(CODE, "pressconf", "opening_remarks", d, url, "html", d, r.title))

    by_month: dict[tuple[int, int], list[Meeting]] = {}
    for m in meetings:
        by_month.setdefault((m.decision_date.year, m.decision_date.month), []).append(m)
    seen_minutes: set[date] = set()
    n_empty_body = 0
    for r in min_rows:
        ym = minutes_month(r.title)
        if ym is None:
            if r.date >= start:
                notes.append(f"excluded minutes-board post {r.date} {r.ntt}: {r.title!r}")
            continue
        cand = by_month.get(ym, [])
        if not cand:
            if r.date >= start:
                notes.append(
                    f"minutes {r.ntt} ({r.title!r}, posted {r.date}): no meeting in {ym[0]}-{ym[1]:02d} "
                    "in the spine; not ingested"
                )
            continue
        if len(cand) > 1:
            notes.append(f"minutes {r.ntt} {r.title!r}: {len(cand)} meetings that month; skipped")
            continue
        m = cand[0]
        if m.decision_date in seen_minutes:
            notes.append(f"DUPLICATE minutes for {m.decision_date}: nttId {r.ntt} dropped")
            continue
        seen_minutes.add(m.decision_date)
        if m.decision_date < MINUTES_BODY_FROM:
            n_empty_body += 1  # the post only attaches the minutes: nothing to fetch
            continue
        refs.append(
            DocRef(
                CODE, "minutes", "minutes_vote_summary", m.decision_date,
                view_url(r, "minutes"), "html", r.date, r.title,
            )
        )  # fmt: skip
    notes.append(
        f"{n_empty_body} minutes posts before the {MINUTES_BODY_FROM} meeting have an empty HTML "
        "body (attachment only); not fetched"
    )
    return Discovery(meetings, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "mp_decision" and d < FULL_DECISION_FROM:
        return ATTACHMENT_ONLY
    if doc_subtype == "mp_decision_stub" and d >= FULL_DECISION_FROM:
        return "full statement is in HTML; no stub"
    if doc_subtype == "opening_remarks" and d < OPENING_REMARKS_FROM:
        return f"no opening remarks in the English HTML before {OPENING_REMARKS_FROM}"
    if doc_subtype == "minutes_vote_summary":
        if d < MINUTES_BODY_FROM:
            return f"{ATTACHMENT_ONLY}: minutes post has no HTML body"
        if today < d + MINUTES_LAG:
            return "minutes not yet released (usually 3-7 weeks after the meeting)"
    return None


# --------------------------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------------------------

_HEADINGS = {"monetary policy decision", "(statement)", "monetary policy decision (statement)"}


def body_paragraphs(html: str) -> list[str]:
    """Paragraphs of the post body (``div.dbdata``).

    The body is Word-exported: spans split words mid-way (so they are joined with no separator),
    ``<style>`` blocks sit inside it, and several paragraphs may share one ``<p>`` separated by
    ``<br><br>``. Block ends become blank lines, which are the paragraph boundaries.
    """
    soup = BeautifulSoup(html, "html.parser")
    d = soup.select_one("div.dbdata")
    if d is None:
        raise ValueError("no div.dbdata in page")
    for t in d(["style", "script", "link"]):
        t.decompose()
    for br in d.find_all("br"):
        br.replace_with("\n")
    for el in d.find_all(["p", "div", "li", "dd", "tr"]):
        el.append("\n\n")
    text = normalize_text(d.get_text(""))
    out = []
    for chunk in re.split(r"\n\s*\n", text):
        lines = [clean(x) for x in chunk.split("\n")]
        lines = [x for x in lines if x and not re.fullmatch(r"_{4,}", x)]
        if lines:
            out.append("\n".join(lines))
    return out


def split_decision(paras: list[str]) -> tuple[list[str], list[str] | None]:
    """(statement paragraphs, opening-remarks paragraphs or None) of a decision post."""
    for i, p in enumerate(paras):
        if _REMARKS_RE.match(p):
            _head, _, rest = p.partition("\n")
            remarks = ([rest] if rest else []) + paras[i + 1 :]
            return paras[:i], remarks
    return paras, None


def is_stub(text: str) -> bool:
    return len(text) < STUB_MAX_CHARS


def minutes_stated_date(paras: list[str]) -> date | None:
    """Meeting date printed in the vote summary: ``(Monetary Policy Board Meeting on ... )``."""
    flat = re.sub(r"\s+", "", " ".join(paras))
    m = _MEETING_ON_RE.search(flat)
    if not m:
        return None
    try:
        return date(int(m[3]), month_number(m[1]), int(m[2]))
    except ValueError:
        return None


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    html = raw.decode("utf-8", errors="replace")
    paras = body_paragraphs(html)
    warnings: list[str] = []
    stated = None
    if ref.doc_subtype == "minutes_vote_summary":
        body = paras
        d = minutes_stated_date(paras)
        if d is None:
            warnings.append("no 'Meeting on <date>' line in the vote summary")
        else:
            stated = (d, d)
        if not body:
            raise ValueError("minutes post has an empty body")
    else:
        statement, remarks = split_decision(paras)
        if ref.doc_subtype == "opening_remarks":
            if remarks is None:
                raise ValueError("no 'Opening Remarks to the Press Conference' heading")
            body = remarks
        else:
            body = [p for p in statement if p.lower() not in _HEADINGS]
            td = title_date(ref.title or "")
            if td is not None:
                stated = (td, td)
    text = "\n\n".join(body)
    if ref.doc_subtype == "mp_decision" and is_stub(text):
        warnings.append(f"{len(text)} chars: looks like a stub, expected the full statement")
    if ref.doc_subtype == "mp_decision_stub" and not is_stub(text):
        warnings.append(f"{len(text)} chars: full statement found where a stub was expected")
    return ParsedDoc(
        title=ref.title,
        text=text,
        release_date=ref.release_date,
        stated_dates=stated,
        warnings=warnings,
    )
