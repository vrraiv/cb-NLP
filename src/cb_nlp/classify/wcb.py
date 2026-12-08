"""The WCB hand labels as training data, and the scores every model is compared on.

``wcb_labeled.parquet`` holds 25,000 sentences (1,000 for each of 25 central banks) with three
labels, in three published train/validation/test splits (70/15/15) keyed by ``seed``. The
sentences are the same in every seed; only the assignment to splits differs. So the seeds are
never pooled: a sentence in one seed's test set is in another seed's training set.

Text. WCB sentences are lower-cased, with typographic quotes, non-breaking spaces and the
hyphen artefacts of its PDF extraction left in. :func:`normalise` is the one function applied
to a sentence before it reaches a model, in training and in scoring alike. Of our 6,969
segments that are also WCB hand-labelled sentences, 88.5% equal the WCB text after it; the rest
differ by those artefacts ("face- to-face").

Scores. Macro-F1 per task on a seed's test split, and for stance the F1 of each class
(``irrelevant`` is 3% of sentences). Reported for all 25 banks, for the ten of our eleven banks
that WCB covers (Norges Bank is not in it), and for 2015 onwards.
"""

from __future__ import annotations

import re
import unicodedata

import pandas as pd
from sklearn.metrics import f1_score

from cb_nlp.paths import PROCESSED

WCB_LABELED = PROCESSED / "wcb_labeled.parquet"
TASKS: dict[str, tuple[str, ...]] = {
    "stance": ("hawkish", "dovish", "neutral", "irrelevant"),
    "temporal": ("forward looking", "not forward looking"),
    "certainty": ("certain", "uncertain"),
}
# Our bank code -> WCB's name for the same bank. Norges Bank is not among WCB's 25.
OUR_BANKS = {
    "fed": "federal_reserve_system", "ecb": "european_central_bank", "boe": "bank_of_england",
    "boj": "bank_of_japan", "boc": "bank_of_canada", "rba": "reserve_bank_of_australia",
    "snb": "swiss_national_bank", "bok": "bank_of_korea", "rbi": "reserve_bank_of_india",
    "banxico": "bank_of_mexico",
}  # fmt: skip
_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """The form in which a sentence is given to a model: NFKC, lower case, single spaces."""
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text).lower()).strip()


def load(path=WCB_LABELED) -> pd.DataFrame:
    """All three seeds, with ``text`` (normalised) and one integer column per task."""
    frame = pd.read_parquet(path)
    frame["text"] = frame["sentence"].map(normalise)
    for task, classes in TASKS.items():
        frame[f"y_{task}"] = frame[task].map({c: i for i, c in enumerate(classes)}).astype("int64")
    return frame


def split(frame: pd.DataFrame, seed: int) -> dict[str, pd.DataFrame]:
    """``{"train": ..., "val": ..., "test": ...}`` of one seed."""
    one = frame[frame["seed"] == seed]
    return {name: part.reset_index(drop=True) for name, part in one.groupby("split")}


def scores(
    truth: pd.DataFrame, predicted: dict[str, list[int]], tasks: dict | None = None
) -> dict[str, float]:
    """Macro-F1 per task, and per-class F1 for stance, on the rows of ``truth``. ``tasks``
    (name -> classes) defaults to the WCB tasks; a task other than stance gets its per-class
    F1 too when ``tasks`` is given.

    ``predicted`` maps a task to predicted class indices, in the row order of ``truth``.
    """
    out: dict[str, float] = {}
    for task, classes in (tasks or TASKS).items():
        if task not in predicted:
            continue
        labels = list(range(len(classes)))
        y, p = truth[f"y_{task}"].to_numpy(), predicted[task]
        out[task] = f1_score(y, p, labels=labels, average="macro", zero_division=0)
        if task == "stance" or tasks is not None:
            each = f1_score(y, p, labels=labels, average=None, zero_division=0)
            out.update(
                {f"{task}/{c or '(empty)'}": float(v) for c, v in zip(classes, each, strict=True)}
            )
    return out


def report(truth: pd.DataFrame, predicted: dict[str, list[int]]) -> pd.DataFrame:
    """:func:`scores` on all rows, on our ten banks and on 2015 onwards; one row each."""
    subsets = {
        "all 25 banks": pd.Series(True, index=truth.index),
        "our 10 banks": truth["bank"].isin(OUR_BANKS.values()),
        "2015 onwards": truth["year"] >= 2015,
    }
    rows = {}
    for name, mask in subsets.items():
        keep = mask.to_numpy()
        if not keep.any():
            continue  # e.g. a held-out bank that is not one of ours
        part = {
            task: [v for v, k in zip(values, keep, strict=True) if k]
            for task, values in predicted.items()
        }
        rows[name] = {"n": int(keep.sum()), **scores(truth[keep], part)}
    return pd.DataFrame(rows).T
