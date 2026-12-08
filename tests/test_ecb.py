"""ECB parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import ecb
from cb_nlp.ingest.banks.base import DocRef, Meeting

LISTING = """
<dl>
<dt isodate="2024-09-12">12 September 2024</dt>
<dd><div class="title"><a href="/press/govcdec/mopo/2024/html/ecb.mp240912~x.en.html">Monetary policy decisions</a></div></dd>
<dt isodate="2024-10-10">10 October 2024</dt>
<dd><div class="title"><a href="/press/accounts/2024/html/ecb.mg241010~y.en.html">Meeting of 11-12 September 2024</a></div></dd>
</dl>
"""


def test_parse_listing():
    items = ecb.parse_listing(LISTING, "https://www.ecb.europa.eu/press/x/index_include.en.html")
    assert [(i.day, i.title) for i in items] == [
        (date(2024, 9, 12), "Monetary policy decisions"),
        (date(2024, 10, 10), "Meeting of 11-12 September 2024"),
    ]
    assert (
        items[0].url
        == "https://www.ecb.europa.eu/press/govcdec/mopo/2024/html/ecb.mp240912~x.en.html"
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Meeting of 11-12 September 2024", (date(2024, 9, 11), date(2024, 9, 12))),
        ("Meeting of 28-29 October 2020", (date(2020, 10, 28), date(2020, 10, 29))),
        ("Meeting of 30 April-1 May 2020", (date(2020, 4, 30), date(2020, 5, 1))),
        ("22 October 2015", (date(2015, 10, 22), date(2015, 10, 22))),
        ("no dates here", None),
    ],
)
def test_parse_day_range(text, expected):
    assert ecb.parse_day_range(text) == expected


QA_PAGE = """
<html><body><main>
<div class="title"><h1>Monetary policy statement (with Q&amp;A)</h1></div>
<div class="section">
<p class="ecb-publicationDate">12 September 2024</p>
<h2 class="ecb-pressContentSubtitle">Christine Lagarde, President of the ECB</h2>
<p>Good afternoon, the Vice-President and I welcome you.</p>
<p>* * *</p>
<p><strong>Question</strong></p>
<p>Will rates fall further?</p>
<p>Lagarde: We are data dependent.</p>
</div></main></body></html>
"""


def test_parse_statement_qa_turns():
    ref = DocRef("ecb", "pressconf", "statement_qa", date(2024, 9, 12), "u", "html")
    doc = ecb.parse(QA_PAGE.encode(), ref)
    assert doc.release_date == date(2024, 9, 12)
    assert doc.stated_dates == (date(2024, 9, 12),) * 2
    roles = [t.role for t in doc.turns]
    assert roles[0] == "official" and "journalist" in roles
    assert doc.turns[0].speaker == "Christine Lagarde"
    assert "data dependent" in doc.turns[-1].text and not doc.turns[-1].text.startswith("Lagarde")


def test_expected_empty():
    m = Meeting("ecb", date(2026, 10, 28), date(2026, 10, 29), False, "s", date(2026, 10, 29))
    assert ecb.expected_empty(m, "account", date(2026, 11, 5)) == "account not yet due"
    assert ecb.expected_empty(m, "account", date(2026, 12, 10)) is None
    x = Meeting("ecb", date(2020, 3, 18), date(2020, 3, 18), True, "s", date(2020, 3, 18))
    assert ecb.expected_empty(x, "statement_qa", date(2026, 12, 4))


def test_account_subtitle_is_the_meeting_not_the_release():
    # 2017-2022 layout: the subtitle carries the meeting's dates and the page no publication
    # date, so the release date must come from the listing (here 18 May 2017), not the subtitle.
    page = (
        b"<html><body><main><div class='title'><h1>Account of the monetary policy meeting</h1></div>"
        b"<div class='section'><h2 class='ecb-pressContentSubtitle'>of the Governing Council of "
        b"the European Central Bank, held in Frankfurt am Main on Wednesday and Thursday, 26-27 "
        b"April 2017</h2><h2>1. Review</h2><p>Text.</p></div></main></body></html>"
    )
    ref = DocRef("ecb", "minutes", "account", date(2017, 4, 27), "u", "html",
                 release_date=date(2017, 5, 18))  # fmt: skip
    doc = ecb.parse(page, ref)
    assert doc.release_date is None  # so the build takes ref.release_date, the listing date
    assert doc.stated_dates == (date(2017, 4, 26), date(2017, 4, 27))


def _account(sub_h2: str) -> bytes:
    return (
        "<html><body><main><div class='title'><h1>Account of the monetary policy meeting</h1></div>"
        f"<div class='section'><h2>{sub_h2}</h2><h2>1. Review</h2><p>Text.</p></div></main></body></html>"
    ).encode()


@pytest.mark.parametrize(
    "h2",
    [
        "of the Governing Council held in Frankfurt on Wednesday and Thursday, 21-22 January 2015",
        "of the Governing Council, held in Frankfurt on Wednesday and Thursday, 25-26 April ",
    ],
)
def test_account_plain_h2_dates(h2):
    day = date(2015, 1, 22) if "2015" in h2 else date(2018, 4, 26)
    ref = DocRef("ecb", "minutes", "account", day, "u", "html", release_date=date(2015, 2, 19))
    doc = ecb.parse(_account(h2), ref)
    assert doc.stated_dates is not None and doc.stated_dates[1] == day
    assert doc.warnings == []
