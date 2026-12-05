"""Bank of Canada: FAD interest-rate press releases, Governing Council deliberations, opening statements.

Source: ``https://www.bankofcanada.ca/core-functions/monetary-policy/key-interest-rate/`` (and
associated archive pages). Because ``www.bankofcanada.ca`` currently blocks automated ``HttpClient``
requests with an Akamai HTTP 403 error (see ``data/ingest_findings.md``), raw HTML files can be
supplied via the local import CLI (``uv run python -m cb_nlp.ingest.banks.boc --import-dir <dir>``)
and then built completely offline with ``uv run python -m cb_nlp.ingest.banks --bank boc --build-only``.

  * ``fad_press_release``  interest-rate announcement press release             (statement)
  * ``deliberations``      Summary of Governing Council deliberations, 2023+    (minutes)
  * ``opening_statement``  Governor's press-conference opening statement        (pressconf)
                           (MPR dates + Mar 2020 unscheduled in 2015-2023; all 8/yr from 2024)
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from cb_nlp.ingest.banks.base import (
    BANKS_RAW,
    Discovery,
    DocRef,
    Meeting,
    ParsedDoc,
    Store,
    Turn,
    month_number,
    normalize_text,
    parse_date,
    repo_relative,
    sha256_hex,
)
from cb_nlp.ingest.banks.htmlutil import blocks, clean
from cb_nlp.ingest.http import HttpClient

log = logging.getLogger(__name__)

CODE = "boc"
PARSER_VERSION = "1"
BASE = "https://www.bankofcanada.ca"
CALENDAR_URL = f"{BASE}/core-functions/monetary-policy/key-interest-rate/"
PRESS_RELEASES_URL = f"{BASE}/press/press-releases/"
VALET_RATE_URL = f"{BASE}/valet/observations/V39079/json"
DOC_SUBTYPES = (
    ("statement", "fad_press_release"),
    ("minutes", "deliberations"),
    ("pressconf", "opening_statement"),
)
# Unscheduled emergency COVID-19 rate cuts outside the 8-a-year Fixed Announcement Dates.
UNSCHEDULED = {date(2020, 3, 13), date(2020, 3, 27)}
FIRST_DELIBERATIONS = date(2023, 1, 25)  # first summary covered the Jan 25, 2023 decision
DELIBERATIONS_LAG_DAYS = 16  # published ~2 weeks (14 days) after the decision
# Prior to 2024, press conferences were held only on MPR dates (Jan, Apr, Jul, Oct) and
# unscheduled emergency decisions. From 2024, every scheduled decision has a press conference.
ALL_PRESSCONF_FROM = date(2024, 1, 1)
MPR_MONTHS = {1, 4, 7, 10}

_MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
_MONTH_ABBR = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
_MDY_DATE_RE = re.compile(rf"\b({_MONTH_NAMES})\s+(\d{{1,2}}),\s+(20\d{{2}})\b")
_DMY_DATE_RE = re.compile(rf"\b(\d{{1,2}})\s+({_MONTH_NAMES})\s+(20\d{{2}})\b")
_ABBR_MDY_RE = re.compile(rf"\b({_MONTH_ABBR})\.?\s+(\d{{1,2}}),\s+(20\d{{2}})\b")
_SLUG_MDY_RE = re.compile(
    rf"({_MONTH_NAMES.lower()})-(\d{{1,2}})-(20\d{{2}})",
    re.IGNORECASE,
)
_DELIB_DECISION_RE = re.compile(
    rf"(?:Fixed Announcement Date\s*:\s*|decision\s+(?:on|of)\s+|announced\s+on\s+)"
    rf"({_MONTH_NAMES})\s+(\d{{1,2}}),\s+(20\d{{2}})",
    re.IGNORECASE,
)
_GOVERNOR_RE = re.compile(
    r"\b(Tiff Macklem|Stephen S\.?\s+Poloz|Carolyn A\.?\s+Wilkins|Carolyn Rogers)\b"
)
_STOP_HEADINGS = {
    "Related Information",
    "Related",
    "Media Contact",
    "Media Relations",
    "Note to Editors",
    "For more information",
    "Related content",
    "Content Type(s)",
    "Topic(s)",
}
_AKAMAI_MARKERS = (
    b"<title>access denied</title>",
    b"errors.edgesuite.net",
    b"you don't have permission to access",
)


def is_akamai_block(raw: bytes) -> bool:
    head = raw[:8192].lower()
    return any(m in head for m in _AKAMAI_MARKERS)


def _parse_mdy(month_str: str, day_str: str, year_str: str) -> date:
    return date(int(year_str), month_number(month_str), int(day_str))


def extract_explicit_date(text: str) -> date | None:
    """Parse the first explicit YYYY-MM-DD, Month DD, YYYY, or DD Month YYYY date in ``text``."""
    s = normalize_text(text)
    if m := _ISO_DATE_RE.search(s):
        return parse_date(m[0], "%Y-%m-%d")
    if m := _MDY_DATE_RE.search(s):
        return _parse_mdy(m[1], m[2], m[3])
    if m := _DMY_DATE_RE.search(s):
        return _parse_mdy(m[2], m[1], m[3])
    if m := _ABBR_MDY_RE.search(s):
        return _parse_mdy(m[1], m[2], m[3])
    return None


def _date_from_slug(url: str) -> date | None:
    path = urlsplit(url).path
    if m := _ISO_DATE_RE.search(path):
        return parse_date(m[0], "%Y-%m-%d")
    if m := _SLUG_MDY_RE.search(path):
        return _parse_mdy(m[1], m[2], m[3])
    return None


def _classify_url(url: str) -> str | None:
    path = urlsplit(url).path.lower()
    if "fad-press-release" in path or "interest-rate-decision" in path:
        return "fad_press_release"
    if "summary-governing-council-deliberations" in path or "deliberations" in path:
        return "deliberations"
    if "opening-statement" in path:
        return "opening_statement"
    return None


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def parse_calendar(
    html: str, source: str
) -> tuple[list[date], dict[tuple[str, date], tuple[str, str]]]:
    """Parse a BoC key-interest-rate / FAD archive page.

    Returns ``(decision_dates, links)`` where ``links[(doc_subtype, decision_date)] = (url, title)``.
    The meeting spine comes from dated table rows and FAD links on the calendar page.
    """
    soup = BeautifulSoup(html, "html.parser")
    dates: set[date] = set()
    links: dict[tuple[str, date], tuple[str, str]] = {}

    # 1. Dated rows in policy-rate / FAD schedule tables.
    for tr in soup.find_all("tr"):
        if tr.find_parent(["nav", "header", "footer", "aside"]):
            continue
        cells = [clean(normalize_text(c.get_text(" "))) for c in tr.find_all(["th", "td"])]
        if not cells:
            continue
        row_date = extract_explicit_date(cells[0])
        if row_date is None:
            continue
        # Require either a rate figure (e.g. "2.25", "0.25%") or a FAD/announcement link in the row
        # so unrelated tables (e.g. publication schedules) do not pollute the meeting spine.
        row_text = " ".join(cells[1:])
        has_rate = bool(re.search(r"\b\d+(?:\.\d+)?%?", row_text))
        row_links = tr.find_all("a", href=True)
        if has_rate or any(_classify_url(a["href"]) for a in row_links):
            dates.add(row_date)
        for a in row_links:
            url = urljoin(source, a["href"])
            sub = _classify_url(url)
            if sub:
                title = clean(normalize_text(a.get_text(" ")))
                links.setdefault((sub, row_date), (url, title))

    # 2. Direct links to FAD press releases / deliberations / opening statements anywhere in main.
    main = soup.select_one("main") or soup.select_one("#main-content") or soup
    for a in main.find_all("a", href=True):
        if a.find_parent(["nav", "header", "footer", "aside"]):
            continue
        url = urljoin(source, a["href"])
        sub = _classify_url(url)
        if not sub:
            continue
        title = clean(normalize_text(a.get_text(" ")))
        d = _date_from_slug(url) or extract_explicit_date(title)
        if d is None:
            continue
        if sub == "fad_press_release":
            dates.add(d)
        links.setdefault((sub, d), (url, title))

    return sorted(dates), links


def _load_imported_refs(store: Store) -> dict[tuple[str, date], tuple[str, str | None]]:
    """Optional sidecar written by the local importer: maps (doc_subtype, meeting_date) -> (url, title).

    Never creates Meeting spine rows; only supplies canonical URLs for imported raw HTML files.
    """
    raw = store.read(f"{CODE}/calendar/imported_refs.json")
    if raw is None:
        return {}
    out: dict[tuple[str, date], tuple[str, str | None]] = {}
    for rec in json.loads(raw.decode("utf-8")):
        d = date.fromisoformat(rec["meeting_date"])
        out[(rec["doc_subtype"], d)] = (rec["url"], rec.get("title"))
    return out


def _discover_from_csv(
    raw_csv: bytes, store: Store, start: date, end: date
) -> tuple[list[Meeting], list[DocRef], list[str]]:
    """Build the meeting spine and statement refs from an imported BoC ``decisions.csv``."""
    notes: list[str] = []
    meetings: list[Meeting] = []
    refs: list[DocRef] = []
    imported = _load_imported_refs(store)

    reader = csv.DictReader(raw_csv.decode("utf-8-sig").splitlines())
    for row in reader:
        d = parse_date(row["announcement_date"], "%Y-%m-%d")
        if not start <= d <= end:
            continue
        unsched = row.get("meeting_type", "").strip().lower() == "unscheduled" or d in UNSCHEDULED
        meetings.append(Meeting(CODE, None, d, unsched, PRESS_RELEASES_URL, d))
        url = (row.get("source_url") or "").strip()
        title = clean(normalize_text(row.get("title") or "")) or None
        refs.append(
            DocRef(
                CODE,
                "statement",
                "fad_press_release",
                d,
                url,
                "txt",
                release_date=d,
                title=title,
            )
        )
        for doc_type, subtype in DOC_SUBTYPES:
            if subtype == "fad_press_release":
                continue
            if (subtype, d) in imported:
                iurl, ititle = imported[(subtype, d)]
                refs.append(DocRef(CODE, doc_type, subtype, d, iurl, "html", title=ititle or None))
    meetings.sort(key=lambda m: m.decision_date)
    return meetings, refs, notes


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    csv_raw = store.read(f"{CODE}/calendar/decisions.csv")
    if csv_raw is not None:
        meetings, refs, csv_notes = _discover_from_csv(csv_raw, store, start, end)
        return Discovery(meetings, refs, notes + csv_notes)

    cal_rel = f"{CODE}/calendar/key_interest_rate.html"
    # refresh=False so locally imported calendar HTML is never clobbered by a blocked online fetch.
    raw = store.get(CALENDAR_URL, bank=CODE, doc_type="calendar", relpath=cal_rel, refresh=False)
    if raw is None:
        return Discovery(
            [],
            [],
            [
                (
                    f"calendar page unavailable ({CALENDAR_URL}); "
                    "import saved HTML via "
                    "`uv run python -m cb_nlp.ingest.banks.boc --import-dir <dir>`"
                )
            ],
        )
    if is_akamai_block(raw):
        return Discovery([], [], [f"calendar file {cal_rel} is an Akamai 403 block page"])

    cal_dates, links = parse_calendar(raw.decode("utf-8-sig", errors="replace"), CALENDAR_URL)

    # Also scan any extra saved archive pages in data/raw/banks/boc/calendar/*.html
    # (e.g. deliberations archive, opening statements archive, or per-year schedules).
    cal_dir = store.path(f"{CODE}/calendar")
    if cal_dir.exists():
        for extra in sorted(cal_dir.glob("*.html")):
            if extra.name == "key_interest_rate.html":
                continue
            ebytes = extra.read_bytes()
            if is_akamai_block(ebytes):
                notes.append(f"ignored Akamai block page in calendar/: {extra.name}")
                continue
            edates, elinks = parse_calendar(
                ebytes.decode("utf-8-sig", errors="replace"), CALENDAR_URL
            )
            if (
                "schedule" in extra.name
                or "decision" in extra.name
                or "key_interest_rate" in extra.name
            ):
                cal_dates = sorted(set(cal_dates) | set(edates))
            for k, v in elinks.items():
                links.setdefault(k, v)

    imported = _load_imported_refs(store)
    for k, (u, t) in imported.items():
        links.setdefault(k, (u, t or ""))

    meetings: list[Meeting] = []
    refs: list[DocRef] = []
    for d in cal_dates:
        if not start <= d <= end:
            continue
        meetings.append(Meeting(CODE, None, d, d in UNSCHEDULED, CALENDAR_URL, d))
        for doc_type, subtype in DOC_SUBTYPES:
            if (subtype, d) in links:
                url, title = links[(subtype, d)]
                refs.append(
                    DocRef(
                        CODE,
                        doc_type,
                        subtype,
                        d,
                        url,
                        "html",
                        title=title or None,
                    )
                )
    return Discovery(meetings, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "deliberations":
        if d < FIRST_DELIBERATIONS:
            return "BoC published no Summary of Governing Council deliberations before Jan 2023"
        if today < d + timedelta(days=DELIBERATIONS_LAG_DAYS):
            return "deliberations not yet due (about two weeks after the decision)"
    if (
        doc_subtype == "opening_statement"
        and d < ALL_PRESSCONF_FROM
        and d.month not in MPR_MONTHS
        and d not in UNSCHEDULED
    ):
        return "no press conference at non-MPR decisions before 2024"
    return None


# --------------------------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------------------------


def _extract_release_date(soup: BeautifulSoup, content) -> date | None:
    for attrs in (
        {"property": "article:published_time"},
        {"name": "dcterms.issued"},
        {"name": "dc.date.issued"},
        {"name": "publish-date"},
    ):
        meta = soup.find("meta", attrs=attrs)
        if meta is not None and meta.get("content"):
            d = extract_explicit_date(meta["content"])
            if d is not None:
                return d
    for t in content.find_all("time"):
        if t.get("datetime"):
            d = extract_explicit_date(t["datetime"])
            if d is not None:
                return d
        d = extract_explicit_date(t.get_text(" "))
        if d is not None:
            return d
    for sel in (".post-date", ".date", ".publication-date", ".release-date"):
        el = content.select_one(sel)
        if el is not None:
            d = extract_explicit_date(el.get_text(" "))
            if d is not None:
                return d
    return None


def _extract_body(content, title: str | None) -> list[str]:
    body = (
        content.select_one(".post-content")
        or content.select_one(".entry-content")
        or content.select_one(".article-content")
        or content
    )
    paras: list[str] = []
    for el in body.find_all(["h2", "h3", "h4", "p", "ul", "ol", "table", "blockquote"]):
        if el.find_parent(["nav", "header", "footer", "aside", "script", "style"]):
            continue
        if el.find_parent(
            class_=lambda c: bool(
                c
                and any(
                    k in " ".join(c) if isinstance(c, list) else k in str(c)
                    for k in ("share", "social", "related", "breadcrumb", "post-meta", "taxonomy")
                )
            )
        ):
            continue
        if el.name in ("ul", "ol") and el.find_parent(["ul", "ol"]):
            continue
        if el.name == "p" and el.find_parent(["blockquote", "li", "table"]):
            continue
        txt = clean(normalize_text(el.get_text(" ")))
        if el.name in ("h2", "h3", "h4") and txt in _STOP_HEADINGS:
            break
        wrapper = BeautifulSoup(f"<div>{el}</div>", "html.parser").div
        paras.extend(clean(b) for b in blocks(wrapper) if b)
    if title:
        paras = [p for p in paras if p != title]
    return paras


def _detect_governor(soup: BeautifulSoup, text: str) -> str:
    for sel in (".author", ".authors", ".post-author", ".speaker", ".byline"):
        el = soup.select_one(sel)
        if el is not None:
            m = _GOVERNOR_RE.search(normalize_text(el.get_text(" ")))
            if m:
                return clean(m[1])
    m = _GOVERNOR_RE.search(text[:1000])
    if m:
        return clean(m[1])
    return "Bank of Canada Governor"


def _parse_txt(raw: bytes, ref: DocRef) -> ParsedDoc:
    """Parse a plain-text statement from the BoC rate-decisions archive.

    Format:
        <Title>
        <YYYY-MM-DD> | Bank of Canada
        <source_url>

        <paragraph 1>

        <paragraph 2>
    """
    text_raw = normalize_text(raw.decode("utf-8-sig", errors="replace")).replace("\r\n", "\n")
    lines = text_raw.split("\n")
    warnings: list[str] = []
    title = ref.title
    release = ref.release_date
    body_start = 0

    if len(lines) >= 3 and re.match(r"^\d{4}-\d{2}-\d{2}\s*\|", lines[1].strip()):
        title = clean(lines[0]) or title
        release = parse_date(lines[1].split("|", 1)[0], "%Y-%m-%d")
        body_start = 3
        while body_start < len(lines) and not lines[body_start].strip():
            body_start += 1
    elif release is None:
        warnings.append("no release date")

    body = "\n".join(lines[body_start:]).strip()
    paras = [clean(p) for p in re.split(r"\n\s*\n", body) if p.strip()]
    stated = (release, release) if release is not None else None
    return ParsedDoc(
        title=title,
        text="\n\n".join(paras),
        release_date=release,
        stated_dates=stated,
        warnings=warnings,
    )


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    if ref.source_format == "txt":
        return _parse_txt(raw, ref)
    if is_akamai_block(raw):
        raise ValueError("raw file is an Akamai 403 Access Denied page")
    soup = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
    content = (
        soup.select_one("article")
        or soup.select_one("main")
        or soup.select_one("#main-content")
        or soup.body
        or soup
    )
    warnings: list[str] = []
    h1 = content.select_one("h1") or soup.select_one("h1")
    title = clean(normalize_text(h1.get_text(" "))) if h1 else None
    if not title:
        og = soup.find("meta", attrs={"property": "og:title"})
        if og is not None and og.get("content"):
            title = clean(normalize_text(og["content"]))

    release = _extract_release_date(soup, content)
    paras = _extract_body(content, title)
    if release is None and paras:
        release = extract_explicit_date(" ".join(paras[:3]))
    if release is None:
        warnings.append("no release date")

    stated: tuple[date, date] | None = None
    if ref.doc_subtype == "deliberations":
        probe = f"{title or ''} " + " ".join(paras[:5])
        m = _DELIB_DECISION_RE.search(probe)
        if m:
            d = _parse_mdy(m[1], m[2], m[3])
            stated = (d, d)
        else:
            d = _date_from_slug(ref.url)
            if d is not None:
                stated = (d, d)
            else:
                warnings.append("decision date not found")
    elif release is not None:
        stated = (release, release)

    text = "\n\n".join(paras)
    turns: list[Turn] = []
    if ref.doc_type == "pressconf" and text:
        speaker = _detect_governor(soup, text)
        turns = [Turn(speaker, "official", text)]
    return ParsedDoc(
        title=title,
        text=text,
        release_date=release,
        stated_dates=stated,
        turns=turns,
        warnings=warnings,
    )


# --------------------------------------------------------------------------------------------
# Local HTML importer (Option B) + Valet rate-change cross-check
# --------------------------------------------------------------------------------------------


def _canonical_url(soup: BeautifulSoup, fallback_name: str) -> str:
    link = soup.find("link", attrs={"rel": "canonical"})
    if link is not None and link.get("href"):
        return str(link["href"]).strip()
    og = soup.find("meta", attrs={"property": "og:url"})
    if og is not None and og.get("content"):
        return str(og["content"]).strip()
    return f"{BASE}/_local_import/{fallback_name}"


def classify_html(
    raw: bytes, filename: str
) -> tuple[str, str | None, date | None, str, str | None]:
    """Classify a saved BoC HTML file.

    Returns ``(kind, doc_subtype, meeting_date, url, title)`` where ``kind`` is one of
    ``"calendar"``, ``"statement"``, ``"minutes"``, ``"pressconf"``, or ``"unknown"``.
    """
    soup = BeautifulSoup(raw.decode("utf-8-sig", errors="replace"), "html.parser")
    url = _canonical_url(soup, filename)
    h1 = soup.select_one("h1")
    title = clean(normalize_text(h1.get_text(" "))) if h1 else None
    low_url = url.lower()
    low_name = filename.lower()
    low_title = (title or "").lower()

    if (
        "key-interest-rate" in low_url
        or "key_interest_rate" in low_name
        or "policy-interest-rate" in low_url
        or "policy interest rate" in low_title
    ):
        return ("calendar", None, None, CALENDAR_URL, title)

    sub = _classify_url(url) or _classify_url(f"/{filename}")
    if sub is None:
        if "summary of governing council deliberations" in low_title:
            sub = "deliberations"
        elif "opening statement" in low_title:
            sub = "opening_statement"
        elif "bank of canada" in low_title and ("rate" in low_title or "overnight" in low_title):
            sub = "fad_press_release"

    if sub is None:
        return ("unknown", None, None, url, title)

    doc_type = {st: dt for dt, st in DOC_SUBTYPES}[sub]
    d: date | None = None
    if sub == "deliberations":
        m = _DELIB_DECISION_RE.search(f"{title or ''} " + normalize_text(soup.get_text(" ")[:2000]))
        if m:
            d = _parse_mdy(m[1], m[2], m[3])
    if d is None:
        d = _date_from_slug(url) or _date_from_slug(f"/{filename}")
    if d is None:
        d = _extract_release_date(soup, soup)
    return (doc_type, sub, d, url, title)


def import_html_dir(
    import_dir: Path,
    *,
    root: Path = BANKS_RAW,
    manifest: Path | None = None,
) -> dict[str, int]:
    """Import user-supplied BoC HTML files into ``data/raw/banks/boc/`` and log to manifest."""
    manifest_path = manifest or root / "manifest.jsonl"
    refs_path = root / CODE / "calendar" / "imported_refs.json"
    existing_refs: dict[tuple[str, str], dict] = {}
    if refs_path.exists():
        for rec in json.loads(refs_path.read_text(encoding="utf-8")):
            existing_refs[(rec["doc_subtype"], rec["meeting_date"])] = rec

    stats = {"imported": 0, "skipped_blocked": 0, "skipped_unknown": 0}
    files = sorted(
        p for p in import_dir.rglob("*") if p.is_file() and p.suffix.lower() in (".html", ".htm")
    )
    for src in files:
        raw = src.read_bytes()
        if is_akamai_block(raw):
            log.warning("SKIPPED (Akamai 403 block page): %s", src)
            stats["skipped_blocked"] += 1
            continue
        kind, sub, d, url, title = classify_html(raw, src.name)
        if kind == "unknown" or (kind != "calendar" and (sub is None or d is None)):
            log.warning("SKIPPED (could not classify or find date): %s", src)
            stats["skipped_unknown"] += 1
            continue

        if kind == "calendar":
            dest = root / CODE / "calendar" / "key_interest_rate.html"
        else:
            assert sub is not None and d is not None
            dest = root / CODE / kind / f"{d:%Y%m%d}_{sub}.html"
            existing_refs[(sub, d.isoformat())] = {
                "doc_subtype": sub,
                "meeting_date": d.isoformat(),
                "url": url,
                "title": title,
            }

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(raw)
        os.replace(tmp, dest)

        rec = {
            "url": url,
            "bank": CODE,
            "doc_type": kind,
            "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": 200,
            "content_type": "text/html; charset=utf-8",
            "bytes": len(raw),
            "sha256": sha256_hex(raw),
            "raw_path": repo_relative(dest),
            "error": None,
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with open(manifest_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        stats["imported"] += 1
        log.info("imported %s -> %s", src.name, dest)

    if existing_refs:
        refs_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(
            existing_refs.values(), key=lambda r: (r["meeting_date"], r["doc_subtype"])
        )
        refs_path.write_text(
            json.dumps(ordered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return stats


def valet_rate_change_dates(
    start: date, end: date, http: HttpClient | None = None
) -> list[tuple[date, float]]:
    """Fetch BoC target overnight rate (V39079) from Valet API and return dates where the rate changed."""
    client = http or HttpClient()
    url = f"{VALET_RATE_URL}?start_date={start:%Y-%m-%d}&end_date={end:%Y-%m-%d}"
    res = client.get(url)
    if not res.ok:
        raise RuntimeError(f"Valet API request failed ({res.status}): {res.error}")
    payload = json.loads(res.content.decode("utf-8"))
    changes: list[tuple[date, float]] = []
    prev: float | None = None
    for obs in payload.get("observations", []):
        v = obs.get("V39079", {}).get("v")
        if v is None:
            continue
        val = float(v)
        d = date.fromisoformat(obs["d"])
        if prev is not None and val != prev:
            changes.append((d, val))
        prev = val
    return changes


def import_archive_dir(
    archive_dir: Path,
    *,
    root: Path = BANKS_RAW,
    manifest: Path | None = None,
) -> dict[str, int]:
    """Import an unpacked BoC rate-decisions archive (``decisions.csv`` + ``statements/``)."""
    manifest_path = manifest or root / "manifest.jsonl"
    csv_src = archive_dir / "decisions.csv"
    if not csv_src.exists():
        raise FileNotFoundError(f"decisions.csv not found in {archive_dir}")

    cal_dest = root / CODE / "calendar" / "decisions.csv"
    cal_dest.parent.mkdir(parents=True, exist_ok=True)
    csv_bytes = csv_src.read_bytes()
    cal_dest.write_bytes(csv_bytes)

    stats = {"imported": 0, "missing_txt": 0}
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(manifest_path, "a", encoding="utf-8", newline="\n") as mf:
        mf.write(
            json.dumps(
                {
                    "url": PRESS_RELEASES_URL,
                    "bank": CODE,
                    "doc_type": "calendar",
                    "fetched_at": now,
                    "status": 200,
                    "content_type": "text/csv; charset=utf-8",
                    "bytes": len(csv_bytes),
                    "sha256": sha256_hex(csv_bytes),
                    "raw_path": repo_relative(cal_dest),
                    "error": None,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        reader = csv.DictReader(csv_bytes.decode("utf-8-sig").splitlines())
        for row in reader:
            d = parse_date(row["announcement_date"], "%Y-%m-%d")
            txt_src = archive_dir / row["text_file"]
            if not txt_src.exists():
                log.warning("MISSING text file for %s: %s", d, txt_src)
                stats["missing_txt"] += 1
                continue
            raw = txt_src.read_bytes()
            dest = root / CODE / "statement" / f"{d:%Y%m%d}_fad_press_release.txt"
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            tmp.write_bytes(raw)
            os.replace(tmp, dest)
            mf.write(
                json.dumps(
                    {
                        "url": (row.get("source_url") or "").strip(),
                        "bank": CODE,
                        "doc_type": "statement",
                        "fetched_at": now,
                        "status": 200,
                        "content_type": "text/plain; charset=utf-8",
                        "bytes": len(raw),
                        "sha256": sha256_hex(raw),
                        "raw_path": repo_relative(dest),
                        "error": None,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            stats["imported"] += 1
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import local Bank of Canada files into raw store.")
    ap.add_argument("--import-dir", type=Path, help="Directory of saved BoC HTML files to import")
    ap.add_argument(
        "--import-archive",
        type=Path,
        help="Directory of unpacked BoC rate-decisions archive (decisions.csv + statements/)",
    )
    ap.add_argument(
        "--check-valet",
        action="store_true",
        help="Cross-check discovered meeting spine against Valet V39079 rate-change dates",
    )
    ap.add_argument("--start", type=date.fromisoformat, default=date(2015, 1, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.import_archive is not None:
        stats = import_archive_dir(args.import_archive)
        print(f"BoC archive import complete: {stats}")

    if args.import_dir is not None:
        stats = import_html_dir(args.import_dir)
        print(f"BoC HTML import complete: {stats}")

    if args.check_valet:
        end = args.end or date.today()
        store = Store(offline=True)
        disc = discover(store, args.start, end)
        spine = {m.decision_date for m in disc.meetings}
        changes = valet_rate_change_dates(args.start, end)
        # Allow up to 4 calendar days between announcement and Valet effective date (e.g. next
        # business day from 2021+, or Friday 2020-03-13 -> Monday 2020-03-16).
        missing = [
            (d, r)
            for d, r in changes
            if not any((d - timedelta(days=lag)) in spine for lag in range(5))
        ]
        print(f"Valet V39079 rate-change dates: {len(changes)}; unmatched in spine: {len(missing)}")
        for d, r in missing:
            print(f"  UNMATCHED {d} (new rate {r}%)")
    if args.import_dir is None and args.import_archive is None and not args.check_valet:
        ap.print_help(sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
