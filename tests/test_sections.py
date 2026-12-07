import pandas as pd

from cb_nlp.normalize import sections
from cb_nlp.normalize.segments import build

_TURNS = pd.DataFrame(columns=["doc_id", "turn_idx"])


def _doc(doc_id, bank, subtype, text):
    return {
        "doc_id": doc_id, "meeting_id": f"{bank}_{doc_id[-8:]}", "bank": bank,
        "doc_type": "minutes", "doc_subtype": subtype, "language": "en",
        "release_date": None, "sha256": "x", "text": text,
    }  # fmt: skip


RBI = [
    "[Under Section 45ZL of the Reserve Bank of India Act, 1934]",
    (
        "The Monetary Policy Committee met in Mumbai and adopted the resolution that is set "
        "out below."
    ),
    "Resolution",
    "The MPC decided to keep the policy repo rate unchanged at 6.50 per cent at this meeting.",
    "Voting on the Resolution to keep the policy repo rate unchanged at 6.50 per cent",
    "Member, Vote",
    "Dr. Ashima Goyal, Yes",
    "Statement by Dr. Ashima Goyal",
    "Inflation has moderated in recent months as food prices eased across most categories.",
    "(Yogesh Dayal) Chief General Manager",
    "Press Release: 2024-2025/1",
]
FED = [
    "Staff Review of the Economic Situation",
    (
        "The information available at the time of the meeting indicated that real gross "
        "domestic product had expanded at a moderate pace."
    ),
    "Participants' Views on Current Conditions and the Economic Outlook",
    "Participants agreed that labor market conditions had remained strong in recent months.",
    "Committee Policy Action",
    (
        "Members judged that it was appropriate to maintain the target range for the federal "
        "funds rate at this meeting."
    ),
]


def test_sections_and_members_are_assigned_and_reprints_are_not_labelable():
    docs = pd.DataFrame(
        [
            _doc("rbi_mpc_minutes_20240607", "rbi", "mpc_minutes", "\n\n".join(RBI)),
            _doc("fed_fomc_minutes_20240612", "fed", "fomc_minutes", "\n\n".join(FED)),
            _doc("ecb_account_20240606", "ecb", "account", "\n\n".join(FED)),
        ]
    )
    seg, _ = build(docs, _TURNS)
    by_text = seg.set_index(seg["text"].str[:30])

    reprint = by_text.loc["The MPC decided to keep the po"]
    assert reprint["section"] == "annex" and not reprint["labelable"]
    statement = by_text.loc["Inflation has moderated in rec"]
    assert statement["section"] == "member_statement" and statement["labelable"]
    assert statement["member"] == "Ashima Goyal"
    assert by_text.loc["The Monetary Policy Committee "]["section"] == "front_matter"

    fed = seg[seg["doc_id"] == "fed_fomc_minutes_20240612"].set_index("text")
    assert fed.filter(like="The information available", axis=0)["section"].item() == "staff_review"
    views = fed.filter(like="Participants agreed", axis=0)
    assert views["section"].item() == "discussion" and views["labelable"].item()
    assert fed.filter(like="Members judged", axis=0)["section"].item() == "decision"

    # A document type without rules gets no section, and nothing else changes for it.
    ecb = seg[seg["doc_id"] == "ecb_account_20240606"]
    assert ecb["section"].isna().all() and ecb["member"].isna().all()
    assert set(seg["section"].dropna()) <= set(sections.SECTIONS)
