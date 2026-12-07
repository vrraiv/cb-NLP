"""BoJ schedule and document parsers on small inline samples (no raw files used as fixtures)."""

from datetime import date

from cb_nlp.ingest.banks import boj
from cb_nlp.ingest.banks.base import Meeting

SCHEDULE = """
<table><caption>Table : 2024</caption>
<thead><tr><th>Date of Meeting</th><th>Outlook Report</th><th>Summary of Opinions</th><th>Minutes</th></tr></thead>
<tbody>
<tr><td><a href="/en/mopo/mpmdeci/mpr_2024/k240123a.pdf">Jan. 22 (Mon.), 23 (Tues.) [PDF 373KB]</a></td>
<td><a href="/en/mopo/outlook/gor2401b.pdf">Jan. 23 (Tues.) [PDF 1,588KB]</a></td>
<td><a href="/en/mopo/mpmsche_minu/opinion_2024/opi240123.pdf">Jan. 31 (Wed.) [PDF 317KB]</a></td>
<td><a href="/en/mopo/mpmsche_minu/minu_2024/g240123.pdf">Mar. 25 (Mon.) [PDF 493KB]</a></td></tr>
<tr><td><a href="/en/mopo/mpmdeci/mpr_2024/k240319a.pdf">Mar. 18 (Mon.), 19 (Tues.) [PDF 464KB]</a></td>
<td>-</td>
<td><a href="/en/mopo/mpmsche_minu/opinion_2024/opi240319.pdf">Mar. 28 (Thurs.) [PDF 394KB]</a></td>
<td>-</td></tr>
</tbody></table>
"""


def test_parse_schedule_dates_and_links():
    rows = boj.parse_schedule(SCHEDULE, "https://www.boj.or.jp/en/mopo/mpmsche_minu/past.htm")
    assert [(r.start, r.end) for r in rows] == [
        (date(2024, 1, 22), date(2024, 1, 23)),
        (date(2024, 3, 18), date(2024, 3, 19)),
    ]
    assert rows[0].statement.endswith("/en/mopo/mpmdeci/mpr_2024/k240123a.pdf")
    assert rows[0].statement.startswith("https://www.boj.or.jp")
    assert rows[0].minutes.endswith("g240123.pdf")
    assert rows[0].minutes_release == date(2024, 3, 25)
    assert rows[0].opinions_release == date(2024, 1, 31)
    assert rows[1].minutes is None  # not yet linked


def test_expected_empty_rules():
    old = Meeting("boj", date(2015, 10, 6), date(2015, 10, 7), False, "s", date(2015, 10, 7))
    assert boj.expected_empty(old, "summary_of_opinions", date(2026, 12, 4))
    assert boj.expected_empty(old, "minutes", date(2026, 12, 4)) is None
    recent = Meeting("boj", date(2026, 10, 29), date(2026, 10, 30), False, "s", date(2026, 10, 30))
    assert boj.expected_empty(recent, "minutes", date(2026, 12, 4))
    assert boj.expected_empty(recent, "summary_of_opinions", date(2026, 12, 4)) is None


def test_bullets_split_into_paragraphs(monkeypatch):
    from datetime import date

    from cb_nlp.ingest.banks import boj
    from cb_nlp.ingest.banks.base import DocRef

    monkeypatch.setattr(
        boj,
        "pdf_paragraphs",
        lambda raw: ["Summary of Opinions  First view.  Second view."],
    )
    ref = DocRef("boj", "minutes", "summary_of_opinions", date(2024, 1, 23), "u", "pdf")
    doc = boj.parse(b"", ref)
    assert doc.text == "Summary of Opinions\n\nFirst view.\n\nSecond view."


def test_section_title_after_the_attendance_list_starts_a_paragraph(monkeypatch):
    from datetime import date

    from cb_nlp.ingest.banks import boj
    from cb_nlp.ingest.banks.base import DocRef

    line = (
        "NAKAMURA Koji, Director-General 5 Present on March 19 from 10:15 a.m. "
        "I. Summary of Staff Reports on Economic and Financial Developments6 A. Market Operations "
        "The Bank had been conducting market operations. Mr. I. Miyashita was present."
    )
    monkeypatch.setattr(boj, "pdf_paragraphs", lambda raw: [line, "V. Votes The Chairman voted."])
    minutes = boj.parse(b"", DocRef("boj", "minutes", "minutes", date(2024, 3, 19), "u", "pdf"))
    assert minutes.text.split("\n\n") == [
        "NAKAMURA Koji, Director-General 5 Present on March 19 from 10:15 a.m.",
        (
            "I. Summary of Staff Reports on Economic and Financial Developments6 A. Market Operations "
            "The Bank had been conducting market operations. Mr. I. Miyashita was present."
        ),
        "V. Votes The Chairman voted.",
    ]
    # Only in minutes: a statement that mentions the title is left as it is.
    statement = boj.parse(
        b"", DocRef("boj", "statement", "mp_statement", date(2024, 3, 19), "u", "pdf")
    )
    assert statement.text.split("\n\n")[0] == line
