from datetime import date

import numpy as np
import pandas as pd
import pytest

from cb_nlp.signals import meeting, ordered_logit, validate

MEETINGS = pd.DataFrame(
    {
        "meeting_id": ["x_1", "x_2", "x_3", "y_1"],
        "bank": ["x", "x", "x", "y"],
        "announcement_date": [date(2020, 1, 30), date(2020, 3, 12), date(2020, 4, 30),
                              date(2020, 2, 1)],
    }
)  # fmt: skip


def test_a_text_counts_toward_the_first_meeting_after_its_release():
    texts = pd.DataFrame(
        {
            "bank": ["x", "x", "x", "x", "y", "x"],
            "release_date": [
                date(2020, 1, 30),  # statement of x_1, released with it: next meeting
                date(2020, 2, 20),  # minutes of x_1, before x_2
                date(2020, 3, 26),  # minutes of x_2 after x_3? no: before x_3
                date(2020, 5, 1),  # after the last meeting
                date(2020, 1, 15),  # another bank's calendar
                None,
            ],
        }
    )
    assert meeting.counts_toward(texts, MEETINGS).tolist() == [
        "x_2", "x_2", "x_3", None, "y_1", None,
    ]  # fmt: skip


def _rows():
    base = {"bank": "x", "meeting_id": "x_1", "doc_role": "decision_text", "doc_id": "d1",
            "release_date": date(2020, 1, 30), "in_wcb_labeled": False, "temporal": "forward looking",
            "risk_to": "", "p_risk_balanced": 0.0, "p_risk_unspecified": 0.0}  # fmt: skip
    sents = [
        {"stance_score": 0.8, "stance": "hawkish", "subject": "domestic", "topic": "inflation",
         "direction_score": 0.6, "risk": "upside", "risk_to": "inflation", "p_risk_upside": 0.9,
         "p_risk_downside": 0.0},
        {"stance_score": -0.4, "stance": "dovish", "subject": "both", "topic": "inflation",
         "direction_score": -0.2, "risk": "none", "p_risk_upside": 0.0, "p_risk_downside": 0.1,
         "in_wcb_labeled": True, "temporal": "not forward looking"},
        {"stance_score": 0.1, "stance": "irrelevant", "subject": "global", "topic": "activity",
         "direction_score": 0.4, "risk": "downside", "risk_to": "activity", "p_risk_upside": 0.0,
         "p_risk_downside": 0.7, "temporal": "not forward looking"},
    ]  # fmt: skip
    return pd.DataFrame([{**base, **s} for s in sents])


def test_aggregate_means_and_counts():
    out = meeting.aggregate(_rows()).iloc[0]
    assert out["n_sentences"] == 3
    assert np.isclose(out["stance"], 0.2) and out["n_stance"] == 2  # the irrelevant one is out
    assert np.isclose(out["stance_no_wcb"], 0.8) and out["n_stance_no_wcb"] == 1
    assert np.isclose(out["stance_forward"], 0.8) and out["n_stance_forward"] == 1
    assert np.isclose(out["dir_domestic_inflation"], 0.2)  # "both" counts as domestic
    assert np.isclose(out["dir_global_inflation"], -0.2)  # ... and as global
    assert np.isclose(out["share_domestic_inflation"], 2 / 3)
    assert np.isnan(out["dir_domestic_activity"]) and out["n_dir_domestic_activity"] == 0
    assert np.isclose(out["risk_tilt"], 0.9 / 3 - 0.8 / 3)
    assert np.isclose(out["risk_tilt_inflation"], 1 / 3)
    assert np.isclose(out["risk_tilt_activity"], -1 / 3)


def test_ordered_logit_recovers_known_coefficients():
    rng = np.random.default_rng(0)
    n, beta, cuts = 20_000, np.array([1.0, -0.5]), np.array([-1.0, 1.5])
    x = rng.normal(size=(n, 2))
    latent = x @ beta + rng.logistic(size=n)
    y = (latent > cuts[0]).astype(int) + (latent > cuts[1]).astype(int)
    model = ordered_logit.fit(x, y)
    assert model.converged
    assert np.allclose(model.beta, beta, atol=0.06) and np.allclose(model.cuts, cuts, atol=0.06)
    probs = ordered_logit.predict(model, x[:5])
    assert np.allclose(probs.sum(axis=1), 1.0)


@pytest.mark.parametrize("n_classes", [3, 4])
def test_ordered_logit_gradient_is_exact(n_classes):
    from scipy.optimize import check_grad

    rng = np.random.default_rng(1)
    x = rng.normal(size=(200, 2))
    y = rng.integers(n_classes, size=200)
    params = np.concatenate([[0.3, -0.2, -0.5], np.full(n_classes - 2, -0.1)])
    for ridge in (0.0, 2.0):
        err = check_grad(lambda p, r=ridge: ordered_logit.objective(p, x, y, r)[0],
                         lambda p, r=ridge: ordered_logit.objective(p, x, y, r)[1], params)  # fmt: skip
        assert err < 1e-6


def test_expanding_z_uses_only_earlier_values():
    rows = pd.DataFrame({"bank": ["x"] * 12, "s": np.arange(12, dtype=float)})
    z = validate.expanding_z(rows, "s", min_past=8)
    assert z.iloc[:8].isna().all() and z.iloc[8:].notna().all()
    past = np.arange(8.0)
    assert np.isclose(z.iloc[8], (8 - past.mean()) / past.std(ddof=1))
    later = rows.copy()
    later.loc[11, "s"] = 1000.0  # a later value must not move an earlier z
    assert np.allclose(validate.expanding_z(later, "s", min_past=8).iloc[:11], z.iloc[:11],
                       equal_nan=True)  # fmt: skip


def test_targets_need_a_decision_and_a_previous_decision():
    meetings = pd.DataFrame(
        {"meeting_id": ["j_1", "j_2", "j_3", "j_4"], "unscheduled": False,
         "announcement_date": [date(2015, 1, 21), date(2016, 1, 29), date(2016, 3, 15),
                               date(2016, 4, 28)]}
    )  # fmt: skip
    decisions = pd.DataFrame(
        {"meeting_id": ["j_1", "j_2", "j_3", "j_4"], "bank": "j",
         "action": [None, "cut", "hold", "hold"]}
    )  # fmt: skip
    rows = validate.targets(decisions, meetings)
    # j_1 has no decision; j_2's previous decision is missing; j_3 and j_4 stay
    assert rows["meeting_id"].tolist() == ["j_3", "j_4"]
    assert rows["prev_cut"].tolist() == [1.0, 0.0] and rows["y"].tolist() == [1, 1]


def test_scoring_starts_once_training_holds_every_decision():
    rng = np.random.default_rng(2)
    n = 400
    days = pd.date_range("2015-01-01", periods=n, freq="7D")
    y = rng.choice([1, 2], size=n)  # no cuts at all ...
    y[days.year >= 2018] = rng.choice([0, 1, 2], size=int((days.year >= 2018).sum()))  # until 2018
    rows = pd.DataFrame({"announcement_date": days, "y": y, "f": rng.normal(size=n)})
    probs = validate.out_of_sample(rows, ["f"], first_year=2016)
    first = rows.loc[probs.index, "announcement_date"].dt.year.min()
    # 2018 is the first year with cuts; the training rows hold 5 of them only from 2019
    assert first == 2019 and all(probs.attrs["converged"])


def test_attach_refuses_a_text_released_on_the_target_day():
    rows = pd.DataFrame({"meeting_id": ["x_2"], "announcement_date": [pd.Timestamp(2020, 3, 12)]})
    signals = pd.DataFrame(
        {"doc_role": ["decision_text"], "counts_toward": ["x_2"],
         "release_date": [date(2020, 3, 12)], "stance": [0.1]}
    )  # fmt: skip
    with pytest.raises(ValueError, match="released on or after"):
        validate.attach(rows, signals, ["stance"])
