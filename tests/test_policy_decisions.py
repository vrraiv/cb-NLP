"""Offline tests for the policy-rate fetch parsers and the policy_decisions builder."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from cb_nlp.ingest.macro import policy_rates as src
from cb_nlp.normalize import policy_decisions as pdn
from cb_nlp.normalize.policy_decisions import Change, Obs, Regime


def daily(start: date, end: date, steps: dict[date, float], first: float) -> list[Obs]:
    """A daily series holding ``first`` until each step date, then that step's value."""
    out, value, day = [], first, start
    while day <= end:
        value = steps.get(day, value)
        out.append(Obs(day, value, "test"))
        day += timedelta(days=1)
    return out


ONE = (Regime("test_rate"),)


def rows_by_id(res: pdn.BankResult) -> dict[str, dict]:
    return {r["meeting_id"]: r for r in res.rows}


# -- parsers ---------------------------------------------------------------------------------


def test_parse_bis_treats_nan_as_missing_and_checks_area():
    body = (
        b"FREQ,REF_AREA,COMPILATION,TIME_PERIOD,OBS_VALUE\n"
        b"D,CA,target for the overnight rate,2015-01-20,1.0\n"
        b"D,CA,target for the overnight rate,2015-01-21,0.75\n"
        b"D,CA,target for the overnight rate,2015-01-24,NaN\n"
    )
    obs, note = src.parse_bis(body, "CA")
    assert obs == [(date(2015, 1, 20), 1.0), (date(2015, 1, 21), 0.75), (date(2015, 1, 24), None)]
    assert note == "target for the overnight rate"
    with pytest.raises(ValueError, match="not for area"):
        src.parse_bis(body, "US")


def test_parse_rbi_current_and_fred():
    html = b"<tr> <th> Policy Repo Rate </th> <td> : 6.00% </td> </tr>"
    assert src.parse_rbi_current(html) == 6.0
    with pytest.raises(ValueError):
        src.parse_rbi_current(b"<html>nothing</html>")
    fred = (
        b'{"observations":[{"date":"2015-12-17","value":"0.25"},{"date":"2015-12-18","value":"."}]}'
    )
    assert src.parse_fred_observations(fred) == [
        (date(2015, 12, 17), 0.25),
        (date(2015, 12, 18), None),
    ]


def test_fetch_urls_carry_no_personal_detail_and_fred_key_is_a_placeholder():
    assert "{key}" in src.FRED_URL and "api_key=" in src.FRED_URL
    assert "@" not in src.BIS_URL + src.ECB_URL + src.RBI_URL


# -- effective-date attribution --------------------------------------------------------------


def test_change_effective_after_announcement_goes_to_the_announcing_meeting():
    # announced 16 Dec, effective 17 Dec (Fed); announced 10 Mar, effective 16 Mar (ECB)
    obs = daily(
        date(2014, 12, 1),
        date(2016, 6, 30),
        {date(2015, 12, 17): 0.375, date(2016, 3, 16): 0.625},
        0.125,
    )
    meetings = [
        ("m_20151028", date(2015, 10, 28)),
        ("m_20151216", date(2015, 12, 16)),
        ("m_20160127", date(2016, 1, 27)),
        ("m_20160310", date(2016, 3, 10)),
        ("m_20160427", date(2016, 4, 27)),
    ]
    res = pdn.build_bank("x", obs, meetings, ONE)
    r = rows_by_id(res)
    assert res.problems == [] and res.unmatched == []
    assert [r[m]["action"] for m, _ in meetings] == ["hold", "hike", "hold", "hike", "hold"]
    hike = r["m_20151216"]
    # a same-day as-of join would read 0.125 on the 16th and call this a hold
    assert (hike["rate_before"], hike["rate_after"], hike["change_bp"]) == (0.125, 0.375, 25.0)
    assert hike["effective_date"] == date(2015, 12, 17)
    assert r["m_20160127"]["rate_before"] == r["m_20160127"]["rate_after"] == 0.375
    assert r["m_20160310"]["effective_date"] == date(2016, 3, 16)
    assert r["m_20160427"]["rate_before"] == 0.625


def test_change_with_no_meeting_within_the_lag_is_unmatched_not_forced():
    # an emergency cut on 16 Mar 2020 whose meeting is missing; previous meeting 29 Jan
    obs = daily(date(2014, 12, 1), date(2020, 6, 30), {date(2020, 3, 16): 0.25}, 1.75)
    meetings = [("m_20200129", date(2020, 1, 29)), ("m_20200429", date(2020, 4, 29))]
    res = pdn.build_bank("x", obs, meetings, ONE)
    r = rows_by_id(res)
    assert res.unmatched == [Change(date(2020, 3, 16), 1.75, 0.25)]
    assert res.problems == []  # the unmatched change is one of the reconciled pieces
    assert r["m_20200129"]["action"] == "hold" and r["m_20200129"]["rate_after"] == 1.75
    assert r["m_20200429"]["rate_before"] == r["m_20200429"]["rate_after"] == 0.25
    assert r["m_20200429"]["action"] == "hold"


def test_two_changes_on_one_meeting_raise():
    changes = [Change(date(2020, 3, 4), 1.0, 0.5), Change(date(2020, 3, 6), 0.5, 0.25)]
    with pytest.raises(ValueError, match="two rate changes"):
        pdn.attribute(changes, [("m", date(2020, 3, 3))])


def test_half_basis_point_midpoints_and_float_noise():
    obs = [Obs(date(2015, 1, 1), 0.125, "t"), Obs(date(2015, 1, 2), 0.125 + 1e-9, "t")]
    obs.append(Obs(date(2015, 1, 3), 0.375, "t"))
    assert pdn.find_changes(obs) == [Change(date(2015, 1, 3), 0.125 + 1e-9, 0.375)]
    assert pdn.find_changes(obs)[0].bp == 25.0


def test_meeting_on_or_after_the_last_observation_is_not_called_a_hold():
    obs = daily(date(2014, 12, 1), date(2015, 3, 10), {}, 2.0)
    meetings = [("m_20150205", date(2015, 2, 5)), ("m_20150310", date(2015, 3, 10))]
    r = rows_by_id(pdn.build_bank("x", obs, meetings, ONE))
    assert r["m_20150205"]["action"] == "hold"
    assert r["m_20150310"]["action"] is None and r["m_20150310"]["rate_after"] is None
    filled = pdn.build_bank("x", obs, meetings, ONE, filled=frozenset({"m_20150310"}))
    assert rows_by_id(filled)["m_20150310"]["action"] == "hold"


def test_meeting_inside_a_gap_that_ends_in_an_unmatched_change_is_not_a_hold():
    # the series stops on 19 Oct; the next known level (a later snapshot) is higher. The
    # 4 Dec meeting is more than the lag before it, so its outcome is unknown, not "hold".
    obs = daily(date(2014, 12, 1), date(2026, 10, 19), {}, 5.5)
    obs.append(Obs(date(2026, 12, 20), 6.0, "snapshot"))
    meetings = [("m_20261007", date(2026, 10, 7)), ("m_20261204", date(2026, 12, 4))]
    res = pdn.build_bank("x", obs, meetings, ONE)
    r = rows_by_id(res)
    assert [c.bp for c in res.unmatched] == [50.0] and res.problems == []
    assert r["m_20261007"]["action"] == "hold"
    assert r["m_20261204"]["action"] is None and r["m_20261204"]["rate_after"] is None
    # with a snapshot taken the day after the meeting the change is attributable
    obs.insert(-1, Obs(date(2026, 12, 5), 6.0, "snapshot"))
    r = rows_by_id(pdn.build_bank("x", obs, meetings, ONE))
    assert r["m_20261204"]["action"] == "hike" and r["m_20261204"]["change_bp"] == 50.0


# -- regimes ---------------------------------------------------------------------------------


def test_regime_boundary_is_not_a_rate_change():
    # the series jumps on the day its definition changes (BoJ, 21 Mar 2024) and later moves
    regimes = (
        Regime("old_rate"),
        Regime("new_rate", date(2024, 3, 21), date(2024, 3, 19), "hike", None, "by hand"),
    )
    obs = daily(
        date(2014, 12, 1),
        date(2024, 9, 30),
        {date(2024, 3, 21): 0.05, date(2024, 8, 1): 0.25},
        -0.1,
    )
    meetings = [
        ("m_20240123", date(2024, 1, 23)),
        ("m_20240319", date(2024, 3, 19)),
        ("m_20240426", date(2024, 4, 26)),
        ("m_20240731", date(2024, 7, 31)),
    ]
    res = pdn.build_bank("x", obs, meetings, regimes)
    r = rows_by_id(res)
    assert res.problems == [] and res.unmatched == []
    ev = r["m_20240319"]
    assert ev["regime_change"] and ev["change_bp"] is None and ev["action"] == "hike"
    assert (ev["rate_before"], ev["rate_after"]) == (-0.1, 0.05)
    assert (ev["rate_name_before"], ev["rate_name"]) == ("old_rate", "new_rate")
    assert r["m_20240123"]["rate_name"] == "old_rate"
    assert r["m_20240426"]["action"] == "hold" and r["m_20240426"]["rate_before"] == 0.05
    assert r["m_20240731"]["change_bp"] == 20.0 and not r["m_20240731"]["regime_change"]


def test_no_policy_rate_gives_null_outcome_until_the_series_starts():
    regimes = (
        Regime("none"),
        Regime("rate", date(2016, 2, 16), date(2016, 1, 29), "cut", None, "statement"),
    )
    obs = daily(date(2016, 2, 16), date(2016, 6, 30), {}, -0.1)
    meetings = [
        ("m_20151218", date(2015, 12, 18)),
        ("m_20160129", date(2016, 1, 29)),
        ("m_20160315", date(2016, 3, 15)),
    ]
    res = pdn.build_bank("x", obs, meetings, regimes)
    r = rows_by_id(res)
    assert res.problems == []
    assert r["m_20151218"]["action"] is None and r["m_20151218"]["rate_after"] is None
    assert r["m_20160129"]["rate_before"] is None and r["m_20160129"]["rate_after"] == -0.1
    assert r["m_20160315"]["action"] == "hold"


def test_regime_tables_point_at_real_dates():
    for bank, regimes in pdn.REGIMES.items():
        assert regimes[0].announced is None, bank
        for r in regimes[1:]:
            assert r.announced <= r.start and r.action in {"cut", "hold", "hike"}, bank


# -- reconciliation --------------------------------------------------------------------------


def _reconcile_case():
    obs = daily(
        date(2014, 12, 1),
        date(2015, 12, 31),
        {date(2015, 2, 4): 2.25, date(2015, 5, 6): 2.0, date(2015, 9, 1): 1.5},
        2.5,
    )
    meetings = [("m_20150203", date(2015, 2, 3)), ("m_20150505", date(2015, 5, 5))]
    return obs, meetings


def test_reconciliation_passes_when_every_change_is_placed_once():
    obs, meetings = _reconcile_case()
    res = pdn.build_bank("x", obs, meetings, ONE)
    assert res.problems == []
    assert [c.bp for c in res.unmatched] == [-50.0]  # 1 Sep 2015: no meeting within the lag
    mapped = sum(r["change_bp"] for r in res.rows)
    assert mapped + sum(c.bp for c in res.unmatched) == (obs[-1].value - 2.5) * 100


def test_reconciliation_reports_a_dropped_or_altered_change():
    obs, meetings = _reconcile_case()
    res = pdn.build_bank("x", obs, meetings, ONE)
    changes = [c for c in pdn.find_changes(obs) if c.effective >= pdn.PERIOD_START]
    matched, unmatched = pdn.attribute(changes, meetings)
    events = [(date(2015, 9, 1), 1.5)]
    args = ("x", obs, 2.5, changes, {})
    assert pdn.reconcile(*args, matched, unmatched, res.rows, events) == []
    # the unmatched change silently dropped
    dropped = pdn.reconcile(*args, matched, [], res.rows, events)
    assert any("2+0 placed" in p for p in dropped) and any("moved -100.0bp" in p for p in dropped)
    # a meeting row that lost its change
    bad_rows = [dict(r, change_bp=0.0) for r in res.rows]
    altered = pdn.reconcile(*args, matched, unmatched, bad_rows, events)
    assert any("do not carry every matched change" in p for p in altered)
    # the chain ending at the wrong level
    wrong_end = pdn.reconcile(*args, matched, unmatched, res.rows, [(date(2015, 5, 5), 2.0)])
    assert any("chained level ends at 2.0" in p for p in wrong_end)


# -- statement text --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bank", "text", "level"),
    [
        (
            "bok",
            "decided today to lower the Base Rate by 25 basis points from 2.00% to 1.75%.",
            1.75,
        ),
        (
            "fed",
            "to raise the target range for the federal funds rate to 1-1/2 to 1-3/4 percent",
            1.625,
        ),
        (
            "fed",
            "the current 0 to 1/4 percent target range for the federal funds rate remains",
            0.125,
        ),
        ("boc", "maintained its target for the overnight rate at 1 ¾ per cent.", 1.75),
        ("boc", "reduced its target for the overnight rate to 4¾%, with the Bank Rate at 5%", 4.75),
        ("snb", "raises SNB policy rate to −0.25% The SNB is tightening", -0.25),
        (
            "boj",
            "will apply a negative interest rate of minus 0.1 percent to current accounts",
            -0.1,
        ),
        (
            "boj",
            "the uncollateralized overnight call rate to remain at around 0 to 0.1 percent.",
            0.05,
        ),
        ("rba", "the targets of 10 basis points for the cash rate and the yield", 0.1),
        ("rbi", "reduce the policy repo rate by 40 bps to 4.0 per cent from 4.40 per cent", 4.0),
        ("norges", "decided to reduce the policy rate to zero percent.", 0.0),
    ],
)
def test_stated_levels(bank, text, level):
    assert level in pdn.stated_levels(bank, text)


def test_stated_levels_does_not_read_a_range_dash_as_a_minus_sign():
    assert pdn.stated_levels("rba", "cash rate. Inflation is in the 2–3 per cent range") == [3.0]


# -- end to end over raw fixtures ------------------------------------------------------------


def _bis_csv(area: str, obs: list[Obs]) -> bytes:
    head = "FREQ,REF_AREA,COMPILATION,TIME_PERIOD,OBS_VALUE\n"
    return (head + "".join(f"D,{area},note,{o.day},{o.value}\n" for o in obs)).encode()


def _ecb_csv(name: str, obs: list[Obs]) -> bytes:
    key = f"FM.D.U2.EUR.4F.KR.{name}.LEV"
    return (
        "KEY,TIME_PERIOD,OBS_VALUE\n" + "".join(f"{key},{o.day},{o.value}\n" for o in obs)
    ).encode()


def _put(root, source, kind, name, ext, content):
    folder = root / source / kind / name
    folder.mkdir(parents=True)
    (folder / f"20200101T000000Z_deadbeef.{ext}").write_bytes(content)


def test_build_ecb_deposit_rate_only_cut_is_a_cut(tmp_path):
    start, end = date(2014, 12, 1), date(2019, 12, 31)
    for area in src.BIS_AREAS.values():
        # BIS XM is the MRO here: flat, so a BIS-based ECB table would say "hold"
        _put(
            tmp_path, src.BIS, src.BIS_KIND, area, "csv", _bis_csv(area, daily(start, end, {}, 0.0))
        )
    dfr = daily(start, end, {date(2019, 9, 18): -0.5}, -0.4)
    _put(tmp_path, src.ECB_FM, src.ECB_KIND, "DFR", "csv", _ecb_csv("DFR", dfr))
    mro = daily(start, end, {}, 0.0)
    _put(tmp_path, src.ECB_FM, src.ECB_KIND, "MRR_FR", "csv", _ecb_csv("MRR_FR", mro))

    ids = [("ecb_20190725", date(2019, 7, 25)), ("ecb_20190912", date(2019, 9, 12))]
    ids += [("ecb_20191024", date(2019, 10, 24)), ("fed_20190918", date(2019, 9, 18))]
    meetings = pd.DataFrame(
        {
            "meeting_id": [m for m, _ in ids],
            "bank": [m.split("_")[0] for m, _ in ids],
            "announcement_date": [d for _, d in ids],
        }
    )
    documents = pd.DataFrame(columns=["meeting_id", "bank", "doc_type", "doc_subtype", "text"])
    rates, dec, unmatched, problems = pdn.build(meetings, documents, root=tmp_path)
    # banks without meetings in this fixture cannot place their regime events; the ECB can
    assert [p for p in problems if p.startswith("ecb")] == []
    assert not any(name.startswith("ecb") for name in unmatched)
    assert list(dec.meeting_id) == list(meetings.meeting_id)
    d = dec.set_index("meeting_id")
    cut = d.loc["ecb_20190912"]
    assert cut.rate_name == "ecb_deposit_facility_rate"
    assert (cut.action, cut.change_bp, cut.rate_after) == ("cut", -10.0, -0.5)
    assert cut.effective_date == date(2019, 9, 18)
    assert (cut.mro_before, cut.mro_after, cut.mro_change_bp) == (0.0, 0.0, 0.0)
    assert d.loc["ecb_20190725"].action == "hold" and d.loc["ecb_20191024"].rate_before == -0.5
    assert dec.other_instrument_change.isna().all()
    assert set(rates[rates.bank == "ecb"].rate_name) == {
        "ecb_deposit_facility_rate",
        "ecb_main_refinancing_rate",
    }


def test_tail_fill_takes_the_level_from_the_meetings_own_statement():
    obs = daily(date(2026, 10, 1), date(2026, 11, 2), {}, 3.0)
    docs = pd.DataFrame(
        {
            "meeting_id": ["bok_20261126"],
            "bank": ["bok"],
            "doc_type": ["statement"],
            "doc_subtype": ["mp_decision"],
            "text": [
                "decided today to raise the Base Rate by 25 basis points from 3.00% to 3.25%."
            ],
        }
    )
    meetings = [("bok_20261015", date(2026, 10, 15)), ("bok_20261126", date(2026, 11, 26))]
    out, filled = pdn.tail_fill("bok", obs, meetings, docs)
    assert filled == {"bok_20261126"}
    assert out[-1] == Obs(date(2026, 11, 26), 3.25, "statement_text:bok_20261126")
    r = rows_by_id(pdn.build_bank("bok", out, meetings, ONE, filled=filled))
    assert r["bok_20261126"]["action"] == "hike" and r["bok_20261126"]["change_bp"] == 25.0


def test_decided_level_takes_the_midpoint_of_a_target_range():
    # The Fed series is the midpoint; the top of the range would make a 25bp hike 37.5bp.
    fed = (
        "In support of its goals, the Committee decided to raise the target range for the "
        "federal funds rate by 1/4 percentage point to 4 to 4-1/4 percent."
    )
    assert pdn.decided_level("fed", fed) == 4.125
    assert pdn.decided_level("fed", fed.replace("to 4 to 4-1/4", "at 3-3/4 to 4")) == 3.875
    assert pdn.decided_level("bok", "raise the Base Rate from 3.00% to 3.25%.") == 3.25
    assert pdn.decided_level("bok", "raise the Base Rate from 3 to 3.25%.") == 3.25
    assert pdn.decided_level("boe", "voted to increase Bank Rate by 0.25 percentage points, "
                             "to 4%. Bank Rate rose from 3.75% to 4%.") == 4.0  # fmt: skip
