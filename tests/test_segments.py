"""Sentence table: boundaries, offsets, segment types, roles."""

from datetime import date

import pandas as pd

from cb_nlp.normalize import roles, segments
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


_BOC_BODY = "The Bank of Canada today held its target for the overnight rate at 5 per cent."
_BOC_TRAILER = (
    "The next scheduled date for announcing the overnight rate target is June 1, 2022. "
    "The Bank will publish its next full outlook for the economy and inflation, including "
    "risks to the projection, in the MPR at the same time.\n\n"
    "12 A market notice providing operational details will appear on the web site today."
)


def _boc(text, **kw):
    kw = {"doc_id": "boc_fad_press_release_20220413", "bank": "boc"} | kw
    return _doc(doc_type="statement", doc_subtype="fad_press_release", text=text, **kw)


def test_boc_information_note_makes_the_rest_of_the_statement_admin():
    for note in ("Information note", "Information note:", "Information notes"):
        doc = _boc(f"{_BOC_BODY}\n\n{note}\n\n{_BOC_TRAILER}")
        seg, _ = build(pd.DataFrame([doc]), pd.DataFrame({"doc_id": [], "turn_idx": []}))
        assert seg["seg_type"].tolist() == ["text", "admin", "admin", "admin", "admin"]
        assert seg["labelable"].tolist() == [True, False, False, False, False]
        assert seg["text"].tolist()[1] == note
        # Offsets are those of the sentence-by-sentence rules: the paragraph number is dropped.
        assert seg["text"].tolist()[-1].startswith("A market notice")
        assert all(
            doc["text"][a:b] == t
            for a, b, t in zip(seg["char_start"], seg["char_end"], seg["text"], strict=True)
        )


def test_boc_information_note_rule_is_for_boc_and_needs_the_line_alone():
    text = f"{_BOC_BODY}\n\nInformation note\n\n{_BOC_TRAILER}"
    plain = [seg_type(s, False) for s in _split(_BOC_TRAILER)]
    assert plain == ["admin", "text", "text"]
    # Another bank: each sentence is still judged on its own.
    other = segment_document(_doc(text=text))
    assert [r["seg_type"] for r in other] == ["text", "admin", *plain]
    # Same segments either way; only the type differs.
    boc = segment_document(_boc(text))
    assert [(r["char_start"], r["char_end"]) for r in boc] == [
        (r["char_start"], r["char_end"]) for r in other
    ]
    # A mention inside a sentence does not open the trailer.
    prose = (
        "Information note 3 explains the change in the timing of announcements in detail.\n\n"
        "Inflation is expected to return to the 2 per cent target by the end of next year."
    )
    assert [r["seg_type"] for r in segment_document(_boc(prose))] == ["admin", "text"]


def test_boc_information_note_block_runs_to_the_end_of_the_statement():
    text = (
        f"{_BOC_BODY}\n\nInformation note\n\n{_BOC_TRAILER}\n\nFootnotes\n\n"
        "1. Effective January 30, the deposit rate will be set at 5 basis points below the "
        "policy interest rate.\n\nBank of Canada announces an adjustment to the deposit rate\n\n"
        "The intent of this change is to improve the circulation of settlement balances."
    )
    rows = segment_document(_boc(text))
    assert [r["seg_type"] for r in rows] == [
        "text", *["admin"] * 8,
    ]  # fmt: skip
    assert not any(r["seg_type"] == "heading" for r in rows)


def test_person_and_post_lines_are_attendance():
    for line in (
        "Dr. Manuel Ramos Francia, Subgobernador.",
        "• Irene Espinosa Cantellano, Subgobernadora.",
        "Rogelio Eduardo Ramírez de la O, Secretario de Hacienda y Crédito Público.",
    ):
        assert segments.seg_type(line, whole_paragraph=True) == "attendance", line
    prose = "El Gobernador señaló que la inflación ha disminuido en los últimos meses."
    assert segments.seg_type(prose, whole_paragraph=True) == "text"


def test_boe_special_minutes_split():
    head = "Minutes of the special Monetary Policy Committee meeting ending on 10 March 2020"
    assert segments._boe_split(f"{head} Publication date. " + "x" * 400 + f" {head} 2") == 0
    both = f"{head} " + "x" * 300 + " Monetary Policy Summary " + "y" * 400 + f" {head} 1 z"
    assert both[segments._boe_split(both) :].startswith(head) and segments._boe_split(both) > 700


def _banxico(text, **kw):
    kw = {"doc_id": "banxico_minutes_20160811", "bank": "banxico", "doc_subtype": "minutes"} | kw
    return _doc(text=text, language="es", **kw)


_BX_PROSE = "La actividad económica continuó expandiéndose a un ritmo moderado en el trimestre."


def test_banxico_caption_remnants_are_not_prose():
    remnants = [
        "Variaciones porcentuales trimestrales, a. e.",
        "contributions in percentage points, s. a.",
        "Nota: Las áreas sombreadas corresponden a cifras observadas.",
        "Source: INEGI for observed figures and Banco de México for forecasts.",
        "de Mercado Laboral (U-NAIRU) Puntos porcentuales",
    ]
    rows = segment_document(_banxico("\n\n".join([_BX_PROSE, *remnants, _BX_PROSE])))
    assert [r["seg_type"] for r in rows] == ["text", *["caption"] * 5, "text"]
    # The same lines in another bank's document are left to the general rules.
    other = segment_document(_doc(text=f"{_BX_PROSE}\n\n{remnants[2]}"))
    assert [r["seg_type"] for r in other] == ["text", "text"]
    # A sentence that mentions a unit is prose.
    prose = (
        "La inflación subyacente anual aumentó de 3.10 a 3.29 por ciento en el periodo referido."
    )
    assert [r["seg_type"] for r in segment_document(_banxico(prose))] == ["text"]


def test_banxico_letter_spaced_tables_titles_and_section_headings():
    spaced = "S e r v ic e s H o u s in g E d u c a tio n ( tu itio n s ) O th e r s e r v ic e s"
    garbled = "E n e r g éy taicn od s g yo Tv ea r nifma se An tu- ta . up toh ro Gr ioz eb die pr"
    parts = [
        "Minuta número 45 Reunión de la Junta de Gobierno del Banco de México, con motivo de la",
        "decisión de política monetaria anunciada el 11 de agosto de 2016",
        "1.1 Lugar: Reunión celebrada por enlaces virtuales.",
        "2.2. Política monetaria y mercados financieros internacionales",
        _BX_PROSE,
        spaced,
        garbled,
        "Lo anterior en un entorno de fortaleza en cuanto al crecimiento de la productividad.",
    ]
    rows = segment_document(_banxico("\n\n".join(parts)))
    kinds = [(r["seg_type"], r["text"][:12]) for r in rows]
    assert [k for k, _ in kinds if k == "text"] == ["text", "text"]
    by_text = {r["text"]: r for r in rows}
    assert by_text[spaced]["seg_type"] == by_text[garbled]["seg_type"] == "table"
    assert (
        by_text["Política monetaria y mercados financieros internacionales"]["seg_type"]
        == "heading"
    )
    assert (
        by_text[_BX_PROSE]["heading"] == "Política monetaria y mercados financieros internacionales"
    )
    assert by_text["1.1 Lugar: Reunión celebrada por enlaces virtuales."]["seg_type"] == "admin"
    assert rows[0]["seg_type"] == rows[1]["seg_type"] == "heading"


def test_banxico_footnotes_name_lines_and_table_rows():
    parts = [
        _BX_PROSE,
        "3/ Ver Nota Metodológica sobre el proceso de ajuste estacional.",
        "Jonathan Ernest Heath-Constable, Deputy Governor.",
        "• Eduardo Magallón, Alternate Secretary of the Governing Board.",
        "Energy products 1st fortnight April 2021 May 2021 June 2021 6.08 5.89 6.02",
        "S",
    ]
    rows = segment_document(_banxico("\n\n".join(parts)))
    assert [r["seg_type"] for r in rows] == [
        "text", "caption", "attendance", "attendance", "table", "fragment",
    ]  # fmt: skip
    # The document title is a heading but is not carried as the section heading.
    title = "Minuta número 45 Reunión de la Junta de Gobierno del Banco de México, con motivo de la"
    rows = segment_document(_banxico(f"{title}\n\n{_BX_PROSE}"))
    assert rows[0]["seg_type"] == "heading" and rows[1]["heading"] == ""


_PROSE = "Economic activity expanded at a moderate pace over the quarter as a whole."


def test_rbi_endnotes_after_the_press_release_line_are_footnotes():
    text = (
        f"{_PROSE}\n\n(Puneet Pancholy) Chief General Manager\n\nPress Release: 2025-2026/62\n\n"
        "PMI manufacturing Future Output Index in March 2025 was placed at 64.4 in the survey."
    )
    doc = _doc(
        text=text,
        bank="rbi",
        doc_subtype="policy_statement",
        doc_id="rbi_policy_statement_20250409",
    )
    assert [r["seg_type"] for r in segment_document(doc)] == ["text", "admin", "admin", "footnote"]
    # The same line in another bank's document opens nothing.
    assert [r["seg_type"] for r in segment_document(_doc(text=text))][-1] == "text"


def test_boj_minutes_attachment_is_an_annex():
    text = (
        f"{_PROSE}\n\nAttachment March 19, 2024 Bank of Japan Statement on Monetary Policy\n\n"
        f"{_PROSE}\n\nA Table Heading"
    )
    minutes = _doc(text=text, bank="boj", doc_subtype="minutes", doc_id="boj_minutes_20240319")
    kinds = [r["seg_type"] for r in segment_document(minutes)]
    assert kinds[0] == "text" and kinds[2] == "annex" and kinds[3] == "heading"
    statement = _doc(
        text=text, bank="boj", doc_subtype="mp_statement", doc_id="boj_mp_statement_20240319"
    )
    assert [r["seg_type"] for r in segment_document(statement)][2] == "text"


def test_closing_lines_and_lists_of_those_present():
    for line in (
        (
            "The President of the ECB will comment on the considerations underlying these decisions "
            "at a press conference starting at 14:30 CET today."
        ),
        (
            "More detailed information on the monetary policy decision can be found in the "
            "introductory remarks of the Governing Board."
        ),
        "The meeting adjourned at 10:10 a.m. on March 20, 2024.",
        (
            "By notation vote completed on April 9, 2024, the Committee unanimously approved the "
            "minutes of the Committee meeting held on March 19-20, 2024."
        ),
        "New forecasts have not been prepared for this monetary policy meeting.",
    ):
        assert seg_type(line, whole_paragraph=False) == "admin", line
    note = (
        "* Members not holding a voting right in March 2024 under Article 10.2 of the ESCB Statute."
    )
    assert seg_type(note, whole_paragraph=True) == "footnote"

    def kind(bank, line):
        doc = _doc(
            text=f"{_PROSE}\n\n{line}",
            bank=bank,
            doc_subtype="minutes",
            doc_id=f"{bank}_minutes_20200101",
        )
        return segment_document(doc)[-1]["seg_type"]

    present = "Sam Beckett was present as the Treasury representative."
    assert kind("boe", present) == "attendance"
    names = (
        "Mr. SUZUKI Hitoshi Mr. KATAOKA Goushi Mr. ADACHI Seiji Mr. NAKAMURA Toyoaki "
        "Mr. NOGUCHI Asahi Ms. NAKAGAWA Junko [Others present]"
    )
    assert kind("boj", names) == "attendance"
    assert (
        kind("boj", "Mr. KATAOKA Goushi dissented, considering that further easing was needed.")
        == "text"
    )


def test_missing_rba_minutes_release_date_is_inferred_from_the_meeting_date():
    docs = pd.DataFrame(
        [
            _doc(doc_id="rba_minutes_20240806", meeting_id="rba_20240806", bank="rba",
                 doc_subtype="minutes", release_date=None),
            _doc(doc_id="rba_minutes_20240924", meeting_id="rba_20240924", bank="rba",
                 doc_subtype="minutes", release_date=date(2024, 10, 8)),
            _doc(release_date=None),
        ]
    )  # fmt: skip
    dr = roles.doc_roles(docs)
    assert dr["release_date"].tolist() == [date(2024, 8, 20), date(2024, 10, 8), None]
    assert dr["release_date_inferred"].tolist() == [True, False, False]
    seg, _ = build(docs, pd.DataFrame(columns=["doc_id", "turn_idx"]))
    assert set(seg.loc[seg["doc_id"] == "rba_minutes_20240806", "release_date"]) == {
        date(2024, 8, 20)
    }
