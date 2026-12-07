"""Which part of the minutes a sentence sits in.

``assign`` adds two values to every segment of the documents that have rules, and nothing
(missing) to the others:

``section``
    front_matter       title, attendance, organisational items, approval of earlier minutes
    summary            the Monetary Policy Summary at the head of Bank of England minutes
    staff_review       staff reports on the economy and markets, including the staff forecast
    discussion         members' views on the economy and the outlook
    policy_discussion  discussion of policy, where the document separates it
    government         remarks by government representatives (Bank of Japan)
    member_statement   one member's own statement (RBI); ``member`` gives the name
    decision           the decision, the vote, dissents
    annex              another document reprinted inside this one: the statement, the directive,
                       the resolution
    footnote           page footnotes printed inside a section (Bank of Japan)
    other              special topics and anything else

``member``
    The member's name for ``member_statement`` segments, where the document says whose it is.

The rules are per bank and work on the document text, not on ``seg_type`` or ``heading``:
section titles are often glued to the paragraph that follows them, or typed as something else
by the sentence builder. Each module says what it falls back to when a marker is missing.

Sentences in ``annex`` and ``footnote`` are copies or notes; ``segments.build`` leaves them out
of the labelable set.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from cb_nlp.normalize.sections import boe, boj, fed, rbi

VERSION = "1"
SECTIONS = (
    "front_matter", "summary", "staff_review", "discussion", "policy_discussion", "government",
    "member_statement", "decision", "annex", "footnote", "other",
)  # fmt: skip
NOT_LABELABLE = ("annex", "footnote")


def _plain(function: Callable) -> Callable:
    return lambda text, segs: [(section, None) for section in function(text, segs)]


def _boe(text: str, segs) -> list[str]:
    # Everything under "The immediate policy decision" is policy_discussion. The heading covers
    # a recap of the outlook as well as the policy debate, and only 34 of 104 documents mark
    # where one ends ("The Committee turned to its immediate policy decision."), so splitting
    # there would make the two sections mean different things in different years.
    return boe.section_of(text, segs, split_at_turn=False)


# (bank, doc_subtype) -> function(document text, its segments) -> [(section, member)]
RULES: dict[tuple[str, str], Callable] = {
    ("fed", "fomc_minutes"): _plain(fed.section_of),
    ("boj", "minutes"): _plain(boj.section_of),
    ("boj", "summary_of_opinions"): _plain(boj.section_of_opinions),
    ("rbi", "mpc_minutes"): rbi.section_of,
    ("boe", "mp_summary_minutes"): _plain(_boe),
    ("boe", "minutes"): _plain(_boe),
}


def assign(segments: pd.DataFrame, texts: dict[str, str]) -> tuple[list, list]:
    """``(section, member)`` for every row of ``segments``; ``texts`` maps doc_id to its text.

    ``segments`` needs ``doc_id``, ``bank``, ``doc_subtype``, ``para_idx``, ``sent_idx``,
    ``char_start``, ``char_end``, ``seg_type``, ``doc_role`` and ``text``, in document order.
    """
    section: list = [None] * len(segments)
    member: list = [None] * len(segments)
    position = pd.Series(range(len(segments)), index=segments.index)
    for (bank, subtype, doc_id), rows in segments.groupby(
        ["bank", "doc_subtype", "doc_id"], sort=False
    ):
        rule = RULES.get((bank, subtype))
        if rule is None:
            continue
        values = rule(texts[doc_id], rows.reset_index(drop=True))
        if len(values) != len(rows):
            raise ValueError(f"{doc_id}: {len(values)} sections for {len(rows)} segments")
        for i, (sec, who) in zip(position[rows.index], values, strict=True):
            if sec not in SECTIONS:
                raise ValueError(f"{doc_id}: unknown section {sec!r}")
            section[i], member[i] = sec, who
    return section, member
