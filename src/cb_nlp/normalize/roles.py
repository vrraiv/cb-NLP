"""Cross-bank mapping from ``doc_subtype`` to a document role.

Roles
    ``decision_text``      what the bank publishes with the decision (statement, press release)
    ``deliberation_text``  the record of the discussion (minutes, account, summary of opinions)
    ``pressconf_text``     press conference or analyst call (outside version 1 of the signals)
    ``other``              published with the decision but not about monetary policy

``rank`` orders alternatives for the same meeting and role (1 = preferred). ``classifiable`` is
False for documents too short to carry a signal. The Bank of England's combined "Monetary Policy
Summary and minutes" is ``split``: its segments are assigned to one role or the other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

DECISION = "decision_text"
DELIBERATION = "deliberation_text"
PRESSCONF = "pressconf_text"
OTHER = "other"
SPLIT = "split"
V1_ROLES = (DECISION, DELIBERATION)


@dataclass(frozen=True)
class Role:
    role: str
    rank: int = 1
    classifiable: bool = True


ROLES: dict[tuple[str, str], Role] = {
    ("fed", "fomc_statement"): Role(DECISION),
    ("fed", "fomc_minutes"): Role(DELIBERATION),
    ("fed", "transcript"): Role(PRESSCONF),
    ("ecb", "mp_decisions"): Role(DECISION),
    ("ecb", "account"): Role(DELIBERATION),
    ("ecb", "statement_qa"): Role(PRESSCONF),
    ("boj", "mp_statement"): Role(DECISION),
    ("boj", "minutes"): Role(DELIBERATION),
    # Released about a week after the meeting; the minutes follow after the next meeting.
    ("boj", "summary_of_opinions"): Role(DELIBERATION, rank=2),
    ("rba", "mp_decision"): Role(DECISION),
    ("rba", "minutes"): Role(DELIBERATION),
    ("rba", "media_conference"): Role(PRESSCONF),
    ("boc", "fad_press_release"): Role(DECISION),
    ("boe", "mp_decision"): Role(DECISION),
    ("boe", "mp_summary_minutes"): Role(SPLIT),
    ("boe", "minutes"): Role(DELIBERATION),
    ("boe", "pressconf_transcript"): Role(PRESSCONF),
    ("boe", "opening_remarks"): Role(PRESSCONF, rank=2),
    # 11 March 2020 only. The meeting's ``mp_summary_minutes`` is the special minutes, with no
    # summary part, so its sentences are all deliberation and this release is the decision text.
    ("boe", "joint_decision_release"): Role(DECISION),
    # June 2020 only: a full Q&A, and the meeting has no ``pressconf_transcript`` to compete with.
    ("boe", "press_briefing_transcript"): Role(PRESSCONF),
    ("snb", "assessment"): Role(DECISION),
    ("snb", "summary_of_discussions"): Role(DELIBERATION),
    ("snb", "introductory_remarks"): Role(PRESSCONF),
    ("norges", "rate_decision"): Role(DECISION),
    ("norges", "assessment"): Role(DELIBERATION),
    # Banxico: the English version when it exists (from 2018-05), never both.
    ("banxico", "mp_statement_en"): Role(DECISION),
    ("banxico", "mp_statement"): Role(DECISION, rank=2),
    ("banxico", "minutes_en"): Role(DELIBERATION),
    ("banxico", "minutes"): Role(DELIBERATION, rank=2),
    ("bok", "mp_decision"): Role(DECISION),
    ("bok", "mp_decision_stub"): Role(DECISION, classifiable=False),
    ("bok", "minutes_vote_summary"): Role(DELIBERATION, classifiable=False),
    ("bok", "opening_remarks"): Role(PRESSCONF),
    # RBI: the MPC resolution from 2016-10; before that the Governor's statement is all there is.
    ("rbi", "mpc_resolution"): Role(DECISION),
    ("rbi", "policy_statement"): Role(DECISION, rank=2),
    ("rbi", "dev_reg_statement"): Role(OTHER),
    ("rbi", "mpc_minutes"): Role(DELIBERATION),
    ("rbi", "pressconf_transcript"): Role(PRESSCONF),
    ("rbi", "analyst_call_transcript"): Role(PRESSCONF, rank=2),
}


# Days from the meeting to publication, for documents whose page gives no usable date. RBA
# minutes: nine pages carry the meeting date (or an earlier one) as their creation date; 113 of
# the other 114 minutes came out exactly 14 days after the meeting, always on a Tuesday.
INFERRED_RELEASE_LAG = {("rba", "minutes"): 14}


def doc_roles(documents: pd.DataFrame) -> pd.DataFrame:
    """One row per document: role, rank, and whether it is the canonical one for its meeting.

    ``canonical`` marks the best-ranked classifiable document per meeting and role. A ``split``
    document is canonical for both of its roles. ``release_date`` is the document's own, or,
    where that is missing and ``INFERRED_RELEASE_LAG`` has a rule, the meeting date in
    ``meeting_id`` plus the lag, with ``release_date_inferred`` True.
    """
    keys = list(zip(documents["bank"], documents["doc_subtype"], strict=True))
    missing = sorted({k for k in keys if k not in ROLES})
    if missing:
        raise KeyError(f"no role defined for {missing}")
    out = documents[["doc_id", "meeting_id", "bank", "doc_type", "doc_subtype", "language"]].copy()
    out["doc_role"] = [ROLES[k].role for k in keys]
    out["role_rank"] = [ROLES[k].rank for k in keys]
    out["classifiable"] = [ROLES[k].classifiable for k in keys]
    out["in_scope_v1"] = out["doc_role"].isin((*V1_ROLES, SPLIT))

    out["canonical"] = False
    for role in (DECISION, DELIBERATION, PRESSCONF):
        pool = out[out["classifiable"] & out["doc_role"].isin((role, SPLIT))]
        if role == PRESSCONF:
            pool = pool[pool["doc_role"] == role]
        best = pool.groupby("meeting_id")["role_rank"].transform("min")
        out.loc[pool.index[pool["role_rank"] == best], "canonical"] = True
    dates, inferred = [], []
    releases = documents.get("release_date", pd.Series(None, index=documents.index, dtype=object))
    for key, meeting_id, release in zip(keys, documents["meeting_id"], releases, strict=True):
        lag = INFERRED_RELEASE_LAG.get(key)
        guess = pd.isna(release) and lag is not None
        if guess:
            meeting = datetime.strptime(str(meeting_id)[-8:], "%Y%m%d").date()
            release = meeting + timedelta(days=lag)
        dates.append(None if pd.isna(release) else release)
        inferred.append(bool(guess))
    out["release_date"] = dates
    out["release_date_inferred"] = inferred
    return out.reset_index(drop=True)
