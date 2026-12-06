"""Offline tests for the other-instrument fields of policy_decisions (no data files needed)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from cb_nlp.normalize import other_instruments as oi
from cb_nlp.normalize import policy_decisions as pdn
from cb_nlp.normalize.other_instruments import ASSET, FX, YCC, Event


def segments(rows: list[tuple]) -> pd.DataFrame:
    """(meeting_id, doc_subtype, doc_role, canonical, speaker_role, sentence) rows in the shape
    of segments.parquet."""
    return pd.DataFrame(
        {
            "meeting_id": [r[0] for r in rows],
            "doc_id": [f"{r[0]}_{r[1]}" for r in rows],
            "doc_subtype": [r[1] for r in rows],
            "doc_role": [r[2] for r in rows],
            "canonical": [r[3] for r in rows],
            "speaker_role": [r[4] for r in rows],
            "para_idx": range(len(rows)),
            "sent_idx": 0,
            "text": [r[5] for r in rows],
        }
    )


def meetings(ids: list[str]) -> pd.DataFrame:
    days = [date(int(i[-8:-4]), int(i[-4:-2]), int(i[-2:])) for i in ids]
    banks = [i.split("_")[0] for i in ids]
    return pd.DataFrame({"meeting_id": ids, "bank": banks, "announcement_date": days})


D, M, P = "decision_text", "deliberation_text", "pressconf_text"
SEG = segments(
    [
        ("x_20200101", "statement", D, True, None, "The Bank kept  the rate unchanged."),
        ("x_20200101", "statement", D, True, None, "Asset purchases continue at 5 billion a week."),
        ("x_20200101", "minutes", M, True, None, "Members agreed to review the yield target."),
        ("x_20200301", "statement", D, True, None, "Asset purchases continue at 5 billion a week."),
        ("x_20200301", "statement", D, True, None, "The Bank will purchase 10 billion a week."),
        ("x_20200301", "minutes", M, True, None, "Members discussed ending asset purchases."),
        ("x_20200301", "minutes", M, True, None, "Members agreed to review the yield target."),
        ("x_20200301", "minutes", M, True, None, "The Bank will purchase 10 billion a week."),
        ("x_20200301", "minutes", M, True, None, "Members decided to end the yield target."),
        ("x_20200301", "release", D, False, None, "The yield target is discontinued."),
        ("x_20200301", "qa", P, True, "official", "Today we decided to intervene in the market."),
        ("x_20200301", "qa", P, True, "journalist", "You decided to sell foreign currency today?"),
        ("x_20200301", "qa", P, True, "unknown", "We announced foreign currency sales."),
        ("x_20200501", "statement", D, True, None, "Weaker purchasing power weighed on demand."),
        ("x_20200901", "qa", P, True, "journalist", "Will you announce asset purchases today?"),
    ]
)
IDS = ["x_20200101", "x_20200301", "x_20200501", "x_20200701", "x_20200901"]
SENTS = oi.meeting_sentences(SEG)


# -- the curated table ------------------------------------------------------------------------


def test_events_use_the_vocabulary_once_per_meeting_and_field_and_quote_the_statement():
    keys = [(e.meeting_id, e.field) for e in oi.EVENTS]
    assert len(keys) == len(set(keys))
    for e in oi.EVENTS:
        assert e.field in oi.FIELDS and e.value in oi.VALUES and e.source in oi.SOURCES, e
        assert e.source == "manual" or len(e.quote) >= 20, e
        assert e.quote == e.quote.strip() and "  " not in e.quote, e
        assert not e.evidence or e.evidence.count("/") == 1, e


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
        # quoted from text other than the canonical decision statement
        ("ecb_20150122", ASSET): "ease",
        ("ecb_20151203", ASSET): "ease",
        ("rbi_20210407", ASSET): "ease",
        ("rbi_20210604", ASSET): "ease",
        ("boe_20210505", ASSET): "tighten",
    }
    assert {k: got.get(k) for k in expected} == expected


# -- meeting text and the quote check ---------------------------------------------------------


def test_meeting_sentences_label_the_source_and_leave_out_non_officials():
    got = SENTS[SENTS.meeting_id == "x_20200301"]
    assert set(got.source) == {
        oi.CANONICAL,
        "minutes/deliberation_text",
        "release/decision_text",
        "qa/pressconf_text",
    }
    assert list(got[got.source == "qa/pressconf_text"].sentence) == [
        "Today we decided to intervene in the market."
    ]
    # a meeting with journalist turns only has no usable text
    assert "x_20200901" not in set(SENTS.meeting_id)


def test_statement_sentences_keep_only_canonical_decision_text_with_whitespace_collapsed():
    sents = oi.statement_sentences(SENTS)
    assert sents["x_20200101"][0] == "The Bank kept the rate unchanged."
    assert sents["x_20200301"] == [
        "Asset purchases continue at 5 billion a week.",
        "The Bank will purchase 10 billion a week.",
    ]
    assert "x_20200701" not in sents


def test_check_accepts_a_quote_that_is_in_the_statement_and_refuses_one_that_is_not():
    good = (Event("x_20200301", ASSET, "ease", "will purchase 10  billion a week"),)
    assert oi.check(good, SENTS, set(IDS)) == []
    # said in the minutes or in a non-canonical statement: refused unless the entry names them
    for quote in ("Members discussed ending asset purchases.", "The yield target is discontinued."):
        bad = (Event("x_20200301", YCC, "tighten", quote),)
        assert any("quote not found" in p for p in oi.check(bad, SENTS, set(IDS)))
    # the right words in another meeting's statement do not count
    other = (Event("x_20200101", ASSET, "ease", "will purchase 10 billion a week"),)
    assert any("quote not found" in p for p in oi.check(other, SENTS, set(IDS)))
    empty = (Event(IDS[0], FX, "ease", ""),)
    assert any("quote not found" in p for p in oi.check(empty, SENTS, set(IDS)))


def test_check_finds_a_quote_in_the_document_named_by_evidence():
    events = (
        Event(IDS[1], YCC, "tighten", "decided to end the yield target", evidence=f"minutes/{M}"),
        Event(IDS[1], FX, "ease", "we decided to intervene", evidence=f"qa/{P}"),
    )
    assert oi.check(events, SENTS, set(IDS)) == []
    texts = oi._texts(SENTS)
    assert [oi.locate(e, texts) for e in events] == [f"minutes/{M}", f"qa/{P}"]
    # the named document must be the one that says it, and must belong to that meeting
    wrong_doc = (Event(IDS[1], FX, "ease", "we decided to intervene", evidence=f"minutes/{M}"),)
    assert any("quote not found in minutes" in p for p in oi.check(wrong_doc, SENTS, set(IDS)))
    wrong_meeting = (Event(IDS[0], FX, "ease", "we decided to intervene", evidence=f"qa/{P}"),)
    assert any("quote not found" in p for p in oi.check(wrong_meeting, SENTS, set(IDS)))


def test_words_of_journalists_and_unidentified_speakers_are_not_evidence():
    for quote in ("You decided to sell foreign currency today?", "We announced foreign currency"):
        event = (Event(IDS[1], FX, "tighten", quote, evidence=f"qa/{P}"),)
        assert any("quote not found" in p for p in oi.check(event, SENTS, set(IDS)))
    asked = (Event(IDS[4], ASSET, "ease", "announce asset purchases today", evidence=f"qa/{P}"),)
    assert any("no text in the corpus" in p for p in oi.check(asked, SENTS, set(IDS)))


def test_locate_prefers_the_canonical_statement_over_the_named_document():
    # in the statement and in the minutes: the entry keeps passing if a document turns canonical
    event = Event(IDS[1], ASSET, "ease", "will purchase 10 billion", evidence=f"minutes/{M}")
    assert oi.locate(event, oi._texts(SENTS)) == oi.CANONICAL


def test_check_refuses_bad_vocabulary_duplicates_and_unknown_meetings():
    quote = "The Bank will purchase 10 billion a week."
    events = (
        Event("x_20200301", ASSET, "expand", quote),
        Event("x_20200301", ASSET, "ease", quote),
        Event("x_20200301", "qe_change", "ease", quote),
        Event("x_19990101", ASSET, "ease", quote),
    )
    problems = oi.check(events, SENTS, set(IDS))
    assert sum("bad field, value or source" in p for p in problems) == 2
    assert any("more than one event" in p for p in problems)
    assert any("no such meeting" in p for p in problems)


def test_manual_entries_only_where_the_meeting_has_no_text():
    ok = (Event("x_20200701", ASSET, "ease", "", "from the press release", "manual"),)
    assert oi.check(ok, SENTS, set(IDS)) == []
    has_text = (Event("x_20200301", ASSET, "ease", "", "from memory", "manual"),)
    assert any("has text in the corpus" in p for p in oi.check(has_text, SENTS, set(IDS)))
    no_note = (Event("x_20200701", ASSET, "ease", "", "", "manual"),)
    assert any("needs a note" in p for p in oi.check(no_note, SENTS, set(IDS)))
    # a quoted entry cannot be checked without text
    quoted = (Event("x_20200701", ASSET, "ease", "The Bank will purchase 10 billion a week."),)
    assert any("no text in the corpus" in p for p in oi.check(quoted, SENTS, set(IDS)))


# -- rule passes ------------------------------------------------------------------------------


def test_candidates_propose_new_instrument_sentences_not_restated_ones():
    cand = oi.candidates(oi.statement_sentences(SENTS), meetings(IDS))
    got = set(zip(cand.meeting_id, cand.field, cand.sentence, strict=True))
    assert got == {
        # the first statement has no predecessor
        ("x_20200101", ASSET, "Asset purchases continue at 5 billion a week."),
        # restated in March: not proposed again; the new sentence is
        ("x_20200301", ASSET, "The Bank will purchase 10 billion a week."),
    }


def test_wide_candidates_need_an_announcement_word_and_new_text_from_an_official():
    cand = oi.wide_candidates(SENTS, meetings(IDS))
    got = set(zip(cand.meeting_id, cand.field, cand.source, cand.sentence, strict=True))
    assert got == {
        ("x_20200101", YCC, f"minutes/{M}", "Members agreed to review the yield target."),
        ("x_20200301", YCC, f"minutes/{M}", "Members decided to end the yield target."),
        ("x_20200301", FX, f"qa/{P}", "Today we decided to intervene in the market."),
    }
    # left out: no announcement word ("Members discussed ..." and the non-canonical release),
    # repeated from the January minutes, repeated from the meeting's own statement, journalists


def test_rules_cover_each_field_and_spanish():
    assert oi.RULES[YCC].search("A target for the yield on 3-year Australian Government bonds")
    assert oi.RULES[FX].search("is discontinuing the minimum exchange rate of CHF 1.20 per euro")
    assert oi.RULES[FX].search("las medidas anunciadas por la Comisión de Cambios")
    assert oi.RULES[ASSET].search("un programa de compra de bonos soberanos")
    assert oi.RULES[ASSET].search("will begin quantitative tightening (QT)")
    assert oi.RULES[ASSET].search("G-SAP 2.0") and oi.RULES[ASSET].search("OMOs in SDLs")
    assert not any(
        p.search("The Committee kept the policy rate unchanged.") for p in oi.RULES.values()
    )


def test_review_counts_split_candidates_into_accepted_and_rejected():
    cand = oi.candidates(oi.statement_sentences(SENTS), meetings(IDS))
    events = (Event("x_20200301", ASSET, "ease", "will purchase 10 billion a week"),)
    counts = oi.review_counts(cand, events)
    assert (counts["candidate_meeting_fields"], counts["accepted"], counts["rejected"]) == (2, 1, 1)
    assert counts["curated_not_proposed"] == 0
    wide = oi.review_counts(oi.wide_candidates(SENTS, meetings(IDS)), ())
    assert (wide["candidate_meeting_fields"], wide["accepted"], wide["rejected"]) == (3, 0, 3)


# -- output columns ---------------------------------------------------------------------------


def test_apply_fills_the_fields_the_flag_the_note_and_the_source():
    actions = ["hold", "cut", "hold", "hold", "hold"]
    dec = pd.DataFrame({"meeting_id": IDS, "bank": "x", "action": actions})
    events = (
        Event("x_20200301", ASSET, "ease", "will purchase 10 billion a week", "mixed: example"),
        Event(IDS[1], YCC, "tighten", "decided to end the yield target", evidence=f"minutes/{M}"),
        Event("x_20200701", FX, "tighten", "", "floor removed, press release", "manual"),
    )
    out, problems = oi.apply(dec, SENTS, events)
    assert problems == []
    assert list(out.columns) == ["meeting_id", "bank", "action", *oi.COLUMNS, oi.FLAG]
    pd.testing.assert_frame_equal(out[list(dec.columns)], dec)
    d = out.set_index("meeting_id")
    assert d.loc["x_20200301", ASSET] == "ease" and d.loc["x_20200301", YCC] == "tighten"
    assert pd.isna(d.loc["x_20200301", FX])
    assert d.loc["x_20200701", FX] == "tighten"
    assert list(out[oi.FLAG]) == [False, True, False, True, False]
    assert out[oi.FLAG].dtype == "boolean" and not out[oi.FLAG].isna().any()
    assert d.loc["x_20200301", oi.NOTE] == "asset_purchase: mixed: example"
    assert d.loc["x_20200701", oi.NOTE].endswith("[manual, no text in the corpus]")
    assert pd.isna(d.loc["x_20200101", oi.NOTE]) and pd.isna(d.loc["x_20200101", oi.SOURCE])
    assert d.loc["x_20200301", oi.SOURCE] == f"{oi.CANONICAL} | minutes/{M}"
    assert d.loc["x_20200701", oi.SOURCE] == "manual"
    cov = oi.coverage(out)
    assert cov.loc["x", ASSET] == 1 and cov.loc["x", "any"] == 2 and cov.loc["x", "meetings"] == 5


def test_apply_reports_an_unverified_quote_as_a_problem():
    dec = pd.DataFrame({"meeting_id": IDS, "bank": "x"})
    events = (Event("x_20200301", ASSET, "ease", "will purchase 20 billion a week"),)
    _, problems = oi.apply(dec, SENTS, events)
    assert len(problems) == 1 and "quote not found" in problems[0]


def test_policy_decisions_has_the_new_columns_after_the_existing_ones():
    assert pdn.COLUMNS[-6:] == [oi.FLAG, *oi.FIELDS, oi.NOTE, oi.SOURCE]
