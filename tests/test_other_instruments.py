"""Offline tests for the other-instrument fields of policy_decisions (no data files needed)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from cb_nlp.normalize import other_instruments as oi
from cb_nlp.normalize import policy_decisions as pdn
from cb_nlp.normalize.other_instruments import ASSET, FX, YCC, Event


def segments(rows: list[tuple[str, str, bool, str]]) -> pd.DataFrame:
    """(meeting_id, doc_role, canonical, sentence) rows in the shape of segments.parquet."""
    return pd.DataFrame(
        {
            "meeting_id": [r[0] for r in rows],
            "doc_id": [r[0] + "_doc" for r in rows],
            "doc_role": [r[1] for r in rows],
            "canonical": [r[2] for r in rows],
            "para_idx": range(len(rows)),
            "sent_idx": 0,
            "text": [r[3] for r in rows],
        }
    )


def meetings(ids: list[str]) -> pd.DataFrame:
    days = [date(int(i[-8:-4]), int(i[-4:-2]), int(i[-2:])) for i in ids]
    banks = [i.split("_")[0] for i in ids]
    return pd.DataFrame({"meeting_id": ids, "bank": banks, "announcement_date": days})


SEG = segments(
    [
        ("x_20200101", "decision_text", True, "The Bank kept  the rate unchanged."),
        ("x_20200101", "decision_text", True, "Asset purchases continue at 5 billion a week."),
        ("x_20200301", "decision_text", True, "Asset purchases continue at 5 billion a week."),
        ("x_20200301", "decision_text", True, "The Bank will purchase 10 billion a week."),
        ("x_20200301", "deliberation_text", True, "Members discussed ending asset purchases."),
        ("x_20200301", "decision_text", False, "The yield target is discontinued."),
        ("x_20200501", "decision_text", True, "Weaker purchasing power weighed on demand."),
    ]
)
IDS = ["x_20200101", "x_20200301", "x_20200501", "x_20200701"]


# -- the curated table ------------------------------------------------------------------------


def test_events_use_the_vocabulary_once_per_meeting_and_field_and_quote_the_statement():
    keys = [(e.meeting_id, e.field) for e in oi.EVENTS]
    assert len(keys) == len(set(keys))
    for e in oi.EVENTS:
        assert e.field in oi.FIELDS and e.value in oi.VALUES and e.source in oi.SOURCES, e
        assert e.source == "manual" or len(e.quote) >= 20, e
        assert e.quote == e.quote.strip() and "  " not in e.quote, e


def test_mixed_and_conditional_cases_carry_a_note():
    notes = {(e.meeting_id, e.field): e.note for e in oi.EVENTS}
    assert notes[("ecb_20161208", ASSET)].startswith("mixed:")
    assert notes[("ecb_20180614", ASSET)].startswith("conditional:")
    assert notes[("boe_20220921", ASSET)].startswith("confirms:")
    assert notes[("fed_20240501", ASSET)] == "run-off slowed"


def test_known_episodes_are_in_the_table():
    got = {(e.meeting_id, e.field): e.value for e in oi.EVENTS}
    expected = {
        ("fed_20200315", ASSET): "ease",
        ("fed_20200323", ASSET): "ease",
        ("fed_20211103", ASSET): "tighten",
        ("fed_20220504", ASSET): "tighten",
        ("fed_20240501", ASSET): "ease",
        ("fed_20251029", ASSET): "ease",
        ("ecb_20160310", ASSET): "ease",
        ("ecb_20171026", ASSET): "tighten",
        ("ecb_20180614", ASSET): "tighten",
        ("ecb_20190912", ASSET): "ease",
        ("ecb_20200318", ASSET): "ease",
        ("ecb_20200604", ASSET): "ease",
        ("ecb_20201210", ASSET): "ease",
        ("ecb_20220609", ASSET): "tighten",
        ("boe_20160803", ASSET): "ease",
        ("boe_20200319", ASSET): "ease",
        ("boe_20200617", ASSET): "ease",
        ("boe_20201104", ASSET): "ease",
        ("boe_20220202", ASSET): "tighten",
        ("boj_20160921", YCC): "ease",
        ("boj_20221220", YCC): "tighten",
        ("boj_20230728", YCC): "tighten",
        ("boj_20231031", YCC): "tighten",
        ("boj_20240319", YCC): "tighten",
        ("snb_20150115", FX): "tighten",
        ("rba_20200319", YCC): "ease",
        ("rba_20201103", ASSET): "ease",
        ("rba_20211102", YCC): "tighten",
        ("rba_20220201", ASSET): "tighten",
        ("boc_20200327", ASSET): "ease",
        ("boc_20200415", ASSET): "ease",
        ("boc_20211027", ASSET): "tighten",
        ("boc_20220413", ASSET): "tighten",
        ("boc_20250129", ASSET): "ease",
    }
    assert {k: got.get(k) for k in expected} == expected


# -- statement text and the quote check -------------------------------------------------------


def test_statement_sentences_keep_only_canonical_decision_text_with_whitespace_collapsed():
    sents = oi.statement_sentences(SEG)
    assert sents["x_20200101"][0] == "The Bank kept the rate unchanged."
    assert sents["x_20200301"] == [
        "Asset purchases continue at 5 billion a week.",
        "The Bank will purchase 10 billion a week.",
    ]
    assert "x_20200701" not in sents


def test_check_accepts_a_quote_that_is_in_the_statement_and_refuses_one_that_is_not():
    sents = oi.statement_sentences(SEG)
    good = (Event("x_20200301", ASSET, "ease", "will purchase 10  billion a week"),)
    assert oi.check(good, sents, set(IDS)) == []
    # said in the minutes and in a non-canonical statement, not in the canonical statement
    for quote in ("Members discussed ending asset purchases.", "The yield target is discontinued."):
        bad = (Event("x_20200301", YCC, "tighten", quote),)
        assert any("quote not found" in p for p in oi.check(bad, sents, set(IDS)))
    # the right words in another meeting's statement do not count
    other = (Event("x_20200101", ASSET, "ease", "will purchase 10 billion a week"),)
    assert any("quote not found" in p for p in oi.check(other, sents, set(IDS)))
    assert any(
        "quote not found" in p for p in oi.check((Event(IDS[0], FX, "ease", ""),), sents, set(IDS))
    )


def test_check_refuses_bad_vocabulary_duplicates_and_unknown_meetings():
    sents = oi.statement_sentences(SEG)
    quote = "The Bank will purchase 10 billion a week."
    events = (
        Event("x_20200301", ASSET, "expand", quote),
        Event("x_20200301", ASSET, "ease", quote),
        Event("x_20200301", "qe_change", "ease", quote),
        Event("x_19990101", ASSET, "ease", quote),
    )
    problems = oi.check(events, sents, set(IDS))
    assert sum("bad field, value or source" in p for p in problems) == 2
    assert any("more than one event" in p for p in problems)
    assert any("no such meeting" in p for p in problems)


def test_manual_entries_only_where_the_statement_text_is_missing():
    sents = oi.statement_sentences(SEG)
    ok = (Event("x_20200701", ASSET, "ease", "", "from the press release", "manual"),)
    assert oi.check(ok, sents, set(IDS)) == []
    has_text = (Event("x_20200301", ASSET, "ease", "", "from memory", "manual"),)
    assert any("statement text is in the corpus" in p for p in oi.check(has_text, sents, set(IDS)))
    no_note = (Event("x_20200701", ASSET, "ease", "", "", "manual"),)
    assert any("needs a note" in p for p in oi.check(no_note, sents, set(IDS)))
    # a quoted entry cannot be checked without text
    quoted = (Event("x_20200701", ASSET, "ease", "The Bank will purchase 10 billion a week."),)
    assert any("no statement text" in p for p in oi.check(quoted, sents, set(IDS)))


# -- rule pass --------------------------------------------------------------------------------


def test_candidates_propose_new_instrument_sentences_not_restated_ones():
    cand = oi.candidates(oi.statement_sentences(SEG), meetings(IDS))
    got = set(zip(cand.meeting_id, cand.field, cand.sentence, strict=True))
    assert got == {
        # the first statement has no predecessor
        ("x_20200101", ASSET, "Asset purchases continue at 5 billion a week."),
        # restated in March: not proposed again; the new sentence is
        ("x_20200301", ASSET, "The Bank will purchase 10 billion a week."),
    }


def test_rules_cover_each_field_and_spanish():
    assert oi.RULES[YCC].search("A target for the yield on 3-year Australian Government bonds")
    assert oi.RULES[FX].search("is discontinuing the minimum exchange rate of CHF 1.20 per euro")
    assert oi.RULES[FX].search("las medidas anunciadas por la Comisión de Cambios")
    assert oi.RULES[ASSET].search("un programa de compra de bonos soberanos")
    assert oi.RULES[ASSET].search("will begin quantitative tightening (QT)")
    assert not any(
        p.search("The Committee kept the policy rate unchanged.") for p in oi.RULES.values()
    )


def test_review_counts_split_candidates_into_accepted_and_rejected():
    cand = oi.candidates(oi.statement_sentences(SEG), meetings(IDS))
    events = (Event("x_20200301", ASSET, "ease", "will purchase 10 billion a week"),)
    counts = oi.review_counts(cand, events)
    assert (counts["candidate_meeting_fields"], counts["accepted"], counts["rejected"]) == (2, 1, 1)
    assert counts["curated_not_proposed"] == 0


# -- output columns ---------------------------------------------------------------------------


def test_apply_fills_the_fields_the_flag_and_the_note_and_leaves_other_columns_alone():
    dec = pd.DataFrame({"meeting_id": IDS, "bank": "x", "action": ["hold", "cut", "hold", "hold"]})
    events = (
        Event("x_20200301", ASSET, "ease", "will purchase 10 billion a week", "mixed: example"),
        Event("x_20200701", FX, "tighten", "", "floor removed, press release", "manual"),
    )
    out, problems = oi.apply(dec, oi.statement_sentences(SEG), events)
    assert problems == []
    assert list(out.columns) == ["meeting_id", "bank", "action", *oi.FIELDS, oi.NOTE, oi.FLAG]
    pd.testing.assert_frame_equal(out[list(dec.columns)], dec)
    d = out.set_index("meeting_id")
    assert d.loc["x_20200301", ASSET] == "ease" and pd.isna(d.loc["x_20200301", YCC])
    assert d.loc["x_20200701", FX] == "tighten"
    assert list(out[oi.FLAG]) == [False, True, False, True]
    assert out[oi.FLAG].dtype == "boolean" and not out[oi.FLAG].isna().any()
    assert d.loc["x_20200301", oi.NOTE] == "asset_purchase: mixed: example"
    assert d.loc["x_20200701", oi.NOTE].endswith("[manual, no statement text]")
    assert pd.isna(d.loc["x_20200101", oi.NOTE])
    cov = oi.coverage(out)
    assert cov.loc["x", ASSET] == 1 and cov.loc["x", "any"] == 2 and cov.loc["x", "meetings"] == 4


def test_apply_reports_an_unverified_quote_as_a_problem():
    dec = pd.DataFrame({"meeting_id": IDS, "bank": "x"})
    events = (Event("x_20200301", ASSET, "ease", "will purchase 20 billion a week"),)
    _, problems = oi.apply(dec, oi.statement_sentences(SEG), events)
    assert len(problems) == 1 and "quote not found" in problems[0]


def test_policy_decisions_has_the_new_columns_after_the_existing_ones():
    assert pdn.COLUMNS[-5:] == [oi.FLAG, *oi.FIELDS, oi.NOTE]
