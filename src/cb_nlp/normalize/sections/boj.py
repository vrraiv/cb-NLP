"""Section of every segment of a Bank of Japan minutes / Summary of Opinions document.

    section_of(doc_text, segments_of_doc)            -> list[str]   (BoJ minutes)
    section_of_opinions(doc_text, segments_of_doc)   -> list[str]   (BoJ Summary of Opinions)
    section_of_diag / section_of_opinions_diag       -> (list[str], diagnostics dict)

``segments_of_doc`` is the rows of segments.parquet for one document, in order (a DataFrame or a
list of dicts with ``char_start``, ``char_end``, ``para_idx``, ``sent_idx``, ``text``).

Rules (no ML):
1. Annex: from the first paragraph that starts with "Attachment" to the end -> "annex". A page
   number before it is allowed ("11 Attachment November 1, 2016 ..."). Roman markers are only
   searched before that offset.
2. Roman-numeral markers "I." .. "XII." are searched in the document text. A marker with a known
   title is accepted anywhere (they are glued to the attendance list or to the next paragraph);
   one with an unknown title only at a paragraph start (a page number may precede it) or right
   after the end of a sentence, and never as numeral I. Numerals must increase by exactly one
   (I, II, III, ...), which rejects initials ("Mr. I. Miyashita") and stray numerals. Recovery:
   a known title at a paragraph start is also accepted when one or two numerals were skipped
   (diagnostics: "gap_before").
3. The title after the numeral decides the section (first matching rule; default "other").
4. Inside a Roman section that is "decision" or "policy_discussion", lettered sub-markers
   ("C. Discussion on the Statement on Monetary Policy", "B. Vote on ...") switch between
   "policy_discussion" and "decision".
4b. Inside a "Discussion on the Statement" / "Discussion regarding the Outlook Report" part, the
   text from the sentence "... the chairman formulated ... and put it to a vote" to the end of
   that part is "decision" (VOTE_TAIL_TO_DECISION = False keeps it in "policy_discussion").
5. A segment gets the section of the last marker that starts before the segment's char_end
   (the title is glued to the first sentence of the section, so that sentence belongs to it).
6. Page footnotes printed inside the body (the reprinted guideline of the previous meeting,
   "Reports were made based on information available ...") -> FOOTNOTE_VALUE (proposed extra
   value "footnote"; set FOOTNOTE_VALUE = None to leave them in the surrounding section).
   Attendance footnotes ("2 Messrs. ... were present on ...") -> "front_matter".

Fallbacks: segments before the first accepted marker are "front_matter"; if a marker is missing
the previous section simply continues (nothing is guessed). If one or two consecutive markers are
missed, the sequence resumes at the next known title at a paragraph start; if three or more are
missed, or the next known title is glued mid-paragraph, all later markers are rejected and the
last accepted section runs to the annex (diagnostics["rejected"] then lists known titles: treat
such a document as unreliable). If no marker at all is found, every segment before the annex is
"front_matter" and diagnostics["n_markers"] == 0; if "Attachment" is missing there is no annex.
"""

from __future__ import annotations

import bisect
import re

FOOTNOTE_VALUE: str | None = "footnote"

_ROMAN = {
    "I": 1,
    "II": 2,
    "III": 3,
    "IV": 4,
    "V": 5,
    "VI": 6,
    "VII": 7,
    "VIII": 8,
    "IX": 9,
    "X": 10,
    "XI": 11,
    "XII": 12,
}
# A Roman numeral, a dot, then a title starting with a capital or a quote.
_MARKER = re.compile(r"(?<![A-Za-z])(XII|XI|IX|X|VIII|VII|VI|IV|V|III|II|I)\. (?=[A-Z\"“])")

# (name, pattern matched at the start of the title, section). First match wins.
_TITLE_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "staff_review",
        re.compile(r"Summary of Staff Reports on Economic and Financial Developments"),
        "staff_review",
    ),
    (
        "special_staff_and_discussion",
        re.compile(r"Summary of Staff Reports and Discussions"),
        "other",
    ),
    ("special_staff", re.compile(r"(?:Summary of )?Staff (?:Reports?|Proposal)"), "other"),
    (
        "discussion",
        re.compile(
            r"Summary of Discussions by the Policy Board on Economic and Financial Developments"
        ),
        "discussion",
    ),
    (
        "policy_discussion",
        re.compile(r"Summary of Discussions on Monetary Policy"),
        "policy_discussion",
    ),
    # 22 May 2020 (unscheduled): "III. Summary of Discussions by the Policy Board" on the new measure
    (
        "policy_discussion_untitled",
        re.compile(r"Summary of Discussions by the Policy Board (?!on )"),
        "policy_discussion",
    ),
    ("special_discussion", re.compile(r"Summary of Discussions by the Policy Board on "), "other"),
    ("government", re.compile(r"Remarks by Government Representatives"), "government"),
    ("votes", re.compile(r"Votes?\b"), "decision"),
    (
        "statement_discussion",
        re.compile(r"Discussion (?:on|regarding) the Statements?\b"),
        "policy_discussion",
    ),
    (
        "outlook_discussion",
        re.compile(r"Discussion (?:and Decision )?(?:on|regarding) the Outlook"),
        "policy_discussion",
    ),
    ("amendment", re.compile(r"Amendments? to\b"), "other"),
    ("approval_minutes", re.compile(r"(?:Timing for )?Approval of the Minutes"), "front_matter"),
    (
        "approval_schedule",
        re.compile(r"Approval of the (?:Scheduled Dates|Change in Schedule)"),
        "front_matter",
    ),
    # March-May 2020: why the meeting was called / rescheduled (the chairman on market conditions)
    ("purpose", re.compile(r"Remarks on the Purpose"), "other"),
]
_KNOWN_START = re.compile(
    r"Summary of |Remarks |Votes?\b|Discussion |Approval |Timing for Approval|Amendments? to|Staff "
)

# Lettered sub-markers inside "Votes" / statement discussions.
_SUB = re.compile(
    r"(?:(?<=\n\n)|(?<=[.:\d\]\"”)] )|(?<=Votes ))(?:\d{1,2} )?[A-H]\. "
    r"(?:(Discussion (?:on|regarding) the Statements?\b)"
    r"|(Votes? on\b|Decision regarding|(?:The Chairman|M[rs]\. [A-Z]\. [A-Z][a-z]+)'s (?:Policy )?Proposal))"
)

_VOTE_TAIL = re.compile(
    r"put (?:it|them|each|these|the [a-z]+) ?(?:of them )?to a vote|w(?:as|ere) (?:then )?put to a vote"
    r"|formulated (?:a|the|his|her) proposal|proposals were submitted|was defeated"
)
VOTE_TAIL_TO_DECISION = True
_ANNEX_START = re.compile(r"(?:\d{1,2} )?Attachment\b")  # a page number may precede it
_FN_GUIDE = re.compile(
    r"(?:\d{1,2} )?(?:The guideline was as follows:|The guidelines were as follows:"
    r"|The target level of the long-term interest rate was as follows:)"
)
_FN_GUIDE_RATE = re.compile(r"\d{1,2} The short-term policy interest rate:")  # needs its number
_FN_REPORTS = re.compile(r"(?:\d{1,2} )?Reports were made based on information available")
_FN_ATTEND = re.compile(
    r"\d{1,2} (?:The minutes of this meeting were approved|Messrs\. |M[rs]\. [A-Z]|Present (?:on|via) )"
)
_PAST = re.compile(r"\b(?:had|was|were|continued|remained|rose|fell|declined)\b")


def _get(seg, key):
    return seg[key] if isinstance(seg, dict) else getattr(seg, key)


def _rows(segments):
    if hasattr(segments, "to_dict"):
        return segments.to_dict("records")
    return list(segments)


def _annex_offset(segs) -> int | None:
    for s in segs:
        if _get(s, "sent_idx") == 0 and _ANNEX_START.match(_get(s, "text")):
            return _get(s, "char_start")
    return None


def _classify(title: str, rules) -> tuple[str, str]:
    for name, pat, sec in rules:
        if pat.match(title):
            return name, sec
    return "unknown_title", "other"


def _roman_markers(text: str, end: int, rules, known_start) -> tuple[list[dict], list[dict]]:
    """Accepted markers (numerals increasing by one) and rejected candidates."""
    accepted, rejected, expected = [], [], 1
    for m in _MARKER.finditer(text, 0, end):
        num = _ROMAN[m.group(1)]
        title = text[m.end() : m.end() + 140].split("\n")[0]
        # A paragraph start, possibly after a page number ("\n\n3 II. Treatment of ...").
        at_para = m.start() == 0 or bool(
            re.search(r"\n\n(?:\d{1,2} )?$", text[max(0, m.start() - 5) : m.start()])
        )
        if not at_para:
            # Glued to the end of the previous paragraph: "... around 3 percent. II. Treatment of"
            before = text[max(0, m.start() - 12) : m.start()]
            at_para = bool(re.search(r"[a-z\d%)\"”]\.\d{0,2} $", before)) and not re.search(
                r"(?:Mr|Ms|Messrs)\. $", before
            )
        known = bool(known_start.match(title))
        name, sec = _classify(title, rules)
        cand = {
            "pos": m.start(),
            "numeral": m.group(1),
            "title": title[:110],
            "rule": name,
            "section": sec,
            "at_paragraph_start": at_para,
        }
        if num == expected and (known or (at_para and num > 1)):
            accepted.append(cand)
            expected += 1
        elif known and at_para and expected < num <= expected + 2:
            # A marker was missed (unknown title glued mid-paragraph): resume, record the gap.
            cand["gap_before"] = num - expected
            accepted.append(cand)
            expected = num + 1
        else:
            rejected.append(cand)
    return accepted, rejected


def _assign(segs, bounds: list[tuple], annex_at: int | None, vote_tail: bool = False):
    """Sections, and the number of segments moved to "decision" by the vote-tail rule."""
    starts = [b[0] for b in bounds]
    out, tail_open, n_tail = [], set(), 0
    for s in segs:
        if annex_at is not None and _get(s, "char_start") >= annex_at:
            out.append("annex")
            continue
        k = bisect.bisect_left(starts, _get(s, "char_end")) - 1  # last marker with pos < char_end
        if k < 0:
            out.append("front_matter")
            continue
        sec = bounds[k][1]
        # In "Discussion on the Statement" / "Discussion regarding the Outlook Report", the text
        # from "the chairman formulated ... and put it to a vote" to the end is the vote.
        if vote_tail and len(bounds[k]) > 2 and bounds[k][2]:  # noqa: SIM102
            if k in tail_open or _VOTE_TAIL.search(_get(s, "text")):
                tail_open.add(k)
                sec = "decision"
                n_tail += 1
        out.append(sec)
    return out, n_tail


def _footnotes(segs, out: list[str]) -> dict:
    """Relabel page footnotes printed inside the body. Returns counts."""
    n_guide = n_reports = n_attend = 0
    paras: dict[int, list[int]] = {}
    for i, s in enumerate(segs):
        paras.setdefault(_get(s, "para_idx"), []).append(i)
    order = sorted(paras)
    in_block = False
    for p in order:
        idx = paras[p]
        if out[idx[0]] in ("annex", "decision"):
            in_block = False
            continue  # footnotes of the vote section are left in "decision"
        first = _get(segs[idx[0]], "text")
        body = " ".join(_get(segs[i], "text") for i in idx)
        if _FN_ATTEND.match(first) and len(body) < 600:
            for i in idx:
                out[i] = "front_matter"
            n_attend += len(idx)
            in_block = False
            continue
        if out[idx[0]] == "front_matter":
            in_block = False
            continue
        if _FN_GUIDE.match(first) or _FN_GUIDE_RATE.match(first):
            in_block = True
        elif _FN_REPORTS.match(first) and len(idx) == 1:
            if FOOTNOTE_VALUE:
                out[idx[0]] = FOOTNOTE_VALUE
            n_reports += 1
            continue  # does not open or close a guideline block
        elif in_block:
            # The guideline is in the future tense ("The Bank will ..."); the reports and the
            # discussions are in the past tense. The block ends at the first past-tense paragraph,
            # at a paragraph that does not open like a sentence, or at a lettered heading.
            cont = (
                not _PAST.search(body)
                and (re.search(r"\bwill\b", body) or body.rstrip().endswith(":"))
                and re.match(r"(?:\(?[a-z1-9]\) ?)?[A-Z]", first)
                and not re.match(r"[A-H]\. [A-Z]", first)
            )
            if not cont:
                in_block = False
        if in_block:
            if FOOTNOTE_VALUE:
                for i in idx:
                    out[i] = FOOTNOTE_VALUE
            n_guide += len(idx)
    return {
        "fn_guideline_segments": n_guide,
        "fn_reports_segments": n_reports,
        "fn_attendance_segments": n_attend,
    }


def section_of_diag(doc_text: str, segments_of_doc) -> tuple[list[str], dict]:
    segs = _rows(segments_of_doc)
    annex_at = _annex_offset(segs)
    end = annex_at if annex_at is not None else len(doc_text)
    markers, rejected = _roman_markers(doc_text, end, _TITLE_RULES, _KNOWN_START)
    bounds: list[tuple[int, str]] = []
    subs = []
    for k, mk in enumerate(markers):
        tail = mk["rule"] in ("statement_discussion", "outlook_discussion")
        bounds.append((mk["pos"], mk["section"], tail))
        if mk["section"] in ("decision", "policy_discussion") and mk["rule"] != "policy_discussion":
            stop = markers[k + 1]["pos"] if k + 1 < len(markers) else end
            for m in _SUB.finditer(doc_text, mk["pos"], stop):
                sec = "policy_discussion" if m.group(1) else "decision"
                bounds.append((m.start(), sec, bool(m.group(1))))
                subs.append(
                    {"pos": m.start(), "text": doc_text[m.start() : m.start() + 70], "section": sec}
                )
    bounds.sort()
    out, n_tail = _assign(segs, bounds, annex_at, VOTE_TAIL_TO_DECISION)
    diag = {
        "vote_tail_segments": n_tail,
        "n_markers": len(markers),
        "markers": markers,
        "rejected": rejected,
        "sub_markers": subs,
        "annex_at": annex_at,
        "rules_found": [m["rule"] for m in markers],
    }
    diag.update(_footnotes(segs, out))
    return out, diag


def section_of(doc_text: str, segments_of_doc) -> list[str]:
    """Section of every segment of one BoJ minutes document, in order."""
    return section_of_diag(doc_text, segments_of_doc)[0]


# ---------------------------------------------------------------- Summary of Opinions
_OP_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("op_economy", re.compile(r"Opinions on Economic and Financial Developments"), "discussion"),
    ("op_policy", re.compile(r"Opinions on Monetary Policy"), "policy_discussion"),
    ("op_government", re.compile(r"Opinions from Government Representatives"), "government"),
    ("op_special", re.compile(r"Opinions on "), "other"),  # 21 Sep 2016: "Comprehensive Assessment"
]
_OP_KNOWN = re.compile(r"Opinions (?:on|from) ")
# Footnotes 1 and 2 of the title, printed at the bottom of page 1 (inside section I).
_OP_FOOTNOTE = re.compile(
    r"(?:[12] )?(?:English translation prepared by the Bank's staff"
    r"|\"Summary of Opinions at the Monetary Policy Meeting\" is made through)"
)


def section_of_opinions_diag(doc_text: str, segments_of_doc) -> tuple[list[str], dict]:
    segs = _rows(segments_of_doc)
    markers, rejected = _roman_markers(doc_text, len(doc_text), _OP_RULES, _OP_KNOWN)
    out, _ = _assign(segs, [(m["pos"], m["section"]) for m in markers], None)
    n_fn = 0
    for i, s in enumerate(segs):
        if _OP_FOOTNOTE.match(_get(s, "text")):
            out[i] = "front_matter"
            n_fn += 1
    return out, {
        "n_markers": len(markers),
        "markers": markers,
        "rejected": rejected,
        "rules_found": [m["rule"] for m in markers],
        "title_footnote_segments": n_fn,
    }


def section_of_opinions(doc_text: str, segments_of_doc) -> list[str]:
    """Section of every segment of one BoJ Summary of Opinions document, in order."""
    return section_of_opinions_diag(doc_text, segments_of_doc)[0]
