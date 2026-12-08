"""Meeting signals: the sentence scores of each text averaged into one row per bank, meeting and
document role.

    uv run python -m cb_nlp.signals.meeting

Sentences. Those of the canonical text of each meeting and role (``decision_text``,
``deliberation_text``; press conferences are outside version 1), labelable, with scores in
``segment_scores`` (stance) and ``segment_assess`` (the codebook's fields).

Signals. With ``p_hawk(i)``, ``p_dove(i)`` the stance model's probabilities for sentence ``i``:

- ``stance`` = mean of ``p_hawk(i) - p_dove(i)`` over the sentences whose most probable stance
  is not ``irrelevant``; -1 all dovish, +1 all hawkish. ``stance_no_wcb`` leaves out the
  sentences in the WCB training labels (the stance model saw their labels);
  ``stance_forward`` keeps only the forward-looking ones.
- ``dir_<subject>_<topic>`` = mean ``direction_score`` (``p_stronger - p_weaker``) over the
  sentences tagged with the subject (``both`` counts for domestic and for global) and the topic,
  and ``share_<subject>_<topic>`` their share of the text's sentences.
- ``risk_<class>`` = mean probability of each risk class over all sentences; ``risk_tilt`` =
  ``risk_upside - risk_downside``; ``risk_tilt_<topic>`` the same on hard labels, for the risks
  to one variable, per sentence of the text.

Every mean comes with ``n_<signal>``, the sentences behind it; a signal with none is NaN.

Timing. ``counts_toward`` is the bank's first meeting announced after the text's release date
(decided 2026-12-07). Strictly after: a statement released with its decision counts toward the
next meeting, and minutes released after the next meeting toward the one after that.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from cb_nlp.paths import PROCESSED

SIGNALS = PROCESSED / "meeting_signals.parquet"
ROLES = ("decision_text", "deliberation_text")
SUBJECTS = {"domestic": ("domestic", "both"), "global": ("global", "both")}
TOPICS = ("activity", "labour", "inflation", "financial")
RISKS = ("upside", "downside", "balanced", "unspecified")
KEY = ["bank", "meeting_id", "doc_role"]


def counts_toward(texts: pd.DataFrame, meetings: pd.DataFrame) -> pd.Series:
    """For each text (``bank``, ``release_date``), the first meeting of its bank announced
    strictly after the release; None after the bank's last meeting or with no release date."""
    out = pd.Series(None, index=texts.index, dtype=object)
    released = pd.to_datetime(texts["release_date"])
    for bank, index in texts.groupby("bank").groups.items():
        mine = meetings[meetings["bank"] == bank]
        days = pd.to_datetime(mine["announcement_date"])
        order = np.argsort(days.to_numpy(), kind="stable")
        days, ids = days.to_numpy()[order], mine["meeting_id"].to_numpy()[order]
        rel = released.loc[index]
        pos = np.searchsorted(days, rel.to_numpy(), side="right")
        out.loc[index] = [
            ids[p] if p < len(ids) and not pd.isna(r) else None
            for p, r in zip(pos, rel, strict=True)
        ]
    return out


def sentences(segments: pd.DataFrame, scores: pd.DataFrame, assess: pd.DataFrame) -> pd.DataFrame:
    """The sentences behind the signals, with their stance and codebook scores."""
    keep = (
        segments["canonical"]
        & segments["in_scope_v1"]
        & segments["labelable"]
        & segments["doc_role"].isin(ROLES)
    )
    cols = ["segment_id", "doc_id", *KEY, "release_date", "in_wcb_labeled"]
    out = segments.loc[keep, cols]
    stance = scores[["segment_id", "stance_score", "stance", "temporal"]]
    fields = ["subject", "topic", "direction_score", "risk", "risk_to"]
    codebook = assess[["segment_id", *fields, *(f"p_risk_{r}" for r in RISKS)]]
    return out.merge(stance, on="segment_id").merge(codebook, on="segment_id")


def _mean(rows: pd.DataFrame, value: pd.Series, mask: pd.Series, name: str) -> pd.DataFrame:
    grouped = value.where(mask).groupby([rows[k] for k in KEY])
    return pd.DataFrame({name: grouped.mean(), f"n_{name}": grouped.count()})


def aggregate(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per bank, meeting and role from the sentences of :func:`sentences`."""
    by = rows.groupby(KEY)
    docs = by["doc_id"].nunique()
    if (docs > 1).any():
        raise ValueError(f"more than one text for {docs[docs > 1].index.tolist()[:3]}")
    out = pd.DataFrame(
        {"doc_id": by["doc_id"].first(), "release_date": by["release_date"].first(),
         "n_sentences": by.size()}
    )  # fmt: skip
    relevant = rows["stance"].astype(str) != "irrelevant"
    parts = [
        _mean(rows, rows["stance_score"], relevant, "stance"),
        _mean(rows, rows["stance_score"], relevant & ~rows["in_wcb_labeled"], "stance_no_wcb"),
        _mean(rows, rows["stance_score"], relevant & (rows["temporal"].astype(str) ==
              "forward looking"), "stance_forward"),
    ]  # fmt: skip
    for subject, tags in SUBJECTS.items():
        for topic in TOPICS:
            on = rows["subject"].isin(tags) & (rows["topic"] == topic)
            part = _mean(rows, rows["direction_score"], on, f"dir_{subject}_{topic}")
            part[f"share_{subject}_{topic}"] = part[f"n_dir_{subject}_{topic}"] / out["n_sentences"]
            parts.append(part)
    for risk in RISKS:
        parts.append(by[f"p_risk_{risk}"].mean().rename(f"risk_{risk}").to_frame())
    out = out.join(parts)
    out["risk_tilt"] = out["risk_upside"] - out["risk_downside"]
    sign = rows["risk"].map({"upside": 1.0, "downside": -1.0}).fillna(0.0)
    for topic in ("activity", "inflation"):
        tilt = (sign * (rows["risk_to"] == topic)).groupby([rows[k] for k in KEY]).sum()
        out[f"risk_tilt_{topic}"] = tilt / out["n_sentences"]
    return out.reset_index()


def build(
    segments: pd.DataFrame, scores: pd.DataFrame, assess: pd.DataFrame, meetings: pd.DataFrame
) -> pd.DataFrame:
    out = aggregate(sentences(segments, scores, assess))
    out.insert(4, "counts_toward", counts_toward(out, meetings))
    return out.sort_values(KEY).reset_index(drop=True)


def main() -> int:
    segments = pd.read_parquet(PROCESSED / "segments.parquet")
    scores = pd.read_parquet(PROCESSED / "segment_scores.parquet")
    assess = pd.read_parquet(PROCESSED / "segment_assess.parquet")
    meetings = pd.read_parquet(PROCESSED / "meetings.parquet")
    out = build(segments, scores, assess, meetings)
    out.to_parquet(SIGNALS, index=False)
    print(f"wrote {len(out):,} rows to {SIGNALS}")
    print(out.groupby(["bank", "doc_role"]).size().unstack(fill_value=0).to_string())
    print("no meeting to count toward (after the last):", int(out["counts_toward"].isna().sum()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
