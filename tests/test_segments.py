"""Sentence table: boundaries, offsets, segment types, roles."""

import pandas as pd

from cb_nlp.normalize import roles
from cb_nlp.normalize.segments import build, seg_type, segment_document, wcb_key
from cb_nlp.normalize.sentences import paragraphs, sentences


def _split(text):
    return [text[i:j] for a, b in paragraphs(text) for i, j in sentences(text, a, b)]


def test_sentence_boundaries():
    text = (
        "1. Before the decision, Mr. Jerome H. Powell spoke. Inflation rose to 4.25% in the "
        "U.S. economy, i.e. above target. Is that right? Yes. See Fig. 3 and No. 5.\n\n"
        "La inflación subió. ¿Bajará?"
    )
    assert _split(text) == [
        "1. Before the decision, Mr. Jerome H. Powell spoke.",
        "Inflation rose to 4.25% in the U.S. economy, i.e. above target.",
        "Is that right?",
        "Yes.",
        "See Fig. 3 and No. 5.",
        "La inflación subió.",
        "¿Bajará?",
    ]


def test_seg_types():
    assert (
        seg_type("Inflation has eased, but it remains above the 2 per cent target.", True) == "text"
    )
    assert seg_type("International Economic Conditions", True) == "heading"
    assert seg_type("Jerome H. Powell, Chair", True) == "attendance"
    assert seg_type("Voting for the monetary policy action were Jerome H. Powell.", False) == "vote"
    assert seg_type("The minutes of the meeting will be published on 22 April.", False) == "admin"
    assert seg_type("7.65 7.99 8.15", True) == "table"
    assert (
        seg_type("Staff see growth of 0.7% in 2024, 1.1% in 2025 and 1.4% in 2026.", False)
        == "text"
    )
    assert seg_type("Thank you.", False) == "fragment"


def _doc(**kw):
    base = {
        "doc_id": "fed_fomc_statement_20200101",
        "meeting_id": "fed_20200101",
        "bank": "fed",
        "doc_type": "statement",
        "doc_subtype": "fomc_statement",
        "language": "en",
        "release_date": "2020-01-01",
        "sha256": "x",
        "text": "Economic Outlook\n\n12 Growth slowed in the quarter. Inflation stayed high.",
    }
    return pd.Series(base | kw)


def test_offsets_round_trip_and_paragraph_number_dropped():
    doc = _doc()
    rows = segment_document(doc)
    assert all(doc["text"][r["char_start"] : r["char_end"]] == r["text"] for r in rows)
    assert [r["text"] for r in rows] == [
        "Economic Outlook",
        "Growth slowed in the quarter.",
        "Inflation stayed high.",
    ]
    assert rows[1]["heading"] == "Economic Outlook"
    assert rows[1]["segment_id"] == "fed_fomc_statement_20200101_p0001_s000"


def test_boe_combined_document_is_split_by_role():
    text = (
        "Monetary Policy Summary, May 2018\n\n"
        + "The Committee voted to maintain Bank Rate. " * 6
        + "\n\nMinutes of the Monetary Policy Committee meeting ending on 9 May 2018\n\n"
        "1 Members discussed the outlook for inflation in some detail."
    )
    rows = segment_document(_doc(bank="boe", doc_subtype="mp_summary_minutes", text=text))
    assert rows[1]["doc_role"] == roles.DECISION
    assert rows[-1]["doc_role"] == roles.DELIBERATION


def test_press_conference_speakers_and_labelable():
    text = (
        "Jane Doe, The Times: Will rates rise further this year, Governor?\n\nA Governor: "
        "We will decide meeting by meeting, depending on the incoming data."
    )
    doc = _doc(
        doc_id="rba_media_conference_20240101",
        bank="rba",
        doc_type="pressconf",
        doc_subtype="media_conference",
        text=text,
    )
    turns = pd.DataFrame(
        {
            "doc_id": doc["doc_id"],
            "turn_idx": [0, 1],
            "speaker": ["Jane Doe, The Times", "A Governor"],
            "role": ["journalist", "official"],
            "text": [
                "Will rates rise further this year, Governor?",
                "We will decide meeting by meeting, depending on the incoming data.",
            ],
        }
    )
    wcb = pd.DataFrame(
        {"sentence": ["we will decide meeting by meeting, depending on the incoming data."]}
    )
    seg, dr = build(pd.DataFrame([doc]), turns, wcb, wcb)
    assert seg["speaker_role"].tolist() == ["journalist", "official"]
    assert seg["labelable"].tolist() == [False, True]
    assert seg["in_wcb"].tolist() == [False, True]
    assert not seg["in_scope_v1"].any()
    assert dr["canonical"].all()


def test_roles_cover_corpus_and_pick_one_canonical():
    docs = pd.DataFrame(
        {
            "doc_id": ["a", "b", "c", "d"],
            "meeting_id": ["banxico_1", "banxico_1", "bok_1", "rbi_1"],
            "bank": ["banxico", "banxico", "bok", "rbi"],
            "doc_type": "statement",
            "doc_subtype": [
                "mp_statement",
                "mp_statement_en",
                "mp_decision_stub",
                "policy_statement",
            ],
            "language": ["es", "en", "en", "en"],
        }
    )
    dr = roles.doc_roles(docs).set_index("doc_id")
    assert dr["canonical"].to_dict() == {"a": False, "b": True, "c": False, "d": True}
    assert not dr.loc["c", "classifiable"]


def test_wcb_key_ignores_case_quotes_and_spacing():
    assert wcb_key("The  Committee’s view—“firm”.") == wcb_key('the committee\'s view-"firm".')


def test_sample_covers_every_stratum_and_is_reproducible():
    from cb_nlp.normalize import sample

    rows = []
    for bank, sub, role, v1, ok in [
        ("fed", "fomc_statement", "decision_text", True, True),
        ("fed", "transcript", "pressconf_text", False, True),
        ("bok", "mp_decision_stub", "decision_text", True, False),
    ]:
        for d in range(4):
            for k in range(3):
                rows.append({
                    "segment_id": f"{bank}_{sub}_{d}_{k}", "doc_id": f"{bank}_{sub}_{d}",
                    "bank": bank, "doc_subtype": sub, "doc_role": role, "language": "en",
                    "release_date": f"20{15 + d}-01-01", "para_idx": k, "sent_idx": 0,
                    "char_start": 0, "char_end": 80, "n_chars": 80, "seg_type": "text",
                    "heading": "", "labelable": ok, "in_scope_v1": v1, "canonical": True, "in_wcb_labeled": False,
                    "text": f"sentence {k} of document {d} " + "x" * 55, "doc_sha256": "h",
                    "segmenter_version": "1",
                })  # fmt: skip
    seg = pd.DataFrame(rows)
    out = sample.draw(seg)
    assert out.groupby("doc_subtype").size().to_dict() == {
        "fomc_statement": 3, "transcript": 2, "mp_decision_stub": 1,
    }  # fmt: skip
    assert out.loc[out["doc_subtype"] == "mp_decision_stub", "note"].item()
    assert out["segment_id"].is_unique and (out[sample.LABELS] == "").all().all()
    assert out["segment_id"].tolist() == sample.draw(seg)["segment_id"].tolist()


def test_hard_wrapped_document_keeps_sentences_whole():
    from cb_nlp.normalize.sentences import hard_wrapped

    body = (
        "Growth had been weaker than had\nbeen expected in the August\nReport. "
        "Prices rose\nfaster than expected."
    )
    text = "\n\n".join([body] * 4)
    assert hard_wrapped(text)
    rows = segment_document(_doc(text=text))
    assert (
        rows[0]["text"] == "Growth had been weaker than had\nbeen expected in the August\nReport."
    )
    assert len(rows) == 8
    assert not hard_wrapped("One sentence here.\n\nAnother one here.\n\n" * 5)


def test_speech_sample_uses_the_speakers_bank_and_raw_offsets():
    from cb_nlp.normalize import sample_speeches as ss

    by = "Speech by Ms A B, Member of the Executive Board of the European Central Bank"
    assert ss.speech_bank(by + ", at a conference hosted by the Bank of England, 1 May 2020.") == (
        "ecb"
    )
    host = "Speech by Mr C D, Governor of the Bank of Spain, at the Federal Reserve Bank of X."
    assert ss.speech_bank(host) is None
    assert (
        ss.speech_bank("Interview with Mr E F, Governor of the Bank of Japan, in Nikkei.") is None
    )
    assert ss.speech_bank(None) is None

    body = (
        "Inflation  in  the  euro  area  has  fallen  steadily  over  the  past  year  and  a  half."
        " Growth  remains  weak  and  the  labour  market  has  begun  to  soften  a  little."
    )
    text = f"## A B: Title\n\n{by}, Frankfurt, 1 May 2020.\n\n* * *\n\n{body}\n\n- 1 See Smith."
    rows = []
    for k, bank in enumerate(["Bank of Canada", "European Central Bank"]):
        for year in (2016, 2019, 2022, 2025):
            rows.append(
                {
                    "speech_id": f"r{year}{k}",
                    "date": pd.Timestamp(year, 3, 1),
                    "title": "Title",
                    "description": f"Speech by Mr X, Governor of the {bank}, at Y, 1 March {year}.",
                    "text": text.replace("2020", str(year)),
                    "duplicate_text": False,
                    "date_suspect": False,
                }
            )
    speeches = pd.DataFrame(rows)
    out = ss.draw(speeches, first_item=100)
    assert out["item"].tolist() == [100, 101, 102, 103]
    assert out["bank"].value_counts().to_dict() == {"boc": 2, "ecb": 2}
    assert out["segment_id"].is_unique and (out[ss.sample.LABELS] == "").all().all()
    raw = dict(zip("bis_" + speeches["speech_id"], speeches["text"], strict=True))
    for r in out.itertuples():
        src = raw[r.segment_id.rsplit("_p", 1)[0]]
        assert " ".join(src[r.char_start : r.char_end].split()) == r.text
        assert "  " not in r.text and "See Smith" not in r.text and "Speech by" not in r.text
    assert out["segment_id"].tolist() == ss.draw(speeches, 100)["segment_id"].tolist()
