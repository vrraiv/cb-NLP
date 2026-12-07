"""Reserve Bank of India: MPC resolutions, policy statements, minutes, press-conference transcripts.

Source: the "Monetary Policy Statements" archive, ``/scripts/Annualpolicy.aspx``. One ASP.NET page
lists a fiscal year (April-March) at a time: the current year loads on GET, every other year by
POSTing the page's own hidden fields (``__VIEWSTATE``, ``__VIEWSTATEGENERATOR``,
``__EVENTVALIDATION``) with ``hdnYear=<FY end year>`` (2016 = FY2015-16, which also holds the
Jan-Mar 2015 reviews under ``hdnYear=2015``). Each page is a run of dated blocks::

    <date>  <group title, e.g. "Fourth Bi-monthly Policy Statement for the year 2016-17">
        <links: documents, audio, webcast>

The block date is the *release* date of what the block lists. The meeting spine is every block
whose group title is a policy-statement title and which links a press-release page (``prid=``):
that is the day the decision was released, which is also the last day of the meeting (the MPC
met Oct 3-4 2016 onwards; earlier reviews were single-day). Transcripts and minutes sit in later
blocks and are mapped to a meeting by the date in their own title, never by release date.

  * ``mpc_resolution``        Resolution of the MPC, with the vote, from 2016-10-04      (statement)
  * ``policy_statement``      Governor's statement: "Bi-monthly Policy Statement" to Sep 2016,
                              separate "Governor's Statement" from Feb 2019            (statement)
  * ``dev_reg_statement``     Statement on Developmental and Regulatory Policies       (statement)
  * ``mpc_minutes``           Minutes of the MPC meeting, ~2 weeks later                 (minutes)
  * ``pressconf_transcript``  Media call (2015-Feb 2019 "Post Policy Conference Call"),
                              press conference transcripts                            (pressconf)
  * ``analyst_call_transcript``  Researchers/analysts call (2015-16 and 2019)         (pressconf)

The archive's "Full Document" links carry no information, so each linked page inside a decision
block is fetched and classified by its own title (``classify_title``). Those pages are stored once
under ``rbi/candidate/`` and copied to their final raw path by ``fetch_refs``. The POSTed listings
cannot go through ``Store.get`` (one URL, many bodies), so they are saved to
``rbi/calendar/fy{YYYY}.html`` here with a manifest line each (key ``<listing url>#fy=YYYY``).
"""

from __future__ import annotations

import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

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
    repo_relative,
    sha256_hex,
)
from cb_nlp.ingest.banks.htmlutil import blocks, clean

log = logging.getLogger(__name__)

CODE = "rbi"
PARSER_VERSION = "2"
BASE = "https://www.rbi.org.in"
LISTING_URL = f"{BASE}/scripts/Annualpolicy.aspx"
DOC_SUBTYPES = (
    ("statement", "mpc_resolution"),
    ("statement", "policy_statement"),
    ("statement", "dev_reg_statement"),
    ("minutes", "mpc_minutes"),
    ("pressconf", "pressconf_transcript"),
    ("pressconf", "analyst_call_transcript"),
)

FIRST_MPC_DECISION = date(2016, 10, 4)  # first MPC meeting was Oct 3-4 2016
# First review with a separate "Governor's Statement" document (Oct 2016-Dec 2018: none).
FIRST_GOVERNOR_STATEMENT = date(2019, 2, 7)
MINUTES_DUE_DAYS = 21
TRANSCRIPT_DUE_DAYS = 14  # longest observed lag from decision to transcript listing is 11 days

# Off-cycle meetings. 2015-01-15 and 2015-03-04: Governor-only inter-meeting cuts. 2020-03-27: the
# MPC advanced its 31 Mar-3 Apr 2020 meeting (Governor's statement, bs_viewcontent Id=3847).
# 2020-05-22 and 2022-05-04: not in the published FY2020-21 / FY2022-23 meeting schedules.
UNSCHEDULED = {
    date(2015, 1, 15),
    date(2015, 3, 4),
    date(2020, 3, 27),
    date(2020, 5, 22),
    date(2022, 5, 4),
}
# Decisions with no Statement on Developmental and Regulatory Policies of their own (found in the
# archive and checked by fetched title; before Oct 2016 it was part of the policy statement).
_NO_DEV_REG_WHY = "no Statement on Developmental and Regulatory Policies issued with this decision"
NO_DEV_REG: dict[date, str] = {
    d: _NO_DEV_REG_WHY
    for d in (
        date(2016, 12, 7),
        date(2022, 5, 4),
        date(2025, 6, 6),
        date(2025, 12, 5),
        date(2026, 6, 5),
    )
}
# Decisions with no press-conference transcript although a press conference/address took place.
NO_PRESSCONF_TRANSCRIPT: dict[date, str] = {
    d: "only a Governor's address was webcast; no press-conference transcript published"
    for d in (date(2020, 8, 6), date(2020, 10, 9))
}
# Researchers/analysts call transcripts were published in these windows only (inclusive).
ANALYST_CALL_WINDOWS = (
    (date(2015, 2, 3), date(2016, 8, 9)),
    (date(2019, 2, 7), date(2019, 12, 5)),
)

# Decisions per calendar year, for spine validation (2015: incl. two inter-meeting cuts).
EXPECTED_PER_YEAR = {2015: 8, 2016: 6, 2017: 6, 2018: 6, 2019: 6, 2020: 6, 2021: 6, 2022: 7}
EXPECTED_PER_YEAR |= {y: 6 for y in range(2023, 2027)}

POLICY_TITLE_RE = re.compile(
    r"Bi-monthly|Monetary Policy Statement|Statement on Monetary Policy", re.IGNORECASE
)

# --------------------------------------------------------------------------------------------
# Fiscal years and postbacks
# --------------------------------------------------------------------------------------------


def fy_end_year(d: date) -> int:
    """Fiscal-year page key (``hdnYear``) holding ``d``: 2016 = FY2015-16 = Apr 2015-Mar 2016."""
    return d.year + (1 if d.month >= 4 else 0)


def fy_span(fy: int) -> tuple[date, date]:
    return date(fy - 1, 4, 1), date(fy, 3, 31)


def fy_label(fy: int) -> str:
    return f"{fy - 1}-{str(fy)[2:]}"


def postback_fields(html: str) -> dict[str, str]:
    """The ASP.NET hidden fields a postback must echo back."""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
        el = soup.find("input", attrs={"name": name})
        if el is None or el.get("value") is None:
            raise ValueError(f"hidden field {name} not found in listing page")
        out[name] = el["value"]
    return out


def build_postback(html: str, fy: int) -> dict[str, str]:
    """Form body that makes the page load fiscal year ``fy`` (what its own ``GetYear`` does)."""
    return {**postback_fields(html), "hdnYear": str(fy)}


def tree_years(html: str) -> list[int]:
    """Fiscal-year keys offered in the page's year tree (``<a id="2027" ...>2026-2027</a>``)."""
    soup = BeautifulSoup(html, "html.parser")
    return [int(a["id"]) for a in soup.select("#treeYear a.year_tree") if a.get("id", "").isdigit()]


# --------------------------------------------------------------------------------------------
# Listing parsing
# --------------------------------------------------------------------------------------------

_HEADER_RE = re.compile(
    r"""<td[^>]*class=["']tableheader["'][^>]*>\s*<b>\s*([A-Z][a-z]{2}) (\d{2}), (\d{4})\s*</b>""",
)
_MONTHS_RE = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
_DAYS_RE = re.compile(
    rf"\b(?P<expr>{_MONTHS_RE}\s+\d{{1,2}}(?:\s*(?:,|and|to|-|–|&)\s*(?:{_MONTHS_RE}\s+)?"
    rf"(?<!\d)\d{{1,2}}(?!\d))*),?\s*(?P<year>\d{{4}})\b"
)
_TOKEN_RE = re.compile(rf"({_MONTHS_RE})|(?<!\d)(\d{{1,2}})(?!\d)")


@dataclass(frozen=True)
class Link:
    label: str
    kind: str  # pr | vc | sp
    ident: int
    url: str


@dataclass
class Block:
    day: date  # release date printed in the block header
    title: str  # group title
    links: list[Link]
    html: str


def canonical_link(href: str) -> tuple[str, int, str] | None:
    """(kind, id, canonical URL) for an archive document link, else None (audio, PDFs, ...)."""
    if m := re.search(r"PressReleaseDisplay\.aspx\?prid=(\d+)", href, re.IGNORECASE):
        return "pr", int(m[1]), f"{BASE}/Scripts/BS_PressReleaseDisplay.aspx?prid={m[1]}"
    if m := re.search(r"bs_viewcontent\.aspx\?Id=(\d+)", href, re.IGNORECASE):
        return "vc", int(m[1]), f"{BASE}/Scripts/bs_viewcontent.aspx?Id={m[1]}"
    if m := re.search(r"BS_SpeechesView\.aspx\?Id=(\d+)", href, re.IGNORECASE):
        return "sp", int(m[1]), f"{BASE}/Scripts/BS_SpeechesView.aspx?Id={m[1]}"
    return None


def parse_blocks(html: str) -> list[Block]:
    """Dated blocks of a listing page. The page's HTML is malformed (unclosed rows), so blocks
    are cut at the date headers in the raw text rather than by walking the table tree."""
    marks = list(_HEADER_RE.finditer(html))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        chunk = html[m.start() : end]
        chunk = re.split(r'<div class="grid_1 archives', chunk)[0]  # sidebar after the last block
        day = date(int(m[3]), month_number(m[1]), int(m[2]))
        soup = BeautifulSoup(chunk, "html.parser")
        heads = [clean(x.get_text(" ")) for x in soup.select("td.tableheader")]
        title = heads[1] if len(heads) > 1 else ""
        links = []
        for a in soup.find_all("a", href=True):
            c = canonical_link(a["href"])
            if c:
                links.append(Link(clean(normalize_text(a.get_text(" "))), c[0], c[1], c[2]))
        out.append(Block(day, title, links, chunk))
    return out


def check_listing_fy(html: str, fy: int) -> list[str]:
    """Problems with a fetched page for fiscal year ``fy`` (a postback that silently returned
    another year is still HTTP 200)."""
    blks = parse_blocks(html)
    lo, hi = fy_span(fy)
    if not blks:
        return ["no dated blocks"]
    # The next year's meeting schedule is announced in late March, so it sits at the top of the
    # page for the year it covers: allow blocks up to 45 days before the fiscal year starts.
    bad = [b.day for b in blks if not lo - timedelta(days=45) <= b.day <= hi]
    return [f"{len(bad)} block date(s) outside FY{fy_label(fy)}, e.g. {bad[0]}"] if bad else []


def parse_meeting_days(text: str) -> tuple[date, date] | None:
    """Last ``October 3-4, 2016`` / ``July 30-August 1, 2018`` / ``June 3, 4 and 6, 2019`` /
    ``September 29, 30 and October 1, 2025`` in ``text`` as (first day, last day)."""
    last = None
    for m in _DAYS_RE.finditer(clean(normalize_text(text))):
        last = m
    if last is None:
        return None
    year = int(last["year"])
    month = None
    days: list[tuple[int, int]] = []
    for mon, day in _TOKEN_RE.findall(last["expr"]):
        if mon:
            month = month_number(mon)
        else:
            days.append((month, int(day)))
    try:
        (m1, d1), (m2, d2) = days[0], days[-1]
        return date(year - (1 if m1 > m2 else 0), m1, d1), date(year, m2, d2)
    except ValueError:
        return None


# --------------------------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------------------------

_NOT_A_SUBTYPE = re.compile(
    r"^Meeting of|Stressed Assets|Opening (?:Remarks|Statement)|Withdraws|Transcript", re.IGNORECASE
)
_POLICY_STATEMENT = re.compile(
    r"^(?:Governor.s Statement|Statement by (?:Governor|Dr\.)|(?:\w+ )?Bi-monthly|"
    r"Monetary Policy Statement|Statement on Monetary Policy)",
    re.IGNORECASE,
)


def classify_title(title: str) -> str | None:
    """Document subtype for a fetched page title (the archive's link labels are all "Full
    Document"); None for pages that are not one of the statement subtypes."""
    t = clean(normalize_text(title or ""))
    # Resolution titles also contain "Monetary Policy Statement": test them first.
    if re.search(r"Resolution of the Monetary Policy Committee", t, re.IGNORECASE):
        return "mpc_resolution"
    if re.search(r"Developmental and Regulatory", t, re.IGNORECASE):
        return "dev_reg_statement"
    if _NOT_A_SUBTYPE.search(t):
        return None
    if _POLICY_STATEMENT.match(t):
        return "policy_statement"
    return None


def transcript_subtype(label: str) -> str:
    """Media/press-conference transcript vs the researchers-and-analysts call."""
    return (
        "analyst_call_transcript"
        if re.search(r"Researchers|Analysts", label)
        else ("pressconf_transcript")
    )


def is_decision_block(b: Block) -> bool:
    return bool(POLICY_TITLE_RE.search(b.title)) and any(link.kind == "pr" for link in b.links)


def map_transcript(
    label: str, block_day: date, title: str, decisions: dict[date, str]
) -> tuple[date | None, str]:
    """Meeting (decision date) a transcript is about, and how it was matched.

    The date in the transcript's own title wins when it names a decision. Otherwise: the latest
    decision of the same group title on or before the block date (<= 10 days earlier)."""
    days = parse_meeting_days(label)
    if days and days[1] in decisions:
        return days[1], "title date"
    cands = [d for d, t in decisions.items() if d <= block_day and t == title]
    if cands and block_day - max(cands) <= timedelta(days=10):
        return max(cands), "group title"
    cands = [d for d in decisions if d <= block_day and block_day - d <= timedelta(days=7)]
    if cands:
        return max(cands), "nearest decision"
    return None, "unmatched"


# --------------------------------------------------------------------------------------------
# Fetching the listings (POSTs bypass Store.get's URL cache)
# --------------------------------------------------------------------------------------------


def _listing_rel(fy: int) -> str:
    return f"{CODE}/calendar/fy{fy}.html"


def _record_listing(store: Store, fy: int, res, ok: bool, error: str | None) -> None:
    dest = store.path(_listing_rel(fy))
    rec = {
        "url": f"{LISTING_URL}#fy={fy}",
        "bank": CODE,
        "doc_type": "calendar",
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": res.status,
        "content_type": res.content_type,
        "bytes": len(res.content) if ok else None,
        "sha256": sha256_hex(res.content) if ok else None,
        "raw_path": repo_relative(dest) if ok else None,
        "error": error,
    }
    store._append(rec)
    if not ok:
        store.stats["failed"] += 1
        store.failures.append(rec)
        log.warning("FAILED %s fy=%s: %s", LISTING_URL, fy, error)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(res.content)
    os.replace(tmp, dest)
    store.stats["fetched"] += 1


def _load_listings(store: Store, years: list[int], end: date, notes: list[str]) -> dict[int, str]:
    pages: dict[int, str] = {}
    refresh = {fy_end_year(end), fy_end_year(end - timedelta(days=45))}
    todo = []
    for fy in years:
        raw = store.read(_listing_rel(fy))
        if raw is not None and (store.offline or (not store.force and fy not in refresh)):
            pages[fy] = raw.decode("utf-8-sig", errors="replace")
            store.stats["cached"] += 1
        elif store.offline:
            notes.append(f"listing FY{fy_label(fy)} missing from raw (offline)")
        else:
            todo.append(fy)
    if not todo:
        return pages
    assert store.http is not None
    first = store.http.get(LISTING_URL)
    if not first.ok:
        notes.append(f"listing page GET failed: {first.error or first.status}")
        _fallback(store, todo, pages, notes)
        return pages
    base_html = first.content.decode("utf-8-sig", errors="replace")
    current = max(tree_years(base_html))
    for fy in todo:
        res = (
            first if fy == current else store.http.post(LISTING_URL, build_postback(base_html, fy))
        )
        html = res.content.decode("utf-8-sig", errors="replace") if res.ok else ""
        problems = check_listing_fy(html, fy) if res.ok else [res.error or f"HTTP {res.status}"]
        _record_listing(store, fy, res, not problems, "; ".join(problems) or None)
        if problems:
            notes.append(f"listing FY{fy_label(fy)}: {'; '.join(problems)}")
            _fallback(store, [fy], pages, notes)
        else:
            pages[fy] = html
    return pages


def _fallback(store: Store, fys: list[int], pages: dict[int, str], notes: list[str]) -> None:
    for fy in fys:
        raw = store.read(_listing_rel(fy))
        if raw is not None:
            pages[fy] = raw.decode("utf-8-sig", errors="replace")
            notes.append(f"listing FY{fy_label(fy)}: using the copy already in raw")


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def page_title(soup: BeautifulSoup) -> str | None:
    """Document title of an archive page: the bold header cell (press releases, speeches) or the
    <th> (``bs_viewcontent`` transcripts); some ``bs_viewcontent`` statements print none."""
    for b in soup.select("td.tableheader b"):
        t = clean(normalize_text(b.get_text(" ")))
        if t and not t.startswith("Date"):
            return t
    th = soup.find("th")
    return clean(normalize_text(th.get_text(" "))) if th else None


def spine_count_problems(meetings: list[Meeting], start: date, end: date) -> list[str]:
    """Calendar years entirely inside [start, end] whose decision count differs from the
    count known from the archive (2015: 8, 2016-2021: 6, 2022: 7, 2023-2026: 6)."""
    counts: dict[int, int] = defaultdict(int)
    for m in meetings:
        counts[m.decision_date.year] += 1
    out = []
    for y, n in EXPECTED_PER_YEAR.items():
        if start <= date(y, 1, 1) and date(y, 12, 31) <= end and counts[y] != n:
            out.append(f"SPINE COUNT {y}: {counts[y]} decisions, expected {n}")
    return out


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    years = list(range(fy_end_year(start), fy_end_year(end) + 1))
    pages = _load_listings(store, years, end, notes)
    blks = [b for fy in sorted(pages) for b in parse_blocks(pages[fy])]

    # Spine: policy blocks that link a press release, within the range.
    decisions: dict[date, Block] = {}
    for b in blks:
        if is_decision_block(b) and start <= b.day <= end:
            if b.day in decisions:
                notes.append(f"{b.day}: second decision block ignored ({b.title})")
                continue
            decisions[b.day] = b
    decision_title = {d: b.title for d, b in decisions.items()}

    # Minutes: by the meeting days in their title.
    minutes: dict[date, tuple[Link, date, tuple[date, date]]] = {}
    for b in blks:
        if not re.match(r"Minutes of the Monetary Policy\s+Committee", b.title):
            continue
        for link in b.links:
            days = parse_meeting_days(link.label)
            if days is None:
                notes.append(f"minutes title without meeting dates: {link.label!r} ({link.url})")
            elif days[1] in minutes:
                notes.append(f"{days[1]}: duplicate minutes link {link.url} ignored")
            else:
                minutes[days[1]] = (link, b.day, days)

    # Transcripts: by the date in the title, else by group title.
    transcripts: dict[tuple[date, str], tuple[Link, date]] = {}
    for b in blks:
        for link in b.links:
            if link.kind == "pr" or not link.label.startswith("Edited Transcript"):
                continue
            d, how = map_transcript(link.label, b.day, b.title, decision_title)
            if d is None:
                if start <= b.day <= end:
                    notes.append(f"transcript not mapped to a decision: {link.label!r} {b.day}")
                continue
            if how != "title date":
                notes.append(f"{d}: transcript {link.url} mapped by {how} (label has no date)")
            key = (d, transcript_subtype(link.label))
            if key in transcripts:
                notes.append(f"{d}: second {key[1]} {link.url} ignored")
            else:
                transcripts[key] = (link, b.day)

    meetings: list[Meeting] = []
    refs: list[DocRef] = []
    for d in sorted(decisions):
        b = decisions[d]
        start_day = None
        if d in minutes and minutes[d][2][0] != d:
            start_day = minutes[d][2][0]
        elif m := re.search(
            r"Resolution of the Monetary Policy Committee \(MPC\)([^<]{0,60})", b.html
        ):
            days = parse_meeting_days(m[1])
            if days and days[1] == d and days[0] != d:
                start_day = days[0]
        meetings.append(Meeting(CODE, start_day, d, d in UNSCHEDULED, LISTING_URL, d))

        taken: dict[str, str] = {}
        for link in b.links:
            if link.kind == "sp" or link.label.startswith("Edited Transcript"):
                continue
            cand = f"{CODE}/candidate/{link.kind}{link.ident}.html"
            raw = store.get(link.url, bank=CODE, doc_type="candidate", relpath=cand)
            if raw is None:
                notes.append(f"{d}: candidate page not available: {link.url} ({link.label!r})")
                continue
            soup = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
            title = page_title(soup) or link.label  # a few statements print no title
            sub = classify_title(title)
            if sub is None:
                notes.append(f"{d}: ignored {link.url}: {title!r}")
            elif sub in taken:
                notes.append(f"{d}: second {sub} {link.url} ignored ({title!r}); kept {taken[sub]}")
            else:
                taken[sub] = link.url
                refs.append(DocRef(CODE, "statement", sub, d, link.url, "html", d, title))
        if d in minutes:
            link, released, days = minutes[d]
            refs.append(
                DocRef(CODE, "minutes", "mpc_minutes", d, link.url, "html", released, link.label)
            )
        for sub in ("pressconf_transcript", "analyst_call_transcript"):
            if (d, sub) in transcripts:
                link, released = transcripts[(d, sub)]
                refs.append(
                    DocRef(CODE, "pressconf", sub, d, link.url, "html", released, link.label)
                )

    for d in minutes:
        if start <= d <= end and d not in decisions:
            notes.append(f"{d}: minutes {minutes[d][0].url} without a decision in the spine")
    notes += spine_count_problems(meetings, start, end)
    return Discovery(meetings, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype in ("mpc_resolution", "mpc_minutes") and d < FIRST_MPC_DECISION:
        return "no MPC before Oct 2016 (no resolution or minutes)"
    if doc_subtype == "mpc_minutes" and today < d + timedelta(days=MINUTES_DUE_DAYS):
        return "minutes not yet due (about two weeks after the meeting)"
    if doc_subtype == "policy_statement" and FIRST_MPC_DECISION <= d < FIRST_GOVERNOR_STATEMENT:
        return "no separate Governor's statement Oct 2016-Dec 2018"
    if doc_subtype == "dev_reg_statement":
        if d < FIRST_MPC_DECISION:
            return "developmental and regulatory measures were part of the single policy statement"
        if d in NO_DEV_REG:
            return NO_DEV_REG[d]
    if doc_subtype == "pressconf_transcript":
        if meeting.unscheduled:
            return "no press conference at an unscheduled meeting"
        if d in NO_PRESSCONF_TRANSCRIPT:
            return NO_PRESSCONF_TRANSCRIPT[d]
        if today < d + timedelta(days=TRANSCRIPT_DUE_DAYS):
            return "transcript not yet due (listed up to 11 days after the decision)"
    if doc_subtype == "analyst_call_transcript" and not any(
        a <= d <= b for a, b in ANALYST_CALL_WINDOWS
    ):
        return "no analyst call transcript published for this meeting"
    return None


# --------------------------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------------------------

_DATE_LINE = re.compile(r"Date\s*:\s*([A-Z][a-z]{2}) (\d{2}), (\d{4})")


def _page_date(soup: BeautifulSoup) -> date | None:
    for cell in soup.select("td.tableheader"):
        if m := _DATE_LINE.search(cell.get_text(" ")):
            return date(int(m[3]), month_number(m[1]), int(m[2]))
    return None


def _content_cells(soup: BeautifulSoup):
    tbl = soup.select_one("table.td")
    if tbl is None:
        return None, []
    return tbl, [td for td in tbl.find_all("td") if td.find_parent("table") is tbl]


def _statement_text(soup: BeautifulSoup) -> str:
    tbl, cells = _content_cells(soup)
    if tbl is None:
        raise ValueError("no content table on page")
    paras: list[str] = []
    for td in cells:
        # A heading set as <span class="head"> between paragraphs, where the page normally has
        # <p class="head"> (two "Statement by ..." lines in MPC minutes): read it as a block.
        for span in td.find_all("span", class_="head", recursive=False):
            span.name = "p"
        paras += [clean(normalize_text(b)) for b in blocks(td) if b]
    total = len(clean(normalize_text(tbl.get_text(" "))))
    if sum(len(p) for p in paras) < 0.8 * total:  # bare text nodes the block walker skips
        paras = [
            clean(normalize_text(x))
            for td in cells
            for x in td.get_text("\n").split("\n")
            if clean(x)
        ]
    return "\n\n".join(p for p in paras if p)


_HONORIFIC = {"shri", "smt", "dr", "mr", "ms", "mrs", "prof", "sh", "km"}


def name_key(name: str) -> tuple[str, str]:
    """(first initial, surname) of a person's name, ignoring titles and middle initials, so
    ``BP Kanungo`` / ``B. P. Kanungo`` and ``Jose Kattoor`` / ``Mr. Jose J. Kattoor`` agree."""
    toks = [t for t in re.split(r"[^A-Za-z]+", name.lower()) if t and t not in _HONORIFIC]
    if not toks:
        return "", ""
    long = [t for t in toks if len(t) > 1]
    return toks[0][0], (long[-1] if long else toks[-1])


def _same_person(a: tuple[str, str], b: tuple[str, str]) -> bool:
    return bool(a[1]) and a[1] == b[1] and a[0] == b[0]


# Governors, deputy governors and executive directors who speak at the conferences, and the
# moderators (communications department). Used when a transcript prints no participants header
# (2015-16 media calls) or prints one the loose matcher misses.
KNOWN_OFFICIALS = {
    ("r", "rajan"),
    ("u", "patel"),
    ("h", "khan"),
    ("r", "gandhi"),
    ("s", "mundra"),
    ("n", "vishwanathan"),
    ("v", "acharya"),
    ("b", "kanungo"),
    ("s", "das"),
    ("m", "jain"),
    ("r", "jain"),
    ("m", "patra"),
    ("m", "rao"),
    ("t", "sankar"),
    ("s", "murmu"),
    ("s", "malhotra"),
    ("s", "swaminathan"),
    ("p", "gupta"),
    ("s", "hansda"),
    ("i", "bhattacharyya"),
    ("r", "shankar"),
}
KNOWN_MODERATORS = {("a", "killawala"), ("j", "kattoor"), ("y", "dayal"), ("b", "raj")}


def parse_participants(lines: list[str]) -> list[tuple[tuple[str, str], str]]:
    """((initial, surname), role) from a transcript header (``Shri X - Deputy Governor`` lines;
    general managers and advisers are the moderators)."""
    out = []
    for line in lines:
        line = clean(normalize_text(line))
        m = re.match(r"^(?:(Moderator)\s*:\s*)?(?P<name>.+?)\s[–—-]\s(?P<title>.+)$", line)
        if not m or len(m["name"]) > 60:
            continue
        title = m["title"]
        if (
            m[1]
            or "(moderator)" in title.lower()
            or re.search(r"General Manager|Adviser|Communications|Moderator", title)
        ):
            role = "moderator"
        else:
            role = "official"
        out.append((name_key(m["name"]), role))
    return out


def speaker_role(speaker: str, people: list[tuple[tuple[str, str], str]]) -> str:
    label = clean(speaker).lower()
    if "moderator" in label:
        return "moderator"
    if label in ("participant", "participants", "unidentified", "unknown", "question", "audio"):
        return "unknown"
    if re.match(r"(deputy |executive )?(governor|director)\b", label):
        return "official"
    key = name_key(re.split(r"[:(,]", speaker)[0])
    for k, role in people:
        if _same_person(key, k):
            return role
    if key in KNOWN_MODERATORS:
        return "moderator"
    if key in KNOWN_OFFICIALS:
        return "official"
    return "journalist"


def _clean_speaker(label: str) -> str:
    return clean(normalize_text(label)).rstrip(":").strip()


def parse_turns_table(soup: BeautifulSoup) -> list[Turn]:
    """Layout to Feb 2020: a two-cell row per turn (speaker | text); single-cell rows after the
    first turn continue the previous speaker; a single-cell row before it is the header."""
    inner = soup.select("table.tablebg table.tablebg")
    tbl = inner[0] if inner else None
    if tbl is None:
        raise ValueError("no transcript table")
    header: list[str] = []
    raw: list[tuple[str, list[str]]] = []
    for tr in tbl.find_all("tr"):
        if tr.find_parent("table") is not tbl:
            continue
        tds = tr.find_all("td", recursive=False)
        if len(tds) >= 2:
            who = _clean_speaker(tds[0].get_text(" "))
            paras = [clean(normalize_text(p.get_text(" "))) for p in tds[1].find_all("p")] or [
                clean(normalize_text(tds[1].get_text(" ")))
            ]
            paras = [p for p in paras if p]
            if who and paras:
                raw.append((who, paras))
        elif len(tds) == 1:
            text = clean(normalize_text(tds[0].get_text(" ")))
            if raw and text:
                raw[-1][1].append(text)
            elif not raw:
                header += tds[0].get_text("\n").split("\n")
    people = parse_participants(header)
    return [Turn(who, speaker_role(who, people), "\n\n".join(p)) for who, p in raw]


_PERSON_LINE = re.compile(r"\s[–—-]\s")


def parse_turns_spans(soup: BeautifulSoup) -> list[Turn]:
    """Layout from Dec 2020: a speaker label is a ``<span class="head">`` (text may follow in
    the same ``<p>`` after a ``<br>``, or in the next ``<p>``) or a whole ``<p class="head">``
    ending in a colon. A paragraph without a label continues the previous speaker. Before the
    first turn, ``head`` paragraphs without a colon are the participants header."""
    tbl, _cells = _content_cells(soup)
    if tbl is None:
        raise ValueError("no content table")
    header: list[str] = []
    raw: list[tuple[str, list[str]]] = []
    for p in tbl.find_all("p"):
        if p.find_parent("table") is not tbl:
            continue
        span = p.find("span", class_="head")
        is_head = span is not None or "head" in (p.get("class") or [])
        lines = p.get_text("\n").split("\n")
        if span is not None:
            label = _clean_speaker(span.get_text(" "))
            span.extract()
            body = clean(normalize_text(p.get_text(" ")))
        elif is_head:
            label, body = _clean_speaker(p.get_text(" ")), ""
        else:
            text = clean(normalize_text(p.get_text(" ")))
            if text and raw:
                raw[-1][1].append(text)
            continue
        if not raw and label.lower().startswith("participants"):
            header += lines[1:]  # names may follow in the same paragraph or the next one
            continue
        if not raw and not clean(p.get_text(" ")).rstrip().endswith(":") and span is None:
            header += lines  # a "head" paragraph of names without the colon of a speaker label
            continue
        if not raw and label.lower() == "moderator" and _PERSON_LINE.search(body):
            header.append(f"Moderator: {body}")
            continue
        raw.append((label, [body] if body else []))
    raw = [(w, t) for w, t in raw if t]
    people = parse_participants(header)
    return [Turn(who, speaker_role(who, people), "\n\n".join(p)) for who, p in raw]


def _parse_transcript(soup: BeautifulSoup, title: str | None, release: date | None) -> ParsedDoc:
    warnings: list[str] = []
    if not soup.select_one("td.head"):  # else: speaker rows in a table (to Feb 2020)
        turns = parse_turns_spans(soup)
    else:
        turns = parse_turns_table(soup)
    if not turns:
        raise ValueError("no speaker turns found")
    if not any(t.role == "official" for t in turns):
        warnings.append("no turn attributed to an official")
    text = "\n\n".join(f"{t.speaker}: {t.text}" for t in turns)
    return ParsedDoc(title=title, text=text, release_date=release, turns=turns, warnings=warnings)


def _soup(raw: bytes) -> BeautifulSoup:
    """Parse a page, closing every ``<p>`` before the next one. Some transcripts never close
    their paragraphs, which html.parser would nest, making each paragraph's text contain all
    the following ones."""
    html = raw.decode("utf-8-sig", errors="replace")
    return BeautifulSoup(re.sub(r"<p(?=[\s>])", "</p><p", html, flags=re.IGNORECASE), "html.parser")


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    soup = _soup(raw)
    title = page_title(soup) or ref.title
    release = _page_date(
        soup
    )  # bs_viewcontent pages print none: ref.release_date (listing) is used
    if ref.doc_type == "pressconf":
        return _parse_transcript(soup, title, release)
    warnings: list[str] = []
    stated = None
    if ref.doc_subtype in ("mpc_minutes", "mpc_resolution"):
        stated = parse_meeting_days(title or "")
        if stated is None and ref.doc_subtype == "mpc_minutes":
            warnings.append("meeting dates not found in title")
    text = _statement_text(soup)
    if release is None and ref.release_date is None:
        warnings.append("no release date")
    return ParsedDoc(
        title=title, text=text, release_date=release, stated_dates=stated, warnings=warnings
    )
