"""ID and date helpers, DocRef paths, and the raw Store's cache and manifest behaviour."""

import json
from datetime import date

import pytest

from cb_nlp.ingest.banks.base import (
    DocRef,
    Store,
    doc_id,
    meeting_id,
    month_number,
    normalize_text,
    parse_date,
)
from cb_nlp.ingest.http import Result


def test_ids_are_deterministic_and_keyed_on_subtype():
    d = date(2015, 1, 28)
    assert meeting_id("fed", d) == "fed_20150128"
    assert doc_id("fed", "fomc_minutes", d) == "fed_fomc_minutes_20150128"
    assert doc_id("boj", "minutes", d) != doc_id("boj", "summary_of_opinions", d)
    assert doc_id("fed", "fomc_minutes", d) == doc_id("fed", "fomc_minutes", d)


def test_parse_date_is_explicit_about_format():
    assert parse_date("07-02-2013", "%d-%m-%Y") == date(2013, 2, 7)
    assert parse_date("07-02-2013", "%m-%d-%Y") == date(2013, 7, 2)
    assert parse_date("March 03, 2020", "%B %d, %Y") == date(2020, 3, 3)
    assert parse_date("February 18, 2015", "%B %d, %Y") == date(2015, 2, 18)
    with pytest.raises(ValueError):
        parse_date("31-02-2013", "%d-%m-%Y")


def test_month_number():
    assert month_number("Jan") == 1
    assert month_number("April") == 4
    assert month_number("Sept") == 9
    with pytest.raises(ValueError):
        month_number("Foo")


def test_normalize_text():
    assert normalize_text("a� b\xa0c 3‑1/2") == "a  b c 3-1/2"


def test_docref_paths_and_ids():
    ref = DocRef("fed", "statement", "fomc_statement", date(2015, 1, 28), "http://x/y", "html")
    assert ref.meeting_id == "fed_20150128"
    assert ref.doc_id == "fed_fomc_statement_20150128"
    assert ref.raw_relpath == "fed/statement/20150128_fomc_statement.html"


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        return self.responses[url]


def _store(tmp_path, responses, **kw):
    return Store(FakeHttp(responses), root=tmp_path / "banks", **kw)


def test_store_caches_successes_and_logs_every_attempt(tmp_path):
    url = "http://x/a.pdf"
    ok = Result(url, 200, b"%PDF-1.4 body", "application/pdf")
    s = _store(tmp_path, {url: ok})
    kw = {
        "bank": "fed",
        "doc_type": "pressconf",
        "relpath": "fed/pressconf/a.pdf",
        "magic": b"%PDF-",
    }
    assert s.get(url, **kw) == b"%PDF-1.4 body"
    assert s.get(url, **kw) == b"%PDF-1.4 body"  # cached: no second request
    assert len(s.http.calls) == 1
    assert s.get(url, refresh=True, **kw)  # volatile pages are re-fetched
    assert len(s.http.calls) == 2
    lines = [
        json.loads(x) for x in (tmp_path / "banks" / "manifest.jsonl").read_text().splitlines()
    ]
    assert len(lines) == 2 and lines[0]["sha256"] and lines[0]["status"] == 200
    # a fresh Store reads the manifest and still skips
    s2 = _store(tmp_path, {url: ok})
    assert s2.get(url, **kw) == b"%PDF-1.4 body" and not s2.http.calls


def test_store_only_writes_raw_on_200_and_records_failures(tmp_path):
    bad = "http://x/missing"
    html404 = Result(bad, 404, b"<html>Page not Found</html>", "text/html")
    notpdf = Result("http://x/n.pdf", 200, b"<html>oops</html>", "text/html")
    blocked = Result("http://x/b", 403, b"", "", "blocked (HTTP 403)", True)
    s = _store(tmp_path, {bad: html404, notpdf.url: notpdf, "http://x/b": blocked})
    assert s.get(bad, bank="fed", doc_type="calendar", relpath="fed/calendar/m.html") is None
    assert (
        s.get(notpdf.url, bank="fed", doc_type="p", relpath="fed/p/n.pdf", magic=b"%PDF-") is None
    )
    assert s.get("http://x/b", bank="fed", doc_type="p", relpath="fed/p/b.html") is None
    assert not (tmp_path / "banks" / "fed").exists()  # nothing written
    assert s.failures[0]["error"] == "HTTP 404"
    assert s.failures[2]["status"] == 403 and s.failures[2]["sha256"] is None
    # failures are not cached: a later run retries
    assert s.get(bad, bank="fed", doc_type="calendar", relpath="fed/calendar/m.html") is None
    assert len(s.http.calls) == 4


def test_offline_store_reads_only_raw(tmp_path):
    root = tmp_path / "banks"
    (root / "fed").mkdir(parents=True)
    (root / "fed" / "a.html").write_bytes(b"hi")
    s = Store(root=root, offline=True)
    assert (
        s.get("http://x/a", bank="fed", doc_type="c", relpath="fed/a.html", refresh=True) == b"hi"
    )
    assert s.get("http://x/b", bank="fed", doc_type="c", relpath="fed/b.html") is None
