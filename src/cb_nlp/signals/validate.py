"""Do the meeting signals predict the next decision? (Stage 3, route 3 of ``docs/nlp_plan.md``.)

    uv run python -m cb_nlp.signals.validate

Model. For the decision ``y_t`` in {cut, hold, hike} = {0, 1, 2} at a bank's meeting ``t``, an
ordered logit (:mod:`cb_nlp.signals.ordered_logit`):

    P(y_t <= k) = F(theta_k - b_cut * cut_{t-1} - b_hike * hike_{t-1} - g * z_t)

``cut_{t-1}`` and ``hike_{t-1}`` mark the bank's previous decision. ``z_t`` is a signal of the
texts that count toward ``t`` (released before its announcement; :mod:`.meeting`), standardised
within the bank by the mean and standard deviation of its earlier values (at least
``MIN_PAST``), so that no later text is used. The baseline drops ``z_t``.

Primary test, fixed on 2026-12-08 before any result was seen: ``z_t`` is the ``stance`` of the
decision text. Everything else is secondary (``SECONDARY``).

Out of sample. For each year ``Y`` from ``FIRST_YEAR``, both models are fitted on the targets
announced before 1 January ``Y`` and predict the targets of ``Y``; both use the same rows, and
scoring starts once the training rows hold ``MIN_EACH`` cuts, holds and hikes. The
score is the log score, the mean of ``log P(actual decision)`` (a model that always says 1/3
each scores ``log(1/3) = -1.099``); the gain is the model's minus the baseline's, with a 95%
interval from resampling calendar quarters (banks moved together in 2020 and 2022, so meetings
of one quarter are not independent).

Rows. Targets with a decision and a previous decision at the same bank (this drops the Bank of
Japan's 2015 meetings, which have no action, and the first meeting of each bank).
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from cb_nlp.paths import PROCESSED
from cb_nlp.signals import meeting, ordered_logit

ACTIONS = {"cut": 0, "hold": 1, "hike": 2}
PREFIX = {"decision_text": "dec", "deliberation_text": "del"}
MIN_PAST = 8
FIRST_YEAR = 2019
MIN_EACH = 5  # a year is scored only if the training rows hold this many of every decision
BASE = ["prev_cut", "prev_hike"]
PRIMARY = ["z_dec_stance"]
SECONDARY = {
    "minutes stance": ["z_del_stance"],
    "statement and minutes stance": ["z_dec_stance", "z_del_stance"],
    "statement forward-looking stance": ["z_dec_stance_forward"],
    "statement stance without WCB sentences": ["z_dec_stance_no_wcb"],
    "statement domestic inflation, activity, labour direction": [
        "z_dec_dir_domestic_inflation", "z_dec_dir_domestic_activity",
        "z_dec_dir_domestic_labour"],
    "statement risk tilt": ["z_dec_risk_tilt"],
}  # fmt: skip
RESULTS = PROCESSED / "validation_outcome.json"


def targets(decisions: pd.DataFrame, meetings: pd.DataFrame) -> pd.DataFrame:
    """Meetings with a decision and a previous decision at the same bank."""
    rows = decisions[["meeting_id", "bank", "action"]].merge(
        meetings[["meeting_id", "announcement_date", "unscheduled"]], on="meeting_id"
    )
    rows["announcement_date"] = pd.to_datetime(rows["announcement_date"])
    rows = rows.sort_values(["bank", "announcement_date"]).reset_index(drop=True)
    rows["prev_action"] = rows.groupby("bank")["action"].shift(1)
    rows = rows[rows["action"].notna() & rows["prev_action"].notna()].copy()
    rows["y"] = rows["action"].map(ACTIONS).astype(int)
    rows["prev_cut"] = (rows["prev_action"] == "cut").astype(float)
    rows["prev_hike"] = (rows["prev_action"] == "hike").astype(float)
    return rows.reset_index(drop=True)


def attach(rows: pd.DataFrame, signals: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Add, per role, the signals of the text that counts toward each target (the latest
    released, if two do), as ``<dec|del>_<signal>``."""
    out = rows.copy()
    for role, short in PREFIX.items():
        mine = signals[(signals["doc_role"] == role) & signals["counts_toward"].notna()]
        mine = mine.sort_values("release_date").drop_duplicates("counts_toward", keep="last")
        mine = mine[["counts_toward", "release_date", *columns]].rename(
            columns={"counts_toward": "meeting_id", "release_date": f"{short}_release_date",
                     **{c: f"{short}_{c}" for c in columns}}
        )  # fmt: skip
        out = out.merge(mine, on="meeting_id", how="left")
        released = pd.to_datetime(out[f"{short}_release_date"])
        late = released.notna() & (released >= out["announcement_date"])
        if late.any():
            raise ValueError(f"{int(late.sum())} {role} texts released on or after the target")
    return out


def expanding_z(rows: pd.DataFrame, column: str, min_past: int = MIN_PAST) -> pd.Series:
    """``(x_t - mean) / sd`` with the mean and sd of the bank's earlier values (rows sorted
    by bank and date); NaN with fewer than ``min_past`` of them."""
    by = rows.groupby("bank")[column]
    past = by.shift(1)
    grouped = past.groupby(rows["bank"])
    mean = grouped.transform(lambda s: s.expanding(min_periods=min_past).mean())
    sd = grouped.transform(lambda s: s.expanding(min_periods=min_past).std())
    return (rows[column] - mean) / sd


def frame(signals: pd.DataFrame, decisions: pd.DataFrame, meetings: pd.DataFrame) -> pd.DataFrame:
    columns = sorted({c.split("_", 2)[2] for spec in [PRIMARY, *SECONDARY.values()] for c in spec})
    rows = attach(targets(decisions, meetings), signals, columns)
    for spec in [PRIMARY, *SECONDARY.values()]:
        for z in spec:
            if z not in rows:
                rows[z] = expanding_z(rows, z.removeprefix("z_"))
    return rows


def out_of_sample(rows: pd.DataFrame, features: list[str], first_year: int = FIRST_YEAR):
    """Predicted probabilities of each test row (``year >= first_year``), each year's model
    fitted on the rows announced before that year. Scoring starts in the first such year whose
    training rows hold ``MIN_EACH`` of every decision: with none of one, the model gives it a
    probability of about zero and a single such decision swamps the log score."""
    out, converged = [], []
    years = rows["announcement_date"].dt.year
    started = False
    for year in range(first_year, int(years.max()) + 1):
        train, test = rows[years < year], rows[years == year]
        counts = np.bincount(train["y"], minlength=len(ACTIONS))
        started = started or bool(counts.min() >= MIN_EACH)
        if test.empty or not started:
            continue
        model = ordered_logit.fit(train[features].to_numpy(), train["y"].to_numpy())
        converged.append(model.converged)
        probs = ordered_logit.predict(model, test[features].to_numpy())
        out.append(pd.DataFrame(probs, index=test.index, columns=list(ACTIONS)))
    probs = pd.concat(out)
    probs["logp"] = np.log(probs.to_numpy()[np.arange(len(probs)), rows.loc[probs.index, "y"]])
    probs.attrs["converged"] = converged
    return probs


def bootstrap(gain: pd.Series, quarter: pd.Series, draws: int = 2000, seed: int = 1):
    """95% interval of the mean of ``gain``, resampling whole calendar quarters."""
    rng = np.random.default_rng(seed)
    groups = [g.to_numpy() for _, g in gain.groupby(quarter)]
    means = []
    for _ in range(draws):
        pick = rng.integers(len(groups), size=len(groups))
        means.append(np.concatenate([groups[i] for i in pick]).mean())
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def compare(rows: pd.DataFrame, features: list[str], first_year: int = FIRST_YEAR) -> dict:
    """The model with ``features`` against the baseline, on the rows where all are known."""
    use = rows.dropna(subset=features).copy()
    base = out_of_sample(use, BASE, first_year)
    model = out_of_sample(use, BASE + features, first_year)
    test = use.loc[model.index]
    gain = model["logp"] - base["logp"]
    quarter = test["announcement_date"].dt.to_period("Q")
    full = ordered_logit.fit(use[BASE + features].to_numpy(), use["y"].to_numpy())
    per_bank = pd.DataFrame({"gain": gain, "bank": test["bank"]}).groupby("bank")["gain"]
    start = int(test["announcement_date"].dt.year.min())
    first_train = use[use["announcement_date"].dt.year < start]
    return {
        "features": features,
        "n_test": len(test),
        "first_test_year": start,
        "all_fits_converged": all(base.attrs["converged"] + model.attrs["converged"])
        and full.converged,
        "first_training_actions": first_train["action"].value_counts().to_dict(),
        "test_actions": test["action"].value_counts().to_dict(),
        "log_score_model": float(model["logp"].mean()),
        "log_score_baseline": float(base["logp"].mean()),
        "gain": float(gain.mean()),
        "gain_95": bootstrap(gain, quarter),
        "accuracy_model": float((model[list(ACTIONS)].to_numpy().argmax(1) == test["y"]).mean()),
        "accuracy_baseline": float((base[list(ACTIONS)].to_numpy().argmax(1) == test["y"]).mean()),
        "accuracy_same_as_last": float((test["action"] == test["prev_action"]).mean()),
        "coef_full_sample": dict(zip(BASE + features, full.beta.round(3).tolist(), strict=True)),
        "gain_by_bank": per_bank.mean().round(4).to_dict(),
        "n_by_bank": per_bank.size().to_dict(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--first-year", type=int, default=FIRST_YEAR)
    args = parser.parse_args(argv)
    signals = pd.read_parquet(meeting.SIGNALS)
    decisions = pd.read_parquet(PROCESSED / "policy_decisions.parquet")
    meetings = pd.read_parquet(PROCESSED / "meetings.parquet")
    rows = frame(signals, decisions, meetings)
    results = {"primary": compare(rows, PRIMARY, args.first_year)}
    scheduled = rows[~rows["unscheduled"].astype(bool)]
    results["primary, scheduled meetings only"] = compare(scheduled, PRIMARY, args.first_year)
    for name, spec in SECONDARY.items():
        results[name] = compare(rows, spec, args.first_year)
    RESULTS.write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    for name, r in results.items():
        lo, hi = r["gain_95"]
        print(f"{name}: n={r['n_test']} from {r['first_test_year']}, log score {r['log_score_model']:.4f} vs "
              f"{r['log_score_baseline']:.4f}, gain {r['gain']:+.4f} [{lo:+.4f}, {hi:+.4f}]; "
              f"accuracy {r['accuracy_model']:.3f} vs {r['accuracy_baseline']:.3f}; "
              f"coef {r['coef_full_sample']}; converged {r['all_fits_converged']}")  # fmt: skip
    print(f"wrote {RESULTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
