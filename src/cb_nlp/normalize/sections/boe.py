"""Section of every sentence in Bank of England MPC minutes (2015-2026).

    section_of(doc_text, segments_of_doc, split_at_turn=True) -> list[str]
                                                            one value per segment, in order
    section_detail_of(doc_text, segments_of_doc) -> list[(section, marker_key)]
    find_markers(doc_text, segments_of_doc) -> list[Marker]  the markers and where they were found

Rule-based.  Markers are a closed list of phrases searched in ``documents.text``; each segment
takes the section of the last marker that starts before it (last marker wins, on character
offsets), so the order of the parts is not assumed.

A marker is searched in two layouts:
  line    the phrase alone on its line (HTML source, from 2021-08)
  glued   the phrase followed by the number of the next paragraph, "Financial markets 2 There
          had been ...", at the start of a line or after the end of a sentence (PDF source,
          2015-01 to 2021-06: the heading has no line of its own in the extracted text)
and three run-in markers are searched anywhere in the text (the vote paragraph, the attendance
paragraph, and the sentence "The Committee turned to its immediate policy decision.").

``split_at_turn`` (default True): in the 33 documents where that sentence follows the heading
"The immediate policy decision", the part of the policy section before it (the Committee's
reading of the outlook) is ``discussion`` and the rest is ``policy_discussion``.  With False the
whole section under the heading is ``policy_discussion``, as in the other documents.

Fallbacks (what happens when a marker is missing):
  no "Monetary Policy Summary, <month>" title   text before the minutes is ``summary`` if its
                                                doc_role is decision_text, else ``front_matter``
  no minutes title                              the minutes start at the first segment whose
                                                doc_role is deliberation_text; if there is none
                                                the whole document is ``summary`` (decision_text)
                                                or ``other``
  no section heading after the preamble         the numbered paragraphs between the preamble and
                                                the first heading are ``staff_review`` (marker
                                                key ``unheaded_block``)
  no "The Committee turned to its immediate     everything under "The immediate policy decision"
  policy decision." sentence                    is ``policy_discussion`` (69 of 103 documents);
                                                with it, the part before it is ``discussion``
  no "The immediate policy decision"            the previous section runs up to the vote paragraph
  no vote paragraph                             ``policy_discussion`` runs up to "Operational
                                                considerations" or the attendance paragraph
  no attendance paragraph                       the last section runs to the end of the document
"""

from __future__ import annotations

import re
from typing import NamedTuple

SECTIONS = (
    "front_matter",
    "summary",
    "staff_review",
    "discussion",
    "policy_discussion",
    "decision",
    "annex",
    "other",
)

A = "[’']"  # both apostrophes
# (key, phrase regex, section).  Headings: matched alone on a line, or glued to a paragraph number.
HEADINGS: list[tuple[str, str, str]] = [
    # the review of data and developments
    ("financial_markets", r"(?:Recent developments )?Financial markets", "staff_review"),
    ("international_economy", r"The international economy", "staff_review"),
    ("money_credit_demand_output", r"Money, credit, demand and output", "staff_review"),
    ("demand_output_money_credit", r"Demand, output, money and credit", "staff_review"),
    ("credit_monetary", r"Credit conditions and monetary developments", "staff_review"),
    ("demand_output", r"Demand and output", "staff_review"),
    ("supply_costs_prices", r"Supply, costs and prices", "staff_review"),
    ("monetary_financial_conditions", r"Monetary and financial conditions", "staff_review"),
    ("current_economic_conditions", r"(?:UK c|C)urrent economic conditions", "staff_review"),
    ("global_conditions", r"Global economic and financial conditions", "staff_review"),
    ("autumn_budget", r"The Autumn Budget", "staff_review"),
    (
        "covid_prior_data",
        r"Data covering the period prior to the escalation of the spread of Covid-19",
        "staff_review",
    ),
    (
        "covid_channels",
        r"Economic channels and impacts related to the spread of Covid-19",
        "staff_review",
    ),
    # the Committee's projections, a section of the 2015 minutes before the combined document
    ("projections_2015", r"The [A-Z][a-z]+ \d{4} growth and inflation projections", "discussion"),
    # second meeting recorded in the same minutes (March 2020)
    (
        "second_meeting",
        r"The Monetary Policy Committee meeting ending on \d{1,2} [A-Z][a-z]+ \d{4}",
        "staff_review",
    ),
    # the Committee's discussion of the economy and outlook (from 2025-11)
    (
        "committee_discussions",
        rf"(?:Overview and )?The Committee{A}s discussions(?: on Bank Rate)?",
        "discussion",
    ),
    (
        "overview_discussions",
        rf"Overview and the Committee{A}s discussions(?: on Bank Rate)?",
        "discussion",
    ),
    # policy
    ("immediate_policy_decision", r"The immediate policy decisions?", "policy_discussion"),
    ("bank_rate_decision", r"Bank Rate decision", "policy_discussion"),
    ("members_views", rf"MPC members{A} views(?: on Bank Rate)?", "policy_discussion"),
    # special topics inside or after the policy section
    (
        "topic_asset_purchases_2018",
        rf"The MPC{A}s asset purchases as Bank Rate rises",
        "policy_discussion",
    ),
    ("topic_smf_2018", r"The Sterling Monetary Framework", "policy_discussion"),
    ("topic_toolkit_2021", rf"The MPC{A}s monetary policy toolkit", "policy_discussion"),
    (
        "topic_bond_sales_2022",
        rf"The MPC{A}s strategy for UK government bond sales",
        "policy_discussion",
    ),
    # the annual decision on the reduction of the stock of gilts (September meetings, from 2023)
    (
        "topic_qt_annual",
        rf"(?:Decision on the annual pace|Annual decision on the pace|The Committee{A}s discussions on the reduction) (?:of|in) (?:reduction in )?the stock of UK government bond purchases held for monetary policy purposes",
        "policy_discussion",
    ),
    # decision
    ("mpc_vote", rf"The MPC{A}s vote", "decision"),
    ("operational", r"Operational considerations", "decision"),
    # trailer
    ("voting_history", r"Monetary Policy Committee voting history(?: \([^)\n]*\))?", "other"),
]
# Run-in markers: a phrase inside a paragraph; the sentence that contains it opens the section.
RUNIN: list[tuple[str, str, str]] = [
    ("vote", r"invited the Committee to vote on the propositions? that", "decision"),
    (
        "turned_to_decision",
        r"The Committee turned to (?:its|the) (?:immediate )?(?:policy )?decisions?(?: [a-zA-Z ]{0,25})?\.",
        "policy_discussion",
    ),
    ("attendance", r"The following members of the Committee were present", "front_matter"),
]
_NUM = r"\d{1,3}[:.)]?"
_SOL = r"(?:(?<=\n)|(?<=\A)|(?<=[.?!”\")] ))"  # start of a line, or after the end of a sentence
_MINUTES_TITLE = re.compile(
    r"(?<!Bank of England )(?<!summary and )(?i:minutes of the (?:special )?monetary policy "
    r"committee meeting)[^\n]{0,160}?\d{4}(?= 1[:.)]? [A-Z]|[ \t]*(?:\n|\Z))"
)
_SUMMARY_TITLE = re.compile(r"Monetary [Pp]olicy [Ss]ummary, ")
_PREAMBLE = re.compile(r"Before turning to its immediate policy decisions?")


class Marker(NamedTuple):
    start: int  # offset of the marker in the document text
    end: int
    key: str
    section: str
    layout: str  # line | glued | runin | title | fallback
    text: str


def _get(segments, name):
    """A column of the segment rows (DataFrame or list of dicts), or None if absent."""
    try:
        if hasattr(segments, "columns"):
            return list(segments[name]) if name in segments.columns else None
        return [s[name] for s in segments]
    except (KeyError, TypeError):
        return None


def find_markers(doc_text: str, segments_of_doc=None, split_at_turn: bool = True) -> list[Marker]:
    t = doc_text
    out: list[Marker] = []
    roles = _get(segments_of_doc, "doc_role") if segments_of_doc is not None else None
    starts = _get(segments_of_doc, "char_start") if segments_of_doc is not None else None

    # 1. where the minutes start
    m = _MINUTES_TITLE.search(t)
    if m:
        body = m.start()
        out.append(Marker(m.start(), m.end(), "minutes_title", "front_matter", "title", m.group(0)))
    elif roles and "deliberation_text" in roles:
        body = starts[roles.index("deliberation_text")]
        out.append(
            Marker(body, body, "minutes_start_from_doc_role", "front_matter", "fallback", "")
        )
    else:
        body = None

    # 2. the summary, before the minutes
    limit = body if body is not None else len(t)
    s = _SUMMARY_TITLE.search(t, 0, limit)
    if s:
        out.append(Marker(s.start(), s.end(), "summary_title", "summary", "title", s.group(0)))
    if body is None:
        return sorted(out)

    # 3. headings and run-in markers, in the minutes only
    for key, phrase, section in HEADINGS:
        for mm in re.finditer(rf"(?m)^{phrase}[ \t]*$", t[body:]):
            out.append(
                Marker(
                    body + mm.start(), body + mm.end(), key, section, "line", mm.group(0).strip()
                )
            )
        for mm in re.finditer(rf"{_SOL}{phrase}(?= {_NUM} [A-Z“\"])", t[body:]):
            out.append(
                Marker(body + mm.start(), body + mm.end(), key, section, "glued", mm.group(0))
            )
    for key, phrase, section in RUNIN:
        for mm in re.finditer(phrase, t[body:]):
            out.append(
                Marker(body + mm.start(), body + mm.end(), key, section, "runin", mm.group(0))
            )
    out = sorted(set(out))
    # one phrase can match two entries (e.g. "Overview and the Committee's discussions"): keep one
    seen, uniq = set(), []
    for mk in out:
        if (mk.start, mk.layout == "runin") in seen:
            continue
        seen.add((mk.start, mk.layout == "runin"))
        uniq.append(mk)
    out = uniq

    # 3b. 33 documents, mostly 2018-02 to 2022-05: the policy section opens with the Committee's
    # reading of the outlook
    # and the run-in sentence "The Committee turned to its/the immediate policy decision." opens the
    # policy discussion proper.  Where that sentence exists, the part before it is ``discussion``.
    for i, mk in enumerate(out):
        if split_at_turn and mk.key == "immediate_policy_decision":
            for nx in out[i + 1 :]:
                if nx.key == "turned_to_decision":
                    out[i] = mk._replace(key="policy_heading_before_turn", section="discussion")
                    break
                if nx.key in ("vote", "immediate_policy_decision"):
                    break

    # 4. numbered paragraphs between the preamble and the first heading, with no heading
    after = [mk for mk in out if mk.start > body and mk.key not in ("summary_title",)]
    first = min((mk.start for mk in after), default=len(t))
    pre = _PREAMBLE.search(t, body, first)
    title_end = m.end() if m else body
    if pre:
        # the number of the preamble paragraph is the last "N " before it, 1 or 2
        nums = re.findall(r"(?:^|\n| )(\d)[:.)]? (?=[A-Z])", t[title_end : pre.start() + 1])
        n = int(nums[-1]) if nums else 1
        frm = pre.end()
    else:
        n, frm = 1, title_end
    # after a line break or a space: in PDF text the paragraph number can follow anything
    nxt = re.search(rf"(?:(?<=\n)|(?<= )){n + 1}[:.)]? (?=[A-Z“\"])", t[frm:first])
    if nxt:
        out.append(
            Marker(
                frm + nxt.start(), frm + nxt.end(), "unheaded_block", "staff_review", "fallback", ""
            )
        )
    return sorted(out)


def section_detail_of(
    doc_text: str, segments_of_doc, split_at_turn: bool = True
) -> list[tuple[str, str]]:
    starts = _get(segments_of_doc, "char_start")
    ends = _get(segments_of_doc, "char_end")
    roles = _get(segments_of_doc, "doc_role") or [None] * len(starts)
    markers = find_markers(doc_text, segments_of_doc, split_at_turn)
    body = next((mk.start for mk in markers if mk.key.startswith("minutes_")), None)
    has_summary = any(mk.key == "summary_title" for mk in markers)
    res = []
    for a, b, role in zip(starts, ends, roles):
        mid = (a + b) / 2
        cur = None
        for mk in markers:
            # a heading opens its section for the segment whose larger half follows it; a run-in
            # phrase for the sentence that contains it
            if mk.start < (b if mk.layout == "runin" else mid):
                cur = mk
            elif mk.start >= b:
                break
        if cur is not None:
            res.append((cur.section, cur.key))
        elif body is None:
            # no minutes in this document
            res.append(
                ("summary", "no_minutes") if role == "decision_text" else ("other", "no_marker")
            )
        elif not has_summary and role == "decision_text":
            res.append(("summary", "summary_from_doc_role"))
        else:
            res.append(("front_matter", "cover"))
    return res


def section_of(doc_text: str, segments_of_doc, split_at_turn: bool = True) -> list[str]:
    """Section of every segment of one BoE minutes document, in the order of the rows given."""
    return [s for s, _ in section_detail_of(doc_text, segments_of_doc, split_at_turn)]
