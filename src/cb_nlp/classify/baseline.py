"""Floor for the encoder: word and character n-grams with logistic regression.

    uv run python -m cb_nlp.classify.baseline

One model per task, fitted on a seed's training split and scored on its test split. No model
download and no GPU. An encoder that does not beat this by a clear margin is not worth its cost.
"""

from __future__ import annotations

import argparse

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline, make_union

from cb_nlp.classify import wcb


def model():
    features = make_union(
        TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
        TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True),
    )
    return make_pipeline(
        features, LogisticRegression(C=10.0, max_iter=2000, class_weight="balanced")
    )


def fit_predict(train: pd.DataFrame, test: pd.DataFrame) -> dict[str, list[int]]:
    out = {}
    for task in wcb.TASKS:
        out[task] = model().fit(train["text"], train[f"y_{task}"]).predict(test["text"]).tolist()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--leave-one-bank-out", action="store_true", help="also 25 transfer runs")
    args = parser.parse_args(argv)
    frame = wcb.load()
    per_seed = []
    for seed in sorted(frame["seed"].unique()):
        parts = wcb.split(frame, seed)
        per_seed.append(wcb.report(parts["test"], fit_predict(parts["train"], parts["test"])))
    mean = sum(per_seed) / len(per_seed)
    spread = pd.concat(per_seed).groupby(level=0).std().loc[mean.index]
    print("Test split, mean over the three seeds:")
    print(mean.round(3).to_string())
    print("Standard deviation over seeds:")
    print(spread.drop(columns="n").round(3).to_string())
    if args.leave_one_bank_out:
        one = frame[frame["seed"] == frame["seed"].min()]
        rows = {}
        for bank in sorted(one["bank"].unique()):
            held = one[one["bank"] == bank].reset_index(drop=True)
            rows[bank] = wcb.scores(held, fit_predict(one[one["bank"] != bank], held))
        lobo = pd.DataFrame(rows).T
        print("Leave one bank out (train on 24 banks' 24,000 sentences, test on the 25th):")
        print(lobo[list(wcb.TASKS)].round(3).to_string())
        print("mean", lobo[list(wcb.TASKS)].mean().round(3).to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
