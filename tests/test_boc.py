"""Bank of Canada parsers, rules, and local HTML importer on inline samples."""

from datetime import date

import pytest

from cb_nlp.ingest.banks import boc
from cb_nlp.ingest.banks.base import DocRef, Meeting, Store
from cb_nlp.ingest.banks.build import build_bank


def _ref(
    doc_type: str, sub: str, d: date, url: str = "https://www.bankofcanada.ca/test/"
) -> DocRef:
    return DocRef("boc", doc_type, sub, d, url, "html")


def test_parse_calendar_extracts_spine_and_links():
    html = """
    <html><body>
      <nav><a href="/2024/01/fad-press-release-2024-01-24/">Ignored Nav</a></nav>
      <main>
        <table>
          <tr><th>Date</th><th>Target</th><th>Announcement</th></tr>
          <tr>
            <td>October 28, 2026</td>
            <td>2.25%</td>
            <td><a href="/2026/10/fad-press-release-2026-10-28/">Press Release</a></td>
          </tr>
          <tr>
            <td>March 27, 2020</td>
            <td>0.25%</td>
            <td><a href="/2020/03/fad-press-release-2020-03-27/">Unscheduled Cut</a></td>
          </tr>
        </table>
        <a href="/2026/11/summary-governing-council-deliberations-fixed-announcement-date-october-28-2026/">
          Summary of Governing Council deliberations
        </a>
      </main>
    </body></html>
    """
    dates, links = boc.parse_calendar(html, boc.CALENDAR_URL)
    assert dates == [date(2020, 3, 27), date(2026, 10, 28)]
    assert ("fad_press_release", date(2026, 10, 28)) in links
    assert ("deliberations", date(2026, 10, 28)) in links
    assert ("fad_press_release", date(2024, 1, 24)) not in links


def test_parse_fad_press_release_strips_trailing_boilerplate():
    html = """
    <html><head>
      <meta property="article:published_time" content="2026-10-28T09:45:00-04:00" />
    </head><body>
      <article>
        <h1>Bank of Canada maintains policy rate at 2.25%</h1>
        <div class="post-content">
          <p>The Bank of Canada today held its target for the overnight rate at 2.25%.</p>
          <p>Inflation remains close to the 2% target.</p>
          <h2>Related Information</h2>
          <p>Media Relations contact details.</p>
        </div>
      </article>
    </body></html>
    """
    doc = boc.parse(html.encode(), _ref("statement", "fad_press_release", date(2026, 10, 28)))
    assert doc.release_date == date(2026, 10, 28)
    assert doc.stated_dates == (date(2026, 10, 28), date(2026, 10, 28))
    assert doc.title == "Bank of Canada maintains policy rate at 2.25%"
    assert "target for the overnight rate" in doc.text
    assert "Media Relations" not in doc.text


def test_parse_deliberations_separates_release_and_decision_dates():
    html = """
    <html><head>
      <meta property="article:published_time" content="2026-11-11T13:30:00-05:00" />
    </head><body>
      <article>
        <h1>Summary of Governing Council deliberations: Fixed Announcement Date: October 28, 2026</h1>
        <div class="post-content">
          <p>This summary reflects discussions leading up to the monetary policy decision on October 28, 2026.</p>
          <p>Governing Council reviewed recent inflation and labour market data.</p>
        </div>
      </article>
    </body></html>
    """
    doc = boc.parse(
        html.encode(),
        _ref(
            "minutes",
            "deliberations",
            date(2026, 10, 28),
            "https://www.bankofcanada.ca/2026/11/summary-governing-council-deliberations-fixed-announcement-date-october-28-2026/",
        ),
    )
    assert doc.release_date == date(2026, 11, 11)
    assert doc.stated_dates == (date(2026, 10, 28), date(2026, 10, 28))
    assert not doc.warnings


def test_parse_opening_statement_emits_single_official_turn():
    html = """
    <html><head>
      <meta property="article:published_time" content="2024-03-06T10:30:00-05:00" />
    </head><body>
      <article>
        <h1>Opening Statement</h1>
        <div class="author">Tiff Macklem, Governor</div>
        <div class="post-content">
          <p>Good morning. Today we held our policy interest rate at 5 percent.</p>
          <p>We are still seeing too much persistence in underlying inflation.</p>
        </div>
      </article>
    </body></html>
    """
    doc = boc.parse(html.encode(), _ref("pressconf", "opening_statement", date(2024, 3, 6)))
    assert doc.release_date == date(2024, 3, 6)
    assert len(doc.turns) == 1
    assert doc.turns[0].speaker == "Tiff Macklem"
    assert doc.turns[0].role == "official"
    assert "Good morning." in doc.turns[0].text


def test_parse_rejects_akamai_block_page():
    akamai = b"<html><head><title>Access Denied</title></head><body>Reference #18.abc errors.edgesuite.net</body></html>"
    with pytest.raises(ValueError, match="Akamai"):
        boc.parse(akamai, _ref("statement", "fad_press_release", date(2026, 10, 28)))


def test_expected_empty_rules():
    today = date(2026, 12, 5)
    # 2022 non-MPR: no deliberations, no opening statement
    m_2022_mar = Meeting("boc", None, date(2022, 3, 2), False, boc.CALENDAR_URL, date(2022, 3, 2))
    assert boc.expected_empty(m_2022_mar, "fad_press_release", today) is None
    assert boc.expected_empty(m_2022_mar, "deliberations", today) is not None
    assert boc.expected_empty(m_2022_mar, "opening_statement", today) is not None

    # 2022 MPR (Jan): opening statement expected, deliberations not yet introduced
    m_2022_jan = Meeting("boc", None, date(2022, 1, 26), False, boc.CALENDAR_URL, date(2022, 1, 26))
    assert boc.expected_empty(m_2022_jan, "opening_statement", today) is None
    assert boc.expected_empty(m_2022_jan, "deliberations", today) is not None

    # March 2020 unscheduled: opening statement expected
    m_2020_unsched = Meeting(
        "boc", None, date(2020, 3, 27), True, boc.CALENDAR_URL, date(2020, 3, 27)
    )
    assert boc.expected_empty(m_2020_unsched, "opening_statement", today) is None

    # 2024 non-MPR (Mar 6): all three expected
    m_2024_mar = Meeting("boc", None, date(2024, 3, 6), False, boc.CALENDAR_URL, date(2024, 3, 6))
    assert boc.expected_empty(m_2024_mar, "fad_press_release", today) is None
    assert boc.expected_empty(m_2024_mar, "deliberations", today) is None
    assert boc.expected_empty(m_2024_mar, "opening_statement", today) is None

    # Recent decision within 16-day deliberations lag window
    m_recent = Meeting("boc", None, date(2026, 11, 25), False, boc.CALENDAR_URL, date(2026, 11, 25))
    assert boc.expected_empty(m_recent, "deliberations", today) is not None


def test_import_html_dir_and_offline_build(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    raw_root = tmp_path / "raw_banks"

    (staging / "key_interest_rate.html").write_text(
        """<html><head><link rel="canonical" href="https://www.bankofcanada.ca/core-functions/monetary-policy/key-interest-rate/" /></head>
        <body><main><h1>Policy interest rate</h1><table>
        <tr><td>March 6, 2024</td><td>5.00%</td><td><a href="/2024/03/fad-press-release-2024-03-06/">Release</a></td></tr>
        </table></main></body></html>""",
        encoding="utf-8",
    )
    body_pad = " ".join(
        ["Economic conditions and inflation remain closely monitored by Governing Council."] * 10
    )
    (staging / "fad.html").write_text(
        f"""<html><head>
        <link rel="canonical" href="https://www.bankofcanada.ca/2024/03/fad-press-release-2024-03-06/" />
        <meta property="article:published_time" content="2024-03-06" />
        </head><body><article><h1>Bank of Canada maintains policy rate</h1>
        <div class="post-content"><p>{body_pad}</p></div></article></body></html>""",
        encoding="utf-8",
    )
    (staging / "delib.html").write_text(
        f"""<html><head>
        <link rel="canonical" href="https://www.bankofcanada.ca/2024/03/summary-governing-council-deliberations-fixed-announcement-date-march-6-2024/" />
        <meta property="article:published_time" content="2024-03-20" />
        </head><body><article><h1>Summary of Governing Council deliberations: Fixed Announcement Date: March 6, 2024</h1>
        <div class="post-content"><p>{body_pad}</p></div></article></body></html>""",
        encoding="utf-8",
    )
    (staging / "open.html").write_text(
        f"""<html><head>
        <link rel="canonical" href="https://www.bankofcanada.ca/2024/03/opening-statement-2024-03-06/" />
        <meta property="article:published_time" content="2024-03-06" />
        </head><body><article><h1>Opening Statement</h1><div class="author">Tiff Macklem</div>
        <div class="post-content"><p>{body_pad}</p></div></article></body></html>""",
        encoding="utf-8",
    )
    (staging / "blocked.html").write_text(
        "<html><head><title>Access Denied</title></head><body>errors.edgesuite.net</body></html>",
        encoding="utf-8",
    )

    stats = boc.import_html_dir(staging, root=raw_root)
    assert stats == {"imported": 4, "skipped_blocked": 1, "skipped_unknown": 0}

    store = Store(root=raw_root, offline=True)
    build = build_bank(boc, store, date(2024, 1, 1), date(2024, 12, 31))
    assert len(build.meetings) == 1
    assert build.meetings[0]["meeting_id"] == "boc_20240306"
    assert len(build.documents) == 3
    assert all(d["flags"] == "" for d in build.documents)
    assert len(build.turns) == 1
    assert build.turns[0]["speaker"] == "Tiff Macklem"


def test_import_archive_dir_and_txt_build(tmp_path):
    archive = tmp_path / "archive"
    (archive / "statements" / "2020").mkdir(parents=True)
    raw_root = tmp_path / "raw_banks"

    (archive / "decisions.csv").write_text(
        "announcement_date,decision,change_bp,overnight_target_pct,early_bank_rate_pct,"
        "meeting_type,title,source_url,french_source_url,text_file\n"
        "2020-03-13,cut,-50,0.75,,unscheduled,Bank of Canada lowers overnight rate target to 3/4 percent,"
        "https://www.bankofcanada.ca/2020/03/unsched/,https://www.banqueducanada.ca/,statements/2020/2020-03-13.txt\n",
        encoding="utf-8",
    )
    body = " ".join(
        ["The Bank of Canada lowered its target for the overnight rate by 50 bps."] * 10
    )
    (archive / "statements" / "2020" / "2020-03-13.txt").write_text(
        "Bank of Canada lowers overnight rate target to 3/4 percent\n"
        "2020-03-13 | Bank of Canada\n"
        "https://www.bankofcanada.ca/2020/03/unsched/\n\n"
        f"{body}\n\n"
        "Second paragraph of the statement.\n",
        encoding="utf-8",
    )

    stats = boc.import_archive_dir(archive, root=raw_root)
    assert stats == {"imported": 1, "missing_txt": 0}

    store = Store(root=raw_root, offline=True)
    build = build_bank(boc, store, date(2015, 1, 1), date(2026, 12, 5))
    assert len(build.meetings) == 1
    assert build.meetings[0]["meeting_id"] == "boc_20200313"
    assert build.meetings[0]["unscheduled"] is True
    assert len(build.documents) == 1
    doc = build.documents[0]
    assert doc["doc_id"] == "boc_fad_press_release_20200313"
    assert doc["source_format"] == "txt"
    assert doc["flags"] == ""
    assert "\n\nSecond paragraph of the statement." in doc["text"]
