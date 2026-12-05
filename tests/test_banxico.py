"""Banxico: listing/date parsing, minutes-title mapping, two-column PDF extraction (inline samples)."""

import io
from datetime import date

import pdfplumber
import pytest

from cb_nlp.ingest.banks import banxico
from cb_nlp.ingest.banks.base import DocRef, Meeting

ES_LISTING = """<table><tbody>
<TR><TD tag="[current].bm:referenceDate" class=bmdateview aria-label="05 de Noviembre 2026"><SPAN aria-hidden=true>05/11/26
</span></td>
<TD tag="[current].bm:linkText" class=bmtextview>La tasa objetivo disminuye en 25 puntos base
<br/><A HREF="/publicaciones-y-prensa/anuncios/{AAA}.pdf"><SPAN>Texto completo</span></A>
</td></tr>
<TR><TD class=bmdateview aria-label="12 de Marzo 2020"><SPAN aria-hidden=true>12/03/20
</span></td>
<TD class=bmtextview>Otra decision<br/><A HREF="/x/{BBB}.pdf"><SPAN>Texto completo</span></A></td></tr>
</tbody></table>"""

EN_LISTING = """<table><tbody>
<TR><TD class=bmdateview aria-label="November 05 of 2026"><SPAN aria-hidden=true>11/05/26
</span></td>
<TD class=bmtextview>The target is decreased by 25 basis points
<br/><A HREF="/publications-and-press/announcements/{CCC}.pdf"><SPAN>Full text</span></A>
</td></tr>
<TR><TD class=bmdateview aria-label="March 12 of 2020"><SPAN aria-hidden=true>03/12/20
</span></td>
<TD class=bmtextview>Other<br/><A HREF="/x/{DDD}.pdf"><SPAN>Full text</span></A></td></tr>
</tbody></table>"""


def test_short_dates_use_each_listings_own_format():
    # the same printed string is a different day in each listing
    assert banxico.parse_short_date("05/11/26", "es") == date(2026, 11, 5)
    assert banxico.parse_short_date("05/11/26", "en") == date(2026, 5, 11)
    assert banxico.parse_short_date("12/03/20", "es") == date(2020, 3, 12)
    assert banxico.parse_short_date("03/12/20", "en") == date(2020, 3, 12)
    with pytest.raises(ValueError):
        banxico.parse_short_date("13/05/20", "en")  # month 13: no silent day/month swap


def test_parse_listing_both_formats_and_label_cross_check():
    es = banxico.parse_listing(ES_LISTING, "es", banxico.LISTINGS["es_stmt"])
    en = banxico.parse_listing(EN_LISTING, "en", banxico.LISTINGS["en_stmt"])
    assert [r.listed for r in es] == [date(2026, 11, 5), date(2020, 3, 12)]
    assert [r.listed for r in en] == [date(2026, 11, 5), date(2020, 3, 12)]
    assert all(r.label_ok for r in es + en)
    assert es[0].title == "La tasa objetivo disminuye en 25 puntos base"
    assert es[0].url == ("https://www.banxico.org.mx/publicaciones-y-prensa/anuncios/{AAA}.pdf")
    # an English row read with the Spanish format would disagree with its own aria-label
    wrong = banxico.parse_listing(EN_LISTING.replace("11/05/26", "05/11/26"), "en", "https://x/")
    assert not wrong[0].label_ok


def test_label_dates():
    assert banxico.parse_label_date("05 de Noviembre 2026", "es") == date(2026, 11, 5)
    assert banxico.parse_label_date("November 05 of 2026", "en") == date(2026, 11, 5)
    assert banxico.parse_label_date("garbage", "en") is None


@pytest.mark.parametrize(
    ("title", "lang", "expected"),
    [
        (
            (
                "Minuta de la reunion de la Junta de Gobierno del Banco de Mexico, con motivo de la "
                "decision de politica monetaria anunciada el 5 de noviembre de 2026"
            ),
            "es",
            date(2026, 11, 5),
        ),
        (
            "Minuta ... anunciada el 26 de marzo de 2015",
            "es",
            date(2015, 3, 26),
        ),
        (
            (
                "Minutes of the meeting of Banco de Mexico's Governing Board on the occasion of the "
                "monetary policy decision announced on November 5, 2026"
            ),
            "en",
            date(2026, 11, 5),
        ),
        # the bank's own typo in the 15 November 2018 English title
        ("... decision announced on Novermber 15, 2018", "en", date(2018, 11, 15)),
        ("Minuta sin fecha", "es", None),
    ],
)
def test_minutes_title_maps_to_meeting_not_release_date(title, lang, expected):
    assert banxico.minutes_meeting_date(title, lang) == expected


def test_decode_html_latin1_and_utf8():
    assert banxico.decode_html("Inter\xe9s".encode("latin-1")) == "Inter\xe9s"
    assert banxico.decode_html("Inter\xe9s".encode()) == "Inter\xe9s"


def test_find_date_both_languages():
    assert banxico.find_date("29 de enero de 2015", "es") == date(2015, 1, 29)
    assert banxico.find_date("November 5, 2026", "en") == date(2026, 11, 5)
    assert banxico.find_date("nothing here", "es") is None


def meeting(d: date) -> Meeting:
    return Meeting("banxico", None, d, False, "cal", d)


def test_expected_empty_rules():
    today = date(2026, 12, 5)
    ee = banxico.expected_empty
    # press conferences never exist
    assert ee(meeting(date(2024, 3, 21)), "press_conference", today)
    # English starts with the 17 May 2018 decision
    assert ee(meeting(date(2018, 2, 8)), "mp_statement_en", today)
    assert ee(meeting(date(2018, 2, 8)), "minutes_en", today)
    assert ee(meeting(date(2018, 5, 17)), "mp_statement_en", today) is None
    assert ee(meeting(date(2018, 2, 8)), "mp_statement", today) is None
    # the extraordinary 2016 meeting has no minutes (either language)
    assert ee(meeting(date(2016, 2, 17)), "minutes", today)
    assert ee(meeting(date(2016, 2, 17)), "minutes_en", today)
    assert ee(meeting(date(2016, 2, 17)), "mp_statement", today) is None
    # minutes not yet due within 21 days
    assert ee(meeting(date(2026, 11, 26)), "minutes", today)
    assert ee(meeting(date(2026, 11, 5)), "minutes", today) is None
    assert ee(meeting(date(2026, 11, 5)), "minutes_en", today) is None


# --------------------------------------------------------------------------------------------
# Column extraction on a synthetic two-column PDF
# --------------------------------------------------------------------------------------------


def make_pdf(ops: list[tuple[str, float, float, float, str]]) -> bytes:
    """One US-letter page; ops are (font, size, x, y_from_bottom, text)."""
    stream = "BT\n"
    for font, size, x, y, text in ops:
        stream += f"/{font} {size} Tf 1 0 0 1 {x} {y} Tm ({text}) Tj\n"
    stream += "ET\n"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>"
        ),
        f"<< /Length {len(stream)} >>\nstream\n{stream}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# left column x=57, right column x=324 (gutter 288-324 empty); body 10 pt, chart labels 5 pt
TWO_COLUMN_OPS = [
    ("F2", 10, 57, 700, "1. HEADING"),
    ("F1", 10, 57, 676, "Left column first line that"),
    ("F1", 10, 57, 664, "continues here."),
    ("F1", 10, 57, 640, "Second left paragraph."),
    ("F1", 10, 324, 700, "Right column starts here"),
    ("F1", 10, 324, 688, "and ends the sentence."),
    ("F1", 10, 324, 600, "Grafica 1"),  # caption label
    ("F1", 10, 324, 590, "Chart title no period"),
    ("F1", 5, 330, 560, "2010 2011 2012"),  # chart axis label at 5 pt
    ("F1", 10, 324, 500, "Text after the chart."),
    # bold-by-overstrike: every glyph printed twice at the same position
    ("F1", 10, 57, 400, "Energia total."),
    ("F1", 10, 57, 400, "Energia total."),
]


def test_column_lines_reads_columns_in_order_and_drops_chart_text():
    with pdfplumber.open(io.BytesIO(make_pdf(TWO_COLUMN_OPS))) as pdf:
        page = pdf.pages[0]
        assert banxico.body_font_size(pdf) == 10.0
        lines = banxico.column_lines(page, 10.0)
    texts = [ln["text"] for ln in lines]
    assert texts == [
        "1. HEADING",
        "Left column first line that",
        "continues here.",
        "Second left paragraph.",
        "Energia total.",  # de-duplicated, not "EEnneerrggiiaa"
        "Right column starts here",
        "and ends the sentence.",
        "Grafica 1",
        "Chart title no period",
        "Text after the chart.",
    ]
    assert not any("2010" in t for t in texts)
    assert [ln["col"] for ln in lines] == [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]


def test_group_paragraphs_and_caption_removal():
    with pdfplumber.open(io.BytesIO(make_pdf(TWO_COLUMN_OPS))) as pdf:
        lines = banxico.column_lines(pdf.pages[0], 10.0)
    lines = banxico.drop_captions(
        [dict(ln, text=ln["text"].replace("Grafica", "Gr\xe1fica")) for ln in lines]
    )
    assert banxico.group_paragraphs(lines) == [
        "1. HEADING",
        "Left column first line that continues here.",
        "Second left paragraph.",
        "Energia total.",
        "Right column starts here and ends the sentence.",
        "Text after the chart.",
    ]


def test_group_paragraphs_joins_a_sentence_across_columns_and_hyphens():
    def ln(col, top, text):
        return {"col": col, "top": top, "bottom": top + 10, "text": text}

    lines = [
        ln(0, 100, "A sentence that runs to the foot of the column and cost-"),
        ln(1, 60, "related pressure carries over."),
        ln(1, 72, "Next line of the same paragraph."),
    ]
    assert banxico.group_paragraphs(lines) == [
        (
            "A sentence that runs to the foot of the column and cost-related pressure carries over. "
            "Next line of the same paragraph."
        )
    ]


def test_full_width_page_is_read_as_one_column():
    ops = [
        ("F1", 10, 150, 700, "Minuta numero 45 con una linea que cruza el centro"),
        ("F1", 10, 150, 688, "de la pagina completa"),
    ]
    with pdfplumber.open(io.BytesIO(make_pdf(ops))) as pdf:
        lines = banxico.column_lines(pdf.pages[0], 10.0)
    assert [ln["text"] for ln in lines] == [
        "Minuta numero 45 con una linea que cruza el centro",
        "de la pagina completa",
    ]


def test_parse_minutes_reads_release_footer():
    ops = [
        *TWO_COLUMN_OPS,
        ("F1", 10, 57, 60, "Documento publicado el 12 de febrero de 2015"),
    ]
    ref = DocRef("banxico", "minutes", "minutes", date(2015, 1, 29), "u", "pdf", language="es")
    doc = banxico.parse(make_pdf(ops), ref)
    assert doc.release_date == date(2015, 2, 12)
    assert "Documento publicado" not in doc.text
    assert "Left column first line that continues here." in doc.text
    assert "2010" not in doc.text


def test_statement_header_is_removed_and_date_read():
    ops = [
        ("F1", 10, 450, 680, "March 24, 2022"),
        ("F1", 10, 240, 660, "Press Release"),
        ("F1", 10, 57, 630, "Monetary Policy Statement"),
        ("F1", 10, 57, 600, "Banco de Mexico decided to raise the target."),
        ("F1", 10, 300, 40, "1"),  # page number
    ]
    ref = DocRef(
        "banxico", "statement", "mp_statement_en", date(2022, 3, 24), "u", "pdf", language="en"
    )
    doc = banxico.parse(make_pdf(ops), ref)
    assert doc.release_date == date(2022, 3, 24)
    assert doc.text == "Banco de Mexico decided to raise the target."
    assert doc.title == "Monetary Policy Statement"


def test_decode_cid_for_arial_subset_without_unicode_map():
    # Arial glyph ids are ASCII - 29: "Reunion" body text; the accented glyphs were read off context
    assert banxico.decode_cid("(cid:53)", "ABCDEF+ArialMT") == "R"
    assert banxico.decode_cid("(cid:121)", "ABCDEF+ArialMT") == "\xf3"
    assert banxico.decode_cid("(cid:112)", "ABCDEF+Arial-BoldMT") == "\xe9"
    assert banxico.decode_cid("a", "ABCDEF+ArialMT") == "a"
    # Calibri cover/footer subsets use another numbering: unreadable, so dropped
    assert banxico.decode_cid("(cid:381)", "ABCDEF+Calibri-Bold") is None
    assert banxico.decode_cid("(cid:53)", "ABCDEF+Calibri") is None


def test_table_label_drops_the_full_width_rows_after_it():
    def ln(col, top, text):
        return {"col": col, "top": top, "bottom": top + 10, "text": text}

    lines = [
        ln(0, 60, "Body sentence before the table."),
        ln(-1, 100, "Table 1"),
        ln(-1, 112, "Consumer Price Index and Components"),
        ln(-1, 150, "SCoubreyacente 3.60 3.54 3.51"),  # overprinted bilingual label
        ln(0, 60, "Body sentence on the next page."),
    ]
    kept = banxico.drop_captions(lines)
    assert [x["text"] for x in kept] == [
        "Body sentence before the table.",
        "Body sentence on the next page.",
    ]


def test_implausible_footer_year_falls_back_to_listing_date():
    ops = [
        *TWO_COLUMN_OPS,
        ("F1", 10, 57, 60, "Document published on January 6, 2021"),  # bank's typo: should be 2022
    ]
    ref = DocRef(
        "banxico",
        "minutes",
        "minutes_en",
        date(2021, 12, 16),
        "u",
        "pdf",
        release_date=date(2022, 1, 6),
        language="en",
    )
    doc = banxico.parse(make_pdf(ops), ref)
    assert doc.release_date == date(2022, 1, 6)
    assert any("implausible" in w for w in doc.warnings)
    assert "Document published" not in doc.text


def test_overprinted_label_line_is_dropped_but_not_its_neighbours():
    ops = [
        ("F1", 10, 57, 700, "Real sentence one."),
        ("F1", 10, 57, 688, "PPeerrcceennttaaggee"),
        ("F1", 10, 57, 676, "Real sentence two."),
    ]
    ref = DocRef("banxico", "minutes", "minutes", date(2020, 1, 1), "u", "pdf", language="es")
    doc = banxico.parse(make_pdf(ops), ref)
    assert doc.text == "Real sentence one. Real sentence two."
    assert any("doubled-glyph" in w for w in doc.warnings)
