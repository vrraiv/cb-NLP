"""RBI listing, classification and transcript parsers on small inline samples."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import rbi
from cb_nlp.ingest.banks.base import DocRef, Meeting

FORM = """
<form method="post" action="./Annualpolicy.aspx" id="form1">
<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="/wEPabc+/=" />
<input type="hidden" name="__VIEWSTATEGENERATOR" id="__VIEWSTATEGENERATOR" value="D4245D6D" />
<input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="/wEdAAs9Gu+x" />
<input type="hidden" name="hdnYear" id="hdnYear" />
</form>
<div id="treeYear"><ul><li><a class="year_tree" href="#" id="2027" onclick='GetYear("2027")'>2026-2027</a></li>
<li><a class="year_tree" href="#" id="2026" onclick='GetYear("2026")'>2025-2026</a></li></ul></div>
"""


def test_postback_echoes_hidden_fields_and_sets_year():
    body = rbi.build_postback(FORM, 2016)
    assert body == {
        "__VIEWSTATE": "/wEPabc+/=",
        "__VIEWSTATEGENERATOR": "D4245D6D",
        "__EVENTVALIDATION": "/wEdAAs9Gu+x",
        "hdnYear": "2016",
    }


def test_postback_missing_field_is_an_error():
    with pytest.raises(ValueError, match="__EVENTVALIDATION"):
        rbi.build_postback(FORM.replace("__EVENTVALIDATION", "x"), 2016)


def test_tree_years_gives_current_fiscal_year_as_max():
    assert max(rbi.tree_years(FORM)) == 2027


@pytest.mark.parametrize(
    "d,fy",
    [
        (date(2015, 1, 15), 2015),  # Jan-Mar 2015 is FY2014-15
        (date(2015, 3, 31), 2015),
        (date(2015, 4, 1), 2016),
        (date(2016, 10, 4), 2017),
        (date(2020, 3, 27), 2020),
        (date(2026, 12, 4), 2027),
    ],
)
def test_fiscal_year_key(d, fy):
    assert rbi.fy_end_year(d) == fy
    lo, hi = rbi.fy_span(fy)
    assert lo <= d <= hi


def test_fiscal_year_span_and_label():
    assert rbi.fy_span(2016) == (date(2015, 4, 1), date(2016, 3, 31))
    assert rbi.fy_label(2016) == "2015-16"


# The Oct 04 2016 block as served: unclosed rows, label text outside the links, bare TDs.
BLOCK_2016 = (
    '<tr><td class="tableheader"><b>Oct 04, 2016</b></td></tr><tr><td class="tableheader">'
    "<b>Fourth Bi-monthly Policy Statement for the year 2016-17</b></td></tr><tr><td>"
    '<table class="tablebg"><TD></TD> <TD colSpan="2"><a href="https://rbidocs.rbi.org.in/x.mp3">'
    "Audio Recording of RBI Press Conference</a></TD> </TR><TD></TD> <TD colSpan='2'>"
    "Statement on Developmental and Regulatory Policies <BR> <DIR> <li>"
    '<a href="https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=38225">Full Document</a>'
    "</li> </DIR><TR> <TD></TD> <TD colSpan='2'> Resolution of the Monetary Policy Committee (MPC), "
    "Reserve Bank of India <BR> <DIR> <li>"
    '<a href="BS_PressReleaseDisplay.aspx?prid=38224">Full Document</a></li> </DIR></TD> </TR>'
    '</table></td></tr><tr><td class="tableheader"><b>Aug 11, 2016</b></td></tr>'
    '<tr><td class="tableheader"><b>Third Bi-monthly Policy Statement for the year 2016-17</b></td>'
    "</tr><tr><td><table><TR><TD><a "
    'href="https://www.rbi.org.in/Scripts/bs_viewcontent.aspx?Id=3236">Edited Transcript of '
    "Reserve Bank of India’s Post Policy Conference Call with Researchers and Analysts</a>"
    '</TD></TR></table></td></tr><div class="grid_1 archives alpha"><a href="BS_PressReleaseDisplay.aspx?prid=1">x</a>'
)


def test_blocks_survive_malformed_rows_and_ignore_sidebar():
    blks = rbi.parse_blocks(BLOCK_2016)
    assert [b.day for b in blks] == [date(2016, 10, 4), date(2016, 8, 11)]
    first = blks[0]
    assert [(link.kind, link.ident) for link in first.links] == [("pr", 38225), ("pr", 38224)]
    assert (
        first.links[1].url
        == "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=38224"
    )
    assert rbi.is_decision_block(first)
    assert not rbi.is_decision_block(blks[1])  # transcript-only block
    assert [link.ident for link in blks[1].links] == [3236]  # sidebar link after the table is cut


def test_check_listing_fy_catches_a_postback_that_returned_another_year():
    assert rbi.check_listing_fy(BLOCK_2016, 2017) == []
    assert "outside FY2015-16" in rbi.check_listing_fy(BLOCK_2016, 2016)[0]


@pytest.mark.parametrize(
    "href,expect",
    [
        ("BS_PressReleaseDisplay.aspx?prid=36124", ("pr", 36124)),
        ("http://rbi.org.in/scripts/bs_viewcontent.aspx?Id=2965", ("vc", 2965)),
        ("https://rbi.org.in/Scripts/BS_SpeechesView.aspx?Id=1583", ("sp", 1583)),
        ("https://rbidocs.rbi.org.in/rdocs/content/Mp3/x.mp3", None),
        ("PublicationsView.aspx?id=16691", None),
    ],
)
def test_canonical_link(href, expect):
    got = rbi.canonical_link(href)
    assert (got[0], got[1]) == expect if expect else got is None


@pytest.mark.parametrize(
    "title,subtype",
    [
        # "Full Document" links are classified by what the page says it is
        (
            (
                "Fourth Bi-monthly Monetary Policy Statement, 2016-17 Resolution of the Monetary "
                "Policy Committee (MPC), Reserve Bank of India"
            ),
            "mpc_resolution",
        ),
        (
            (
                "Monetary Policy Statement, 2022-23 Resolution of the Monetary Policy Committee "
                "(MPC) May 2 and 4, 2022"
            ),
            "mpc_resolution",
        ),
        (
            "Statement on Developmental and Regulatory Policies Reserve Bank of India",
            "dev_reg_statement",
        ),
        ("Sixth Bi-monthly Monetary Policy Statement, 2015-16", "policy_statement"),
        ("Statement by Dr. Raghuram G Rajan, Governor, on Monetary Policy", "policy_statement"),
        ("Governor’s Statement: December 08, 2021", "policy_statement"),
        (
            "Statement by Governor - Sixth Bi-monthly Monetary Policy Press Conference for 2018-19",
            "policy_statement",
        ),
        # not subtypes
        (
            (
                "Meeting of the Monetary Policy Committee for the Sixth Bi-monthly Monetary Policy "
                "Statement, 2018-19"
            ),
            None,
        ),
        ("Governor’s Statement on Framework for Resolution of Stressed Assets", None),
        ("MPC Press Conference - Governor’s Opening Remarks", None),
        ("Governor’s Opening Statement to the Post-Policy Press Conference, August 9, 2016", None),
        ("Transcript of Governor’s statement at the Press Conference", None),
        ("RBI Withdraws the Incremental CRR", None),
        ("Minutes of the Monetary Policy Committee Meeting, October 5 to 7, 2026", None),
    ],
)
def test_classify_title(title, subtype):
    assert rbi.classify_title(title) == subtype


@pytest.mark.parametrize(
    "text,expect",
    [
        (
            "Minutes of the Monetary Policy Committee Meeting October 3-4, 2016",
            ((2016, 10, 3), (2016, 10, 4)),
        ),
        (
            "Minutes of the Monetary Policy Committee Meeting July 30-August 1, 2018",
            ((2018, 7, 30), (2018, 8, 1)),
        ),
        ("Meeting, June 3, 4 and 6, 2019", ((2019, 6, 3), (2019, 6, 6))),
        ("Meeting February 4 to 6, 2020", ((2020, 2, 4), (2020, 2, 6))),
        ("Meeting, May 2 and 4, 2022", ((2022, 5, 2), (2022, 5, 4))),
        ("Meeting, September 29, 30 and October 1, 2025", ((2025, 9, 29), (2025, 10, 1))),
        ("Meeting March 24, 26 and 27, 2020", ((2020, 3, 24), (2020, 3, 27))),
        ("Meeting, October 1, 3 and 4, 2019", ((2019, 10, 1), (2019, 10, 4))),
        (
            "Resolution of the Monetary Policy Committee (MPC) December 2 to 4, 2026",
            ((2026, 12, 2), (2026, 12, 4)),
        ),
        ("Press Conference: February 05, 2021", ((2021, 2, 5), (2021, 2, 5))),
        (
            "Post-Monetary Policy Press Conference: October 7, 2026 (Wednesday)",
            ((2026, 10, 7), (2026, 10, 7)),
        ),
    ],
)
def test_parse_meeting_days(text, expect):
    assert rbi.parse_meeting_days(text) == (date(*expect[0]), date(*expect[1]))


def test_parse_meeting_days_none_without_a_date():
    assert (
        rbi.parse_meeting_days("Edited Transcript of Post Policy Conference Call with Media")
        is None
    )
    assert rbi.parse_meeting_days("Bi-monthly Monetary Policy Statement, 2026-2027") is None


def test_minutes_map_to_meeting_by_title_not_release_date():
    # Mar 2020 minutes were released on 13 Apr 2020, after the FY changed; the title says Mar 27.
    label = "Minutes of the Monetary Policy Committee Meeting March 24, 26 and 27, 2020"
    assert rbi.parse_meeting_days(label)[1] == date(2020, 3, 27)
    decisions = {date(2020, 3, 27): "x", date(2020, 2, 6): "y"}
    assert date(2020, 4, 13) not in decisions and rbi.parse_meeting_days(label)[1] in decisions


def test_transcript_mapping_by_title_date_then_group_title():
    decisions = {
        date(2016, 2, 2): "Sixth Bi-monthly Policy Statement for the year 2015-16",
        date(2015, 12, 1): "Fifth Bi-monthly Policy Statement for the year 2015-16",
        date(2022, 9, 30): "Bi-monthly Monetary Policy Statement, 2022-2023",
    }
    # dated title: released Oct 4, decision Sep 30
    lab = "Edited Transcript of Press Conference: September 30, 2022"
    got = rbi.map_transcript(
        lab, date(2022, 10, 4), "Bi-monthly Monetary Policy Statement, 2022-2023", decisions
    )
    assert got == (date(2022, 9, 30), "title date")
    # undated title: same group title, latest decision on or before the block date
    lab = "Edited Transcript of Reserve Bank of India's Post Policy Conference Call with Media"
    title = "Sixth Bi-monthly Policy Statement for the year 2015-16"
    assert rbi.map_transcript(lab, date(2016, 2, 3), title, decisions) == (
        date(2016, 2, 2),
        "group title",
    )
    # a block with no matching decision close enough stays unmapped
    assert rbi.map_transcript(lab, date(2017, 1, 1), "Other", decisions)[0] is None


def test_transcript_subtype_from_label():
    assert rbi.transcript_subtype(
        "Edited Transcript of ... Call with Researchers and Analysts"
    ) == ("analyst_call_transcript")
    assert rbi.transcript_subtype(
        "Edited Transcript of ... Post Policy Conference Call with Media"
    ) == ("pressconf_transcript")
    assert rbi.transcript_subtype(
        "Edited Transcript of ... Monetary Policy Press Conference: x"
    ) == ("pressconf_transcript")


# --- transcripts -------------------------------------------------------------------------

TABLE_LAYOUT = """
<html><body><table class="tablebg"><tr><td class="tableheader">( 64 kb )</td></tr>
<tr><th>Edited Transcript of Post Policy Conference Call with Media</th></tr>
<tr><td><table class="tablebg">
<tr><td colspan="2"><p class="head">Participants from RBI:<br/>Dr. Urjit R. Patel – Governor<br/>
 Mr. B. P. Kanungo – Deputy Governor<br/>Dr. Michael D. Patra – Executive Director</p>
 <p class="head">Moderator: Ms. Alpana Killawala – Principal Chief General Manager</p></td></tr>
<tr><td class="head">Moderator:</td><td>Good Day, Ladies and Gentlemen. Welcome.</td></tr>
<tr><td class="head">Dr. Urjit R. Patel:</td><td>Good afternoon. Let me begin.</td></tr>
<tr><td colspan="2">Second paragraph of the opening statement.</td></tr>
<tr><td class="head">BP Kanungo:</td><td>As has been said, several announcements.</td></tr>
<tr><td class="head">Anup Roy: Business Standard</td><td>Governor, a question on liquidity.</td></tr>
<tr><td class="head">Alpana Killawala:</td><td>Next question please.</td></tr>
<tr><td class="head">Vibha Patra: Mint</td><td>Is a rate cut coming?</td></tr>
<tr><td class="head">Dr. Michael Patra:</td><td>The data will tell.</td></tr>
</table></td></tr></table></body></html>
"""

SPAN_LAYOUT = """
<html><body><table class="tablebg"><tr><td class="tableheader">( 209 kb )</td></tr>
<tr><td class="tableheader"><b>Date : Oct 10, 2026</b></td></tr>
<tr><td class="tableheader"><b>Edited Transcript of the Post-Monetary Policy Press Conference</b></td></tr>
<tr><td><table class="td"><tr><td>
<p><a href="https://youtube.com/x"><img src="/Images/Video.png"/></a></p>
<p><span class="head">Participants from the Reserve Bank of India:</span><br/>
 Shri Sanjay Malhotra - Governor, Reserve Bank of India<br/>
 Shri Swaminathan J - Deputy Governor, Reserve Bank of India</p>
<p><span class="head">Moderator:</span><br/>Shri Brij Raj - Chief General Manager, Reserve Bank of India</p>
<p><span class="head">Brij Raj:</span><br/>Good afternoon, everyone. Welcome.</p>
<p>Sir, there are 26 participants from the media.</p>
<p><span class="head">Sanjay Malhotra:</span><br/>Yes, let's begin.</p>
<p><span class="head">Latha Venkatesh, CNBC TV18:</span><br/>Did you consider a 50-basis point hike?</p>
<p><span class="head">Sanjay Malhotra:</span><br/>We discuss all possibilities.</p>
<p>As regards the real rate, a recalibration thereof.</p>
<p><span class="head">Swaminathan J:</span><br/>Adding to that.</p>
</td></tr></table></td></tr></table></body></html>
"""


def _ref(sub, d=date(2026, 10, 7), dt="pressconf"):
    return DocRef("rbi", dt, sub, d, "u", "html", date(2026, 10, 10))


def test_table_layout_speaker_turns_and_roles():
    doc = rbi.parse(TABLE_LAYOUT.encode(), _ref("pressconf_transcript"))
    got = [(t.speaker, t.role) for t in doc.turns]
    assert got == [
        ("Moderator", "moderator"),
        ("Dr. Urjit R. Patel", "official"),
        ("BP Kanungo", "official"),  # header has "B. P. Kanungo"
        ("Anup Roy: Business Standard", "journalist"),
        ("Alpana Killawala", "moderator"),  # named only in the header's Moderator line
        ("Vibha Patra: Mint", "journalist"),  # same surname as ED Patra, different first name
        ("Dr. Michael Patra", "official"),
    ]
    # the single-cell row continues the Governor's turn rather than starting a new one
    assert (
        doc.turns[1].text
        == "Good afternoon. Let me begin.\n\nSecond paragraph of the opening statement."
    )
    assert doc.text.startswith("Moderator: Good Day")
    assert "Participants from RBI" not in doc.text
    assert doc.title.startswith("Edited Transcript")


def test_span_layout_speaker_turns_roles_and_release_date():
    doc = rbi.parse(SPAN_LAYOUT.encode(), _ref("pressconf_transcript"))
    got = [(t.speaker, t.role) for t in doc.turns]
    assert got == [
        ("Brij Raj", "moderator"),
        ("Sanjay Malhotra", "official"),
        ("Latha Venkatesh, CNBC TV18", "journalist"),
        ("Sanjay Malhotra", "official"),
        ("Swaminathan J", "official"),
    ]
    # an unlabelled paragraph continues the previous speaker (Brij Raj, then the Governor)
    assert (
        doc.turns[0].text
        == "Good afternoon, everyone. Welcome.\n\nSir, there are 26 participants from the media."
    )
    assert doc.turns[3].text.endswith("recalibration thereof.")
    assert doc.release_date == date(2026, 10, 10)


def test_name_key_matches_initials_and_titles():
    assert rbi.name_key("Shri. Shaktikanta Das") == rbi.name_key("Shaktikanta Das")
    assert rbi.name_key("B. P. Kanungo") == rbi.name_key("BP Kanungo")
    assert rbi.name_key("Mr. Jose J. Kattoor") == rbi.name_key("Jose Kattoor")
    assert rbi.name_key("Shri Swaminathan J") == ("s", "swaminathan")


# --- statements and minutes ---------------------------------------------------------------

STATEMENT = """
<html><body><table class="tablebg"><tr><td class="tableheader">( 270 kb )</td></tr>
<tr><td align="right" class="tableheader"><b> Date : Oct 04, 2016</b></td></tr>
<tr><td align="center" class="tableheader"><b>Fourth Bi-monthly Monetary Policy Statement, 2016-17
 Resolution of the Monetary Policy Committee (MPC), Reserve Bank of India</b></td></tr>
<tr class="tablecontent1"><td><table class="td"><tr><td><p>On the basis of an assessment, the MPC decided to:</p>
<p>reduce the policy repo rate by 25 basis points.</p><p class="head">Assessment</p><p>2. Global growth has slowed.</p>
</td></tr></table></td></tr></table></body></html>
"""

MINUTES = STATEMENT.replace("Oct 04, 2016", "Oct 18, 2016").replace(
    "Fourth Bi-monthly Monetary Policy Statement, 2016-17\n Resolution of the Monetary Policy "
    "Committee (MPC), Reserve Bank of India",
    "Minutes of the Monetary Policy Committee Meeting October 3-4, 2016",
)


def test_resolution_parse_release_and_title():
    ref = DocRef("rbi", "statement", "mpc_resolution", date(2016, 10, 4), "u", "html")
    doc = rbi.parse(STATEMENT.encode(), ref)
    assert doc.release_date == date(2016, 10, 4)
    assert doc.text == (
        "On the basis of an assessment, the MPC decided to:\n\nreduce the policy repo rate by 25 "
        "basis points.\n\nAssessment\n\n2. Global growth has slowed."
    )
    assert "Resolution of the Monetary Policy Committee" in doc.title


def test_minutes_parse_states_meeting_days_from_title():
    ref = DocRef("rbi", "minutes", "mpc_minutes", date(2016, 10, 4), "u", "html")
    doc = rbi.parse(MINUTES.encode(), ref)
    assert doc.stated_dates == (date(2016, 10, 3), date(2016, 10, 4))
    assert doc.release_date == date(2016, 10, 18)


# --- expected-empty rules ------------------------------------------------------------------

TODAY = date(2026, 12, 5)


def _m(d, unscheduled=False):
    return Meeting("rbi", None, d, unscheduled, "src")


def test_expected_empty_rules():
    ee = rbi.expected_empty
    # before the MPC
    assert ee(_m(date(2016, 8, 9)), "mpc_resolution", TODAY)
    assert ee(_m(date(2016, 8, 9)), "mpc_minutes", TODAY)
    assert ee(_m(date(2016, 8, 9)), "dev_reg_statement", TODAY)
    assert ee(_m(date(2016, 10, 4)), "mpc_resolution", TODAY) is None
    # no separate Governor's statement Oct 2016-Dec 2018
    assert ee(_m(date(2018, 12, 5)), "policy_statement", TODAY)
    assert ee(_m(date(2019, 2, 7)), "policy_statement", TODAY) is None
    assert ee(_m(date(2016, 8, 9)), "policy_statement", TODAY) is None
    # recency
    assert ee(_m(date(2026, 12, 4)), "mpc_minutes", TODAY)
    assert ee(_m(date(2026, 12, 4)), "pressconf_transcript", TODAY)
    assert ee(_m(date(2026, 10, 7)), "mpc_minutes", TODAY) is None
    # unscheduled meetings had no press conference, but 2015-03-04 had an analyst call
    assert ee(_m(date(2020, 5, 22), True), "pressconf_transcript", TODAY)
    assert ee(_m(date(2015, 3, 4), True), "analyst_call_transcript", TODAY) is None
    assert ee(_m(date(2015, 1, 15), True), "analyst_call_transcript", TODAY)
    # analyst-call windows
    assert ee(_m(date(2019, 6, 6)), "analyst_call_transcript", TODAY) is None
    assert ee(_m(date(2020, 2, 6)), "analyst_call_transcript", TODAY)
    assert ee(_m(date(2017, 6, 7)), "analyst_call_transcript", TODAY)


def test_spine_count_check_only_covers_complete_years():
    ms = [_m(date(2023, m, 8)) for m in (2, 4, 6, 8, 10)]
    out = rbi.spine_count_problems(ms, date(2015, 1, 1), date(2026, 12, 5))
    assert any("2023" in p for p in out)
    assert not rbi.spine_count_problems(ms, date(2023, 3, 1), date(2023, 12, 31))


PARAGRAPH_HEAD_LAYOUT = """
<html><body><table class="tablebg"><tr><td class="tableheader">( 140 kb )</td></tr>
<tr><th>Edited Transcript of Monetary Policy Press Conference: April 07, 2021</th></tr>
<tr><td><table class="td"><tr><td><p><a href="https://youtu.be/x"><img src="/Images/Video.png"/></a></p>
<p class="head">Participants from RBI:</p>
<p class="head">Shri Shaktikanta Das \u2013 Governor, Reserve Bank of India<br/>
 Shri M. K. Jain \u2013 Deputy Governor, Reserve Bank of India<br/>
 Shri Yogesh Dayal \u2013 Chief General Manager, Reserve Bank of India</p>
<p class="head">Yogesh Dayal (Moderator):</p>
<p>Hello, and welcome to this post policy press conference.</p>
<p class="head">Shaktikanta Das:</p><p>Yes. Go ahead, please.</p>
<p class="head">Ira Dugal (Bloomberg Quint):</p><p>Good morning. A question on bond purchases.</p>
<p>A second question on OMOs.</p>
<p><span class="head">Shaktikanta Das:</span></p><p>Thank you.</p>
</td></tr></table></td></tr></table></body></html>
"""


def test_paragraph_label_layout_header_names_and_empty_span_bodies():
    doc = rbi.parse(PARAGRAPH_HEAD_LAYOUT.encode(), _ref("pressconf_transcript"))
    assert [(t.speaker, t.role) for t in doc.turns] == [
        ("Yogesh Dayal (Moderator)", "moderator"),
        ("Shaktikanta Das", "official"),
        ("Ira Dugal (Bloomberg Quint)", "journalist"),
        ("Shaktikanta Das", "official"),
    ]
    assert (
        doc.turns[2].text
        == "Good morning. A question on bond purchases.\n\nA second question on OMOs."
    )
    assert not doc.warnings


def test_media_call_without_participants_header_uses_known_officials():
    html = """<html><body><table class="tablebg"><tr><th>Edited Transcript of Call with Media</th></tr>
    <tr><td><table class="tablebg">
    <tr><td class="head">Moderator:</td><td>Good Day.</td></tr>
    <tr><td class="head">Dr. Urjit R Patel:</td><td>Opening remarks.</td></tr>
    <tr><td class="head">Shri R. Gandhi:</td><td>On liquidity.</td></tr>
    <tr><td class="head">Latha:</td><td>A question.</td></tr></table></td></tr></table></body></html>"""
    doc = rbi.parse(html.encode(), _ref("pressconf_transcript"))
    assert [t.role for t in doc.turns] == ["moderator", "official", "official", "journalist"]


def test_unclosed_paragraphs_do_not_nest_into_each_other():
    html = (
        '<html><body><table class="tablebg"><tr><th>Edited Transcript of Press Conference</th></tr>'
        '<tr><td><table class="td"><tr><td>'
        '<p class="head">Participants From RBI:<br>Shri S. Das \u2013 Governor<br>'
        "Moderator: Shri Y. Dayal \u2013 Chief General Manager</p>"
        '<p><span class="head">Yogesh Dayal:</span><br>Welcome.'  # no </p>
        '<p><span class="head">Latha Venkatesh, CNBC:</span><br>A question.'
        '<p><span class="head">S. Das:</span><br>An answer.'
        "</td></tr></table></td></tr></table></body></html>"
    )
    doc = rbi.parse(html.encode(), _ref("pressconf_transcript"))
    assert [t.text for t in doc.turns] == ["Welcome.", "A question.", "An answer."]
    assert doc.text.count("A question.") == 1


def test_heading_set_as_a_span_between_paragraphs_is_kept():
    html = MINUTES.replace(
        '<p class="head">Assessment</p>',
        '<span class="head">\n Statement by Dr. Michael Debabrata Patra </span>',
    )
    ref = DocRef("rbi", "minutes", "mpc_minutes", date(2016, 10, 4), "u", "html")
    blocks = rbi.parse(html.encode(), ref).text.split("\n\n")
    assert blocks[-2:] == [
        "Statement by Dr. Michael Debabrata Patra",
        "2. Global growth has slowed.",
    ]
