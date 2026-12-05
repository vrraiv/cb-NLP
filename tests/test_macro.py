"""Macro ingestion: raw store, key redaction, FRED / StatCan / Eurostat parsers. No network."""

import json
import logging
from datetime import UTC, datetime

import pytest
import requests

from cb_nlp.ingest import http as h
from cb_nlp.ingest.macro import eurostat, fred, statcan
from cb_nlp.ingest.macro.registry import ALL_SERIES, STATCAN_SERIES, Series
from cb_nlp.ingest.macro.store import MacroStore, redact_url, scrub

KEY = "abcdefghijklmnopqrstuvwxyz012345"  # 32 chars, fake


class Resp:
    def __init__(self, status=200, body=b"", ctype="text/plain"):
        self.status_code, self._body = status, body
        self.headers = {"content-type": ctype}

    def iter_content(self, n):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text(self):
        return self._body.decode()


class Session:
    """Routes by longest matching URL prefix; records calls. robots.txt defaults to 404."""

    def __init__(self, routes):
        self.headers = {}
        self.routes = routes
        self.calls = []

    def get(self, url, **kw):
        if url.endswith("/robots.txt"):
            return self.routes.get(url, Resp(404))
        return self._serve("GET", url)

    def request(self, method, url, data=None, **kw):
        self.calls.append((method, url, kw.get("json")))
        return self._serve(method, url)

    def _serve(self, method, url):
        match = [p for p in self.routes if url.startswith(p)]
        item = self.routes[max(match, key=len)]
        if isinstance(item, list):
            item = item.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(h.time, "sleep", lambda s: None)


def store(tmp_path, routes, **kw):
    http = h.HttpClient(session=Session(routes), min_interval=0, retries=2)
    return MacroStore(http, root=tmp_path / "macro", **kw)


def manifest(st):
    return [json.loads(x) for x in st.manifest.read_text(encoding="utf-8").splitlines()]


# -- redaction -----------------------------------------------------------------------------


def test_redact_url_and_scrub():
    u = f"https://api.stlouisfed.org/fred/series?series_id=CPIAUCSL&api_key={KEY}&file_type=json"
    assert KEY not in redact_url(u)
    assert "api_key=REDACTED" in redact_url(u)
    assert "series_id=CPIAUCSL" in redact_url(u)
    assert KEY not in scrub(f"error for ...?x=1&api_key={KEY}", [KEY])
    assert KEY not in scrub(f"leaked {KEY} bare", [KEY])
    assert redact_url("https://x.org/a?id=1") == "https://x.org/a?id=1"


# -- key discovery -------------------------------------------------------------------------


def test_load_fred_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("bea_api_key=" + "A" * 36 + "\nfec_api_key=" + "a" * 40 + "\n", encoding="utf-8")
    assert fred.load_fred_key(env) is None  # 36 and 40 chars: not FRED-shaped
    env.write_text(f"other_name={KEY}\nfec_api_key={'a' * 40}\n", encoding="utf-8")
    assert fred.load_fred_key(env) == KEY  # 32-char lowercase alphanumeric, any name
    env.write_text(f"FRED_API_KEY='{KEY}'\n", encoding="utf-8")
    assert fred.load_fred_key(env) == KEY
    assert fred.load_fred_key(tmp_path / "missing") is None
    env.write_text("fred_api_key=" + "A" * 32 + "\n", encoding="utf-8")
    assert fred.load_fred_key(env) == "A" * 32  # named entry is taken as is


# -- http.post_json ------------------------------------------------------------------------


def test_post_json_sends_json_body():
    sess = Session({"https://h.test/": Resp(200, b"{}")})
    c = h.HttpClient(session=sess, min_interval=0)
    r = c.post_json("https://h.test/api", [{"a": 1}])
    assert r.ok
    assert sess.calls == [("POST", "https://h.test/api", [{"a": 1}])]


# -- FRED ----------------------------------------------------------------------------------

CSV = b"observation_date,CPIAUCSL\n1947-01-01,21.480\n1947-02-01,.\n1947-03-01,22.000\n"
PAGE = (
    b'<p>Updated: <span title="Nov 10, 2026 8:12 AM CST"> x</span></p>'
    b'Next Release Date: <span class="a">Dec 10, 2026</span>'
)
CSV_URL = fred.CSV_URL.format(id="CPIAUCSL")
ALFRED = (
    "https://alfred.stlouisfed.org/series/downloaddata",
    Resp(200, b'<option value="2026-11-10">x</option>'),
)
CPI = Series("US", "fred", "CPIAUCSL", "CPI", "headline", "index", "SA")


def test_fred_keyless_stores_csv_and_manifest(tmp_path):
    st = store(
        tmp_path,
        {
            CSV_URL: Resp(200, CSV),
            fred.PAGE_URL.format(id="CPIAUCSL"): Resp(200, PAGE),
            ALFRED[0]: ALFRED[1],
        },
    )
    assert fred.fetch_all(st, (CPI,)) == "keyless"
    vd = next(r for r in manifest(st) if r["kind"] == "vintage_dates")
    assert vd["summary"]["CPIAUCSL"]["n"] == 1
    recs = manifest(st)
    csv_rec = next(r for r in recs if r["kind"] == "observations")
    assert csv_rec["summary"]["CPIAUCSL"] == {"first": "1947-01-01", "last": "1947-03-01", "n": 2}
    assert csv_rec["source_updated"] == "Nov 10, 2026 8:12 AM CST"
    assert csv_rec["next_release_date"] == "Dec 10, 2026"
    assert csv_rec["auth_mode"] == "keyless"
    assert csv_rec["retrieved_at"].endswith("Z")
    assert (tmp_path / "macro" / "fred" / "observations" / "CPIAUCSL").exists()


def test_fred_rejects_wrong_header_and_404(tmp_path):
    st = store(
        tmp_path,
        {
            CSV_URL: Resp(200, b"observation_date,OTHER\n2020-01-01,1\n"),
            "https://fred.stlouisfed.org/series": Resp(404),
            ALFRED[0]: ALFRED[1],
        },
    )
    fred.fetch_all(st, (CPI,))
    assert st.failures and all(
        r["raw_path"] is None for r in manifest(st) if r["kind"] != "vintage_dates"
    )
    assert any("unexpected CSV header" in (r["error"] or "") for r in manifest(st))
    assert not (tmp_path / "macro" / "fred" / "observations").exists()


def test_fred_blocked_by_robots(tmp_path):
    robots = {"https://fred.stlouisfed.org/robots.txt": Resp(200, b"User-agent: *\nDisallow: /\n")}
    st = store(tmp_path, robots)
    assert fred.fetch_all(st, (CPI,)) == "blocked"
    assert not st.manifest.exists()


def test_raw_files_are_write_once_and_unchanged_is_not_duplicated(tmp_path):
    t = iter(
        [
            datetime(2026, 12, 1, tzinfo=UTC),
            datetime(2026, 12, 2, tzinfo=UTC),
            datetime(2026, 12, 3, tzinfo=UTC),
        ]
    )
    st = store(
        tmp_path,
        {CSV_URL: [Resp(200, CSV), Resp(200, CSV), Resp(200, CSV + b"1947-04-01,23\n")]},
        now=lambda: next(t),
    )
    for _ in range(3):
        st.fetch(
            source="fred",
            kind="observations",
            name="CPIAUCSL",
            ext="csv",
            url=CSV_URL,
            inspect=fred.inspect_csv("CPIAUCSL"),
        )
    files = sorted((tmp_path / "macro" / "fred" / "observations" / "CPIAUCSL").glob("*.csv"))
    assert len(files) == 2  # identical second retrieval wrote nothing
    assert [r["unchanged"] for r in manifest(st)] == [False, True, False]
    assert files[0].read_bytes() == CSV  # earlier file untouched by the later release


def test_fred_api_key_never_reaches_manifest_files_or_logs(tmp_path, caplog):
    boom = requests.ConnectionError(
        f"HTTPSConnectionPool: Max retries exceeded with url: /fred/series?series_id=CPIAUCSL&api_key={KEY}"
    )
    meta = json.dumps(
        {
            "seriess": [
                {
                    "id": "CPIAUCSL",
                    "last_updated": "2026-11-10 07:44:02-06",
                    "observation_start": "1947-01-01",
                    "observation_end": "2026-10-01",
                }
            ]
        }
    )
    obs = json.dumps({"observations": [{"date": "1947-01-01", "value": "21.48"}]})
    routes = {
        f"{fred.API}/series?": Resp(200, meta.encode(), "application/json"),
        f"{fred.API}/series/observations": [boom] * 4,
        f"{fred.API}/series/vintagedates": Resp(
            200, b'{"vintage_dates": ["1947-01-01", "2026-11-10"]}'
        ),
    }
    st = store(tmp_path, routes, secrets=[KEY], auth_mode="api_key")
    try:
        with caplog.at_level(logging.DEBUG):
            fred.fetch_series(st, CPI, KEY)
        assert any(
            r["kind"] == "vintagedates" and r["summary"]["vintage_dates"]["n"] == 2
            for r in manifest(st)
        )
        failed = [r for r in manifest(st) if r["error"]]
        assert failed and "REDACTED" in failed[0]["error"]
        assert KEY not in caplog.text
        everything = st.manifest.read_text(encoding="utf-8") + "".join(
            p.read_text(encoding="utf-8")
            for p in (tmp_path / "macro").rglob("*")
            if p.is_file() and p.suffix == ".json"
        )
        assert KEY not in everything
        assert "api_key=REDACTED" in everything
        # and a successful key-mode observations response is also stored without the key in the URL
        routes[f"{fred.API}/series/observations"] = Resp(200, obs.encode(), "application/json")
        fred.fetch_series(st, CPI, KEY)
        assert KEY not in st.manifest.read_text(encoding="utf-8")
    finally:
        logging.getLogger("cb_nlp.ingest.http").filters.clear()


# -- StatCan -------------------------------------------------------------------------------

WDS = statcan.WDS


def _vec_body(vid=41690973):
    return json.dumps(
        [
            {
                "status": "SUCCESS",
                "object": {
                    "vectorId": vid,
                    "vectorDataPoint": [
                        {"refPer": "1914-01-01", "value": 6.0, "releaseTime": "2007-06-19T07:00"},
                        {"refPer": "2026-10-01", "value": 170.4, "releaseTime": "2026-11-16T08:30"},
                    ],
                },
            }
        ]
    ).encode()


def test_statcan_vector_ok_and_item_failure(tmp_path):
    code = "v41690973"
    url = f'{WDS}/getDataFromVectorByReferencePeriodRange?vectorIds="41690973"&startRefPeriod=1900-01-01&endReferencePeriod=2026-12-01'
    st = store(tmp_path, {url: Resp(200, _vec_body())})
    f = st.fetch(
        source="statcan",
        kind="observations",
        name=code,
        ext="json",
        url=url,
        inspect=statcan.inspect_vector(code),
    )
    assert f and f.record["summary"][code] == {"first": "1914-01-01", "last": "2026-10-01", "n": 2}
    assert f.record["source_updated"] == "2026-11-16T08:30"
    bad = json.dumps([{"status": "FAILED", "object": {"responseStatusCode": 2}}]).encode()
    st2 = store(tmp_path / "b", {url: Resp(200, bad)})
    assert (
        st2.fetch(
            source="statcan",
            kind="observations",
            name=code,
            ext="json",
            url=url,
            inspect=statcan.inspect_vector(code),
        )
        is None
    )
    assert "WDS item status FAILED" in st2.failures[0]["error"]
    st3 = store(tmp_path / "c", {url: Resp(200, _vec_body(999))})
    assert (
        st3.fetch(
            source="statcan",
            kind="observations",
            name=code,
            ext="json",
            url=url,
            inspect=statcan.inspect_vector(code),
        )
        is None
    )


def test_statcan_post_body_recorded_and_vector_mapping_checked(tmp_path):
    body = [{"productId": 18100004, "coordinate": "2.2.0.0.0.0.0.0.0.0"}]
    ok = json.dumps(
        [
            {
                "status": "SUCCESS",
                "object": {"coordinate": body[0]["coordinate"], "vectorId": 41690973},
            }
        ]
    ).encode()
    st = store(tmp_path, {f"{WDS}/getSeriesInfoFromCubePidCoord": [Resp(200, ok), Resp(200, ok)]})
    url = f"{WDS}/getSeriesInfoFromCubePidCoord"
    f = st.fetch(
        source="statcan",
        kind="series_info",
        name="18100004",
        ext="json",
        url=url,
        body=body,
        inspect=statcan.inspect_series_info({body[0]["coordinate"]: "v41690973"}),
    )
    assert f and manifest(st)[0]["body"] == body and manifest(st)[0]["method"] == "POST"
    assert (
        st.fetch(
            source="statcan",
            kind="series_info",
            name="x",
            ext="json",
            url=url,
            body=body,
            inspect=statcan.inspect_series_info({body[0]["coordinate"]: "v1"}),
        )
        is None
    )
    assert "vector mismatch" in st.failures[0]["error"]


def test_statcan_registry_is_consistent():
    vectors = [s.code for _, _, s in STATCAN_SERIES]
    assert len(vectors) == len(set(vectors))
    assert all(c.count(".") == 9 for _, c, _ in STATCAN_SERIES)


# -- Eurostat ------------------------------------------------------------------------------


def _js():
    # dims: freq(1) x unit(2) x coicop18(1) x geo(2) x time(3): flat index = u*6 + g*3 + t
    return {
        "id": ["freq", "unit", "coicop18", "geo", "time"],
        "size": [1, 2, 1, 2, 3],
        "updated": "2026-12-01T11:00:00+0100",
        "dimension": {
            "freq": {"category": {"index": {"M": 0}}},
            "unit": {"category": {"index": {"I15": 0, "RCH_A": 1}}},
            "coicop18": {"category": {"index": {"TOTAL": 0}}},
            "geo": {"category": {"index": {"EA": 0, "EA20": 1}}},
            "time": {"category": {"index": {"2026-01": 0, "2026-02": 1, "2026-03": 2}}},
        },
        "value": {
            "0": 100.0,
            "1": 101.0,
            "3": 99.0,
            "4": 99.5,
            "5": 99.9,
            "6": 1.0,
            "9": 2.0,
            "10": 2.5,
        },
        "status": {"4": "p"},
    }


def test_jsonstat_flatten_and_inspect():
    s = eurostat.jsonstat_series(_js())
    assert s["I15/TOTAL/EA"] == [
        ("2026-01", 100.0, None),
        ("2026-02", 101.0, None),
        ("2026-03", None, None),
    ]
    assert s["I15/TOTAL/EA20"][1] == ("2026-02", 99.5, "p")
    assert s["RCH_A/TOTAL/EA20"][0] == ("2026-01", 2.0, None)
    insp = eurostat.inspect_dataset("prc_hicp_minr")(json.dumps(_js()).encode())
    assert insp.error is None and insp.source_updated == "2026-12-01T11:00:00+0100"
    assert insp.summary["prc_hicp_minr/I15/TOTAL/EA"] == {
        "first": "2026-01",
        "last": "2026-02",
        "n": 2,
    }
    assert eurostat.inspect_dataset("x")(b'{"error": "bad"}').error


def test_eurostat_url_and_registry():
    u = eurostat.dataset_url("prc_hicp_minr", "coicop18", ["TOTAL"], ["I15", "RCH_A"])
    assert u.endswith("geo=EA&geo=EA20&coicop18=TOTAL&unit=I15&unit=RCH_A")
    assert len({s.code for s in ALL_SERIES}) == len(ALL_SERIES)


def test_fetch_all_registers_key_even_if_store_was_built_without_it(tmp_path, caplog):
    boom = requests.ConnectionError(f"Max retries exceeded with url: /fred/series?api_key={KEY}")
    st = store(tmp_path, {f"{fred.API}/series": [boom, boom] * 4})
    try:
        with caplog.at_level(logging.DEBUG):
            assert fred.fetch_all(st, (CPI,), key=KEY) == "api_key"
        assert st.failures and KEY not in caplog.text
        assert KEY not in st.manifest.read_text(encoding="utf-8")
    finally:
        logging.getLogger("cb_nlp.ingest.http").filters.clear()


def test_malformed_bodies_are_failures_not_crashes():
    assert fred._json_inspect(fred._check_obs("X"))(
        b'{"observations": [{"date": "2020-01-01"}]}'
    ).error
    assert fred._json_inspect(fred._check_vintages)(b'{"vintage_dates": null}').error
    assert fred._json_inspect(fred._check_series)(b'{"seriess": [{}]}').error
    assert fred._json_inspect(fred._check_series)(
        b'{"error_code": 400, "error_message": "x"}'
    ).error
    ok_empty = json.dumps(
        [{"status": "SUCCESS", "object": {"vectorId": 1, "vectorDataPoint": []}}]
    ).encode()
    assert statcan.inspect_vector("v1")(ok_empty).error
    no_ref = json.dumps(
        [{"status": "SUCCESS", "object": {"vectorId": 1, "vectorDataPoint": [{"value": 1}]}}]
    ).encode()
    assert statcan.inspect_vector("v1")(no_ref).error
    assert statcan.inspect_metadata(1)(b'[{"status": "SUCCESS", "object": null}]').error
    assert eurostat.inspect_dataset("x")(b'{"value": {"0": 1}, "id": ["time"]}').error


def test_registry_concepts_and_sa_labels():
    from cb_nlp.ingest.macro.registry import CORE_CONCEPTS

    by = {s.code: s for s in ALL_SERIES}
    assert by["PCEPI"].concept == "headline_alt" and by["PCEPI"].concept not in CORE_CONCEPTS
    assert by["PCEPILFE"].concept in CORE_CONCEPTS
    assert by["v112593704"].concept == "headline_alt"
    assert by["v1481215116"].sa == "UNSPEC"
    assert all(s.sa == "NSA" for s in ALL_SERIES if s.source == "eurostat")
    assert not any("I96" in s.code for s in ALL_SERIES)


def test_fred_vintages_keyed_request_is_redacted_and_paged(tmp_path, caplog):
    def page(rows, count, offset):
        body = {"count": count, "limit": 2, "offset": offset, "observations": rows}
        return Resp(200, json.dumps(body).encode(), "application/json")

    o = lambda d, rs: {
        "realtime_start": rs,
        "realtime_end": "9999-12-31",
        "date": d,
        "value": "1.0",
    }
    routes = {
        f"{fred.API}/series/observations": [
            page([o("2020-01-01", "2020-02-01"), o("2020-02-01", "2020-03-01")], 3, 0),
            page([o("2020-03-01", "2020-04-01")], 3, 2),
        ]
    }
    st = store(tmp_path, routes, secrets=[KEY], auth_mode="api_key")
    monkey = fred.VINTAGE_LIMIT
    try:
        fred.VINTAGE_LIMIT = 2
        with caplog.at_level(logging.DEBUG):
            assert fred.fetch_vintages(st, "CPIAUCSL", KEY) == 2
    finally:
        fred.VINTAGE_LIMIT = monkey
        logging.getLogger("cb_nlp.ingest.http").filters.clear()
    recs = manifest(st)
    assert [r["name"] for r in recs] == ["CPIAUCSL", "CPIAUCSL_p2"]
    assert all("realtime_start=1776-07-04&realtime_end=9999-12-31" in r["url"] for r in recs)
    assert all("api_key=REDACTED" in r["url"] and KEY not in r["url"] for r in recs)
    assert recs[0]["summary"]["CPIAUCSL"]["vintages"] == 2
    assert KEY not in caplog.text
