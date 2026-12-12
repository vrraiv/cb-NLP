from datetime import date

import numpy as np
import pandas as pd
import pytest

from cb_nlp.signals import forecast, meeting, panel, validate

BANKS = list("abcdef")
SIGNAL_COLUMNS = [
    "stance", "stance_forward", "stance_no_wcb", "dir_domestic_inflation",
    "dir_domestic_activity", "dir_domestic_labour", "risk_tilt", "risk_balance",
    "risk_tilt_inflation", "risk_tilt_activity",
]  # fmt: skip
ROLES = [("decision_text", "canonical"), ("deliberation_text", "canonical"),
         ("pressconf_text", "opening")]  # fmt: skip


def _world(n=40, seed=0):
    """Six banks meeting every 45 days (staggered by a day), a statement released with each
    decision, and decisions that lean toward the stance of the statement before them."""
    rng = np.random.default_rng(seed)
    meetings, decisions, signals = [], [], []
    for k, bank in enumerate(BANKS):
        stance = rng.normal(size=n)
        for i in range(n):
            day = (pd.Timestamp("2015-01-05") + pd.Timedelta(days=45 * i + k)).date()
            mid = f"{bank}_{day:%Y%m%d}"
            meetings.append({"meeting_id": mid, "bank": bank, "announcement_date": day,
                             "unscheduled": False})  # fmt: skip
            lean = stance[i - 1] if i else 0.0
            action = rng.choice(["cut", "hold", "hike"], p=np.array([1, 2, 1]) / 4
                                if abs(lean) < 0.5 else ([0.1, 0.3, 0.6] if lean > 0
                                                         else [0.6, 0.3, 0.1]))  # fmt: skip
            # as in policy_decisions, which carries its own announcement_date
            decisions.append({"meeting_id": mid, "bank": bank, "announcement_date": day,
                              "action": action})  # fmt: skip
            for role, variant in ROLES:
                row = {"bank": bank, "meeting_id": mid, "doc_role": role, "variant": variant,
                       "doc_id": f"{mid}_{role}", "release_date": day}  # fmt: skip
                row |= {c: stance[i] for c in SIGNAL_COLUMNS}
                row |= {f"n_{c}": 20 for c in SIGNAL_COLUMNS}
                signals.append(row)
    signals, meetings = pd.DataFrame(signals), pd.DataFrame(meetings)
    signals["counts_toward"] = meeting.counts_toward(signals, meetings)
    return signals, pd.DataFrame(decisions), meetings


@pytest.fixture
def few_others(monkeypatch):
    monkeypatch.setattr(panel, "MIN_OTHERS", 3)


def test_targets_keep_a_pending_meeting_without_a_decision():
    meetings = pd.DataFrame(
        {"meeting_id": ["j_1", "j_2", "j_3"], "unscheduled": False,
         "announcement_date": [date(2016, 1, 29), date(2016, 3, 15), date(2016, 4, 28)]}
    )  # fmt: skip
    decisions = pd.DataFrame(
        {"meeting_id": ["j_1", "j_2", "j_3"], "bank": "j", "action": ["cut", "hold", None]}
    )
    assert validate.targets(decisions, meetings)["meeting_id"].tolist() == ["j_2"]
    rows = validate.targets(decisions, meetings, frozenset({"j_3"}))
    assert rows["meeting_id"].tolist() == ["j_2", "j_3"]
    assert rows["pending"].tolist() == [False, True] and rows["y"].tolist() == [1, -1]
    assert rows["prev_action"].tolist() == ["cut", "hold"]


def test_add_upcoming_refuses_decided_or_past_meetings():
    _, decisions, meetings = _world(n=10)
    last = meetings[meetings["bank"] == "a"]["announcement_date"].max()
    with pytest.raises(ValueError, match="already decided"):
        forecast.add_upcoming(meetings, decisions, [("a", last)])
    with pytest.raises(ValueError, match="meetings after"):
        forecast.add_upcoming(meetings, decisions, [("a", date(2015, 2, 1))])
    with pytest.raises(ValueError, match="unknown bank"):
        forecast.add_upcoming(meetings, decisions, [("zz", date(2030, 1, 1))])
    m, d, ids = forecast.add_upcoming(meetings, decisions, [("a", date(2030, 1, 1))])
    assert ids == {"a_20300101": ("a", date(2030, 1, 1))}
    assert len(m) == len(meetings) + 1 and d["action"].isna().sum() == 1


def test_predict_uses_the_last_statement_and_only_known_decisions(few_others):
    signals, decisions, meetings = _world()
    last_a = meetings[meetings["bank"] == "a"]["announcement_date"].max()
    last_b = meetings[meetings["bank"] == "b"]["announcement_date"].max()
    up_a = last_a + pd.Timedelta(days=45)
    up_b = up_a - pd.Timedelta(days=1)  # b decides the day before a: no decision known yet
    table = forecast.predict(signals, decisions, meetings, [("a", up_a), ("b", up_b)])
    assert set(table["model"]) == set(forecast.MODELS) and len(table) == 6
    assert np.allclose(table[forecast.PROBS].sum(axis=1), 1.0)
    assert table["converged"].all() and table["n_train"].nunique() == 1
    a = table[table["meeting_id"] == f"a_{up_a:%Y%m%d}"].iloc[0]
    assert a["dec_release_date"] == last_a  # the statement of a's last meeting
    # its z uses a's earlier statements only
    own = signals[(signals["bank"] == "a") & (signals["doc_role"] == "decision_text")]
    # meeting 1 has no previous decision, so the targets are meetings 2 on, holding the
    # statements of meetings 1 to the last but one; the pending meeting holds the last
    past = own.sort_values("release_date")["stance"].iloc[:-1]
    assert np.isclose(a["z_dec_stance"], (a["dec_stance"] - past.mean()) / past.std())
    # others_action for a takes b's last known decision, not b's pending meeting
    others = [decisions.set_index("meeting_id").loc[f"{x}_{d:%Y%m%d}", "action"]
              for x in "bcdef" for d in [meetings[meetings["bank"] == x]["announcement_date"].max()]]  # fmt: skip
    moves = [validate.ACTIONS[o] - 1.0 for o in others]
    assert np.isclose(a["others_action"], np.mean(moves))
    assert last_b < up_b


def test_currency_warns_about_stale_inputs(few_others):
    signals, decisions, meetings = _world()
    last_a = meetings[meetings["bank"] == "a"]["announcement_date"].max()
    soon, late = last_a + pd.Timedelta(days=45), last_a + pd.Timedelta(days=200)
    table = forecast.predict(signals, decisions, meetings, [("a", soon)])
    assert forecast.currency(signals, decisions, meetings, table) == []
    table = forecast.predict(signals, decisions, meetings, [("a", late)])
    (warning,) = forecast.currency(signals, decisions, meetings, table)
    assert f"last known decision is of {last_a:%Y-%m-%d}" in warning


def test_predict_does_not_change_the_validation_rows(few_others):
    signals, decisions, meetings = _world()
    before = validate.frame(signals, decisions, meetings)
    upcoming = [("a", meetings["announcement_date"].max() + pd.Timedelta(days=40))]
    m, d, ids = forecast.add_upcoming(meetings, decisions, upcoming)
    after = validate.frame(signals, d, m, frozenset(ids))
    known = after[~after["pending"]].drop(columns="pending").reset_index(drop=True)
    cols = [c for c in before if c != "pending"]
    pd.testing.assert_frame_equal(
        before[cols].reset_index(drop=True), known[cols], check_dtype=False
    )


def test_score_keeps_the_last_forecast_made_before_the_day():
    meetings = pd.DataFrame(
        {"meeting_id": ["a_1"], "bank": "a", "announcement_date": [date(2026, 12, 17)]}
    )
    decisions = pd.DataFrame({"meeting_id": ["a_1"], "bank": "a", "action": ["hold"]})
    forecasts = pd.DataFrame(
        {"made_at": ["2026-12-10T09:00:00+00:00", "2026-12-16T09:00:00+00:00",
                     "2026-12-17T08:00:00+00:00", "2026-12-15T12:00:00+00:00"],
         "bank": "a", "announcement_date": "2026-12-17",
         "model": ["primary", "primary", "primary", "market"],
         "p_cut": [0.2, 0.1, 0.0, 0.05], "p_hold": [0.6, 0.8, 1.0, 0.9],
         "p_hike": [0.2, 0.1, 0.0, 0.05]}
    )  # fmt: skip
    out = forecast.score(forecasts, decisions, meetings).set_index("model")
    assert np.isclose(out.loc["primary", "p_actual"], 0.8)  # 12-16, not the one on the day
    assert np.isclose(out.loc["market", "logp"], np.log(0.9))
    missing = pd.concat([forecasts, forecasts.tail(1).assign(model="post_hoc", p_cut=np.nan,
                         p_hold=np.nan, p_hike=np.nan)])  # fmt: skip
    assert "post_hoc" not in set(forecast.score(missing, decisions, meetings)["model"])
    bad = forecasts.assign(p_hike=0.5)
    with pytest.raises(ValueError, match="sum to 1"):
        forecast.score(bad, decisions, meetings)
