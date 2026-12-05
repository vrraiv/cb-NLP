"""Bank of England parsers and discovery on small inline samples (no raw files are fixtures)."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import boe
from cb_nlp.ingest.banks.base import DocRef, Meeting

BASE = boe.BASE


def _page(
    h1: str,
    published: str,
    paras: list[str],
    *,
    desc: str = "",
    pdfs: tuple[tuple[str, str], ...] = (),
) -> str:
    body = "".join(f"<p>{p}</p>" if not p.startswith("<h") else p for p in paras)
    links = "".join(f'<a href="{u}">{t}</a>' for t, u in pdfs)
    return f"""<html><head><title>{h1} | Bank of England</title></head><body><main>
    <section class="page-banner"><h1>{h1}</h1><div class="page-description">{desc}</div></section>
    <section><div class="published-date">Published on \r\n   {published}</div>
    <div class="content-block"><div class="page-content">{body}</div></div>
    <div class="content-block"><a href="/x.pdf">Download</a></div>{links}
    </section><section class="container-latest"><div class="content-block">other news</div>
    </section></main></body></html>"""


# --------------------------------------------------------------------------------------------
# dates and links
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, published, expected",
    [
        ("At its meeting ending on 4 November 2026, the MPC", None, (None, date(2026, 11, 4))),
        ("Minutes of the MPC Meeting ending 8 July 2015", None, (None, date(2015, 7, 8))),
        ("special MPC meeting on 19 March 2020", None, (None, date(2020, 3, 19))),
        (
            "Meeting held on 7 and 8 January 2015",
            None,
            (date(2015, 1, 7), date(2015, 1, 8)),
        ),
        # no year printed: taken from the publication date
        ("at its meeting on 8 July voted to maintain", date(2015, 7, 9), (None, date(2015, 7, 8))),
        ("at its meeting today voted to maintain", date(2015, 1, 8), (None, None)),
    ],
)
def test_meeting_dates(text, published, expected):
    assert boe.meeting_dates(text, published) == expected


def test_sitemap_paths_strip_host():
    xml = (
        f"<urlset><url><loc>{BASE}/a/b</loc></url><url><loc>https://x.org/c</loc></url>"
        f"<url><loc>{BASE}</loc></url></urlset>"
    )
    assert boe.sitemap_paths(xml) == ["/a/b", ""]


@pytest.mark.parametrize(
    "text, url, expected",
    [
        ("Governor's opening remarks", "/-/media/boe/files/x/opening-remarks-may-2015.pdf", "opening_remarks"),
        ("Press conference transcript", "/-/media/boe/files/x/press-conference-transcript.pdf", "pressconf_transcript"),
        # the Feb 2023 slides file is named like opening remarks: slides must win
        ("MPR press conference slides", "/-/media/boe/files/x/mpr-february-2023-opening-remarks-slides.pdf", None),
        ("Transcript of the Governor's interview", "/-/media/boe/files/x/interview-transcript.pdf", None),
        ("Fan charts", "/-/media/boe/files/x/fan-charts-may-2015.pdf", None),
    ],
)  # fmt: skip
def test_classify_pc_link(text, url, expected):
    assert boe.classify_pc_link(text, url) == expected


def test_parse_page_body_banner_and_links():
    html = _page(
        "Bank Rate held",
        "06 August 2026",
        [
            "<h2>Monetary Policy Summary, August 2026</h2>",
            "At its meeting ending on 5 August 2026, the Committee voted 9-0.",
            "<h2>Minutes of the Monetary Policy Committee meeting ending on 5 August 2026</h2>",
        ]
        + [f"{i}: Paragraph {i}." for i in range(1, 7)],
        desc="Lead.",
        pdfs=(("Summary and minutes", "/-/media/boe/files/monetary-policy-summary-and-minutes/2026/a.pdf"),),
    )  # fmt: skip
    pg = boe.parse_page(html, "/monetary-policy-summary-and-minutes/2026/august-2026")
    assert pg.published == date(2026, 8, 6) and pg.ended == date(2026, 8, 5)
    assert pg.has_minutes and not pg.placeholder
    assert pg.paras[0] == "Monetary Policy Summary, August 2026"
    assert "other news" not in pg.text and "Download" not in pg.text  # not body text
    assert (
        boe.minutes_pdf(pg)
        == f"{BASE}/-/media/boe/files/monetary-policy-summary-and-minutes/2026/a.pdf"
    )


def test_parse_page_summary_only_and_placeholder():
    thin = _page(
        "Bank Rate held",
        "06 August 2015",
        ["The MPC voted. At its meeting ending on 5 August 2015, ..."],
    )
    assert not boe.parse_page(thin, "/p").has_minutes
    ph = _page(
        "Summary and minutes - December 2026 (to be published at 12pm)",
        "17 December 2026",
        ["This Monetary Policy Summary will be published on 17 December 2026."],
    )
    assert boe.parse_page(ph, "/p").placeholder


def test_minutes_pdf_ignores_other_meetings_and_transcripts():
    d = "/-/media/boe/files/monetary-policy-summary-and-minutes/"
    html = _page(
        "x",
        "03 August 2017",
        ["At its meeting ending on 2 August 2017"],
        pdfs=(
            ("Summary and minutes", f"{d}2017/august-2017.pdf"),
            ("Summary and minutes", f"{d}2018/february-2018.pdf"),  # stray link to another meeting
            ("Transcript", f"{d}2017/transcript-august-2017.pdf"),
        ),
    )
    pg = boe.parse_page(html, "/monetary-policy-summary-and-minutes/2017/august-2017")
    assert boe.minutes_pdf(pg) == f"{BASE}{d}2017/august-2017.pdf"
    pg2 = boe.parse_page(html, "/monetary-policy-summary-and-minutes/2017/other")
    assert boe.minutes_pdf(pg2) is None  # ambiguous: no guess


def test_parse_report_page_regex_reader():
    html = (
        '<div class="published-date">Published on  \r\n 07 August 2025</div>'
        '<a href="/-/media/boe/files/monetary-policy-report/2025/august/opening-remarks-august-2025.pdf">'
        "<span>Opening remarks</span> (PDF 1MB)</a><a href='/x.html'>no</a>"
    )
    pub, pdfs = boe.parse_report_page(html, "/monetary-policy-report/2025/august-2025")
    assert pub == date(2025, 8, 7)
    assert [(t, u.rsplit("/", 1)[-1]) for t, u in pdfs] == [
        ("Opening remarks (PDF 1MB)", "opening-remarks-august-2025.pdf")
    ]


def test_fix_cids():
    assert boe.fix_cids("Ka(cid:415)e Mar(cid:415)n se(cid:425)lements A(cid:332)er") == (
        "Katie Martin settlements After"
    )


# --------------------------------------------------------------------------------------------
# transcript turns
# --------------------------------------------------------------------------------------------


def _lines(*texts: str, x0: float = 72.0) -> list[dict]:
    return [{"x0": x0, "x1": 520.0 if not t.endswith(".") else 300.0, "text": t} for t in texts]


def test_split_turns_colon_labels_and_roles():
    lines = _lines(
        "Inflation Report Q&A",
        "5th November 2015",
        "Richard Edgar, ITV News: Governor, has much changed?",
        "Mark Carney: Yes, well there is a lot to say.",
        "Ben Broadbent: And I would add one thing.",
        "Jenny Scott: Next question, please.",
        "Sam Fleming: Sam Fleming, with the Financial Times.",
        "Ban Broadbent: A typo in the transcript.",
    ) + _lines("Dave: hello.", "Ed: an ambiguous first name.")
    # five colon labels are needed for this layout to be detected: pad with more questions
    lines += _lines(*[f"Jo Bloggs, The Times: Question {i}?" for i in range(5)])
    turns, header, warnings = boe.split_turns(lines)
    assert header == ["Inflation Report Q&A", "5th November 2015"]
    by = {t.speaker: t.role for t in turns}
    assert by["Richard Edgar, ITV News"] == "journalist"
    assert by["Mark Carney"] == "official" and by["Ben Broadbent"] == "official"
    assert by["Jenny Scott"] == "moderator"
    assert by["Sam Fleming"] == "journalist"  # a full name that is neither panel nor staff
    assert by["Ed"] == "unknown"  # not unique / not a panel member: never guessed
    assert by["Dave"] == "official"  # a first name held by exactly one panel member
    assert "Dave" in {t.speaker for t in turns}  # the printed label is kept
    assert [t.speaker for t in turns].count("Ben Broadbent") == 2  # typo "Ban" fixed
    assert header and not warnings


def test_split_turns_continuation_lines_join_into_one_turn():
    lines = (
        _lines("Title", "Thursday 2 May 2019")
        + _lines("Mark Carney: With that, we would take your questions.")
        + _lines(*[f"A B, BBC: Q{i}?" for i in range(5)])
        + [{"x0": 72.0, "x1": 520.0, "text": "A B, BBC: First line of a long"}]
        + [{"x0": 72.0, "x1": 520.0, "text": "question that wraps"}]
    )
    turns, _, _ = boe.split_turns(lines)
    assert turns[-1].text == "First line of a long question that wraps"


def test_split_turns_name_alone_layout_and_unlabelled_lead():
    lines = _lines(
        "Katie Martin",
        "Welcome to the press conference.",
        "Andrew Bailey",
        "Thank you, Katie. Inflation has fallen.",
        "Faisal Islam",
        "Faisal Islam from BBC News.",
        "Will rates fall further?",
        "Andrew Bailey",
        "That depends on the data.",
        "Andrew Bailey Sorry, one more point.",
        "Mehreen Khan",
        "Mehreen Khan, Times. A question.",
    )
    turns, header, warnings = boe.split_turns(lines)
    assert [(t.speaker, t.role) for t in turns] == [
        ("Katie Martin", "moderator"),
        ("Andrew Bailey", "official"),
        ("Faisal Islam", "journalist"),
        ("Andrew Bailey", "official"),
        ("Andrew Bailey", "official"),  # inline interjection "Name text"
        ("Mehreen Khan", "journalist"),
    ]
    assert turns[4].text == "Sorry, one more point."
    assert turns[2].text.startswith("Faisal Islam from BBC News.")
    assert not header and not warnings


def test_split_turns_unlabelled_text_before_first_label_is_unknown():
    lines = _lines(
        "Katie Martin",  # makes the layout "name alone"
        "Thank you.",
    )
    lines = _lines("Opening words that start the transcript without any label at all here.") + lines
    turns, header, warnings = boe.split_turns(lines)
    assert turns[0].speaker == "Unknown" and turns[0].role == "unknown"
    assert warnings and not header


# --------------------------------------------------------------------------------------------
# discovery on a fake store
# --------------------------------------------------------------------------------------------


class FakeStore:
    """Serves pages by URL; anything else is unavailable (like a 404)."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    def get(self, url, *, bank, doc_type, relpath, refresh=False, magic=None):
        self.asked.append(url)
        return self.pages.get(url)


def _sitemap(paths: list[str]) -> bytes:
    locs = "".join(f"<url><loc>{BASE}{p}</loc></url>" for p in paths)
    return f"<urlset>{locs}</urlset>".encode()


def _build_store() -> FakeStore:
    d = "/-/media/boe/files/monetary-policy-summary-and-minutes/"
    summ = "/monetary-policy-summary-and-minutes"
    pages = {
        # modern page: summary and minutes in HTML
        f"{BASE}{summ}/2026/november-2026": _page(
            "Bank rate increased to 4%",
            "05 November 2026",
            [
                "<h2>Monetary Policy Summary, November 2026</h2>",
                "At its meeting ending on 4 November 2026, the MPC voted 8-1.",
                "<h2>Minutes of the Monetary Policy Committee meeting ending on 4 November 2026</h2>",
            ]
            + [f"{i}: Para {i}." for i in range(1, 7)],
            pdfs=(("Summary and minutes", f"{d}2026/november.pdf"),),
        ).encode(),
        # placeholder for the next meeting
        f"{BASE}{summ}/2026/december-2026": _page(
            "Summary - December 2026 (to be published at 12pm)",
            "17 December 2026",
            ["This summary will be published on 17 December 2026."],
        ).encode(),
        # summary-only HTML (2017): the PDF is the source
        f"{BASE}{summ}/2017/may-2017": _page(
            "Bank Rate held",
            "11 May 2017",
            ["At its meeting ending on 10 May 2017, the MPC voted 7-1."],
            pdfs=(("Summary and minutes", f"{d}2017/may-2017.pdf"),),
        ).encode(),
        # special meeting of 10 March 2020: minutes only, published on the 13th
        f"{BASE}{summ}/2020/13march-2020": _page(
            "Minutes of the special Monetary Policy Committee meeting ending on 10 March 2020",
            "13 March 2020",
            ["The Governor invited the Committee to vote."],
            pdfs=(("Minutes", f"{d}2020/march13-2020.pdf"),),
        ).encode(),
        # old scheme (Jan 2015): two-day meeting, decision page says only "today"
        f"{BASE}/minutes/2015/monetary-policy-committee-january-2015": _page(
            "Minutes of the Monetary Policy Committee Meeting held on 7 and 8 January 2015",
            "21 January 2015",
            ["The Governor invited the Committee to vote on the propositions that:"],
            pdfs=(("Minutes of the meeting", f"{d}2015/minutes-january-2015.pdf"),),
        ).encode(),
        f"{BASE}/news/2015/january/mpc-january-2015": _page(
            "Bank Rate held",
            "08 January 2015",
            ["The MPC at its meeting today voted to maintain Bank Rate at 0.5%."],
        ).encode(),
        # an Inflation Report published a week after the February 2015 decision
        f"{BASE}/inflation-report/2015/february-2015": (
            b'<div class="published-date">Published on 12 February 2015</div>'
            b'<a href="/-/media/boe/files/inflation-report/2015/opening-remarks-february-2015.pdf">'
            b"Governor's opening remarks</a>"
            b'<a href="/-/media/boe/files/inflation-report/2015/press-conference-transcript-february-2015.pdf">'
            b"Press conference transcript</a>"
        ),
        f"{BASE}/minutes/2015/monetary-policy-committee-february-2015": _page(
            "Minutes of the Monetary Policy Committee Meeting held on 4 and 5 February 2015",
            "18 February 2015",
            ["The Governor invited the Committee to vote on the propositions that:"],
            pdfs=(("Minutes of the meeting", f"{d}2015/minutes-february-2015.pdf"),),
        ).encode(),
        f"{BASE}/news/2015/february/mpc-february-2015": _page(
            "Bank Rate held",
            "05 February 2015",
            ["The MPC at its meeting today voted to maintain Bank Rate at 0.5%."],
        ).encode(),
        # the 2020-03-11 conference sits on a news page
        f"{BASE}/news/2020/march/press-conference-11-march-2020": (
            b'<div class="published-date">Published on 11 March 2020</div>'
            b'<a href="/-/media/boe/files/news/2020/march/opening-remarks-march11-2020.pdf">Opening statement</a>'
            b'<a href="/-/media/boe/files/news/2020/march/interest-rate-cut-11-march-2020-transcript.pdf">'
            b"Press conference transcript - March 2020</a>"
        ),
        boe.SITEMAP_URL: _sitemap(
            [
                f"{summ}/2026/november-2026",
                f"{summ}/2026/december-2026",
                f"{summ}/2027/march-2027",  # after the end date: never fetched
                f"{summ}/2017/may-2017",
                f"{summ}/2020/13march-2020",
                "/minutes/2015/monetary-policy-committee-january-2015",
                "/news/2015/january/mpc-january-2015",
                "/minutes/2015/monetary-policy-committee-february-2015",
                "/news/2015/february/mpc-february-2015",
                "/inflation-report/2015/february-2015",
                "/inflation-report/2017/november-2017-visual-summary",  # not a report page
                "/news/2020/march/press-conference-11-march-2020",
            ]
        ),
        boe.VOTING_URL: b"xlsx",
    }
    return FakeStore(dict(pages))


@pytest.fixture(scope="module")
def disc():
    store = _build_store()
    out = boe.discover(store, date(2015, 1, 1), date(2026, 12, 5))
    assert f"{BASE}/monetary-policy-summary-and-minutes/2027/march-2027" not in store.asked
    assert boe.VOTING_URL in store.asked  # saved to raw for the spine cross-check
    return out


def test_discover_spine_dates(disc):
    got = {m.decision_date: m for m in disc.meetings}
    assert sorted(got) == [
        date(2015, 1, 8), date(2015, 2, 5), date(2017, 5, 10), date(2020, 3, 10), date(2026, 11, 4),
    ]  # fmt: skip
    # decision_date is the last day of the meeting; the announcement is the next day...
    assert got[date(2026, 11, 4)].announcement_date == date(2026, 11, 5)
    # ...except Jan-Apr 2015 (same day) and the unscheduled 10 March 2020 cut (announced the 11th)
    assert got[date(2015, 1, 8)].announcement_date == date(2015, 1, 8)
    assert got[date(2015, 1, 8)].start_date == date(2015, 1, 7)
    assert got[date(2020, 3, 10)].announcement_date == date(2020, 3, 11)
    assert got[date(2020, 3, 10)].unscheduled and not got[date(2026, 11, 4)].unscheduled


def test_discover_sources_by_regime(disc):
    refs = {r.doc_id: r for r in disc.refs}
    nov = refs["boe_mp_summary_minutes_20261104"]
    assert nov.source_format == "html" and nov.release_date == date(2026, 11, 5)
    may = refs["boe_mp_summary_minutes_20170510"]  # HTML is only the summary: use the PDF
    assert may.source_format == "pdf" and may.url.endswith("/2017/may-2017.pdf")
    assert refs["boe_mp_summary_minutes_20200310"].url.endswith("march13-2020.pdf")
    # Jan 2015: the decision is the HTML release, the minutes are the PDF
    assert refs["boe_mp_decision_20150108"].source_format == "html"
    assert refs["boe_minutes_20150108"].source_format == "pdf"
    assert not any("december" in r.url for r in disc.refs)  # placeholder skipped
    assert any("placeholder" in n for n in disc.notes)


def test_discover_pairs_conferences_with_the_latest_decision(disc):
    refs = {r.doc_id: r for r in disc.refs}
    # the Feb 2015 report came a week after the decision: still that meeting's conference
    assert refs["boe_opening_remarks_20150205"].release_date == date(2015, 2, 12)
    assert refs["boe_pressconf_transcript_20150205"].url.endswith(
        "press-conference-transcript-february-2015.pdf"
    )
    # 11 March 2020: attached to the 10 March meeting
    assert "boe_pressconf_transcript_20200310" in refs
    assert not any(
        r.doc_type == "pressconf" and r.meeting_date == date(2015, 1, 8) for r in disc.refs
    )
    assert len({r.doc_id for r in disc.refs}) == len(disc.refs)


# --------------------------------------------------------------------------------------------
# expected-empty cells and parse
# --------------------------------------------------------------------------------------------


def _m(d: date, unscheduled: bool = False) -> Meeting:
    return Meeting("boe", None, d, unscheduled, "s", d)


TODAY = date(2026, 12, 5)


def test_expected_empty_scheme_and_pressconf_rules():
    old, new = _m(date(2015, 7, 8)), _m(date(2023, 6, 21))
    assert boe.expected_empty(old, "mp_summary_minutes", TODAY)
    assert boe.expected_empty(old, "mp_decision", TODAY) is None
    assert boe.expected_empty(new, "mp_decision", TODAY) and boe.expected_empty(
        new, "minutes", TODAY
    )
    assert boe.expected_empty(new, "mp_summary_minutes", TODAY) is None
    # press conferences: report months only (Feb/May/Aug/Nov; Feb/Apr/Jul/Nov in 2026)
    assert boe.expected_empty(new, "pressconf_transcript", TODAY)  # June
    assert boe.expected_empty(_m(date(2024, 8, 1)), "pressconf_transcript", TODAY) is None
    assert boe.expected_empty(_m(date(2026, 4, 29)), "opening_remarks", TODAY) is None
    assert boe.expected_empty(_m(date(2026, 5, 6)), "opening_remarks", TODAY)  # May: Apr in 2026
    assert boe.expected_empty(_m(date(2020, 1, 29)), "opening_remarks", TODAY) is None  # Jan 2020
    # unscheduled: no conference, except the 11 March 2020 one
    assert boe.expected_empty(_m(date(2020, 3, 19), True), "opening_remarks", TODAY)
    assert boe.expected_empty(_m(date(2020, 3, 10), True), "opening_remarks", TODAY) is None


def test_parse_html_summary_with_warnings():
    html = _page(
        "Bank Rate held",
        "05 November 2026",
        ["At its meeting ending on 4 November 2026, the MPC voted.", "Press release"],
        pdfs=(("Press release", "/files/x.pdf"),),
    ).encode()
    ref = DocRef("boe", "statement", "mp_summary_minutes", date(2026, 11, 4), f"{BASE}/p/q", "html",
                 date(2026, 11, 5), "T")  # fmt: skip
    doc = boe.parse(html, ref)
    assert (
        doc.text == "At its meeting ending on 4 November 2026, the MPC voted."
    )  # link label dropped
    assert doc.release_date == date(2026, 11, 5) and doc.stated_dates == (date(2026, 11, 4),) * 2
    assert doc.warnings == ["HTML page has no minutes section"]  # modern pages must carry them
    wrong = DocRef("boe", "statement", "mp_decision", date(2015, 7, 7), f"{BASE}/p/q", "html")
    assert any("spine has" in w for w in boe.parse(html, wrong).warnings)


def test_split_turns_initial_alias():
    lines = _lines(
        "Mark Carney (MC): Welcome.",
        "Jo Bloggs, The Times: First question?",
        "MC: An answer.",
    ) + _lines(*[f"Jo Bloggs, The Times: Question {i}?" for i in range(5)])
    turns, _, _ = boe.split_turns(lines)
    assert [t.speaker for t in turns if t.role == "official"] == ["Mark Carney", "Mark Carney"]
