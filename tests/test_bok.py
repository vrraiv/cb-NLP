"""Bank of Korea parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import bok
from cb_nlp.ingest.banks.base import DocRef, Meeting, Store


def _row(d: str, title: str, ntt: str, board: str = "E0000627") -> str:
    return f"""
        <li class="bbsRowCls"><span class="i"><span class="t1">Monetary Policy Decisions</span></span>
        <span class="dataInfo"><span class="hits">12</span><span class="date">{d}</span></span>
        <div class="set"><a href="/eng/bbs/{board}/view.do?nttId={ntt}&searchCnd=1&pageIndex=1&menuNo=400022" class="title">
            {title}
        </a></div></li>"""


def _listing(*rows: str, total: int = 319) -> str:
    return (
        f'<div class="sh-BxSet"><p class="count-total">Total : <strong>{total:,}</strong></p></div>'
        f'<div class="bd-line"><ul>{"".join(rows)}</ul></div>'
    )


DEC_LIST = _listing(
    _row("2024.08.22", "★Monetary Policy Decision &amp; Opening Remarks to the Press Conference(August 22,2024)", "10086572"),
    _row("2024.12.04", "Market Stabilization Measures for Financial and FX Markets", "10088407"),
    _row("2022.05.26", "★ Monetary Policy Decision(May 26, 2022)", "10070767"),
    _row("2020.03.16", "★ Bank of Korea announces 50bp Base Rate cut and measures to stabilize economic and financial conditions", "10057024"),
    _row("2020.01.17", "★ Monetary Policy Decision(Jan 17, 2020)", "10056081"),
    _row("2016.12.29", "Monetary Policy Direction for 2017", "224889"),
    _row("2015.05.15", "★ Monetary Policy Decisioin(May 15, 2015)", "209266"),
)  # fmt: skip


def _page(body: str) -> bytes:
    return f'<html><body><div class="bd-view">x</div><div class="dbdata">{body}</div></body></html>'.encode()


def _ref(sub: str, d: date = date(2024, 8, 22), title: str = "T") -> DocRef:
    return DocRef("bok", "statement", sub, d, "https://x", "html", d, title)


# --------------------------------------------------------------------------------------------
# listing and titles
# --------------------------------------------------------------------------------------------


def test_parse_list_rows_and_total():
    rows = bok.parse_list(DEC_LIST)
    assert bok.parse_total(DEC_LIST) == 319
    assert [(r.date, r.ntt, r.board) for r in rows][:2] == [
        (date(2024, 8, 22), "10086572", "E0000627"),
        (date(2024, 12, 4), "10088407", "E0000627"),
    ]
    assert rows[0].title.startswith("Monetary Policy Decision & Opening Remarks")  # star stripped


def test_decision_titles_and_exclusions():
    titles = {r.ntt: r.title for r in bok.parse_list(DEC_LIST)}
    kept = {n for n, t in titles.items() if bok.is_decision_title(t)}
    # the bank's "Decisioin" typo and the 2020-03-16 emergency post are decisions
    assert kept == {"10086572", "10070767", "10057024", "10056081", "209266"}
    assert not bok.is_decision_title(
        "Monetary Policy Board's policy-setting meeting dates for 2026"
    )


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Monetary Policy Decision & Opening Remarks to the Press Conference(August 22,2024)", date(2024, 8, 22)),
        ("Monetary Policy Decision(Apr 9, 2020)", date(2020, 4, 9)),
        ("Monetary Policy Decisioin(May 15, 2015)", date(2015, 5, 15)),
        ("Opening Remarks to the Press Conference (July 16, 2026)", date(2026, 7, 16)),
        ("Bank of Korea announces 50bp Base Rate cut", None),
    ],
)  # fmt: skip
def test_title_date_mixed_formats(title, expected):
    assert bok.title_date(title) == expected


def test_minutes_title_maps_to_meeting_month():
    assert bok.minutes_month("Minutes of the Monetary Policy Board Meeting(October 2026)") == (
        2026,
        10,
    )
    assert bok.minutes_month("Minutes of the Monetary Policy Committee Meeting(June 2015)") == (
        2015,
        6,
    )
    assert bok.minutes_month("Monetary Policy Direction for 2017") is None


# --------------------------------------------------------------------------------------------
# meeting-dates page
# --------------------------------------------------------------------------------------------


def _cal_table(months: list[str], cells: list[str]) -> str:
    th = "".join(f"<th>{m}</th>" for m in months)
    td = "".join(f'<td><p style="text-align:center">{c}</p></td>' for c in cells)
    return f"<table><tr>{th}</tr><tr>{td}</tr></table>"


CAL = (
    "<h2>2026</h2>"
    + _cal_table(["Jan.", "Feb.", "Apr.", "May."], ["Jan.15 (Thu)", "Feb.26 (Thu)", "Apr.10 (Fri)", "May.28 (Thu)"])
    + "<h2>2020 2018</h2>"  # garbled headings: years come from position and weekdays
    + _cal_table(["Jan.", "Feb."], ["Jan.16 (Thu)", "Feb.25 (Tue)"])
)  # fmt: skip


def test_calendar_years_from_position_and_weekdays():
    notes: list[str] = []
    got = bok.parse_calendar(CAL, date(2026, 12, 5), notes)
    assert date(2026, 1, 15) in got and date(2025, 1, 16) in got and date(2025, 2, 25) in got
    assert len(got) == 6 and not notes


def test_calendar_rejects_inconsistent_weekday():
    bad = CAL + _cal_table(["Jan."], ["Jan.16 (Fri)"])
    notes: list[str] = []
    got = bok.parse_calendar(bad, date(2026, 12, 5), notes)
    assert len(got) == 6 and any("does not fit" in n for n in notes)


# --------------------------------------------------------------------------------------------
# bodies: stub, full decision, opening remarks, minutes
# --------------------------------------------------------------------------------------------

STUB = _page(
    "<p>The Monetary Policy Committee of the Bank of Korea decided today to leave the Base Rate "
    "unchanged at 2.00% for the intermeeting period.</p>"
)
FULL = _page(
    "<style>.x{color:red}</style>"
    "<p>Monetary Policy Decision</p><p>(Statement)</p>"
    "<p><span>The Monetary Policy Board of the Bank of Kor</span><span>ea decided today to raise the Base "
    "Rate by 25 basis points, from 3.00% to 3.25%.</span></p>"
    "<p>&nbsp;</p>"
    f"<p>{'The global economy has slowed. ' * 40}</p>"
    "<p>Opening Remarks to the Press Conference (November 24, 2022)</p>"
    "<p>Good afternoon. I will now explain the decision.<br><br>Inflation remains high.</p>"
    "<p>All the Board members supported the decision unanimously.</p>"
)
MINUTES = _page(
    "<p>The majority of members shared the view that it would be desirable to hold the Base Rate at 3.00%.</p>"
    "<p>(Monetary Policy Board Meeting on Novem</p><p>ber 26, 2020)</p>"
)


def test_stub_detection_and_subtype_warning():
    p = bok.parse(STUB, _ref("mp_decision_stub", date(2015, 1, 15)))
    assert p.text.startswith("The Monetary Policy Committee") and bok.is_stub(p.text)
    assert not p.warnings
    wrong = bok.parse(STUB, _ref("mp_decision"))  # a stub filed as a full decision is flagged
    assert any("stub" in w for w in wrong.warnings)


def test_decision_and_opening_remarks_split():
    stmt = bok.parse(FULL, _ref("mp_decision", date(2022, 11, 24), "Decision (November 24, 2022)"))
    rem = bok.parse(FULL, _ref("opening_remarks", date(2022, 11, 24)))
    assert stmt.text.startswith(
        "The Monetary Policy Board of the Bank of Korea decided"
    )  # spans joined, headings dropped
    assert "color:red" not in stmt.text and "Opening Remarks" not in stmt.text
    assert "Good afternoon" not in stmt.text and not stmt.warnings
    assert stmt.stated_dates == (date(2022, 11, 24),) * 2
    assert rem.text.startswith("Good afternoon.") and "Inflation remains high." in rem.text
    assert rem.text.count("\n\n") == 2  # <br><br> splits one <p> into two paragraphs
    assert rem.text.endswith("supported the decision unanimously.")
    assert "Bank of Korea decided" not in rem.text


def test_opening_remarks_missing_heading_is_an_error():
    with pytest.raises(ValueError):
        bok.parse(STUB, _ref("opening_remarks"))
    with pytest.raises(ValueError):
        bok.parse(b"<html>no body</html>", _ref("mp_decision"))


def test_minutes_vote_summary_states_meeting_date_despite_split_words():
    ref = DocRef("bok", "minutes", "minutes_vote_summary", date(2020, 11, 26), "https://x", "html")
    p = bok.parse(MINUTES, ref)
    assert p.stated_dates == (date(2020, 11, 26),) * 2
    assert p.text.startswith("The majority of members")
    ref2 = bok.parse(_page("<p>(Monetary Policy Board Meeting on August 22 , 2024)</p>"), ref)
    assert ref2.stated_dates == (date(2024, 8, 22),) * 2


# --------------------------------------------------------------------------------------------
# expected-empty rules
# --------------------------------------------------------------------------------------------


def _mtg(d: date) -> Meeting:
    return Meeting("bok", None, d, False, "x", d)


@pytest.mark.parametrize(
    "d, sub, reason",
    [
        (date(2020, 5, 28), "mp_decision", bok.ATTACHMENT_ONLY),
        (date(2020, 7, 16), "mp_decision", None),
        (date(2020, 5, 28), "mp_decision_stub", None),
        (date(2020, 7, 16), "mp_decision_stub", "full statement is in HTML; no stub"),
        (date(2022, 5, 26), "opening_remarks", "no opening remarks in the English HTML before 2022-07-13"),
        (date(2022, 7, 13), "opening_remarks", None),
        (date(2018, 2, 27), "minutes_vote_summary", f"{bok.ATTACHMENT_ONLY}: minutes post has no HTML body"),
        (date(2018, 4, 12), "minutes_vote_summary", None),
        (date(2026, 11, 26), "minutes_vote_summary", "minutes not yet released (usually 3-7 weeks after the meeting)"),
        (date(2026, 10, 22), "minutes_vote_summary", None),  # released 2026-11-10, 19 days later
    ],
)  # fmt: skip
def test_expected_empty(d, sub, reason):
    assert bok.expected_empty(_mtg(d), sub, date(2026, 12, 5)) == reason


# --------------------------------------------------------------------------------------------
# discovery, offline from saved calendar pages
# --------------------------------------------------------------------------------------------


def _year_table(cells: list[str]) -> str:
    """One table per year with two header/date row pairs, as on the page."""
    rows = ""
    for months, chunk in (
        (["Jan.", "Feb.", "Apr.", "May."], cells[:4]),
        (["Jul.", "Aug.", "Oct.", "Nov."], cells[4:]),
    ):
        rows += "<tr>" + "".join(f"<th>{m}</th>" for m in months) + "</tr>"
        rows += "<tr>" + "".join(f"<td><p>{c}</p></td>" for c in chunk) + "</tr>"
    return f"<table>{rows}</table>"


def test_discover_spine_refs_and_minutes_mapping(tmp_path):
    # real meeting-dates tables for 2022, 2021, 2020 (newest first, as on the page)
    cal = (
        _year_table(["Jan.14 (Fri)", "Feb.24 (Thu)", "Apr.14 (Thu)", "May.26 (Thu)",
                     "Jul.13 (Wed)", "Aug.25 (Thu)", "Oct.12 (Wed)", "Nov.24 (Thu)"])
        + _year_table(["Jan.15 (Fri)", "Feb.25 (Thu)", "Apr.15 (Thu)", "May.27 (Thu)",
                       "Jul.15 (Thu)", "Aug.26 (Thu)", "Oct.12 (Tue)", "Nov.25 (Thu)"])
        + _year_table(["Jan.17 (Fri)", "Feb.27 (Thu)", "Apr.9 (Thu)", "May.28 (Thu)",
                       "Jul.16 (Thu)", "Aug.27 (Thu)", "Oct.14 (Wed)", "Nov.26 (Thu)"])
    ).encode()  # fmt: skip
    dec = _listing(
        _row("2022.07.13", "★Monetary Policy Decision &amp; Opening Remarks to the Press Conference (July 13, 2022)", "3"),
        _row("2020.05.28", "★ Monetary Policy Decision(May 28, 2020)", "2"),
        _row("2020.03.16", "★ Bank of Korea announces 50bp Base Rate cut", "1"),
        _row("2020.01.17", "★ Monetary Policy Decision(Jan 17, 2020)", "0"),
    )  # fmt: skip
    mins = _listing(
        _row("2022.08.16", "Minutes of the Monetary Policy Board Meeting(July 2022)", "13", "E0001620"),
        _row("2020.04.14", "Minutes of the Monetary Policy Board Meeting(March 2020)", "11", "E0001620"),
        _row("2020.02.18", "Minutes of the Monetary Policy Board Meeting(January 2020)", "10", "E0001620"),
        _row("2019.01.15", "Minutes of the Monetary Policy Board Meeting(November 2018)", "9", "E0001620"),
    )  # fmt: skip
    (tmp_path / "bok" / "calendar").mkdir(parents=True)
    for name, html in (("decisions_01", dec), ("minutes_01", mins)):
        (tmp_path / "bok" / "calendar" / f"{name}.html").write_text(html, encoding="utf-8")
    (tmp_path / "bok" / "calendar" / "meeting_dates.html").write_bytes(cal)
    disc = bok.discover(Store(offline=True, root=tmp_path), date(2020, 1, 1), date(2022, 12, 31))
    by = {m.decision_date: m for m in disc.meetings}
    assert len(by) == 25  # 24 scheduled + the emergency cut; spine is not limited to posts found
    assert by[date(2020, 3, 16)].unscheduled and not by[date(2020, 1, 17)].unscheduled
    assert by[date(2020, 3, 16)].calendar_source == bok.ARCHIVE_URL
    assert by[date(2020, 1, 17)].calendar_source == bok.CALENDAR_URL
    assert any("2021-01-15: scheduled" in n and "no decision post" in n for n in disc.notes)
    refs = {(r.doc_subtype, r.meeting_date): r for r in disc.refs}
    assert set(refs) == {
        ("mp_decision_stub", date(2020, 1, 17)),
        ("mp_decision_stub", date(2020, 3, 16)),
        ("mp_decision_stub", date(2020, 5, 28)),
        ("mp_decision", date(2022, 7, 13)),
        ("opening_remarks", date(2022, 7, 13)),
        ("minutes_vote_summary", date(2020, 1, 17)),
        ("minutes_vote_summary", date(2020, 3, 16)),  # titled by month: March -> the only March meeting
        ("minutes_vote_summary", date(2022, 7, 13)),
    }  # fmt: skip
    assert (
        refs[("mp_decision", date(2022, 7, 13))].url
        == refs[("opening_remarks", date(2022, 7, 13))].url
    )
    assert refs[("minutes_vote_summary", date(2022, 7, 13))].release_date == date(2022, 8, 16)
    assert refs[("minutes_vote_summary", date(2022, 7, 13))].url.endswith("nttId=13&menuNo=400021")
