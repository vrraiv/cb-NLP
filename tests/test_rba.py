"""RBA parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

from cb_nlp.ingest.banks import rba
from cb_nlp.ingest.banks.base import DocRef, Meeting

SRC = "https://www.rba.gov.au/monetary-policy/int-rate-decisions/2026/"


def test_parse_listing_ignores_sidebar_advisory_group_links():
    html = """
    <ul><li><a href="/monetary-policy/int-rate-decisions/2026/mr-26-19.html">11 August 2026</a></li>
    <li><a href="/media-releases/2020/mr-20-08.html">19 March 2020</a></li></ul>
    <aside><a href="/monetary-policy/expert-advisory-group/meetings/2026-06-03.html">3 June 2026</a></aside>
    """
    out = rba.parse_listing(html, SRC)
    assert [d for d, _ in out] == [date(2026, 8, 11), date(2020, 3, 19)]


def _ref(sub, d):
    return DocRef("rba", "x", sub, d, "u", "html")


def test_media_release_date_from_time_tag():
    html = (
        '<html><body><div id="content"><h1><span>Media Release</span> Decision</h1>'
        '<time itemprop="datePublished" datetime="2026-08-11T14:30+10:00">11 August 2026</time>'
        "<div class='rss-mr-content'><p>At its meeting today, the Board decided.</p></div>"
        "</div></body></html>"
    )
    doc = rba.parse(html.encode(), _ref("mp_decision", date(2026, 8, 11)))
    assert doc.release_date == date(2026, 8, 11)
    assert doc.stated_dates == (date(2026, 8, 11), date(2026, 8, 11))
    assert "At its meeting today" in doc.text


def test_minutes_release_from_dcterms_created_and_meeting_days():
    html = (
        '<html><head><title>6 February 2024 | Minutes</title><meta name="dcterms.created" content="2024-02-20" /></head><body><div id="content">'
        "<h1>Minutes of the Monetary Policy Meeting</h1>"
        "<p><strong>Sydney – 5\xa0and 6\xa0February 2024</strong></p><p>Members present.</p>"
        "</div></body></html>"
    )
    doc = rba.parse(html.encode(), _ref("minutes", date(2024, 2, 6)))
    assert doc.release_date == date(2024, 2, 20)
    assert doc.stated_dates == (date(2024, 2, 5), date(2024, 2, 6))


def test_media_conference_turns_with_h2_or_h3_speakers():
    for tag in ("h2", "h3"):
        html = (
            '<html><body><div id="content"><div class="js-page-header"><h1>Media Conference</h1>'
            '<time datetime="2026-08-11">11 August 2026</time></div><div class="page-transcript">'
            f'<{tag}>Michele Bullock</{tag}><div class="speech-part"><p>Good afternoon.</p></div>'
            f"<{tag}>Jane Doe, ABC</{tag}>"
            '<div class="speech-part"><p>Will rates rise?</p></div>'
            "</div></div></body></html>"
        )
        doc = rba.parse(html.encode(), _ref("media_conference", date(2026, 8, 11)))
        assert [t.role for t in doc.turns] == ["official", "journalist"]
        assert doc.release_date == date(2026, 8, 11)


def test_expected_empty():
    m = Meeting("rba", None, date(2023, 6, 6), False, "s", date(2023, 6, 6))
    assert rba.expected_empty(m, "media_conference", date(2026, 12, 4))
    assert rba.expected_empty(m, "minutes", date(2026, 12, 4)) is None
    late = Meeting("rba", None, date(2026, 11, 3), False, "s", date(2026, 11, 3))
    assert rba.expected_empty(late, "minutes", date(2026, 11, 10))
