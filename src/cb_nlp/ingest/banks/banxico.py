"""Banco de Mexico: monetary policy announcements and Board minutes (Spanish canonical, English alongside).

Sources: the bank's static listing pages (ISO-8859-1 bytes, one table row per document: a short
date, a headline, a link to a "Texto completo"/"Full text"/"Minuta"/"Minutes" PDF). PDF URLs hold
random GUIDs, so they can only be scraped from the listings.

  * Spine: the Spanish announcements archive (``anuncios-politica-monetaria-t.html``). Decisions are
    single-day meetings announced on Thursdays at 13:00, so ``start_date`` is null and
    ``announcement_date`` = ``decision_date``.
  * ``mp_statement`` / ``mp_statement_en``   announcement of the decision (statement; es / en)
  * ``minutes`` / ``minutes_en``             minutes of the Board meeting (minutes; es / en)
  * ``press_conference``                     Banco de Mexico holds none: every cell is expected-empty

Date formats differ per listing and each is parsed with its own explicit format: the Spanish
listings print ``dd/mm/yy`` and the English ones ``mm/dd/yy``. Each row also carries a long-form
``aria-label`` ("05 de Noviembre 2026" / "November 05 of 2026") that is used to cross-check it.
English listings start with the 17 May 2018 decision / meeting.

Minutes are tied to their meeting by the title's "... anunciada el D de mes de YYYY" /
"... announced on Month D, YYYY", never by release date. The minutes PDFs are two-column pages
with charts; ``parse`` extracts each column separately and drops the chart/table text.
"""

from __future__ import annotations

import io
import itertools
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

log = logging.getLogger(__name__)

CODE = "banxico"
PARSER_VERSION = "1"
BASE = "https://www.banxico.org.mx"
LISTINGS = {
    "es_stmt": f"{BASE}/publicaciones-y-prensa/anuncios-de-las-decisiones-de-politica-monetaria/"
    "anuncios-politica-monetaria-t.html",
    "en_stmt": f"{BASE}/publications-and-press/announcements-of-monetary-policy-decisions/"
    "monetary-policy-announcements.html",
    "es_min": f"{BASE}/publicaciones-y-prensa/minutas-de-las-decisiones-de-politica-monetaria/"
    "minutas-politica-monetaria-ta.html",
    "en_min": f"{BASE}/publications-and-press/minutes-of-the-board-of-governors-meetings-regardi/"
    "minutes-regarding-monetary-po.html",
}
DOC_SUBTYPES = (
    ("statement", "mp_statement"),
    ("statement", "mp_statement_en"),
    ("minutes", "minutes"),
    ("minutes", "minutes_en"),
    ("pressconf", "press_conference"),
)
# (doc_type, language, listing key) for each document subtype that has a listing
_SOURCES = {
    "mp_statement": ("statement", "es", "es_stmt"),
    "mp_statement_en": ("statement", "en", "en_stmt"),
    "minutes": ("minutes", "es", "es_min"),
    "minutes_en": ("minutes", "en", "en_min"),
}
FIRST_ENGLISH = date(2018, 5, 17)  # first decision / meeting with an English statement and minutes
NO_MINUTES = {date(2016, 2, 17)}  # extraordinary meeting: the Board published no minutes
# Decisions outside the published annual calendar. 2016-02-17 is labelled "extraordinary" in its
# headline; 2020-03-20 was brought forward from the scheduled 26 March. 2020-04-21 has no label
# in the listing, but its own minutes say the Board took "una decision de politica monetaria fuera
# del calendario anunciado" (the listing links only the current year's calendar PDF).
UNSCHEDULED = {date(2016, 2, 17), date(2020, 3, 20), date(2020, 4, 21)}
MINUTES_LAG_DAYS = 21  # 14 days after the meeting, 21 after the December ones: use the larger

_ES_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
# "... anunciada el 5 de noviembre de 2026" / "... announced on November 5, 2026"
_ES_TITLE_RE = re.compile(r"anunciada el (\d{1,2}) de ([A-Za-z\xe1\xe9]+) de (\d{4})")
_EN_TITLE_RE = re.compile(r"announced on ([A-Za-z]+) (\d{1,2}), (\d{4})")
_ES_LABEL_RE = re.compile(r"(\d{1,2}) de ([A-Za-z]+) (\d{4})")
_EN_LABEL_RE = re.compile(r"([A-Za-z]+) (\d{1,2}) of (\d{4})")


# --------------------------------------------------------------------------------------------
# Listing parsing
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    listed: date  # the row's own date (decision date for statements, release date for minutes)
    title: str
    url: str
    label_ok: bool  # the long-form aria-label agrees with the short date


def decode_html(raw: bytes) -> str:
    """The pages declare utf-8 but are served as ISO-8859-1: accept real UTF-8, else Latin-1."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("iso-8859-1")


def es_month(name: str) -> int:
    try:
        return _ES_MONTHS[name.strip().lower()]
    except KeyError:
        raise ValueError(f"not a Spanish month: {name!r}") from None


def parse_short_date(text: str, lang: str) -> date:
    """Spanish listing ``dd/mm/yy``; English listing ``mm/dd/yy``. Explicit, never guessed."""
    return parse_date(text, "%d/%m/%y" if lang == "es" else "%m/%d/%y")


def parse_label_date(label: str, lang: str) -> date | None:
    """The row's aria-label: "05 de Noviembre 2026" (es) / "November 05 of 2026" (en)."""
    if lang == "es":
        m = _ES_LABEL_RE.fullmatch(label.strip())
        return date(int(m[3]), es_month(m[2]), int(m[1])) if m else None
    m = _EN_LABEL_RE.fullmatch(label.strip())
    return date(int(m[3]), month_number(m[1]), int(m[2])) if m else None


def parse_listing(html: str, lang: str, source: str) -> list[Row]:
    """Every dated row of a listing page, in page order, with an absolute PDF URL."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.select("tr"):
        d = tr.select_one("td.bmdateview")
        t = tr.select_one("td.bmtextview")
        a = tr.find("a", href=True)
        if d is None or t is None or a is None:
            continue
        listed = parse_short_date(d.get_text(strip=True), lang)
        label = parse_label_date(d.get("aria-label", ""), lang)
        link_text = a.get_text(" ", strip=True)
        title = clean(normalize_text(t.get_text(" ", strip=True)))
        title = clean(title.removesuffix(link_text))
        out.append(Row(listed, title, urljoin(source, a["href"]), label in (None, listed)))
    return out


def minutes_meeting_date(title: str, lang: str) -> date | None:
    """Meeting a minutes document is about, from its title (month names parsed explicitly)."""
    if lang == "es":
        m = _ES_TITLE_RE.search(title)
        return date(int(m[3]), es_month(m[2]), int(m[1])) if m else None
    m = _EN_TITLE_RE.search(title)
    # month_number reads the first three letters, which also absorbs the "Novermber" typo
    return date(int(m[3]), month_number(m[1]), int(m[2])) if m else None


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def discover(store: Store, start: date, end: date) -> Discovery:
    notes: list[str] = []
    rows: dict[str, list[Row]] = {}
    for key, url in LISTINGS.items():
        raw = store.get(
            url, bank=CODE, doc_type="calendar", relpath=f"{CODE}/calendar/{key}.html", refresh=True
        )
        if raw is None:
            notes.append(f"{key} listing unavailable: {url}")
            rows[key] = []
            continue
        lang = key[:2]
        rows[key] = parse_listing(decode_html(raw), lang, url)
        for r in rows[key]:
            if not r.label_ok:
                notes.append(f"{key}: row dated {r.listed} disagrees with its aria-label")

    meetings: dict[date, Meeting] = {}
    refs: list[DocRef] = []
    seen: set[tuple[str, date]] = set()

    def add(subtype: str, d: date, row: Row, release: date | None) -> None:
        if (subtype, d) in seen:
            notes.append(f"DUPLICATE {subtype} {d}: {row.url} (dropped)")
            return
        seen.add((subtype, d))
        doc_type, lang, _ = _SOURCES[subtype]
        refs.append(DocRef(CODE, doc_type, subtype, d, row.url, "pdf", release, row.title, lang))

    for r in sorted(rows["es_stmt"], key=lambda r: r.listed):
        d = r.listed
        if not start <= d <= end:
            continue
        if d in meetings:
            notes.append(f"DUPLICATE announcement {d}: {r.url} (dropped)")
            continue
        meetings[d] = Meeting(CODE, None, d, d in UNSCHEDULED, LISTINGS["es_stmt"], d)
        add("mp_statement", d, r, d)
    for r in rows["en_stmt"]:
        if r.listed in meetings:
            add("mp_statement_en", r.listed, r, r.listed)
        elif start <= r.listed <= end:
            notes.append(f"{r.listed}: English statement without a meeting in the spine")
    for subtype in ("minutes", "minutes_en"):
        lang = _SOURCES[subtype][1]
        for r in rows[f"{lang}_min"]:
            d = minutes_meeting_date(r.title, lang)
            if d is None:
                if start <= r.listed <= end:
                    notes.append(f"{subtype}: no meeting date in title {r.title[:90]!r}")
                continue
            if d in meetings:
                add(subtype, d, r, r.listed)
            elif start <= d <= end:
                notes.append(f"{subtype} {r.listed}: meeting {d} not in the spine")
    ordered = [meetings[d] for d in sorted(meetings)]
    if date(2020, 4, 21) in meetings:
        notes.append(
            "2020-04-21: unlabelled in the listing; marked unscheduled because its minutes state "
            "the decision was taken outside the announced calendar (no 2020 calendar fetched)"
        )
    return Discovery(ordered, refs, notes)


def expected_empty(meeting: Meeting, doc_subtype: str, today: date) -> str | None:
    d = meeting.decision_date
    if doc_subtype == "press_conference":
        return "Banco de Mexico holds no press conference after decisions"
    if doc_subtype.endswith("_en") and d < FIRST_ENGLISH:
        return "English statements and minutes start with the 17 May 2018 decision"
    if doc_subtype in ("minutes", "minutes_en"):
        if d in NO_MINUTES:
            return "extraordinary meeting of 17 Feb 2016: no minutes published"
        if today < d + timedelta(days=MINUTES_LAG_DAYS):
            return "minutes not yet due (14 days after the meeting, 21 after December ones)"
    return None


# --------------------------------------------------------------------------------------------


_ES_DATE_RE = re.compile(r"(\d{1,2}) de ([A-Za-z]+) de (\d{4})")
_EN_DATE_RE = re.compile(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})")
# first-page / running headers of the statements ("Comunicado de Prensa 13 de febrero de 2020")
_HEADER_RE = re.compile(
    r"Comunicado de Prensa|Press Release|Anuncio de Pol[ií]tica Monetaria"
    r"|Monetary Policy (?:Statement|Announcement)",
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"Anuncio de Pol[ií]tica Monetaria|Monetary Policy Statement", re.IGNORECASE)
# translator's note printed on every English statement
_TRANSLATION_NOTE_RE = re.compile(
    r"This document is provided for.*?official document\.?", re.DOTALL
)


def find_date(text: str, lang: str) -> date | None:
    """First long-form date in ``text``: "29 de enero de 2015" (es) / "January 29, 2015" (en)."""
    if lang == "es":
        m = _ES_DATE_RE.search(text)
        return date(int(m[3]), es_month(m[2]), int(m[1])) if m else None
    m = _EN_DATE_RE.search(text)
    return date(int(m[3]), month_number(m[1]), int(m[2])) if m else None


def _statement_lines(raw: bytes, lang: str) -> tuple[list[list[dict]], date | None, str | None]:
    """Page lines minus running headers; the dated header's date and the title line, if any."""
    from cb_nlp.ingest.banks.pdfutil import pdf_lines, strip_furniture

    pages = strip_furniture(pdf_lines(raw))
    release = None
    title = None
    kept = []
    for lines in pages:
        keep = []
        for ln in lines:
            text = ln["text"]
            if re.fullmatch(r"\d{1,3}", text) and ln["top"] > ln["page_h"] * 0.85:
                continue  # page number
            if ln["top"] < ln["page_h"] * 0.3 and len(text) < 80:
                rest = _HEADER_RE.sub(" ", text)
                d = find_date(rest, lang)
                if d is not None:
                    rest = (_ES_DATE_RE if lang == "es" else _EN_DATE_RE).sub(" ", rest, count=1)
                if not rest.strip() and (d is not None or _HEADER_RE.search(text)):
                    release = release or d
                    if m := _TITLE_RE.search(text):
                        title = title or m[0]
                    continue
            keep.append(ln)
        kept.append(keep)
    return kept, release, title


def parse_statement(raw: bytes, ref: DocRef) -> ParsedDoc:
    pages, release, title = _statement_lines(raw, ref.language)
    lines = [
        dict(ln, col=i, bottom=ln["top"] + 10.0)  # one "column" per page
        for i, page in enumerate(pages)
        for ln in page
    ]
    paras = [_TRANSLATION_NOTE_RE.sub(" ", p).strip() for p in group_paragraphs(lines)]
    warnings = [] if release else ["no date line in the PDF"]
    return ParsedDoc(
        title=title,
        text="\n\n".join(re.sub(r"\s{2,}", " ", p) for p in paras if p),
        release_date=release,
        stated_dates=(release, release) if release else None,
        warnings=warnings,
    )


# --------------------------------------------------------------------------------------------
# Minutes: two-column pages with charts
# --------------------------------------------------------------------------------------------

_BODY_SIZE_FRACTION = 0.9  # chart axis labels / legends are set well below the 10 pt body
_LETTER = r"[A-Za-z\xc0-\xff]"
_DOUBLED_RE = re.compile(rf"\b(?:({_LETTER})\1){{3,}}")
_RELEASE_RE = re.compile(r"(?:Documento publicado el|Document published on) (.+?)\s*$")


_CID_RE = re.compile(r"\(cid:(\d+)\)")
# The 15 Nov 2018 minutes (es and en) embed Arial without a ToUnicode map, so pdfminer returns
# "(cid:N)". Arial's glyph ids follow ASCII - 29; the accented letters were read off their
# contexts ("aci(121)n" = "acion", "M(112)xico" = "Mexico", "mayor(116)a", "se(120)al", ...).
_CID_ACCENTS = {
    105: "á",
    112: "é",
    116: "í",
    121: "ó",
    126: "ú",
    120: "ñ",
    200: "Á",
    203: "Í",
    207: "Ó",
    182: "’",
    177: '"',
    178: '"',
    179: '"',
    180: '"',
}


def decode_cid(text: str, fontname: str) -> str | None:
    """Real character for a ``(cid:N)`` glyph of an Arial/Times body font; None when unknown
    (the Calibri cover and footer subsets use a different, per-document, numbering)."""
    m = _CID_RE.fullmatch(text)
    if m is None:
        return text
    n = int(m[1])
    if not re.search(r"Arial|Times", fontname):
        return None
    if n in _CID_ACCENTS:
        return _CID_ACCENTS[n]
    return chr(n + 29) if 3 <= n <= 97 else None


def _body_chars(page, body_size: float) -> set[int]:
    """ids of the characters to keep: body-sized, and each glyph once (an overstruck duplicate
    within 1 pt of an identical glyph is dropped; pdfplumber's own ``dedupe_chars`` is O(n^2))."""
    keep: set[int] = set()
    seen: dict[tuple[str, int, int], list[tuple[float, float]]] = {}
    for c in page.chars:
        if c["size"] < body_size * _BODY_SIZE_FRACTION:
            continue
        real = decode_cid(c["text"], c["fontname"])
        if real is None:
            continue
        c["text"] = real
        x, y = float(c["x0"]), float(c["top"])
        ix, iy = int(x), int(y)
        if any(
            abs(x - px) <= 1 and abs(y - py) <= 1
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for px, py in seen.get((c["text"], ix + dx, iy + dy), ())
        ):
            continue
        seen.setdefault((c["text"], ix, iy), []).append((x, y))
        keep.add(id(c))
    return keep


def _line_dict(ln: dict, col: int, page_h: float) -> dict | None:
    text = normalize_text(ln["text"]).strip()
    if not text:
        return None
    return {
        "x0": float(ln["x0"]),
        "x1": float(ln["x1"]),
        "top": float(ln["top"]),
        "bottom": float(ln["bottom"]),
        "text": text,
        "col": col,
        "page_h": page_h,
    }


def column_lines(page, body_size: float, *, mid: float | None = None) -> list[dict]:
    """Text lines of one page in reading order: left column then right column.

    Characters are de-duplicated (the bold-by-overstrike tables print every glyph twice, which
    otherwise reads "EEnneerrgg") and anything set below ``_BODY_SIZE_FRACTION`` of the body size
    (chart axis labels, legends, rotated captions) is dropped. Two-column text leaves the centre
    gutter empty, so a line with a character in the gutter is full width (cover page, closing
    footer): it is emitted as ``col`` -1 and splits the page into bands read column by column.
    """
    keep = _body_chars(page, body_size)
    page = page.filter(lambda o: o.get("object_type") != "char" or id(o) in keep)
    w, h = float(page.width), float(page.height)
    mid = mid if mid is not None else w / 2
    wide = [
        ln
        for ln in page.extract_text_lines()
        if any(c["text"].strip() and c["x0"] < mid + 10 and c["x1"] > mid - 10 for c in ln["chars"])
    ]
    out: list[dict] = []

    def band(y0: float, y1: float) -> None:
        if y1 - y0 < 1:
            return
        for ci, (x0, x1) in enumerate(((0.0, mid), (mid, w))):
            for ln in page.within_bbox((x0, y0, x1, y1)).extract_text_lines():
                if (d := _line_dict(ln, ci, h)) is not None:
                    out.append(d)

    y = 0.0
    for ln in sorted(wide, key=lambda ln: ln["top"]):
        band(y, float(ln["top"]))
        if (d := _line_dict(ln, -1, h)) is not None:
            out.append(d)
        y = float(ln["bottom"])
    band(y, h)
    return out


def body_font_size(pdf) -> float:
    """Most common character size of the document (the body text)."""
    from collections import Counter

    sizes: Counter[float] = Counter()
    for page in pdf.pages:
        for c in page.chars:
            if c["text"].strip():
                sizes[round(float(c["size"]), 1)] += 1
    return sizes.most_common(1)[0][0] if sizes else 10.0


_PAGE_NUM_ONLY = re.compile(r"^\d{1,3}$")
_TERMINAL = re.compile(r"[.:;?!)\]”\"']\s*$")


_BULLET_RE = re.compile(r"^[\u2022\u25cf\uf0b7]")
_CAPTION_RE = re.compile(r"^(?:Gr[aá]fica|Cuadro|Chart|Table|Figure|Recuadro|Box)\s+\d+$")
_SOURCE_RE = re.compile(r"^(?:Fuente|Source|Nota|Note)s?:")
# unit line of a chart title ("Variación anual en por ciento, a. e.")
_UNIT_RE = re.compile(
    r"^(?:Variación|Millones|Miles|En (?:por ciento|miles|millones)|Por ciento|[ÍI]ndice"
    r"|Porcentaje|Annual|Percent|In (?:percent|millions|thousands)|Millions|Thousands|Index)\b"
)


_TABLE_RE = re.compile(r"^(?:Cuadro|Table)\s+\d+$")


def drop_captions(lines: list[dict]) -> list[dict]:
    """Remove chart/table captions: a bare "Gráfica 3" label, the title/unit lines stacked right
    under it (same column, no sentence punctuation) and "Fuente:" source lines.

    The annex tables ("Cuadro 1"/"Table 1") are full-width rows whose overprinted bilingual labels
    read as garbage ("SCoubreyacente"), so a table label also drops the full-width lines after it.
    """
    out: list[dict] = []
    skipping: dict | None = None
    in_table = False
    for ln in lines:
        if in_table and ln["col"] == -1:
            continue
        in_table = False
        if _CAPTION_RE.match(ln["text"]):
            skipping = ln
            in_table = bool(_TABLE_RE.match(ln["text"])) and ln["col"] == -1
            continue
        if skipping is not None:
            near = (
                ln["col"] == skipping["col"]
                and -3 < ln["top"] - skipping["bottom"] < 8
                and len(ln["text"]) < 100
                and (not _TERMINAL.search(ln["text"]) or _UNIT_RE.match(ln["text"]))
            )
            if near:
                skipping = ln
                continue
            skipping = None
        if _SOURCE_RE.match(ln["text"]):
            continue
        out.append(ln)
    return out


def group_paragraphs(lines: list[dict]) -> list[str]:
    """Join column lines into paragraphs from vertical gaps (the minutes set no first-line indent).

    Headings are set off by the same extra space. A new column or page continues the previous
    paragraph unless that ended a sentence.
    """
    if not lines:
        return []
    gaps = sorted(
        b["top"] - a["top"]
        for a, b in itertools.pairwise(lines)
        if a["col"] == b["col"] and 0 < b["top"] - a["top"] < 30
    )
    step = gaps[len(gaps) // 4] if gaps else 12.0  # lower quartile: the ordinary line pitch
    paras: list[list[str]] = []
    prev = None
    for ln in lines:
        if prev is None or _BULLET_RE.match(ln["text"]):
            new = True
        elif prev["col"] == ln["col"] and ln["top"] > prev["top"]:
            new = (ln["top"] - prev["top"]) > step * 1.35
        else:  # column or page change
            new = bool(_TERMINAL.search(prev["text"]))
        if new:
            paras.append([ln["text"]])
        else:
            prev_text = paras[-1][-1]
            if prev_text.endswith("-") and not prev_text.endswith(" -"):
                paras[-1][-1] = prev_text + ln["text"]  # keep the hyphen: "cost-related"
            else:
                paras[-1].append(ln["text"])
        prev = ln
    return [re.sub(r"\s{2,}", " ", " ".join(p)).strip() for p in paras if p]


def parse_minutes(raw: bytes, ref: DocRef) -> ParsedDoc:
    import pdfplumber

    warnings: list[str] = []
    lines: list[dict] = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        body = body_font_size(pdf)
        for page in pdf.pages:
            for ln in column_lines(page, body):
                edge = ln["top"] < ln["page_h"] * 0.05 or ln["top"] > ln["page_h"] * 0.85
                if edge and _PAGE_NUM_ONLY.match(ln["text"]):
                    continue
                lines.append(ln)
    footer = None
    kept = []
    for ln in lines:
        m = _RELEASE_RE.search(ln["text"])
        if m:
            try:
                footer = find_date(m[1], "es") if ref.language == "es" else find_date(m[1], "en")
            except ValueError:
                footer = None
            continue
        kept.append(ln)
    # overprinted chart labels ("PPeerrcceenttaaggee"): drop the line, not the paragraph around it
    clean_lines = [ln for ln in kept if not _DOUBLED_RE.search(ln["text"])]
    if len(clean_lines) < len(kept):
        warnings.append(f"dropped {len(kept) - len(clean_lines)} line(s) of doubled-glyph text")
    paras = [
        _TRANSLATION_NOTE_RE.sub(" ", p).strip()
        for p in group_paragraphs(drop_captions(clean_lines))
    ]
    paras = [re.sub(r"\s{2,}", " ", p) for p in paras if p.strip()]
    # The footer date is preferred, but two footers carry a typo'd year and one is unreadable
    # (2018-11-15, cid glyphs): then the listing's date stands. Minutes follow 14-21 days later.
    release = footer
    lag = (footer - ref.meeting_date).days if footer else None
    if footer is not None and not 7 <= lag <= 45:
        warnings.append(f"footer date {footer} implausible for a meeting on {ref.meeting_date}")
        release = None
    release = release or ref.release_date
    if release is None:
        warnings.append("no release date: footer unusable and none in the listing")
    title = ref.title
    return ParsedDoc(
        title=title,
        text="\n\n".join(paras),
        release_date=release,
        stated_dates=None,
        warnings=warnings,
    )


def parse(raw: bytes, ref: DocRef) -> ParsedDoc:
    if ref.doc_type == "statement":
        return parse_statement(raw, ref)
    return parse_minutes(raw, ref)
