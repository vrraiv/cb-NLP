"""Paragraph and sentence boundaries as character offsets into the original text.

Rule-based and deterministic, so that ``text[start:end]`` always reproduces a segment and a
label stored against offsets survives a rebuild. Handles English and Spanish.
"""

from __future__ import annotations

import itertools
import re

VERSION = "1"

# Never end a sentence.
_ABBR = {
    "mr", "mrs", "ms", "messrs", "dr", "drs", "prof", "st", "jr", "sr", "sra", "sres", "lic",
    "ing", "shri", "smt", "hon", "gov", "vs", "cf", "e.g", "i.e", "viz", "approx", "incl",
    "excl", "inc", "ltd", "corp", "u.s", "u.k", "u.s.a", "ph.d", "p.ej", "núm", "art", "arts",
}  # fmt: skip
# End a sentence unless a number follows ("No. 5", "Fig. 3", "Dec. 16").
_ABBR_BEFORE_NUMBER = {
    "no", "nos", "fig", "figs", "vol", "sec", "para", "p", "pp", "ch", "jan", "feb", "mar",
    "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}  # fmt: skip
# "a.m." and "p.m." end a sentence only before a capitalised word that is not a weekday/month.
_CLOSERS = "\"'”’»)]"
_OPENERS = "\"'“‘«([¿¡"

_PARA = re.compile(r"[^\n]+")
_BLOCK = re.compile(r"(?:[^\n]+\n?)+")
_CANDIDATE = re.compile(rf"([.!?…]+)[{re.escape(_CLOSERS)}]*(?=\s)")
_ENUMERATOR = re.compile(r"^[(\[]?(\d{1,3}|[ivxlcIVXLC]{1,5}|[A-Za-z])[)\].:]*$")


def hard_wrapped(text: str) -> bool:
    """True when most line breaks fall mid-sentence (a document wrapped at a fixed width)."""
    lines = [text[a:b] for a, b in paragraphs(text)]
    if len(lines) < 8:
        return False
    enders = ".!?:;…" + _CLOSERS
    broken = sum(p[-1] not in enders and q[0].islower() for p, q in itertools.pairwise(lines))
    return broken / (len(lines) - 1) > 0.5


def paragraphs(text: str, wrapped: bool = False) -> list[tuple[int, int]]:
    """Spans of non-empty lines, trimmed of surrounding whitespace.

    With ``wrapped`` a paragraph is a block between blank lines, so that sentences broken
    across lines stay whole; such a segment contains the line breaks.
    """
    out = []
    for m in (_BLOCK if wrapped else _PARA).finditer(text):
        raw = m.group()
        lead = len(raw) - len(raw.lstrip())
        body = raw.strip()
        if body:
            out.append((m.start() + lead, m.start() + lead + len(body)))
    return out


def _is_boundary(text: str, start: int, m: re.Match[str]) -> bool:
    nxt = text[m.end() :].lstrip()
    if not nxt:
        return False
    first = nxt[0]
    marks = m.group(1)
    if marks[-1] in "!?…" or len(marks) > 1:
        return first.isupper() or first.isdigit() or first in _OPENERS
    if not (first.isupper() or first.isdigit() or first in _OPENERS):
        return False
    head = text[start : m.start()]
    if _ENUMERATOR.match(head.strip()):  # "1." or "(a)." opening a paragraph
        return False
    word = head.split()[-1].lstrip(_OPENERS).lower() if head.split() else ""
    if word in _ABBR:
        return False
    if word in _ABBR_BEFORE_NUMBER and first.isdigit():
        return False
    last = head.split()[-1].lstrip(_OPENERS) if head.split() else ""
    # An initial, as in "Jerome H. Powell", does not end a sentence.
    return not (len(last) == 1 and last.isalpha() and last.isupper() and len(head.split()) > 1)


def sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Sentence spans inside ``text[start:end]`` (one paragraph)."""
    out = []
    pos = start
    for m in _CANDIDATE.finditer(text, start, end):
        if m.end() >= end:
            break
        if _is_boundary(text[:end], pos, m):
            out.append((pos, m.end()))
            pos = m.end() + len(text[m.end() : end]) - len(text[m.end() : end].lstrip())
    if pos < end:
        out.append((pos, end))
    return out
