from datetime import date

import numpy as np
import pandas as pd
import pytest

from cb_nlp.signals import meeting, ordered_logit, panel, validate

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
            "variant": "canonical",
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
    assert np.isclose(out["se_stance"], np.std([0.8, -0.4], ddof=1) / np.sqrt(2))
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


def test_expanding_demean_keeps_the_scale_and_looks_back_only():
    rows = pd.DataFrame({"bank": ["x"] * 10 + ["y"] * 10, "s": [0.01] * 9 + [0.05] + [0.2] * 10})
    d = validate.expanding_demean(rows, "s", min_past=8)
    assert d.iloc[:8].isna().all() and np.isclose(d.iloc[8], 0.0)
    assert np.isclose(d.iloc[9], 100 * (0.05 - 0.01))  # not divided by the bank's (zero) spread
    assert d.iloc[10:18].isna().all() and np.isclose(d.iloc[19], 0.0)  # banks kept apart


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
         "variant": ["canonical"], "release_date": [date(2020, 3, 12)], "stance": [0.1]}
    )  # fmt: skip
    with pytest.raises(ValueError, match="released on or after"):
        validate.attach(rows, signals, ["stance"])


def _segments():
    def row(doc, sub, bank, role, start, speaker="official", labelable=True, canonical=True):
        return {"segment_id": f"{doc}_{start}", "doc_id": doc, "doc_subtype": sub, "bank": bank,
                "meeting_id": f"{bank}_1", "doc_role": role, "char_start": start,
                "speaker_role": speaker, "labelable": labelable, "canonical": canonical,
                "in_scope_v1": role != "pressconf_text"}  # fmt: skip

    rows = [row("t1", "transcript", "fed", "pressconf_text", i * 10) for i in range(6)]
    rows += [row("t1", "transcript", "fed", "pressconf_text", 60, "journalist", False)]
    rows += [row("t1", "transcript", "fed", "pressconf_text", 70 + i) for i in range(3)]  # answers
    # a transcript with no question found, and one whose opening is a single line
    rows += [row("t2", "transcript", "fed", "pressconf_text", i) for i in range(8)]
    rows += [row("t3", "statement_qa", "ecb", "pressconf_text", 0)]
    rows += [row("t3", "statement_qa", "ecb", "pressconf_text", 5, "journalist", False)]
    # a document that is an opening statement, not canonical (the transcript is)
    rows += [row("o1", "opening_remarks", "boe", "pressconf_text", i, canonical=False)
             for i in range(5)]  # fmt: skip
    rows += [row("s1", "summary_of_opinions", "boj", "deliberation_text", i, canonical=False)
             for i in range(2)]  # fmt: skip
    rows += [row("m1", "minutes", "boj", "deliberation_text", i) for i in range(2)]
    return pd.DataFrame(rows)


def test_openings_are_what_officials_say_before_the_first_question():
    found = meeting.openings(_segments())
    assert found.groupby("doc_id").size().to_dict() == {"o1": 5, "t1": 6}
    assert found.loc[found["doc_id"] == "t1", "char_start"].max() == 50


def test_select_gives_each_text_its_variant():
    picked = meeting.select(_segments())
    assert picked.groupby(["doc_id", "variant"]).size().to_dict() == {
        ("m1", "canonical"): 2,
        ("o1", "opening"): 5,
        ("s1", "summary_of_opinions"): 2,
        ("t1", "opening"): 6,
    }


def _texts():
    days = pd.date_range("2020-01-15", periods=12, freq="30D")
    rows = []
    for bank, shift, slope in (("a", 0.0, 0.1), ("b", 1.0, 0.05), ("c", -1.0, -0.07)):
        for i, day in enumerate(days):
            rows.append(
                {"bank": bank, "meeting_id": f"{bank}_{i}", "doc_id": f"{bank}{i}",
                 "doc_role": "decision_text", "variant": "canonical", "release_date": day.date(),
                 "stance": shift + slope * i + 0.01 * (i % 3) * (bank != "a"), "n_stance": 20}
            )  # fmt: skip
    return pd.DataFrame(rows)


def test_text_scores_standardise_within_the_bank():
    scores = panel.text_scores(_texts(), "decision_text", min_past=8)
    a = scores[scores["bank"] == "a"].reset_index(drop=True)
    assert np.isclose(a["z_full"].mean(), 0.0) and np.isclose(a["z_full"].std(), 1.0)
    assert a["z_expanding"].iloc[:8].isna().all()
    past = 0.1 * np.arange(8)
    assert np.isclose(a["z_expanding"].iloc[8], (0.8 - past.mean()) / past.std(ddof=1))


def test_latest_respects_the_date_and_the_age_limit():
    scores = panel.text_scores(_texts(), "decision_text", min_past=8)
    when = pd.DataFrame({"bank": ["a", "a", "a"],
                         "date": ["2020-01-15", "2020-02-13", "2021-06-01"]})  # fmt: skip
    same_day = panel.latest(scores, when, strict=False)
    assert same_day["doc_id"].tolist()[:2] == ["a0", "a0"]
    assert pd.isna(same_day["doc_id"].iloc[2])  # the last text is 166 days old by then
    before = panel.latest(scores, when, strict=True)
    assert pd.isna(before["doc_id"].iloc[0]) and before["doc_id"].iloc[1] == "a0"


def test_others_mean_and_pairs():
    values = pd.DataFrame({"series": "statement", "date": pd.Timestamp("2020-01-31"),
                           "bank": list("abcd"), "z_full": [1.0, 0.0, -1.0, np.nan],
                           "z_expanding": [1.0, 0.0, -1.0, np.nan]})  # fmt: skip
    mean, n = panel.others_mean(values, "z_full", min_others=2)
    assert mean.tolist()[:3] == [-0.5, 0.0, 0.5] and n.tolist() == [2, 2, 2, 3]
    assert np.isclose(mean.iloc[3], 0.0)  # a bank with no value still has the others' mean
    assert panel.others_mean(values, "z_full", min_others=3)[0].iloc[:3].isna().all()
    table = panel.pairs(values)
    assert len(table) == 3  # no pair with the bank that has no value
    ab = table[(table["bank_a"] == "a") & (table["bank_b"] == "b")]
    assert ab["divergence_full"].iloc[0] == 1.0


def test_others_before_leaves_out_the_bank_itself_and_same_day_texts():
    texts = _texts()
    targets = pd.DataFrame(
        {"bank": ["a", "b"], "announcement_date": pd.to_datetime(["2020-12-11", "2020-12-10"])}
    )
    scores = panel.text_scores(texts, "decision_text", min_past=8)
    z = scores.set_index("doc_id")["z_expanding"]
    old = panel.MIN_OTHERS
    panel.MIN_OTHERS = 2
    try:
        found = panel.others_before(texts, targets, "decision_text")
    finally:
        panel.MIN_OTHERS = old
    # texts of 2020-12-10 (number 11) are out for the second target, in for the first
    assert np.isclose(found.iloc[0], (z["b11"] + z["c11"]) / 2)
    assert np.isclose(found.iloc[1], (z["a10"] + z["c10"]) / 2)
