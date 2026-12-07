"""Fed parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import fed
from cb_nlp.ingest.banks.base import Meeting

# ---- calendar labels ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label, year, expected",
    [
        ("January 27-28", 2026, (date(2026, 1, 27), date(2026, 1, 28), "regular")),
        ("March 17-18*", 2026, (date(2026, 3, 17), date(2026, 3, 18), "regular")),
        ("Jan/Feb 31-1", 2023, (date(2023, 1, 31), date(2023, 2, 1), "regular")),
        ("Apr/May 30-1", 2024, (date(2024, 4, 30), date(2024, 5, 1), "regular")),
        ("April/May 30-1 Meeting - 2019", 2019, (date(2019, 4, 30), date(2019, 5, 1), "regular")),
        ("Oct/Nov 31-1", 2017, (date(2017, 10, 31), date(2017, 11, 1), "regular")),
        ("August 22 (notation vote)", 2025, (date(2025, 8, 22), date(2025, 8, 22), "notation")),
        (
            "March 15 (unscheduled) Meeting - 2020",
            2020,
            (date(2020, 3, 15),) * 2 + ("unscheduled",),
        ),
        ("October 4 (unscheduled) - 2019", 2019, (date(2019, 10, 4),) * 2 + ("unscheduled",)),
        (
            "March 17-18 (cancelled) Meeting - 2020",
            2020,
            (date(2020, 3, 17), date(2020, 3, 18), "cancelled"),
        ),
        ("March 19 (notation vote) - 2020", 2020, (date(2020, 3, 19),) * 2 + ("notation",)),
        ("December 8-9*", 2026, (date(2026, 12, 8), date(2026, 12, 9), "regular")),
    ],
)
def test_parse_meeting_label(label, year, expected):
    assert fed.parse_meeting_label(label, year) == expected


def test_parse_meeting_label_rejects_garbage():
    with pytest.raises(ValueError):
        fed.parse_meeting_label("Press release", 2020)


CURRENT = """
<div class="panel panel-default">
 <div class="panel-heading"><h4><a id="1">2026 FOMC Meetings</a></h4></div>
 <div class="row fomc-meeting">
  <div class="fomc-meeting__month"><strong>January</strong></div>
  <div class="fomc-meeting__date">27-28</div>
  <div><strong>Statement:</strong><br>
    <a href="/monetarypolicy/files/monetary20260128a1.pdf">PDF</a> |
    <a href="/newsevents/pressreleases/monetary20260128a.htm">HTML</a><br>
    <a href="/newsevents/pressreleases/monetary20260128a1.htm">Implementation Note</a></div>
  <div><a href="/monetarypolicy/fomcpressconf20260128.htm">Press Conference</a><br>
    <a href="/newsevents/pressreleases/monetary20260128b.htm">Statement on Longer-Run Goals</a></div>
  <div class="fomc-meeting__minutes"><strong>Minutes:</strong><br>
    <a href="/monetarypolicy/files/fomcminutes20260128.pdf">PDF</a> |
    <a href="/monetarypolicy/fomcminutes20260128.htm">HTML</a><br> (Released February 18, 2026)</div>
 </div>
 <div class="fomc-meeting--shaded row fomc-meeting">
  <div class="fomc-meeting__month"><strong>December</strong></div>
  <div class="fomc-meeting__date">8-9*</div>
  <div></div><div></div><div class="fomc-meeting__minutes"></div>
 </div>
 <div class="row fomc-meeting">
  <div class="fomc-meeting__month"><strong>August</strong></div>
  <div class="fomc-meeting__date">22 (notation vote)</div>
  <div><a href="/newsevents/pressreleases/monetary20250822a.htm">Statement on Longer-Run Goals</a></div>
 </div>
</div>
"""

HISTORICAL = """
<div class="panel panel-default panel-padded">
 <h5 class="panel-heading panel-heading--shaded">Jan/Feb 31-1 Meeting - 2017</h5>
 <div class="row"><div>
   <p><a href="/newsevents/pressreleases/monetary20170201a.htm">Statement</a></p>
   <p><a href="/monetarypolicy/files/FOMC_LongerRunGoals_201701.pdf">Statement on Longer-Run Goals (PDF)</a></p>
 </div><div>
   <p>Minutes (Released February 22, 2017):<br>
      <a href="/monetarypolicy/fomcminutes20170201.htm">HTML</a> |
      <a href="/monetarypolicy/files/fomcminutes20170201.pdf">PDF</a></p>
   <p><a href="/monetarypolicy/files/FOMC20170201meeting.pdf">Transcript (2.19 MB PDF)</a></p>
 </div></div>
</div>
<div class="panel panel-default panel-padded">
 <h5 class="panel-heading panel-heading--shaded">March 2 (unscheduled) Meeting - 2020</h5>
 <div><p><a href="/newsevents/pressreleases/monetary20200303a.htm">Statement</a></p>
  <p><a href="/monetarypolicy/files/FOMC20200302confcall.pdf">Transcript (989 KB PDF)</a></p>
  <p><a href="https://www.federalreserve.gov/monetarypolicy/fomcpresconf20200303.htm">Press Conference</a></p></div>
</div>
"""


def test_parse_current_calendar():
    rows = fed.parse_current_calendar(CURRENT, fed.CURRENT_CALENDAR)
    assert [(r.start, r.end, r.kind) for r in rows] == [
        (date(2026, 1, 27), date(2026, 1, 28), "regular"),
        (date(2026, 12, 8), date(2026, 12, 9), "regular"),
        (date(2026, 8, 22), date(2026, 8, 22), "notation"),
    ]
    jan = rows[0]
    assert jan.statement_url.endswith("/newsevents/pressreleases/monetary20260128a.htm")
    assert jan.minutes_url.endswith("/monetarypolicy/fomcminutes20260128.htm")
    assert jan.minutes_release == date(2026, 2, 18)
    assert (
        jan.press_url == "https://www.federalreserve.gov/monetarypolicy/fomcpressconf20260128.htm"
    )
    assert rows[1].statement_url is None and rows[1].minutes_url is None
    # the longer-run-goals release in a notation-vote row is not a statement
    assert rows[2].statement_url is None


def test_parse_historical_calendar():
    rows = fed.parse_historical_calendar(HISTORICAL, fed.historical_url(2017))
    assert [(r.start, r.end, r.kind) for r in rows] == [
        (date(2017, 1, 31), date(2017, 2, 1), "regular"),
        (date(2020, 3, 2), date(2020, 3, 2), "unscheduled"),
    ]
    a, b = rows
    assert a.statement_url.endswith("monetary20170201a.htm")  # not the longer-run-goals PDF
    assert (
        a.minutes_release == date(2017, 2, 22) and a.press_url is None
    )  # meeting transcript != presser
    assert b.press_url == "https://www.federalreserve.gov/monetarypolicy/fomcpresconf20200303.htm"
    assert b.minutes_url is None


def test_find_transcript_pdf():
    html = '<a href="/videos.htm">v</a><a href="/mediacenter/files/FOMCpresconf20250129.pdf">T</a>'
    assert fed.find_transcript_pdf(html, "https://www.federalreserve.gov/x.htm") == (
        "https://www.federalreserve.gov/mediacenter/files/FOMCpresconf20250129.pdf"
    )
    assert fed.find_transcript_pdf("<a href='/other.pdf'>x</a>", "https://h/x") is None


# ---- expected-empty rules --------------------------------------------------------------------------


def _m(y, mo, d, start=None, unscheduled=False):
    dd = date(y, mo, d)
    return Meeting("fed", start or dd, dd, unscheduled, "src")


def test_expected_empty_rules():
    today = date(2026, 12, 4)
    assert fed.expected_empty(_m(2015, 1, 28), "transcript", today)  # quarterly era
    assert fed.expected_empty(_m(2018, 5, 2), "transcript", today)
    assert fed.expected_empty(_m(2018, 6, 13), "transcript", today) is None
    assert (
        fed.expected_empty(_m(2019, 1, 30), "transcript", today) is None
    )  # every meeting from 2019
    assert fed.expected_empty(_m(2026, 10, 28), "fomc_minutes", today) is None  # released Nov 18
    assert fed.expected_empty(_m(2026, 11, 25), "fomc_minutes", today)  # not yet due
    assert fed.expected_empty(_m(2020, 3, 2), "fomc_minutes", today)  # bundled
    assert fed.expected_empty(_m(2020, 3, 2), "fomc_statement", today) is None


# ---- statement -------------------------------------------------------------------------------------

STATEMENT = """<html><body><div id="article">
<div class="heading col-sm-8"><p class="article__time">March 03, 2020</p>
<h2>Federal Reserve issues FOMC statement</h2><p>For release at 10:00 a.m. EST</p><a>Share</a></div>
<div class="col-sm-4 hidden-sm"></div>
<div class="col-sm-8">
<p>The fundamentals remain strong.\ufffd The Committee decided to lower the range to 1 to 1\u20111/4 percent.</p>
<p>Voting for the action were A. B, Chair; and C. D.</p>
<p>For media inquiries, please email <a href="/cdn-cgi/l/email-protection">[email protected]</a> or call 202-452-2955.</p>
<p>Implementation Note issued March 3, 2020</p>
</div><div class="col-sm-4">&nbsp;</div></div></body></html>"""


def test_parse_statement_strips_boilerplate_and_normalises():
    p = fed.parse_statement(STATEMENT.encode("utf-8"))
    assert p.title == "Federal Reserve issues FOMC statement"
    assert p.release_date == date(2020, 3, 3)
    assert p.stated_dates == (date(2020, 3, 3), date(2020, 3, 3))
    paras = p.text.split("\n\n")
    assert len(paras) == 2
    assert "\ufffd" not in p.text and "1 to 1-1/4 percent" in p.text
    for junk in (
        "media inquiries",
        "Implementation Note",
        "For release",
        "Share",
        "[email protected]",
    ):
        assert junk not in p.text


# ---- minutes ---------------------------------------------------------------------------------------

MINUTES = """<html><body><div id="article">
<h3>Minutes of the Federal Open Market Committee</h3>
<p><strong>January 27\u201328, 2026 </strong><br/> A joint meeting was held on Tuesday.<a href="#fn1"><sup>1</sup></a><a name="f1"></a></p>
<p><strong>Annual Organizational Matters<a href="#fn2"><sup>2</sup></a></strong><br/> The agenda reported advices.</p>
<table><tr><td>Jerome H. Powell</td><td>Chair</td></tr></table>
<blockquote><p>"Effective January 29, the Desk is directed to:"</p><ul><li>Undertake operations.</li></ul></blockquote>
<center><p>_____________________________</p><p><strong>Joshua Gallin</strong><br/><strong>Secretary</strong></p></center>
<hr align="left" size="1" width="33%"/>
<p><a name="fn1"></a>1. The FOMC is referenced as the "Committee". <a href="#f1">Return to text</a></p>
</div></body></html>"""


def test_parse_minutes_cuts_footnotes_and_reads_stated_dates():
    p = fed.parse_minutes(MINUTES.encode("utf-8"))
    assert p.title == "Minutes of the Federal Open Market Committee"
    assert p.stated_dates == (date(2026, 1, 27), date(2026, 1, 28))
    blocks = p.text.split("\n\n")
    assert blocks[0].startswith("January 27") and blocks[1].startswith("A joint meeting")
    assert "Annual Organizational Matters" in blocks and "Jerome H. Powell, Chair" in blocks
    assert "Undertake operations." in blocks
    assert "Return to text" not in p.text and 'Committee".' not in p.text
    assert "____" not in p.text and blocks[-2:] == ["Joshua Gallin", "Secretary"]
    assert not p.warnings


@pytest.mark.parametrize(
    "line, expected",
    [
        ("January 27-28, 2015", (date(2015, 1, 27), date(2015, 1, 28))),
        ("January 31\u2013February 1, 2017", (date(2017, 1, 31), date(2017, 2, 1))),
        ("March 15, 2020", (date(2020, 3, 15), date(2020, 3, 15))),
        ("Minutes of the Federal Open Market Committee", None),
    ],
)
def test_parse_stated_dates(line, expected):
    assert fed.parse_stated_dates(line) == expected


# ---- transcript turns (lines in, so no PDF is needed) -----------------------------------------------

L, I = 72.0, 108.0  # left margin, paragraph indent
LINES = [
    (L, "March 18, 2015 Chair Yellen\u2019s Press Conference FINAL"),
    (186.5, "Transcript of Chair Yellen\u2019s FOMC Press Conference"),
    (262.0, "March 18, 2015"),
    (I, "CHAIR YELLEN. Good afternoon. The Committee reaffirmed the range for the"),
    (L, "federal funds rate and the longer-"),
    (L, "term outlook\u2014"),
    (L, "is stable."),
    (I, "Second paragraph of the opening statement."),
    (L, "Page 1 of 2"),
    (L, "March 18, 2015 Chair Yellen\u2019s Press Conference FINAL"),
    (L, "carried over from the prior page."),
    (I, "HOWARD SCHNEIDER. Thank you. Howard Schneider, Reuters. A question about"),
    (L, "growth."),
    (I, "CHAIR YELLEN. Well, that is a good question."),
    (I, "NANCY MARSHALL-GENZER. Hello."),
    (I, "MICHELLE SMITH. Next, please."),
    (I, "CHAIR YELLEN. The U.S. economy is fine."),
    (L, "U.S. growth continues."),
    (I, "UNIDENTIFIED REPORTER. Hi."),
    (L, "Page 2 of 2"),
]


def test_parse_transcript_lines():
    title, printed, turns = fed.parse_transcript_lines(LINES)
    assert title == "Transcript of Chair Yellen\u2019s FOMC Press Conference"
    assert printed == date(2015, 3, 18)
    assert [t.speaker for t in turns] == [
        "CHAIR YELLEN",
        "HOWARD SCHNEIDER",
        "CHAIR YELLEN",
        "NANCY MARSHALL-GENZER",
        "MICHELLE SMITH",
        "CHAIR YELLEN",
        "UNIDENTIFIED REPORTER",
    ]
    assert [t.role for t in turns] == [
        "official", "journalist", "official", "journalist", "moderator", "official", "unknown"
    ]  # fmt: skip
    first = turns[0].text.split("\n\n")
    assert first[0] == (
        "Good afternoon. The Committee reaffirmed the range for the federal funds rate and the "
        "longer-term outlook\u2014is stable."
    )
    assert (
        first[1] == "Second paragraph of the opening statement. carried over from the prior page."
    )
    assert turns[1].text == "Thank you. Howard Schneider, Reuters. A question about growth."
    # "U.S." at the start of a wrapped line is not a speaker
    assert turns[5].text == "The U.S. economy is fine. U.S. growth continues."
    for t in turns:
        assert "Page" not in t.text and "FINAL" not in t.text


def test_speaker_role():
    assert fed.speaker_role("CHAIRMAN POWELL") == "official"
    assert fed.speaker_role("VICE CHAIR BRAINARD") == "official"
    assert fed.speaker_role("MICHELLE SMITH") == "moderator"
    assert fed.speaker_role("NICK TIMIRAOS") == "journalist"


def test_speaker_role_tolerates_printed_typos():
    assert fed.speaker_role("CHAIMRAN POWELL") == "official"
    assert fed.speaker_role("CHAIRIMAN POWELL") == "official"
    assert fed.speaker_role("MICHELLE SMTH") == "moderator"
    assert fed.speaker_role("MICHELE SMITH") == "moderator"
    assert fed.speaker_role("COLBY SMITH") == "journalist"


def test_colon_after_speaker_label():
    lines = [
        (108.0, "CHAIRMAN POWELL: Good afternoon."),
        (72.0, "More remarks."),
        (108.0, "NICK TIMIRAOS: Thank you."),
    ]
    _, _, turns = fed.parse_transcript_lines(lines)
    assert [(t.speaker, t.role) for t in turns] == [
        ("CHAIRMAN POWELL", "official"),
        ("NICK TIMIRAOS", "journalist"),
    ]


def test_minutes_footnotes_without_rule_and_date_fallback():
    html = (
        '<html><body><div id="article"><h3>Minutes</h3>'
        "<p>A joint meeting was held on Tuesday, April 30, 2019, at 10:00 a.m. and continued on "
        "Wednesday, May 1, 2019, at 9:00 a.m.</p>"
        "<p><strong>June 16</strong><strong>–1</strong><strong>7, 2026</strong><br/>Body text.</p>"
        '<p><a name="fn1"></a>1. Attended. <a href="#f1">Return to text</a></p></div></body></html>'
    )
    p = fed.parse_minutes(html.encode("utf-8"))
    assert p.stated_dates == (date(2019, 4, 30), date(2019, 5, 1))
    assert "Return to text" not in p.text and "Attended" not in p.text
    blocks = p.text.split("\n\n")
    assert blocks[1] == "June 16–1" + "7, 2026" and blocks[2] == "Body text."
    assert not p.warnings


def test_running_header_variants_are_stripped_even_when_fused_with_body():
    lines = [
        (108.0, "CHAIR POWELL. Opening remarks that continue"),
        (
            72.0,
            "March 15, 2020 Chair Powell’s Press Conference Call FINAL provide jobs for entrants.",
        ),
        (72.0, "September 20, 2017 Chair Yellen’s PressConference FINAL"),
        (72.0, "and more text."),
    ]
    _, _, turns = fed.parse_transcript_lines(lines)
    assert (
        turns[0].text == "Opening remarks that continue provide jobs for entrants. and more text."
    )


def test_notation_vote_exception_and_announcement_rules():
    today = date(2026, 12, 4)
    m = _m(2020, 3, 23)
    assert "notation" in fed.expected_empty(m, "fomc_minutes", today)
    assert "notation" in fed.expected_empty(m, "transcript", today)
    assert fed.expected_empty(m, "fomc_statement", today) is None
    assert date(2020, 3, 23) in fed.INCLUDED_NOTATION
    assert date(2019, 10, 4) in fed.EXCLUDED_UNSCHEDULED


def test_minutes_continue_after_a_footnote_block_inside_a_reprinted_document():
    html = (
        '<html><body><div id="article"><h3>Minutes</h3>'
        "<p>A meeting was held on Tuesday, June 13, 2017, at 1:00 p.m. and continued on "
        "Wednesday, June 14, 2017, at 9:00 a.m.</p>"
        "<p>POLICY NORMALIZATION PRINCIPLES AND PLANS</p>"
        '<div class="footnotes"><p><a name="fn1a">1. </a>Adopted in 2014. '
        '<a href="#f1a">Return to text</a></p></div>'
        "<p><strong>Staff Review of the Economic Situation</strong><br/>Labor market conditions "
        "continued to strengthen.</p>"
        '<blockquote>"Effective June 15, 2017, the Committee directs the Desk to undertake '
        'open market operations.<br/><br/>The Committee directs the Desk to continue rolling over."'
        "</blockquote>"
        '<hr/><div class="footnotes"><p><a name="fn1">1.</a> Attended Tuesday only. '
        '<a href="#f1">Return to text</a></p></div></div></body></html>'
    )
    blocks = fed.parse_minutes(html.encode("utf-8")).text.split("\n\n")
    assert blocks[1:4] == [
        "POLICY NORMALIZATION PRINCIPLES AND PLANS",
        "Staff Review of the Economic Situation",
        "Labor market conditions continued to strengthen.",
    ]
    # A quotation with no block element inside it is kept (the directive in 2015-01, 2016-01).
    assert blocks[4].startswith('"Effective June 15, 2017') and "rolling over" in blocks[4]
    assert not any(
        "Return to text" in b or "Attended" in b or "Adopted in 2014" in b for b in blocks
    )
