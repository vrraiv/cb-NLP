"""Sentence table for the whole corpus.

    uv run python -m cb_nlp.normalize.segments

Writes ``data/processed/segments.parquet`` (one row per sentence) and ``doc_roles.parquet`` (one
row per document). ``documents.text`` is read, never changed: every segment is a pair of
character offsets into it, and ``text[char_start:char_end]`` reproduces the segment exactly.

``seg_type`` says what a segment is, so that non-prose can be left out:

    text        a sentence of prose; the only type that is classified
    heading     a short line without sentence punctuation (the nearest one above a segment is
                carried in ``heading``)
    attendance  a list of names
    vote        a roll call of votes
    admin       release notes, publication dates, contacts, links
    footnote    numbered references
    table       mostly numbers
    caption     what is left of a chart or table caption: a unit line, a note, a source
    annex       another document reprinted at the end of this one
    fragment    too short to judge

``section`` says which part of the minutes a sentence sits in (staff review, discussion,
decision, a reprinted statement, ...) for the banks that have rules, and ``member`` whose
statement it is in RBI minutes: see :mod:`cb_nlp.normalize.sections`. Sentences in a reprinted
document or a page footnote are not labelable.

For press conferences ``speaker_role`` is taken from ``pressconf_turns``; journalists' and
moderators' sentences are kept but are never labelable. ``labelable`` is the filter for sampling
and classification. ``in_wcb`` marks sentences that also appear in the WCB corpus (the source of
the stance labels) and ``in_wcb_labeled`` those among its 25,000 hand-labelled sentences, which
must be excluded from any evaluation.

Trailers. From the line that opens one to the end of the document, segments get one type,
whatever the sentence looks like on its own (``_TRAILERS``):

- Bank of Canada statements: the block headed "Information note" (next announcement date,
  next Monetary Policy Report, operational notices, and in one statement footnotes and two
  market notices) is ``admin``; so is "Notes to Editors" in Bank of England decisions.
- RBI: the endnotes that follow the "Press Release: 2025-2026/62" line are ``footnote``.
- Bank of Japan minutes: the statement reprinted from "Attachment" on is ``annex``, so that
  it is not counted twice.

Closing lines that say where to find more (ECB "The President of the ECB will comment ...",
SNB "More detailed information ...", Fed "The meeting adjourned at ...") are ``admin``, and
lists of those present in Bank of England and Bank of Japan minutes are ``attendance``.

Banco de México's PDFs get rules of their own (``_banxico_kind``), because the rules above
read these lines as prose: caption remnants ("Variaciones porcentuales trimestrales, a. e.",
"Nota: ...", "Fuente: ...") are ``caption``; letter-spaced text from rotated or overprinted
tables is ``table``; the two lines of the document title and a section title that follows
its number ("2.2.1.") are ``heading``; the place and date lines are ``admin``.
"""

from __future__ import annotations

import argparse
import bisect
import re
import unicodedata

import pandas as pd

from cb_nlp.normalize import roles, sections
from cb_nlp.normalize.sentences import VERSION, hard_wrapped, paragraphs, sentences
from cb_nlp.paths import PROCESSED

MIN_CHARS, MAX_CHARS = 40, 1200

_ADMIN = re.compile(
    r"https?://|www\.|\.aspx\b|^Press Release\s*:|Publication date:|^Notes to Editors"
    r"|^Information note|^For (further|media|more) (information|inquiries|enquiries)"
    r"|^Contacts?\s*:|^Media (contact|enquiries|inquiries)|Chief General Manager\s*$"
    r"|(minutes|account|summary|statement|report|transcript)[^.]{0,80} will be "
    r"(published|released|made available)"
    r"|^Release of the next|next (scheduled )?(meeting|date|monetary policy|announcement)"
    r"[^.]{0,60}\b(is|are|will be|would be) (scheduled|held|on|published|announced)"
    r"|^The next (scheduled date|meeting|full update)|\((XLSX|PDF|pdf)\b|^Enquiries"
    r"|^These are the minutes of|^They are (also )?available|^Implementation Note"
    r"|^Last update|^Related (information|links)|^Reproduction is permitted"
    r"|^Pr[oó]xima|ser[aá] publicad[ao]|^\[Under Section"
    # closing lines: ECB decisions, SNB assessments, Fed minutes, Norges Bank
    r"|will comment on the considerations underlying"
    r"|^More detailed information on the monetary policy decision"
    r"|^The meeting adjourned at|^By notation vote completed on"
    r"|^New forecasts (have not been|were not) prepared for this"
    r"|^Introductory statement by Governor|will be presented at an event",
    re.IGNORECASE,
)
_VOTE = re.compile(
    r"^Voting (for|against)\b|^Votes? (for|against)\b|^(In favou?r|Against)\s*:"
    r"|^Vot(aron|ó) (a favor|en contra)",
    re.IGNORECASE,
)
_PRESENT = re.compile(
    r"^(PRESENT|Members? (Present|Participating)|Others? (Present|Participating)"
    r"|Policy Board Members Present|The following members of the Committee were present"
    r")\b"
    # with a colon only: "Participants agreed that ..." is prose, "Participants' Views" a heading
    r"|^(?:Asistentes|Participants)\s*:",
    re.IGNORECASE,
)
# One person and a post, as in Banco de México minutes: "Dr. X Y, Subgobernador."
_PERSON_AND_POST = re.compile(
    r"^[•·\-\s]*(?:(?:Dr|Dra|Lic|Mtro|Mtra|Ing|Act)\.\s+)?"
    r"(?:(?:de|del|la|las|los|y)\s+|[A-ZÁÉÍÓÚÑ][\wáéíóúñü.-]*\s+){1,8}[A-ZÁÉÍÓÚÑ][\wáéíóúñü-]*,\s+"
    r"(?:Alternate )?(?:Gobernador|Subgobernador|Secretari[oa]|Subsecretari[oa]|Presidente|Governor"
    r"|Deputy Governor|Secretary|Undersecretary)[^,?]*$"
)
_FOOTNOTE = re.compile(r"^\[?\d{1,3}\]?\s+\S")
# ECB accounts: notes to the list of those present.
_STARRED_NOTE = re.compile(
    r"^\*{1,3} (?:Members not holding a voting right|In accordance with Article)"
)
_CITATION = re.compile(
    r"doi:|\bVol\.|\bpp\.|\(\d{4}\)|Working Paper|Journal|\bSee\b|Ibid", re.IGNORECASE
)
_SPEAKER_LABEL = re.compile(r"^[A-Z][A-Z .'\-]{2,40}[.:]$")
_STOP = {
    "of", "the", "and", "for", "de", "del", "la", "y", "to", "in", "on", "at", "as", "a",
    "an", "was", "were", "also", "by", "el", "los", "las", "en",
}  # fmt: skip
_PARA_NUMBER = re.compile(r"(?:\d{1,3}[.:)]?\s+(?=[A-Z\"“‘]))?")
_TERMINAL = ".!?…"
_CLOSERS = "\"'”’»)]"
_WORD = re.compile(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*")


def _cap_ratio(text: str) -> tuple[float, int]:
    words = [w for w in _WORD.findall(text) if len(w) > 1 and w.lower() not in _STOP]
    if not words:
        return 0.0, 0
    return sum(w[0].isupper() for w in words) / len(words), len(words)


def seg_type(text: str, whole_paragraph: bool) -> str:
    """Classify one sentence; ``whole_paragraph`` is True when it is its paragraph's only one."""
    if _ADMIN.search(text):
        return "admin"
    solid = [c for c in text if not c.isspace()]
    alpha = sum(c.isalpha() for c in solid) / len(solid) if solid else 0.0
    stripped = text.rstrip(_CLOSERS)
    unterminated = not stripped or stripped[-1] not in _TERMINAL
    # Mostly numbers. A full sentence that quotes several figures is still prose.
    if alpha < 0.4 or (alpha < 0.55 and (unterminated or len(text.split()) < 8)):
        return "table"
    if _VOTE.search(text):
        return "vote"
    if _STARRED_NOTE.match(text):
        return "footnote"
    if _FOOTNOTE.match(text) and _CITATION.search(text):
        return "footnote"
    ratio, n_words = _cap_ratio(text)
    if _PRESENT.match(text) and (ratio >= 0.5 or len(text) < 80):
        return "attendance"
    if len(text) <= 160 and _PERSON_AND_POST.match(text):
        return "attendance"
    if n_words >= 5 and ratio >= 0.72 and (text.count(",") >= 2 or text.count(";") >= 1):
        return "attendance"
    first = text.lstrip("\"'“‘«([¿¡")[:1]
    if _SPEAKER_LABEL.match(text) and len(text.split()) <= 6:
        return "heading"
    if (
        whole_paragraph
        and unterminated
        and len(text) <= 120
        and len(text.split()) <= 16
        and (first.isupper() or first.isdigit())
    ):
        return "attendance" if (n_words >= 2 and ratio == 1.0 and "," in text) else "heading"
    if len(text) < 25 or len(text.split()) < 4:
        return "fragment"
    return "text"


# The line that opens the trailer of a Bank of Canada statement, alone in its paragraph.
_BOC_NOTE = re.compile(r"Information notes?:?", re.IGNORECASE)
# The same kind of trailer in the Bank of England's 2015 decision notices.
_BOE_NOTES = re.compile(r"Notes to Editors:?", re.IGNORECASE)
_BOE_MINUTES = re.compile(r"Minutes of the Monetary Policy Committee meeting ending on")
_BOE_SPECIAL = re.compile(r"Minutes of the special Monetary Policy Committee meeting")


# Trailers: from the line that opens one to the end of the document, segments get one type.
# RBI: the endnotes of a statement or of the minutes follow the "Press Release: 2025-2026/62"
# line, without their numbers.
_RBI_RELEASE = re.compile(r"Press Release\s*:\s*\d{4}-\d{2,4}/\d+\s*$")
# Bank of Japan minutes end with the statement of the meeting, reprinted as an attachment.
# Three minutes have the page number in front: "11 Attachment November 1, 2016 ...".
_BOJ_ATTACHMENT = re.compile(r"(?:\d{1,3} )?Attachment\b")
# (pattern matched at the start of a paragraph, type, the paragraph must be that line alone)
_TRAILERS: dict[tuple[str, str | None], tuple[re.Pattern[str], str, bool]] = {
    ("boc", None): (re.compile(_BOC_NOTE.pattern + "$", re.IGNORECASE), "admin", True),
    ("boe", "mp_decision"): (re.compile(_BOE_NOTES.pattern + "$", re.IGNORECASE), "admin", True),
    ("rbi", None): (_RBI_RELEASE, "footnote", True),
    ("boj", "minutes"): (_BOJ_ATTACHMENT, "annex", False),
}
# Bank of England: who attended, at the end of the minutes.
_BOE_PRESENT = re.compile(
    r"\bw(?:as|ere) (?:also )?present (?:as|on|at)\b|^As permitted under the Bank of England Act"
    r"|\bas an observer\b|^[A-Z][a-z]+ [A-Z][a-z]+, (?:Chair|Governor) [A-Z][a-z]+ [A-Z][a-z]+\b"
)
_BOJ_NAME = re.compile(r"\b(?:Mr|Ms)\. [A-Z]{2,} [A-Z][a-z]+")


def _bank_kind(bank: str, text: str, kind: str) -> str:
    """Bank-specific lines that the general rules read as prose."""
    if kind != "text":
        return kind
    if bank == "boe" and (_BOE_PRESENT.search(text) or text.count("Deputy Governor") >= 2):
        return "attendance"
    if bank == "boj" and len(_BOJ_NAME.findall(text)) >= 3:
        return "attendance"
    return kind


# Banco de México. The PDF parser drops chart and table titles, but a unit line, the tail of a
# wrapped title, a note or a source line often survives as a paragraph of its own.
_BX_SEASONAL = re.compile(r"(?:\ba\. ?e\.?|\bs\. ?a\.?)\s*(?:\d/)?$")  # "a. e.", "s. a."
_BX_NOTE = re.compile(r"^(?:Nota|Note|Fuente|Source)s?:")
_BX_FOOTNOTE = re.compile(r"^\d{1,2}/ ?\S")  # "3/ Ver Nota Metodológica ..."
_BX_NUMBERS_END = re.compile(r"(?:\s-?\d+(?:\.\d+)?%?){3,}\s*$")  # a table row
_BX_UNIT = re.compile(
    r"[Pp]untos porcentuales|[Pp]untos base\b|[Bb]asis points|[Pp]ercentage points?"
    r"|[Vv]ariaci[oó]n(?:es)? (?:anual|porcentual|trimestral|mensual)|percentage change"
    r"|[Aa]nnual change|\ben por ciento\b|\b[Ii]n percent\b|\bPor ciento$|\bPercent$"
    r"|[ÍI]ndices? \d{4} ?= ?100|Inde(?:x|xes) \d{4} ?= ?100|[Dd][oó]lares por barril"
    r"|[Dd]ollars per barrel"
)
# The document title, which the parser leaves as two lines. "polí ca" is a lost ligature.
_BX_TITLE = re.compile(
    r"^(?:Minuta n[uú]mero \d+|Minutes number \d+"
    r"|decisi[oó]n de pol[ií] ?(?:ti)?ca monetaria anunciada el"
    r"|the monetary policy decision announced on)\b"
)
_BX_PLACE = re.compile(
    r"^(?:\d\.\d\.? )?(?:Lugar|Place|Fecha de la sesi[oó]n"
    r"|Date of (?:the )?(?:Governing Board )?meeting)\b[^.]{0,40}:"
)
_SECTION_NUMBER = re.compile(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\.?$")


def _letter_spaced(text: str) -> bool:
    """A rotated or overprinted table: "S e r v ic e s H o u s in g E d u c a tio n"."""
    words = text.split()
    if len(words) < 8:
        return False
    one = sum(len(w) == 1 for w in words) / len(words)
    two = sum(len(w) <= 2 for w in words) / len(words)
    return one >= 0.4 or (one >= 0.25 and two >= 0.75)


def _banxico_kind(text: str, kind: str, sent_idx: int, n_sents: int, first: str) -> str:
    """``seg_type`` of a Banco de México segment; ``first`` is its paragraph's first sentence."""
    if _letter_spaced(text):
        return "table"
    if len(text) <= 200 and (
        _BX_SEASONAL.search(text) or _BX_NOTE.match(text) or _BX_FOOTNOTE.match(text)
    ):
        return "caption"
    if _BX_TITLE.match(text):
        return "heading"
    if _BX_PLACE.match(text):
        return "admin"
    stripped = text.rstrip(_CLOSERS)
    unterminated = not stripped or stripped[-1] not in _TERMINAL + ":"
    # "2.2.1." and the section title after it come out as two sentences of one paragraph.
    if (
        kind != "attendance"
        and sent_idx > 0
        and unterminated
        and len(text) <= 140
        and _SECTION_NUMBER.match(first)
    ):
        return "heading"
    if n_sents == 1 and unterminated and len(text) <= 200 and _BX_UNIT.search(text):
        return "caption"
    if n_sents == 1 and unterminated and _BX_NUMBERS_END.search(text):
        return "table"
    if kind == "heading" and not re.search(r"[^\W\d_]{3}", text):
        return "fragment"  # "S", "1 u": single letters of a rotated table
    return kind


def _boe_split(text: str) -> int | None:
    """Offset where the minutes start in a combined BoE summary-and-minutes document."""
    special = [m.start() for m in _BOE_SPECIAL.finditer(text)]
    if special:
        # Special meetings (March 2020): the title is also the page header, so it repeats.
        # With no summary the whole document is minutes; otherwise they start at the first
        # header after the summary.
        summary = text.find("Monetary Policy Summary")
        if summary < 0:
            return 0
        later = [h for h in special if h > summary + 200]
        return later[0] if later else None
    hits = [m.start() for m in _BOE_MINUTES.finditer(text)]
    # The PDF cover repeats the title at offset 0. The minutes proper start at the first match
    # after it; a later one is a page header (2015-09).
    hits = [h for h in hits if h > 200]
    return hits[0] if hits else None


def _turn_spans(text: str, turns: pd.DataFrame) -> list[tuple[int, int, str]]:
    spans, pos = [], 0
    for t in turns.itertuples():
        i = text.find(t.text, pos)
        if i < 0:
            continue
        spans.append((i, i + len(t.text), t.role))
        pos = i + len(t.text)
    return spans


def segment_document(doc: pd.Series, turns: pd.DataFrame | None = None) -> list[dict]:
    """All segments of one document, in order."""
    text = doc["text"]
    role = roles.ROLES[(doc["bank"], doc["doc_subtype"])]
    split_at = _boe_split(text) if role.role == roles.SPLIT else None
    spans = _turn_spans(text, turns) if turns is not None and len(turns) else []
    is_pressconf = role.role == roles.PRESSCONF
    starts = [a for a, _, _ in spans]
    is_banxico = doc["bank"] == "banxico"
    trailer = _TRAILERS.get((doc["bank"], doc["doc_subtype"])) or _TRAILERS.get((doc["bank"], None))

    rows, heading, k, in_trailer = [], "", 0, False
    for p, (a, b) in enumerate(paragraphs(text, wrapped=hard_wrapped(text))):
        sents = sentences(text, a, b)
        for s, (i, j) in enumerate(sents):
            kind = seg_type(text[i:j], whole_paragraph=len(sents) == 1)
            if is_banxico:
                first = text[sents[0][0] : sents[0][1]]
                kind = _banxico_kind(text[i:j], kind, s, len(sents), first)
            kind = _bank_kind(doc["bank"], text[i:j], kind)
            if s == 0 and kind == "text":
                # Paragraph numbers ("23 Cost pressures...", "4. The MPC...") are not prose.
                i += _PARA_NUMBER.match(text[i:j]).end()
            seg = text[i:j]
            if trailer is not None:
                # After the offsets are fixed, so that only ``seg_type`` differs.
                pattern, trailer_kind, alone = trailer
                if s == 0 and pattern.match(seg) and (len(sents) == 1 or not alone):
                    in_trailer = True
                if in_trailer and (trailer_kind == "admin" or kind in ("text", "fragment")):
                    kind = trailer_kind
            if kind == "heading" and not (is_banxico and _BX_TITLE.match(seg)):
                heading = seg  # the document title is not a section heading
            if role.role == roles.SPLIT:
                seg_role = (
                    roles.DELIBERATION if split_at is not None and i >= split_at else roles.DECISION
                )
            else:
                seg_role = role.role
            speaker = None
            if is_pressconf:
                speaker = "official" if not spans else "unknown"
                # A turn that opens inside the sentence: drop the speaker label before it.
                n = bisect.bisect_right(starts, i)
                if n < len(starts) and starts[n] < j:
                    i = starts[n]
                    seg = text[i:j]
                mid = (i + j) // 2
                while k < len(spans) and spans[k][1] <= mid:
                    k += 1
                if k < len(spans) and spans[k][0] <= mid:
                    speaker = spans[k][2]
            rows.append(
                {
                    "segment_id": f"{doc['doc_id']}_p{p:04d}_s{s:03d}",
                    "doc_id": doc["doc_id"],
                    "para_idx": p,
                    "sent_idx": s,
                    "char_start": i,
                    "char_end": j,
                    "text": seg,
                    "n_chars": j - i,
                    "seg_type": kind,
                    "heading": "" if kind == "heading" else heading,
                    "doc_role": seg_role,
                    "speaker_role": speaker,
                }
            )
    return rows


def wcb_key(s: str) -> str:
    """Form in which a sentence is compared with the lower-cased WCB sentences."""
    s = unicodedata.normalize("NFKC", s).lower()
    s = s.translate(str.maketrans("’‘“”–—‐‑", "''\"\"----"))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def build(
    documents: pd.DataFrame,
    turns: pd.DataFrame,
    wcb: pd.DataFrame | None = None,
    wcb_labeled: pd.DataFrame | None = None,
):
    """Return ``(segments, doc_roles)`` for the given documents."""
    dr = roles.doc_roles(documents)
    by_doc = {k: g.sort_values("turn_idx") for k, g in turns.groupby("doc_id")}
    rows: list[dict] = []
    for _, doc in documents.iterrows():
        rows.extend(segment_document(doc, by_doc.get(doc["doc_id"])))
    seg = pd.DataFrame(rows)
    meta = documents[["doc_id", "meeting_id", "bank", "doc_type", "doc_subtype", "language"]].merge(
        dr[["doc_id", "role_rank", "classifiable", "canonical", "release_date"]], on="doc_id"
    )  # release_date from doc_roles: a missing one may have been inferred there
    meta["doc_sha256"] = documents["sha256"].to_numpy()
    seg = seg.merge(meta, on="doc_id", how="left", validate="m:1")
    seg["in_scope_v1"] = seg["doc_role"].isin(roles.V1_ROLES)
    texts = dict(zip(documents["doc_id"], documents["text"], strict=True))
    seg["section"], seg["member"] = sections.assign(seg, texts)
    seg["labelable"] = (
        (seg["seg_type"] == "text")
        & seg["n_chars"].between(MIN_CHARS, MAX_CHARS)
        & seg["classifiable"]
        & (seg["doc_role"] != roles.OTHER)
        & (seg["speaker_role"].isna() | (seg["speaker_role"] == "official"))
        & ~seg["section"].isin(sections.NOT_LABELABLE)
    )
    key = seg["text"].map(wcb_key)
    for col, frame in (("in_wcb", wcb), ("in_wcb_labeled", wcb_labeled)):
        seg[col] = False
        if frame is not None and len(frame):
            seg[col] = key.isin(set(frame["sentence"].dropna().map(wcb_key)) - {""})
    seg["segmenter_version"] = VERSION
    cols = [
        "segment_id", "doc_id", "meeting_id", "bank", "doc_type", "doc_subtype", "doc_role",
        "role_rank", "canonical", "in_scope_v1", "language", "release_date", "para_idx",
        "sent_idx", "char_start", "char_end", "n_chars", "seg_type", "heading", "section",
        "member", "speaker_role",
        "labelable", "in_wcb", "in_wcb_labeled", "text", "doc_sha256", "segmenter_version",
    ]  # fmt: skip
    return seg[cols], dr


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    documents = pd.read_parquet(PROCESSED / "documents.parquet")
    turns = pd.read_parquet(PROCESSED / "pressconf_turns.parquet")
    wcb = [
        pd.read_parquet(path, columns=["sentence"]) if path.exists() else None
        for path in (PROCESSED / "wcb_sentences.parquet", PROCESSED / "wcb_labeled.parquet")
    ]
    seg, dr = build(documents, turns, *wcb)

    text = dict(zip(documents["doc_id"], documents["text"], strict=True))
    bad = sum(
        text[d][a:b] != t
        for d, a, b, t in zip(
            seg["doc_id"], seg["char_start"], seg["char_end"], seg["text"], strict=True
        )
    )
    if bad:
        raise SystemExit(f"{bad} segments do not match their offsets")
    seg.to_parquet(PROCESSED / "segments.parquet", index=False)
    dr.to_parquet(PROCESSED / "doc_roles.parquet", index=False)
    print(f"{len(seg):,} segments from {seg['doc_id'].nunique():,} documents")
    print(
        f"labelable {int(seg['labelable'].sum()):,}; in WCB {int(seg['in_wcb'].sum()):,}; "
        f"in WCB labelled set {int(seg['in_wcb_labeled'].sum()):,}"
    )
    print(seg["seg_type"].value_counts().to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
