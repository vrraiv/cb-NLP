"""Small HTML-to-text helpers shared by the bank parsers (BeautifulSoup trees -> paragraphs)."""

from __future__ import annotations

import re
from collections.abc import Iterator

from bs4 import Tag

from cb_nlp.ingest.banks.base import normalize_text


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def pblocks(p: Tag) -> Iterator[str]:
    """Text of a <p>: one block, except a leading bold run-in heading becomes its own block."""
    br = p.find("br")
    before = list(br.previous_siblings) if br is not None else []
    run_in = any(isinstance(x, Tag) for x in before) and all(
        (isinstance(x, Tag) and x.name in ("strong", "b")) or (isinstance(x, str) and not x.strip())
        for x in before
    )
    for b in p.find_all("br"):
        b.replace_with("\n")
    lines = [clean(normalize_text(x)) for x in p.get_text().split("\n")]
    lines = [x for x in lines if x and not re.fullmatch(r"_{4,}", x)]
    if not lines:
        return
    if run_in and len(lines) > 1:
        yield lines[0]
        lines = lines[1:]
    yield "\n".join(lines)


def blocks(el: Tag) -> Iterator[str]:
    for child in el.children:
        if not isinstance(child, Tag):
            continue
        if child.name in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            yield from pblocks(child)
        elif child.name == "table":
            for tr in child.find_all("tr"):
                cells = [clean(normalize_text(c.get_text())) for c in tr.find_all(["td", "th"])]
                line = ", ".join(c for c in cells if c)
                if line:
                    yield line
        elif child.name == "li":
            yield clean(normalize_text(child.get_text()))
        elif child.name in ("blockquote", "div", "center", "ul", "ol"):
            yield from blocks(child)
