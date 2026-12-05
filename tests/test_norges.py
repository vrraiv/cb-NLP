"""Norges Bank parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

from cb_nlp.ingest.banks import norges
from cb_nlp.ingest.banks.base import DocRef

LIST = """
<article class="article-list__item"><h3 class="article-list__item-heading">
<a href="/en/topics/monetary-policy/Monetary-policy-meetings/2015/Rate-decision-December-2015/"> Rate decision December 2015 </a></h3>
<p class="article-list__intro">Release of the interest rate decision after the meeting of the Executive Board on 16 December 2015.</p>
<div class="article-list__meta"><span class="tag">Interest rate decisions</span><div class="meta">17 December 2015</div></div></article>
<article class="article-list__item"><h3><a href="/x/june-2023/">Rate decision June 2023</a></h3>
<p class="article-list__intro">At its meeting on 22 June 2023, the Committee decided to raise the policy rate.</p>
<div class="meta">22 June 2023</div></article>
"""

PAGE = """
<html><body><main><h2>Breadcrumb</h2><h2>Javascript is disabled</h2>
<h2>At its meeting on 22 June 2023, the Committee decided to raise the policy rate to 3.75 percent.</h2>
<p>Norges Bank's Committee decided to raise the policy rate.</p>
<h3>Contact:</h3><p>press@norges-bank.no</p>
<h2>Monetary policy assessment</h2>
<h3>The krone has been weaker than expected</h3><p>The krone has weakened.</p>
<h2>Monetary Policy Report 2/2023</h2><p>Report text.</p>
</main></body></html>
"""


def test_parse_list_dates():
    items = norges.parse_list(LIST)
    assert [(i["release"], i["meeting"]) for i in items] == [
        (date(2015, 12, 17), date(2015, 12, 16)),
        (date(2023, 6, 22), date(2023, 6, 22)),
    ]


def test_sections_split_decision_and_assessment():
    decision, assess = norges._sections(PAGE)
    assert decision[0].startswith("At its meeting on 22 June 2023")
    assert "Breadcrumb" not in decision and not any("@" in t for t in decision)
    assert assess == [
        "Monetary policy assessment",
        "The krone has been weaker than expected",
        "The krone has weakened.",
    ]
    assert "Report text." not in assess


def test_parse_statement_states_meeting_date():
    ref = DocRef(
        "norges", "statement", "rate_decision", date(2023, 6, 22), "u", "html", date(2023, 6, 22)
    )
    doc = norges.parse(PAGE.encode(), ref)
    assert doc.stated_dates == (date(2023, 6, 22), date(2023, 6, 22))
    assert "krone" not in doc.text


def test_meeting_links_old_layout():
    html = (
        "<main><a href='/en/news-events/news/Press-releases/2015/Press-release-17122015/'>Key policy rate decision</a>"
        "<a href='/contentassets/x/executive_board.pdf?v=1'>The Executive Board's assessment </a></main>"
    )
    links = norges.meeting_links(html)
    assert links["statement"].endswith("Press-release-17122015/")
    assert links["assessment"].endswith("executive_board.pdf?v=1")
