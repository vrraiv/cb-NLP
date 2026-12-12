"""Processed macro tables: timestamps, known_from rules, as-of slices, roles, meeting_macro.

Fixtures only; no network and no real raw store.
"""

import dataclasses
import json
from datetime import date

import pandas as pd
import pytest

from cb_nlp.ingest.macro import build as b
from cb_nlp.ingest.macro import fred, oecd, rtd
from cb_nlp.ingest.macro.catalogue import BY_ID, ECONOMY_OF_BANK, ROLES, SERIES, Role
from cb_nlp.ingest.macro.meeting_macro import (
    asof_slice,
    build_meeting_macro,
    change_pp,
    compute_rates,
)

D = date


def test_normalise_source_updated_three_formats():
    assert b.normalise_source_updated("fred", "Nov 10, 2026 8:12 AM CST") == "2026-11-10T14:12:00Z"
    assert b.normalise_source_updated("fred", "Jul 10, 2026 8:12 AM CDT") == "2026-07-10T13:12:00Z"
    assert b.normalise_source_updated("statcan", "2026-11-16T08:30") == "2026-11-16T13:30:00Z"
    assert (
        b.normalise_source_updated("eurostat", "2026-12-01T11:00:00+0100") == "2026-12-01T10:00:00Z"
    )
    assert b.normalise_source_updated("fred", "garbage") is None
    assert b.normalise_source_updated("statcan", None) is None


def test_catalogue_ids_roles_and_naming():
    ids = [s.series_id for s in SERIES]
    assert len(ids) == len(set(ids))
    economies = set(ECONOMY_OF_BANK.values())
    assert all(i == i.lower() and i.split(".")[0] in economies for i in ids)
    assert all(i.startswith(f"{s.economy}.{s.concept}") for i, s in zip(ids, SERIES, strict=True))
    assert {r.series_id for r in ROLES} <= set(ids)
    b.check_role_conflicts(b.build_roles())
    for s in SERIES:
        assert s.twin is None or BY_ID[s.twin].twin == s.series_id


def test_role_overlap_is_rejected():
    r = Role("us.pce.core", "fed", "watched", D(2012, 1, 1), None, "x")
    r2 = Role("us.pce.core", "fed", "preferred_core", D(2015, 1, 1), None, "x")
    with pytest.raises(ValueError):
        b.check_role_conflicts(pd.DataFrame([r.__dict__, r2.__dict__]))


def test_canada_roles_switch_at_2017():
    roles = b.build_roles()
    from cb_nlp.ingest.macro.meeting_macro import role_on

    assert role_on(roles, "ca.cpi.core.cpix.nsa", "boc", D(2016, 12, 7)) == "preferred_core"
    assert role_on(roles, "ca.cpi.core.cpix.nsa", "boc", D(2017, 1, 18)) is None
    assert role_on(roles, "ca.cpi.core.trim", "boc", D(2016, 12, 7)) is None
    assert role_on(roles, "ca.cpi.core.trim", "boc", D(2017, 1, 18)) == "preferred_core"
    assert "ca.cpi.core.common" not in set(roles.series_id)  # CPI-common dropped by decision
    assert role_on(roles, "us.pce.headline", "fed", D(2026, 1, 1)) == "target"


def _obs(rows):
    cols = [
        "series_id",
        "period_start",
        "value",
        "known_from",
        "known_from_basis",
        "is_first_release",
        "is_latest",
        "status",
        "source_flag",
        "base_period",
        "raw_path",
        "flags",
    ]
    return pd.DataFrame(
        [
            (sid, p, v, kf, "release_calendar", None, True, "final", None, base, "x", None)
            for sid, p, v, kf, base in rows
        ],
        columns=cols,
    )


def test_asof_slice_uses_newest_vintage_strictly_before_t():
    o = _obs(
        [
            ("s", D(2026, 1, 1), 100.0, D(2026, 2, 10), "b"),
            ("s", D(2026, 1, 1), 101.0, D(2026, 3, 10), "b"),  # revision
            ("s", D(2026, 2, 1), 102.0, D(2026, 3, 10), "b"),
        ]
    )
    s1 = asof_slice(o, D(2026, 3, 10))  # same-day rows excluded
    assert s1.value.tolist() == [100.0]
    s2 = asof_slice(o, D(2026, 3, 11))
    assert s2.sort_values("period_start").value.tolist() == [101.0, 102.0]
    assert len(asof_slice(o, D(2026, 3, 10), strict=False)) == 2


def test_compute_rates_in_slice_and_base_mismatch():
    rows = [
        ("s", D(2025, 5, 1), 310.0, D(2025, 6, 10), "82"),
        ("s", D(2026, 4, 1), 319.2, D(2026, 5, 10), "82"),
        ("s", D(2026, 5, 1), 320.0, D(2026, 6, 10), "82"),
    ]
    sl = asof_slice(_obs(rows), D(2026, 7, 1))
    yoy, chg, flag = compute_rates("index", "sa", False, sl, D(2026, 5, 1), 320.0, "82")
    assert yoy == pytest.approx(100 * (320 / 310 - 1)) and chg == pytest.approx(
        100 * (320 / 319.2 - 1)
    )
    yoy, chg, flag = compute_rates("index", "nsa", False, sl, D(2026, 5, 1), 320.0, "82")
    assert chg is None  # m/m only from SA
    yoy, chg, flag = compute_rates("index", "sa", True, sl, D(2026, 5, 1), 320.0, "82")
    assert yoy is None  # NSA twin exists: y/y comes from the NSA series
    yoy, chg, flag = compute_rates("index", "nsa", False, sl, D(2026, 5, 1), 320.0, "2015")
    assert yoy is None and flag == "yoy_base_mismatch"
    assert compute_rates("rate_yoy_pct", "unspec", False, sl, D(2026, 5, 1), 1.8, None) == (
        1.8,
        None,
        None,
    )


def _write_csv(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_series_observations_calendar_lag_and_snapshots(tmp_path):
    spec = dataclasses.replace(BY_ID["us.pce.headline"], release_group="us.pce")  # latest-only path
    p1 = _write_csv(
        tmp_path, "a.csv", "observation_date,PCEPI\n2026-01-01,100.0\n2026-02-01,101.0\n"
    )
    p2 = _write_csv(
        tmp_path,
        "b.csv",
        "observation_date,PCEPI\n2026-01-01,100.5\n2026-02-01,101.0\n2026-03-01,102.0\n",
    )
    s1 = b.Snapshot("raw/a.csv", D(2026, 3, 5), "2026-03-05T00:00:00Z", None, p1)
    s2 = b.Snapshot("raw/b.csv", D(2026, 4, 5), "2026-04-05T00:00:00Z", None, p2)
    rel = {("us.pce", D(2026, 1, 1)): D(2026, 2, 27)}
    rows = pd.DataFrame(b.build_series_observations(spec, [s1, s2], rel))
    jan = rows[rows.period_start == D(2026, 1, 1)].sort_values("known_from")
    assert jan.known_from.tolist() == [D(2026, 2, 27), D(2026, 4, 5)]
    assert jan.known_from_basis.tolist() == ["release_calendar", "own_snapshot"]
    assert jan.is_latest.tolist() == [False, True] and jan.value.tolist() == [100.0, 100.5]
    feb = rows[rows.period_start == D(2026, 2, 1)]
    assert len(feb) == 1 and feb.known_from_basis.iloc[0] == "lag_rule"
    assert feb.known_from.iloc[0] == D(2026, 2, 28) + pd.Timedelta(days=31).to_pytimedelta()
    assert feb["flags"].iloc[0] == "known_from_approx"
    assert (rows.known_from > rows.period_start).all()


def test_back_cast_clamp_for_trim(tmp_path):
    spec = BY_ID["ca.cpi.core.trim"]
    pts = [
        {"refPer": "2015-06-01", "value": 1.5, "releaseTime": "2026-11-16T08:30", "symbolCode": 0},
        {"refPer": "2017-01-01", "value": 1.6, "releaseTime": "2026-11-16T08:30", "symbolCode": 0},
    ]
    p = tmp_path / "v.json"
    p.write_text(
        json.dumps(
            [{"status": "SUCCESS", "object": {"vectorId": 108785715, "vectorDataPoint": pts}}]
        )
    )
    snap = b.Snapshot("raw/v.json", D(2026, 12, 5), "2026-12-05T00:00:00Z", None, p)
    rows = pd.DataFrame(b.build_series_observations(spec, [snap], {})).sort_values("period_start")
    assert rows.known_from.iloc[0] == D(2016, 12, 22)
    assert rows.known_from_basis.iloc[0] == "first_published_clamp"
    assert rows.known_from_basis.iloc[1] == "lag_rule"  # 2017-02-23: after the clamp


def test_headline_source_release_time_only_when_plausible(tmp_path):
    spec = BY_ID["ca.cpi.headline.nsa"]
    pts = [
        {
            "refPer": "2015-06-01",
            "value": 127.2,
            "releaseTime": "2021-07-28T08:30",
            "symbolCode": 0,
        },
        {
            "refPer": "2026-10-01",
            "value": 170.4,
            "releaseTime": "2026-11-16T08:30",
            "symbolCode": 0,
        },
    ]
    p = tmp_path / "h.json"
    p.write_text(
        json.dumps(
            [{"status": "SUCCESS", "object": {"vectorId": 41690973, "vectorDataPoint": pts}}]
        )
    )
    snap = b.Snapshot("raw/h.json", D(2026, 12, 5), "2026-12-05T00:00:00Z", None, p)
    rows = pd.DataFrame(b.build_series_observations(spec, [snap], {})).sort_values("period_start")
    assert rows.known_from_basis.tolist() == ["lag_rule", "source_release_time"]
    assert rows.known_from.iloc[1] == D(2026, 11, 16)
    assert rows.is_first_release.tolist() == [True, True]  # NSA CPI is never revised


def test_alfred_vintage_page_parsing():
    html = '<select><option value="1972-07-21">x</option><option value="2026-11-10">y</option></select><option value="">'
    assert fred.parse_vintage_dates(html) == ["1972-07-21", "2026-11-10"]
    assert fred.inspect_vintage_page("X")(b"<html></html>").error


def test_meeting_macro_strict_same_day_flag_and_roles():
    o = _obs(
        [
            ("us.pce.headline", D(2024, 3, 1), 120.0, D(2024, 4, 26), "2017"),
            ("us.pce.headline", D(2023, 3, 1), 117.0, D(2023, 4, 28), "2017"),
            (
                "us.pce.headline",
                D(2024, 4, 1),
                120.3,
                D(2024, 5, 31),
                "2017",
            ),  # released on meeting day
        ]
    )
    series = pd.DataFrame(
        [{"series_id": "us.pce.headline", "economy": "us", "measure": "index", "seas_adj": "sa"}]
    )
    meetings = pd.DataFrame(
        [
            {"meeting_id": "fed_20240531", "bank": "fed", "announcement_date": D(2024, 5, 31)},
            {"meeting_id": "boj_20240531", "bank": "boj", "announcement_date": D(2024, 5, 31)},
        ]
    )
    mm = build_meeting_macro(o, series, b.build_roles(), meetings)
    assert len(mm) == 1  # only the Fed's own economy; boj is not in scope
    r = mm.iloc[0]
    assert r.period_start == D(2024, 3, 1) and r.same_day_release and r.role == "target"
    assert r.age_days == 35 and r.yoy == pytest.approx(100 * (120 / 117 - 1))
    assert r.known_from < r.asof_date


def test_validate_catches_bad_known_from():
    o = _obs([("s", D(2026, 1, 1), 1.0, D(2025, 12, 1), "b")])
    problems = b.validate(o, pd.DataFrame(columns=b.RELEASE_COLS), [{"raw_path": "x"}])
    assert any("known_from <= period_start" in p for p in problems)


def test_fred_api_stamp_and_vintage_support():
    assert b.normalise_source_updated("fred", "2026-11-10 07:44:02-06") == "2026-11-10T13:44:02Z"
    assert {s.vintage_support for s in SERIES if s.source == "fred"} == {"alfred"}
    assert "ca.cpi.core.common" not in BY_ID


def _manifest_entry(source, kind, name, raw_path):
    return {
        "source": source,
        "kind": kind,
        "name": name,
        "raw_path": raw_path,
        "error": None,
        "retrieved_at": "2026-12-05T10:00:00Z",
        "source_updated": None,
    }


def test_alfred_vintages_to_rows(tmp_path):
    obs = [
        {
            "realtime_start": "2026-02-27",
            "realtime_end": "2026-03-26",
            "date": "2026-01-01",
            "value": "100.0",
        },
        {
            "realtime_start": "2026-03-27",
            "realtime_end": "9999-12-31",
            "date": "2026-01-01",
            "value": "100.4",
        },
        {
            "realtime_start": "2026-03-27",
            "realtime_end": "9999-12-31",
            "date": "2026-02-01",
            "value": "101.0",
        },
        {
            "realtime_start": "1972-07-21",
            "realtime_end": "9999-12-31",
            "date": "1950-01-01",
            "value": ".",
        },
    ]
    f = tmp_path / "v.json"
    f.write_text(json.dumps({"observations": obs}))
    man = [_manifest_entry("fred", "vintages", "PCEPI", "v.json")]
    rows = pd.DataFrame(b.build_vintage_observations(BY_ID["us.pce.headline"], man, tmp_path))
    jan = rows[rows.period_start == D(2026, 1, 1)].sort_values("known_from")
    assert jan.known_from.tolist() == [D(2026, 2, 27), D(2026, 3, 27)]
    assert set(jan.known_from_basis) == {"alfred"}
    assert jan.is_first_release.tolist() == [True, False] and jan.is_latest.tolist() == [
        False,
        True,
    ]
    assert (rows.period_start != D(1950, 1, 1)).all()  # "." is a missing value, no row
    assert b.build_vintage_observations(BY_ID["us.cpi.core.sa"], man, tmp_path) is None


RTD_HEAD = "KEY,TIME_PERIOD,OBS_VALUE,ACTION,VALID_FROM,VALID_TO,UNIT_INDEX_BASE\n"


def _rtd(rows):
    return (
        RTD_HEAD
        + "".join(f"RTD.M.S0.N.P_C_OV.X,{p},{v},{a},{vf},,2025 = 100\n" for p, v, a, vf in rows)
    ).encode()


def test_rtd_parse_regimes_and_ignored_rows():
    rows = [
        ("2015-01", 100.0, "Replace", "2015-02-03T14:30:00Z"),
        ("2015-02", 100.5, "Replace", "2015-02-03T14:30:00Z"),
        ("2015-02", 100.6, "Replace", "2015-03-10T14:30:00Z"),  # ordinary revision
        ("2015-01", 50.0, "Replace", "2015-04-14T14:30:00Z"),
        ("2015-02", 50.3, "Replace", "2015-04-14T14:30:00Z"),  # rebasing
        ("2015-03", "", "Replace", "2015-04-14T14:30:00Z"),
        ("2015-01", "", "Delete", ""),
    ]
    parsed, ignored = rtd.parse_rtd(_rtd(rows[:6] + [rows[6][:3] + ("2015-05-01T00:00:00Z",)]))
    assert ignored == 2 and len(parsed) == 5
    assert [r.base for r in parsed[:3]] == [
        "rtd_regime_2015-02-03"
    ] * 3  # revision keeps the regime
    assert {r.base for r in parsed[3:]} == {"rtd_regime_2015-04-14"}  # UNIT_INDEX_BASE is ignored
    assert parsed[0].vintage == D(2015, 2, 3)
    assert (
        rtd.inspect_rtd("M.S0.N.P_C_OV.X")(_rtd(rows[:5])).summary["M.S0.N.P_C_OV.X"]["vintages"]
        == 3
    )
    assert rtd.inspect_rtd("other")(_rtd(rows[:5])).error


def test_oecd_edition_rule_regimes_and_changes_only():
    head = "REF_AREA,MEASURE,EDITION,TIME_PERIOD,OBS_VALUE\n"
    lines = [
        ("201901", "2018-11", 100.0),
        ("201901", "2018-12", 100.2),
        ("201902", "2018-11", 100.0),
        ("201902", "2018-12", 100.2),
        ("201902", "2019-01", 100.5),  # new period only
        ("201903", "2018-11", 99.0),
        ("201903", "2018-12", 99.2),
        ("201903", "2019-01", 99.5),
    ]  # rebasing
    content = (head + "".join(f"CAN,CP,{e},{p},{v}\n" for e, p, v in lines)).encode()
    rows = oecd.parse_oecd(content)
    assert [(r.edition, r.period.isoformat()[:7]) for r in rows] == [
        ("201901", "2018-11"),
        ("201901", "2018-12"),
        ("201902", "2019-01"),
        ("201903", "2018-11"),
        ("201903", "2018-12"),
        ("201903", "2019-01"),
    ]
    assert rows[0].known_from == D(2019, 2, 1) and rows[2].known_from == D(2019, 3, 1)
    assert [r.regime for r in rows] == ["201901"] * 3 + ["201903"] * 3
    assert oecd.edition_known_from("201912") == D(2020, 1, 1)


def test_finish_keeps_changes_and_marks_latest():
    spec = BY_ID["ea.cpi.headline.rtd"]
    r = lambda v, kf, base="b": b._row(spec, D(2020, 1, 1), v, kf, "rtd_vintage", "x", base, None)
    out = b._finish(
        [r(1.0, D(2020, 3, 1)), r(1.0, D(2020, 4, 1)), r(2.0, D(2020, 5, 1)), r(2.0, D(2020, 5, 1))]
    )
    assert [(x["value"], x["is_latest"]) for x in out] == [(1.0, False), (2.0, True)]


def _stes_csv(rows):
    head = "STRUCTURE,REF_AREA,FREQ,MEASURE,UNIT_MEASURE,ACTIVITY,EDITION,TIME_PERIOD,OBS_VALUE\n"
    body = "".join(f"X,{a},{f},{m},{u},_T,{e},{p},{v}\n" for a, f, m, u, e, p, v in rows)
    return (head + body).encode()


def test_oecd_quarters_and_one_series_of_a_multi_series_file():
    assert oecd.period_start("2026-Q3") == date(2026, 7, 1)
    assert oecd.period_start("2026-10") == date(2026, 10, 1)
    raw = _stes_csv([
        ("EA19", "M", "UNEMP", "PT_LF", "202302", "2022-12", "6.6"),
        ("EA19", "Q", "B1GQ_Q", "XDC", "202302", "2022-Q4", "100"),
        ("EA20", "M", "UNEMP", "PT_LF", "202304", "2022-12", "6.7"),  # the splice: EA20 later
        ("EA20", "M", "UNEMP", "PT_LF", "202304", "2023-02", "6.6"),
    ])  # fmt: skip
    rows = oecd.parse_oecd(raw, "M.UNEMP.PT_LF")
    assert [(r.period, r.value, r.edition) for r in rows] == [
        (date(2022, 12, 1), 6.6, "202302"),
        (date(2022, 12, 1), 6.7, "202304"),
        (date(2023, 2, 1), 6.6, "202304"),
    ]
    assert rows[0].known_from == date(2023, 3, 1)
    gdp = oecd.parse_oecd(raw, "Q.B1GQ_Q.XDC")
    assert [(r.period, r.value) for r in gdp] == [(date(2022, 10, 1), 100.0)]


def test_oecd_edition_with_two_areas_is_refused():
    raw = _stes_csv([
        ("EA19", "M", "UNEMP", "PT_LF", "202304", "2023-02", "6.6"),
        ("EA20", "M", "UNEMP", "PT_LF", "202304", "2023-02", "6.6"),
    ])  # fmt: skip
    with pytest.raises(ValueError, match="holds EA19 and EA20"):
        oecd.parse_oecd(raw, "M.UNEMP.PT_LF")


def test_change_in_points_over_six_months_works_for_months_and_quarters():
    def sl(values):
        return pd.DataFrame({"period_start": list(values), "value": list(values.values())})

    monthly = sl({date(2026, m, 1): 4.0 + 0.1 * m for m in range(1, 11)})
    chg, interpolated = change_pp(monthly, date(2026, 10, 1), 5.0)
    assert chg == pytest.approx(0.6) and not interpolated
    quarterly = sl({date(2025, 10, 1): 2.0, date(2026, 1, 1): 2.2, date(2026, 4, 1): 2.5})
    assert change_pp(quarterly, date(2026, 4, 1), 2.5, monthly=False)[0] == pytest.approx(0.5)
    assert change_pp(monthly, date(2026, 3, 1), 4.3) == (None, False)  # nothing 6 months back


def test_a_single_missing_month_is_interpolated_and_flagged():
    # US unemployment for October 2025 was never published: the mean of September and November.
    values = {date(2025, 9, 1): 4.4, date(2025, 11, 1): 4.6, date(2026, 4, 1): 4.3}
    snap = pd.DataFrame({"period_start": list(values), "value": list(values.values())})
    chg, interpolated = change_pp(snap, date(2026, 4, 1), 4.3)
    assert interpolated and chg == pytest.approx(4.3 - 4.5)
    del values[date(2025, 11, 1)]  # two months missing: no guess
    snap = pd.DataFrame({"period_start": list(values), "value": list(values.values())})
    assert change_pp(snap, date(2026, 4, 1), 4.3) == (None, False)
    quarterly = pd.DataFrame({"period_start": [date(2025, 7, 1), date(2026, 4, 1)],
                              "value": [2.0, 2.5]})  # fmt: skip
    assert change_pp(quarterly, date(2026, 4, 1), 2.5, monthly=False) == (None, False)


def test_growth_inside_one_edition_ignores_regime_labels():
    # The year-earlier quarter was not revised by the benchmark revision: same value in the new
    # edition, old label. Its growth is the one consistent with the revision.
    snap = pd.DataFrame(
        {"period_start": [date(2016, 7, 1), date(2017, 7, 1)], "value": [100.0, 102.0],
         "base_period": ["oecd_regime_201706", "oecd_regime_201709"]}
    )  # fmt: skip
    args = ("volume", "unspec", False, snap, date(2017, 7, 1), 102.0, "oecd_regime_201709")
    assert compute_rates(*args) == (None, None, "yoy_base_mismatch")
    yoy, _, flag = compute_rates(*args, one_edition=True)
    assert yoy == pytest.approx(2.0) and flag is None


def _bis_csv(rows):
    head = "FREQ,REF_AREA,UNIT_MEASURE,TIME_PERIOD,OBS_VALUE\n"
    return (head + "".join(f"M,{a},771,{p},{v}\n" for a, p, v in rows)).encode()


def test_bis_cpi_monthly_and_quarterly_australia():
    from cb_nlp.ingest.macro import bis_cpi

    raw = _bis_csv([("US", "2025-09", "3.0"), ("US", "2025-10", "NaN"), ("US", "2025-11", "2.7"),
                    ("AU", "2026-04", "3.9"), ("AU", "2026-05", "3.9"), ("AU", "2026-06", "3.9"),
                    ("AU", "2026-07", "3.8"), ("AU", "2026-08", "3.8")])  # fmt: skip
    assert bis_cpi.parse(raw, "US") == [(date(2025, 9, 1), 3.0), (date(2025, 11, 1), 2.7)]
    assert bis_cpi.parse(raw, "AU", quarterly=True) == [
        (date(2026, 4, 1), 3.9),
        (date(2026, 7, 1), 3.8),
    ]
    bad = _bis_csv([("AU", "2026-04", "3.9"), ("AU", "2026-05", "4.0")])
    with pytest.raises(ValueError, match="months of a quarter differ"):
        bis_cpi.parse(bad, "AU", quarterly=True)


def test_quarterly_lag_runs_from_the_quarters_end():
    au, us = BY_ID["au.cpi.headline.bis"], BY_ID["us.cpi.headline.bis"]
    assert b.period_end(au, date(2026, 4, 1)) == date(2026, 6, 30)
    assert b.period_end(us, date(2026, 4, 1)) == date(2026, 4, 30)
    kf, basis, _ = b._known_from_first(au, b.Obs(date(2026, 4, 1), 3.9), {})
    assert kf == date(2026, 7, 30) and basis == "lag_rule"
