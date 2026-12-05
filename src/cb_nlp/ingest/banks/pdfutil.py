"""PDF -> paragraphs for the bank parsers (pdfplumber text lines, margins and indents)."""

from __future__ import annotations

import io
import re
from collections import Counter

from cb_nlp.ingest.banks.base import normalize_text

_PAGE_NUM_RE = re.compile(
    r"^(?:[-–]\s*)?\d{1,3}(?:\s*[-–])?$|^Page \d+(?: of \d+)?$", re.IGNORECASE
)


def pdf_lines(raw: bytes) -> list[list[dict]]:
    """Per page: dicts with x0, x1, top, bottom, text (and page height under ``page_h``)."""
    import pdfplumber

    pages = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for page in pdf.pages:
            lines = []
            for ln in page.extract_text_lines():
                lines.append(
                    {
                        "x0": float(ln["x0"]),
                        "x1": float(ln["x1"]),
                        "top": float(ln["top"]),
                        "text": normalize_text(ln["text"]).strip(),
                        "page_h": float(page.height),
                    }
                )
            pages.append([ln for ln in lines if ln["text"]])
    return pages


def strip_furniture(pages: list[list[dict]], edge: float = 0.08) -> list[list[dict]]:
    """Drop page numbers and running headers/footers (same text near the page edge on 3+ pages)."""
    seen: Counter[str] = Counter()
    for lines in pages:
        for ln in lines:
            if ln["top"] < ln["page_h"] * edge or ln["top"] > ln["page_h"] * (1 - edge):
                seen[re.sub(r"\d+", "#", ln["text"])] += 1
    out = []
    for lines in pages:
        keep = []
        for ln in lines:
            near_edge = ln["top"] < ln["page_h"] * edge or ln["top"] > ln["page_h"] * (1 - edge)
            if near_edge and (
                _PAGE_NUM_RE.match(ln["text"]) or seen[re.sub(r"\d+", "#", ln["text"])] >= 3
            ):
                continue
            keep.append(ln)
        out.append(keep)
    return out


def _join(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        if not out:
            out = ln
        elif out[-1] in "-–—":
            out += ln
        else:
            out += " " + ln
    return out


def paragraphs(pages: list[list[dict]]) -> list[str]:
    """Group lines into paragraphs: a break follows a short line, or precedes an indented one."""
    flat = [ln for lines in pages for ln in lines]
    if not flat:
        return []
    x1s = sorted(ln["x1"] for ln in flat)
    right = x1s[int(0.9 * (len(x1s) - 1))]
    margin = min(ln["x0"] for ln in flat)
    paras: list[list[str]] = []
    prev = None
    for ln in flat:
        new = prev is None
        if prev is not None:
            ends = bool(re.search(r"[.:;?!)\]”\"'][0-9]{0,2}\s*$", prev["text"]))
            short = prev["x1"] < right - 30 and ends
            indented = ln["x0"] - margin > 10 and prev["x0"] - margin <= 10 and ends
            bullet = bool(re.match(r"^(?:[•●–-]|\(?\d{1,2}[.)]|\([a-z]\)|[a-z]\))\s", ln["text"]))
            new = short or indented or bullet
        if new:
            paras.append([ln["text"]])
        else:
            paras[-1].append(ln["text"])
        prev = ln
    return [p for p in (_join(x) for x in paras) if p]


def pdf_paragraphs(raw: bytes) -> list[str]:
    return paragraphs(strip_furniture(pdf_lines(raw)))
