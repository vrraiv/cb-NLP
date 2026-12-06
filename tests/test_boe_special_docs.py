"""Bank of England documents outside the regular patterns, on small inline samples:
the 11 March 2020 joint decision release and the June 2020 press-briefing transcript."""

from datetime import date

import pandas as pd
import pytest

from cb_nlp.ingest.banks import boe
from cb_nlp.ingest.banks.base import DocRef, Meeting
from cb_nlp.normalize import roles

BASE = boe.BASE
FILES = "/-/media/boe/files/monetary-policy-summary-and-minutes/"
SUMM = "/monetary-policy-summary-and-minutes"
RELEASE = boe.DECISION_RELEASES[date(2020, 3, 10)]
BRIEFING_PDF = f"{FILES}2020/transcript-june-2020-mpc-decision-press-briefing.pdf"
RELEASE_PARAS = [
    "The Bank's three policy committees are today announcing a package of measures.",
    "<h2>MPC reduces Bank Rate and launches new Term Funding Scheme</h2>",
    "At its special meeting ending on 10 March 2020, the MPC voted unanimously to reduce Bank "
    + "Rate by 50 basis points to 0.25%.",
    "<h2>FPC releases the UK Countercyclical Capital Buffer</h2>",
    "The Financial Policy Committee (FPC) has reduced the UK countercyclical capital buffer rate.",
]


def _page(
    h1: str, published: str, paras: list[str], pdfs: tuple[tuple[str, str], ...] = ()
) -> bytes:
    body = "".join(p if p.startswith("<h") else f"<p>{p}</p>" for p in paras)
    links = "".join(f'<a href="{u}">{t}</a>' for t, u in pdfs)
    return f"""<html><head><title>{h1} | Bank of England</title></head><body><main>
    <section class="page-banner"><h1>{h1}</h1></section>
    <section><div class="published-date">Published on {published}</div>
    <div class="content-block"><div class="page-content">{body}</div></div>{links}
    </section></main></body></html>""".encode()


class FakeStore:
    """Serves pages by URL; anything else is unavailable (like a 404)."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    def get(self, url, *, bank, doc_type, relpath, refresh=False, magic=None):
        self.asked.append(url)
        return self.pages.get(url)


def _store(
    *, release_published: str = "11 March 2020", release_in_sitemap: bool = True
) -> FakeStore:
    paths = [f"{SUMM}/2020/13march-2020", f"{SUMM}/2020/june-2020", f"{SUMM}/2020/may-2020"]
    if release_in_sitemap:
        paths.append(RELEASE)
    locs = "".join(f"<url><loc>{BASE}{p}</loc></url>" for p in paths)
    pages = {
        boe.SITEMAP_URL: f"<urlset>{locs}</urlset>".encode(),
        # special meeting of 10 March 2020: this page (published on the 13th) has the minutes only
        f"{BASE}{SUMM}/2020/13march-2020": _page(
            "Minutes of the special Monetary Policy Committee meeting ending on 10 March 2020",
            "13 March 2020",
            ["The Governor invited the Committee to vote."],
            pdfs=(("Minutes of the meeting", f"{FILES}2020/march13-2020.pdf"),),
        ),
        f"{BASE}{RELEASE}": _page(
            "Bank of England measures to respond to the economic shock from Covid-19",
            release_published,
            RELEASE_PARAS,
        ),
        # June 2020: the meeting page links the minutes and a press-briefing transcript
        f"{BASE}{SUMM}/2020/june-2020": _page(
            "Bank Rate maintained at 0.1% - June 2020",
            "18 June 2020",
            ["At its meeting ending on 17 June 2020, the MPC voted unanimously."],
            pdfs=(
                ("Monetary Policy Summary and minutes (PDF 0.4MB)", f"{FILES}2020/june-2020.pdf"),
                ("Transcript - June 2020 MPC decision press briefing (PDF 0.3MB)", BRIEFING_PDF),
            ),
        ),
        # a meeting with no briefing
        f"{BASE}{SUMM}/2020/may-2020": _page(
            "Bank Rate maintained at 0.1% - May 2020",
            "07 May 2020",
            ["At its meeting ending on 6 May 2020, the MPC voted unanimously."],
            pdfs=(("Monetary Policy Summary and minutes", f"{FILES}2020/may-2020.pdf"),),
        ),
    }
    return FakeStore(pages)


def _discover(**kw):
    return boe.discover(_store(**kw), date(2015, 1, 1), date(2026, 12, 5))


# --------------------------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------------------------


def test_discover_joint_decision_release_belongs_to_the_10_march_meeting():
    disc = _discover()
    refs = {r.doc_id: r for r in disc.refs}
    ref = refs["boe_joint_decision_release_20200310"]
    assert ref.meeting_id == "boe_20200310" and ref.doc_type == "statement"
    assert ref.url == BASE + RELEASE and ref.source_format == "html"
    assert ref.release_date == date(2020, 3, 11)  # the announcement, not the meeting's last day
    assert ref.title == "Bank of England measures to respond to the economic shock from Covid-19"
    assert ref.raw_relpath == "boe/statement/20200310_joint_decision_release.html"
    # the meeting itself still comes from its own page, and keeps its minutes
    assert [m.decision_date for m in disc.meetings] == [
        date(2020, 3, 10), date(2020, 5, 6), date(2020, 6, 17),
    ]  # fmt: skip
    assert refs["boe_mp_summary_minutes_20200310"].url.endswith("march13-2020.pdf")
    assert not any("release" in n for n in disc.notes)


def test_discover_skips_a_release_that_is_missing_or_does_not_match_the_meeting():
    missing = _discover(release_in_sitemap=False)
    assert "boe_joint_decision_release_20200310" not in {r.doc_id for r in missing.refs}
    assert any(RELEASE in n and "not available" in n for n in missing.notes)
    wrong_day = _discover(release_published="12 March 2020")  # not the announcement date
    assert "boe_joint_decision_release_20200310" not in {r.doc_id for r in wrong_day.refs}
    assert any(RELEASE in n and "skipped" in n for n in wrong_day.notes)


def test_discover_press_briefing_transcript_from_the_meeting_page():
    disc = _discover()
    refs = {r.doc_id: r for r in disc.refs}
    ref = refs["boe_press_briefing_transcript_20200617"]
    assert ref.meeting_id == "boe_20200617" and ref.doc_type == "pressconf"
    assert ref.url == BASE + BRIEFING_PDF and ref.source_format == "pdf"
    assert ref.release_date == date(2020, 6, 18)
    assert ref.raw_relpath == "boe/pressconf/20200617_press_briefing_transcript.pdf"
    # the transcript never stands in for the minutes, and other meetings get no briefing
    assert refs["boe_mp_summary_minutes_20200617"].url.endswith("/2020/june-2020.pdf")
    briefings = [r.doc_id for r in disc.refs if r.doc_subtype == "press_briefing_transcript"]
    assert briefings == ["boe_press_briefing_transcript_20200617"]
    assert len({r.doc_id for r in disc.refs}) == len(disc.refs)


def test_briefing_transcripts_reads_link_text_and_file_name():
    html = _page(
        "x",
        "18 June 2020",
        ["At its meeting ending on 17 June 2020"],
        pdfs=(
            ("Summary and minutes", f"{FILES}2020/june-2020.pdf"),
            ("Transcript - press briefing", f"{FILES}2020/briefing.pdf"),
            ("Press briefing", f"{FILES}2020/transcript-june-2020.pdf"),
            ("Press conference transcript", "/-/media/boe/files/monetary-policy-report/t.pdf"),
        ),
    ).decode()
    pg = boe.parse_page(html, f"{SUMM}/2020/june-2020")
    assert boe.briefing_transcripts(pg) == [
        f"{BASE}{FILES}2020/briefing.pdf",
        f"{BASE}{FILES}2020/transcript-june-2020.pdf",
    ]


def test_expected_empty_for_the_two_one_off_subtypes():
    today = date(2026, 12, 5)

    def m(d: date, unscheduled: bool = False) -> Meeting:
        return Meeting("boe", None, d, unscheduled, "s", d)

    subtypes = {st for _dt, st in boe.DOC_SUBTYPES}
    assert {"joint_decision_release", "press_briefing_transcript"} <= subtypes
    assert boe.expected_empty(m(date(2020, 3, 10), True), "joint_decision_release", today) is None
    assert boe.expected_empty(m(date(2020, 3, 19), True), "joint_decision_release", today)
    assert boe.expected_empty(m(date(2015, 1, 8)), "joint_decision_release", today)
    assert boe.expected_empty(m(date(2020, 6, 17)), "press_briefing_transcript", today) is None
    assert boe.expected_empty(m(date(2020, 5, 6)), "press_briefing_transcript", today)
    assert boe.expected_empty(m(date(2023, 6, 21)), "press_briefing_transcript", today)
    # the June 2020 briefing is not a press conference: those cells stay declared empty
    assert boe.expected_empty(m(date(2020, 6, 17)), "pressconf_transcript", today)
    assert boe.expected_empty(m(date(2020, 6, 17)), "opening_remarks", today)


# --------------------------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------------------------


def test_parse_joint_decision_release_keeps_all_three_committees():
    raw = _page("Bank of England measures", "11 March 2020", RELEASE_PARAS)
    ref = DocRef("boe", "statement", "joint_decision_release", date(2020, 3, 10), BASE + RELEASE,
                 "html", date(2020, 3, 11), "Bank of England measures")  # fmt: skip
    doc = boe.parse(raw, ref)
    paras = doc.text.split("\n\n")
    assert len(paras) == 5 and paras[1].startswith("MPC reduces Bank Rate")
    assert "reduce Bank Rate by 50 basis points to 0.25%" in paras[2]
    assert paras[4].startswith("The Financial Policy Committee")  # not only the MPC section
    assert doc.release_date == date(2020, 3, 11)
    assert doc.stated_dates == (date(2020, 3, 10),) * 2 and doc.warnings == []


def _lines(*texts: str) -> list[dict]:
    return [
        {"x0": 72.0, "x1": 300.0 if t.endswith((".", "?")) else 520.0, "text": t} for t in texts
    ]


BRIEFING_LINES = _lines(
    "Monetary Policy Committee decision and minutes of the Monetary",
    "Policy Committee meeting ending on 17 June 2020 Press Briefing",
    "Thursday 18 June 2020",
    "Ed Conway, Sky: Can I ask a negative interest rate question. Where are we on",
    "that?",
    "Andrew Bailey: We are assessing the case for negative interest rates in this",
    "country.",
    "Larry Elliott, Guardian: You seem to be a bit more upbeat than in May?",
    "Andrew Bailey: I'll kick off but I think Ben may want to come in on that.",
    "Ben Broadbent: I would emphasise the difference between output and inflation.",
    *[f"Jo Bloggs, The Times: Question {i}?" for i in range(4)],
)


def _briefing_ref(meeting: date = date(2020, 6, 17)) -> DocRef:
    return DocRef("boe", "pressconf", "press_briefing_transcript", meeting, BASE + BRIEFING_PDF,
                  "pdf", date(2020, 6, 18), None)  # fmt: skip


def test_parse_press_briefing_dates_and_turns(monkeypatch):
    monkeypatch.setattr(boe, "_pdf_pages", lambda raw: [[dict(ln) for ln in BRIEFING_LINES]])
    doc = boe.parse(b"%PDF-", _briefing_ref())
    # the title names the meeting (17 June) before the briefing's own date (18 June)
    assert doc.release_date == date(2020, 6, 18)
    assert doc.stated_dates == (date(2020, 6, 17),) * 2
    assert doc.title.endswith("meeting ending on 17 June 2020 Press Briefing")
    assert doc.warnings == []
    assert [(t.speaker, t.role) for t in doc.turns[:5]] == [
        ("Ed Conway, Sky", "journalist"),
        ("Andrew Bailey", "official"),
        ("Larry Elliott, Guardian", "journalist"),
        ("Andrew Bailey", "official"),
        ("Ben Broadbent", "official"),
    ]
    assert doc.turns[0].text.endswith("Where are we on that?")  # continuation line joined
    assert boe.turn_quality(doc.turns)["unknown_role"] == 0
    assert "Ed Conway, Sky: Can I ask" in doc.text and "Ben Broadbent: I would" in doc.text


def test_parse_press_briefing_warns_when_the_header_names_another_meeting(monkeypatch):
    monkeypatch.setattr(boe, "_pdf_pages", lambda raw: [[dict(ln) for ln in BRIEFING_LINES]])
    doc = boe.parse(b"%PDF-", _briefing_ref(date(2020, 5, 6)))
    assert any("header says the meeting ended 2020-06-17" in w for w in doc.warnings)


def test_header_date_first_by_default_last_on_request():
    header = ["Meeting ending on 17 June 2020 Press Briefing", "Thursday 18 June 2020"]
    assert boe._header_date(header) == date(2020, 6, 17)
    assert boe._header_date(header, last=True) == date(2020, 6, 18)
    assert boe._header_date(["Press Conference"]) is None


# --------------------------------------------------------------------------------------------
# roles
# --------------------------------------------------------------------------------------------


def test_roles_and_canonical_documents():
    release = roles.ROLES[("boe", "joint_decision_release")]
    briefing = roles.ROLES[("boe", "press_briefing_transcript")]
    assert (release.role, release.rank, release.classifiable) == (roles.DECISION, 1, True)
    assert (briefing.role, briefing.rank, briefing.classifiable) == (roles.PRESSCONF, 1, True)
    rows = [
        ("boe_mp_summary_minutes_20200310", "boe_20200310", "statement", "mp_summary_minutes"),
        ("boe_joint_decision_release_20200310", "boe_20200310", "statement",
         "joint_decision_release"),
        ("boe_pressconf_transcript_20200310", "boe_20200310", "pressconf", "pressconf_transcript"),
        ("boe_opening_remarks_20200310", "boe_20200310", "pressconf", "opening_remarks"),
        ("boe_mp_summary_minutes_20200617", "boe_20200617", "statement", "mp_summary_minutes"),
        ("boe_press_briefing_transcript_20200617", "boe_20200617", "pressconf",
         "press_briefing_transcript"),
    ]  # fmt: skip
    docs = pd.DataFrame(rows, columns=["doc_id", "meeting_id", "doc_type", "doc_subtype"])
    docs["bank"], docs["language"] = "boe", "en"
    dr = roles.doc_roles(docs).set_index("doc_id")
    assert dr.loc["boe_joint_decision_release_20200310", "doc_role"] == roles.DECISION
    assert dr.loc["boe_joint_decision_release_20200310", "in_scope_v1"]
    # the special minutes carry no summary, so the release is the canonical decision text
    assert dr.loc["boe_joint_decision_release_20200310", "canonical"]
    assert dr.loc["boe_mp_summary_minutes_20200310", "canonical"]
    # the briefing is the only press-conference text of the June 2020 meeting
    assert dr.loc["boe_press_briefing_transcript_20200617", "doc_role"] == roles.PRESSCONF
    assert dr.loc["boe_press_briefing_transcript_20200617", "canonical"]
    assert not dr.loc["boe_press_briefing_transcript_20200617", "in_scope_v1"]
    assert dr.loc["boe_pressconf_transcript_20200310", "canonical"]
    assert not dr.loc["boe_opening_remarks_20200310", "canonical"]


@pytest.mark.parametrize("subtype", ["joint_decision_release", "press_briefing_transcript"])
def test_every_boe_subtype_has_a_role(subtype):
    assert ("boe", subtype) in roles.ROLES
    assert all(("boe", st) in roles.ROLES for _dt, st in boe.DOC_SUBTYPES)
