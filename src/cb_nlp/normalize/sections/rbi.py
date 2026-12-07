"""Section tagging for RBI MPC minutes (rule-based, forward-only state machine).

section_of(doc_text, segments_of_doc) -> list[(section, member_name | None)], one per segment, in order.
section_of_debug(...) -> (same list, info dict with marker offsets and fallbacks that fired).

Markers are searched as whole lines of doc_text (re.M); a segment gets the state of the last
marker whose offset is <= its char_start.  Sections are monotone:
    front_matter -> annex -> decision -> member_statement -> other (trailer / endnotes)
"""

from __future__ import annotations

import re

HON = r"(?:Dr|Shri|Smt|Prof|Professor|Mr|Ms|Mrs)\b\.?\s*"
RE_RESOLUTION = re.compile(r"^[ \t]*Resolution[ \t]*$", re.MULTILINE)
RE_RES_FALLBACK = re.compile(
    r"adopted the resolution that is set out below\.?[ \t]*$", re.MULTILINE
)
RE_VOTING = re.compile(r"^[ \t]*Voting on the Resolution\b[^\n]*$", re.MULTILINE)
RE_VOTEROW = re.compile(r"^[ \t]*(" + HON + r"[^,\n]{3,60}),[ \t]*(Yes|No)\b[^\n]*$", re.MULTILINE)
RE_MEMBERVOTE = re.compile(r"^[ \t]*Member,[ \t]*Vote\b[^\n]*$", re.MULTILINE)
RE_PUBLISH = re.compile(
    r"^[^\n]*(?:minutes of the MPC.s meeting will be published|next meeting of the MPC is scheduled)[^\n]*$",
    re.MULTILINE,
)
RE_STMT = re.compile(
    r"^[ \t]*(?:\d+\.[ \t]*)?Statement by[ \t]+([^\n]{3,70}?)[ \t]*:?[ \t]*$", re.MULTILINE
)
RE_PRESS = re.compile(r"^[ \t]*Press Release[ \t]*:[^\n]*$", re.MULTILINE)
RE_SIGN = re.compile(
    r"^[ \t]*\(?[A-Z][A-Za-z. ]{2,40}\)?[ \t]+(?:Principal Adviser|Assistant Adviser|Adviser|Chief General Manager|Deputy General Manager|General Manager|Director)[ \t]*$",
    re.MULTILINE,
)


def canon_name(raw: str) -> str:
    """Strip honorifics and trailing punctuation, collapse spaces: 'Prof Ram Singh' -> 'Ram Singh'."""
    s = re.sub(r"\s+", " ", raw).strip(" .:;,")
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"^" + HON, "", s).strip()
    return s


def section_of_debug(doc_text, segments_of_doc):
    segs = (
        segments_of_doc.to_dict("records")
        if hasattr(segments_of_doc, "to_dict")
        else list(segments_of_doc)
    )
    info = {"fallbacks": []}
    n = len(doc_text)

    # --- member statements (searched over the whole text; all later markers depend on them)
    stmts = [(m.start(), m.group(1)) for m in RE_STMT.finditer(doc_text)]
    first_stmt = stmts[0][0] if stmts else None

    # --- start of the reprinted resolution
    m = RE_RESOLUTION.search(doc_text, 0, first_stmt if first_stmt is not None else n)
    if m:
        res_start = m.start()
    else:
        m = RE_RES_FALLBACK.search(doc_text)
        if m:
            res_start = m.end() + 1  # resolution starts after the sentence that announces it
            info["fallbacks"].append(
                "resolution: no 'Resolution' line; started after 'adopted the resolution that is set out below'"
            )
        else:
            res_start = None
            info["fallbacks"].append(
                "resolution: no marker; no annex, front_matter runs to the vote marker"
            )

    # --- start of the vote table
    lo = res_start if res_start is not None else 0
    hi = first_stmt if first_stmt is not None else n
    m = RE_VOTING.search(doc_text, lo, hi)
    rows = [r for r in RE_VOTEROW.finditer(doc_text, lo, hi)]
    if m:
        vote_start = m.start()
    else:
        mv = RE_MEMBERVOTE.search(doc_text, lo, hi)
        if mv:
            vote_start = mv.start()
            info["fallbacks"].append(
                "decision: no 'Voting on the Resolution' line; started at 'Member, Vote' row"
            )
        elif rows:
            vote_start = rows[0].start()
            info["fallbacks"].append(
                "decision: no 'Voting on the Resolution' line; started at first 'Name, Yes/No' row"
            )
        else:
            pubs = [p for p in RE_PUBLISH.finditer(doc_text, lo, hi)]
            if pubs and first_stmt is not None:
                vote_start = pubs[-1].end() + 1
                info["fallbacks"].append(
                    "decision: no vote marker/rows; started after last 'minutes will be published / next meeting' line"
                )
            else:
                vote_start = None
                info["fallbacks"].append("decision: no marker; no decision section")
    rows = [r for r in rows if vote_start is not None and r.start() >= vote_start]
    info["voters"] = [canon_name(r.group(1)) for r in rows]
    info["voters_raw"] = [r.group(1).strip() for r in rows]

    # --- end of decision when there are no statements: after the last vote row
    if first_stmt is None:
        info["fallbacks"].append(
            "member_statement: no 'Statement by' line; text after the vote table is 'other'"
        )
        dec_end = (rows[-1].end() + 1) if rows else vote_start
    else:
        dec_end = first_stmt

    # --- trailer: signature line directly before 'Press Release :', else the Press Release line
    after = first_stmt if first_stmt is not None else (dec_end or 0)
    presses = [p for p in RE_PRESS.finditer(doc_text, after)]
    if presses:
        p = presses[-1] if len(presses) == 1 else presses[0]
        trailer = p.start()
        sig = None
        for s in RE_SIGN.finditer(doc_text, max(after, trailer - 300), trailer):
            sig = s
        if sig is not None and not doc_text[sig.end() : trailer].strip():
            trailer = sig.start()
    else:
        sigs = [s for s in RE_SIGN.finditer(doc_text, after)]
        if sigs:
            trailer = sigs[-1].start()
            info["fallbacks"].append(
                "trailer: no 'Press Release :' line; ended last statement at signature line"
            )
        else:
            trailer = None
            info["fallbacks"].append("trailer: none found; last statement runs to end of document")
    # a voter without a 'Statement by' line: cannot be located by rule, flagged only
    found = {canon_name(s[1]) for s in stmts}
    info["missing_statements"] = [v for v in info["voters"] if v not in found]
    # The missing statement is merged into the statement of the voter listed just before in the
    # vote table, so that block's name is unreliable: it is returned as None (section unchanged).
    ambiguous = set()
    for v in info["missing_statements"]:
        i = info["voters"].index(v)
        while i > 0 and info["voters"][i - 1] not in found:
            i -= 1
        if i > 0:
            ambiguous.add(info["voters"][i - 1])
    info["ambiguous_members"] = sorted(ambiguous)
    if info["missing_statements"] and stmts:
        info["fallbacks"].append(
            "member_statement: no 'Statement by' line for "
            + ", ".join(info["missing_statements"])
            + "; member name set to None for the block of "
            + ", ".join(sorted(ambiguous))
        )
    # segments already typed footnote by the sentence builder are never given a member
    info.update(
        res_start=res_start,
        vote_start=vote_start,
        dec_end=dec_end,
        trailer=trailer,
        statements_raw=[s[1] for s in stmts],
        statements=[canon_name(s[1]) for s in stmts],
    )

    out = []
    for sg in segs:
        o = int(sg["char_start"])
        if trailer is not None and o >= trailer:
            out.append(("other", None))
            continue
        if sg.get("seg_type") == "footnote" and first_stmt is not None and o >= first_stmt:
            out.append(("other", None))
            continue
        if first_stmt is not None and o >= first_stmt:
            name = None
            for off, raw in stmts:
                if off <= o:
                    name = canon_name(raw)
                else:
                    break
            out.append(("member_statement", None if name in ambiguous else name))
            continue
        if vote_start is not None and o >= vote_start:
            out.append(
                ("decision", None)
                if (dec_end is None or o < dec_end or first_stmt is not None)
                else ("other", None)
            )
            continue
        if res_start is not None and o >= res_start:
            out.append(("annex", None))
            continue
        out.append(("front_matter", None))
    return out, info


def section_of(doc_text, segments_of_doc):
    return section_of_debug(doc_text, segments_of_doc)[0]
