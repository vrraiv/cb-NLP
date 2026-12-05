"""SNB parsers on small inline samples (no raw files are used as fixtures)."""

from datetime import date

from cb_nlp.ingest.banks import snb
from cb_nlp.ingest.banks.base import DocRef, Meeting

PAGE = """
<a class="m-mixed-list-item h-typo-body" href="/en/publications/communication/press-releases-restricted/pre_20250925">
<span class="m-mixed-list-item__text">Monetary policy assessment of 25 September 2025</span></a>
<a class="m-mixed-list-item" href="/en/publications/communication/summaries/zus_20251023">
<span class="m-mixed-list-item__text">Monetary policy assessment of September 2025: Summary of discussion</span></a>
<a class="m-mixed-list-item" href="/en/publications/communication/speeches/2015/ref_20150319_tjn">
<span class="m-mixed-list-item__text">Introductory remarks, news conference</span></a>
"""


def test_parse_decisions_and_pdf_url():
    items = snb.parse_decisions(PAGE)
    assert [(k, d) for k, d, _t, _h in items] == [
        ("pre", date(2025, 9, 25)),
        ("zus", date(2025, 10, 23)),
        ("ref", date(2015, 3, 19)),
    ]
    assert snb.pdf_url(items[0][3]).endswith(
        "/press-releases-restricted/pre_20250925/publications0_en/pre_20250925.en.pdf"
    )
    assert snb.pdf_url("/en/x/pre_20240620").endswith(
        "pre_20240620/publications0_en/pre_20240620_e.pdf"
    )


def test_strip_running_headers_and_letterhead():
    p = "Against this 20 June 2024 Press release background, some banks eased."
    assert snb._strip(p) == "Against this background, some banks eased."
    head = (
        "News conference Embargo 15 December 2022, 10.00 am Introductory remarks by Thomas Jordan "
        "Ladies and gentlemen It is my pleasure to welcome you."
    )
    assert snb._strip(head).startswith("Ladies and gentlemen It is my pleasure")
    assert snb._strip("welcome you to the news conference of the SNB").endswith(
        "news conference of the SNB"
    )


def test_parse_dates_from_pdf_text(monkeypatch):
    monkeypatch.setattr(
        snb,
        "pdf_paragraphs",
        lambda raw: [
            "Press release Communications P.O. Box x snb.ch Zurich, 19 March 2015 Policy.",
            "Body.",
        ],
    )
    ref = DocRef("snb", "statement", "assessment", date(2015, 3, 19), "u", "pdf")
    doc = snb.parse(b"", ref)
    assert doc.release_date == date(2015, 3, 19)
    assert doc.stated_dates == (date(2015, 3, 19), date(2015, 3, 19))
    assert doc.text == "Zurich, 19 March 2015 Policy.\n\nBody."


def test_summary_decision_date(monkeypatch):
    monkeypatch.setattr(
        snb,
        "pdf_paragraphs",
        lambda raw: [
            "Summary Zurich/Berne, 23 October 2025 Summary of discussion",
            "The SNB communicated its monetary policy decision to the public on 25 September 2025.",
        ],
    )
    ref = DocRef("snb", "minutes", "summary_of_discussions", date(2025, 9, 25), "u", "pdf")
    doc = snb.parse(b"", ref)
    assert doc.release_date == date(2025, 10, 23)
    assert doc.stated_dates == (date(2025, 9, 25), date(2025, 9, 25))


def _m(d):
    return Meeting("snb", None, d, False, "s", d)


def test_expected_empty_rules():
    today = date(2026, 12, 4)
    assert snb.expected_empty(_m(date(2018, 3, 15)), "introductory_remarks", today)
    assert snb.expected_empty(_m(date(2018, 6, 14)), "introductory_remarks", today) is None
    assert snb.expected_empty(_m(date(2015, 3, 19)), "introductory_remarks", today) is None
    assert snb.expected_empty(_m(date(2023, 3, 23)), "introductory_remarks", today) is None
    assert snb.expected_empty(_m(date(2024, 6, 20)), "summary_of_discussions", today)
    assert snb.expected_empty(_m(date(2026, 9, 24)), "summary_of_discussions", today) is None
    assert snb.expected_empty(_m(date(2026, 12, 3)), "summary_of_discussions", today)
